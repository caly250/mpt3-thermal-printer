# -*- coding: utf-8 -*-
"""
cliphtml.py -- 从剪贴板读取【富文本格式】，还原被吃掉的换行

问题背景:
  从 AI 网页 / 聊天窗口复制文字，Windows 剪贴板的纯文本格式里
  【换行符是 0 个】—— 段落是 HTML <p> 标签换的，转纯文本时全被吃掉，
  478 个字连成一整行，粘到编辑器里就是一大坨。

解法:
  剪贴板里同时存了 HTML 格式（"HTML Format"），里面有 <p>/<br>/<li> 结构。
  读它、解析它，就能完整还原段落、标题、列表、表格。

用法:
  import cliphtml
  text, source = cliphtml.get_best_text()   # source: "html" / "plain" / None
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import html as _html
import io
import os
import re
import time
import urllib.parse
import urllib.request
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# --- 64 位下必须声明返回类型，否则指针被截断
user32.OpenClipboard.argtypes = [ctypes.c_void_p]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.restype = wintypes.UINT
user32.GetClipboardFormatNameW.argtypes = [wintypes.UINT, wintypes.LPWSTR, ctypes.c_int]
user32.GetClipboardFormatNameW.restype = ctypes.c_int

kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
kernel32.GlobalSize.restype = ctypes.c_size_t

CF_UNICODETEXT = 13
CF_TEXT = 1


def _open_clip(retries=6):
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.04)
    return False


def _read_raw(fmt_id):
    """读取指定格式的原始字节"""
    if not _open_clip():
        return None
    try:
        h = user32.GetClipboardData(fmt_id)
        if not h:
            return None
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            return None
        try:
            size = kernel32.GlobalSize(h)
            if size <= 0:
                return None
            return ctypes.string_at(ptr, size)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def list_formats() -> list[str]:
    """列出剪贴板里当前所有格式名（排障用）"""
    names = []
    if not _open_clip():
        return names
    try:
        fmt = 0
        while True:
            fmt = user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            if fmt < 0xC000:            # 标准格式
                names.append(f"#{fmt}")
            else:
                buf = ctypes.create_unicode_buffer(256)
                n = user32.GetClipboardFormatNameW(fmt, buf, 256)
                names.append(buf.value if n else f"#{fmt}")
    finally:
        user32.CloseClipboard()
    return names


def _extract_html_fragment(data: bytes) -> str:
    """
    CF_HTML 带一段 ASCII 头，标明 fragment 的【字节】偏移。
    必须按字节切片再解码，否则中文会错位。
    """
    head = data[:4096].decode("ascii", "ignore")
    m1 = re.search(r"StartFragment:(\d+)", head)
    m2 = re.search(r"EndFragment:(\d+)", head)
    if m1 and m2:
        s, e = int(m1.group(1)), int(m2.group(1))
        if 0 <= s < e <= len(data):
            return data[s:e].decode("utf-8", "replace")
    for tag in (b"<html", b"<body", b"<HTML", b"<BODY"):
        i = data.find(tag)
        if i >= 0:
            return data[i:].decode("utf-8", "replace")
    return data.decode("utf-8", "replace")


def has_html() -> bool:
    fmt = user32.RegisterClipboardFormatW("HTML Format")
    return bool(_read_raw(fmt))


def get_html_with_meta() -> tuple[str | None, str]:
    """读取剪贴板的 HTML 格式及其 SourceURL，返回 (fragment, source_url)"""
    fmt = user32.RegisterClipboardFormatW("HTML Format")
    if not fmt:
        return None, ""
    raw = _read_raw(fmt)
    if not raw:
        return None, ""
    head = raw[:4096].decode("ascii", "ignore")
    m = re.search(r"SourceURL:([^\r\n]+)", head)
    source_url = m.group(1).strip() if m else ""
    return _extract_html_fragment(raw), source_url


def get_html() -> str | None:
    """读取剪贴板的 HTML 格式（没有则 None）"""
    frag, _ = get_html_with_meta()
    return frag


# ================================================================ 图片缓存提取
IMG_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_clip_imgs")
_IMG_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff")


def _pil_to_white_rgb(im):
    """把含透明通道的图像合成到纯白底并转为 RGB"""
    from PIL import Image
    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    if has_alpha:
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    if im.mode != "RGB":
        return im.convert("RGB")
    return im


def _save_pil_to_cache(im) -> str | None:
    """将 PIL 图像按内容 SHA1 前 12 位缓存为 PNG，返回正斜杠绝对路径"""
    if im is None or im.width < 8 or im.height < 8:
        return None
    try:
        im = _pil_to_white_rgb(im)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        data = buf.getvalue()
        h = hashlib.sha1(data).hexdigest()[:12]
        os.makedirs(IMG_CACHE_DIR, exist_ok=True)
        out_path = os.path.join(IMG_CACHE_DIR, f"{h}.png")
        if not os.path.exists(out_path):
            with open(out_path, "wb") as f:
                f.write(data)
        return out_path.replace("\\", "/")
    except Exception:
        return None


def _save_img_src(src: str, base_url: str = "") -> str | None:
    """解析 HTML <img> 的 src（data/file/本地路径/http）并缓存为本地 PNG"""
    if not src:
        return None
    src = _html.unescape(src).strip()
    if not src:
        return None
    try:
        from PIL import Image

        # 1. data:image/...;base64,...
        if src.lower().startswith("data:image/"):
            m = re.match(r"^data:image/[^;]+;base64,(.+)$", src, re.DOTALL | re.IGNORECASE)
            if not m:
                return None
            raw = base64.b64decode(m.group(1).strip())
            with Image.open(io.BytesIO(raw)) as im:
                return _save_pil_to_cache(im)

        # 相对路径用 base_url 补全
        parsed = urllib.parse.urlparse(src)
        is_win_abs = len(src) >= 2 and src[1] == ":" and src[0].isalpha()
        if not parsed.scheme and not is_win_abs and not src.startswith("\\\\") and base_url:
            src = urllib.parse.urljoin(base_url, src)
            parsed = urllib.parse.urlparse(src)

        # 2. file:// 或本地路径
        if parsed.scheme.lower() == "file":
            path = urllib.parse.unquote(parsed.path or "")
            if parsed.netloc and parsed.netloc.lower() != "localhost":
                local_path = f"//{parsed.netloc}{path}"
            else:
                if len(path) >= 3 and path[0] == "/" and path[2] == ":":
                    path = path[1:]
                local_path = path.replace("/", os.sep)
            if os.path.exists(local_path):
                with Image.open(local_path) as im:
                    return _save_pil_to_cache(im)
            return None

        if is_win_abs or src.startswith("\\\\") or (not parsed.scheme and os.path.exists(src)):
            if os.path.exists(src):
                with Image.open(src) as im:
                    return _save_pil_to_cache(im)
            return None

        # 3. http:// / https://
        if parsed.scheme.lower() in ("http", "https"):
            req = urllib.request.Request(
                src,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read()
            with Image.open(io.BytesIO(raw)) as im:
                return _save_pil_to_cache(im)
    except Exception:
        return None
    return None


def get_plain() -> str | None:
    """读取剪贴板的纯文本（Unicode）"""
    raw = _read_raw(CF_UNICODETEXT)
    if not raw:
        return None
    try:
        return raw.decode("utf-16-le", "replace").rstrip("\x00")
    except Exception:
        return None


# ================================================================ HTML 解析
from html.parser import HTMLParser      # noqa: E402

_SKIP_TAGS = {"script", "style", "head", "meta", "link", "title"}
_BLOCK_TAGS = {"p", "div", "section", "article", "header", "footer",
               "main", "aside", "figure", "figcaption", "dd", "dt"}
_HEAD_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


class _MD(HTMLParser):
    """
    HTML -> Markdown 风格文本

    输出 Markdown 而不是直接输出纯文本，是为了复用 textdoc.clean_markdown
    里已有的"表格/列表/引用转热敏排版"逻辑。
    """

    def __init__(self, base_url: str = "", extract_images: bool = True):
        super().__init__(convert_charrefs=True)
        self.buf: list[str] = []
        self.skip = 0
        self.pre = 0
        self.base_url = base_url
        self.extract_images = extract_images
        self.img_count = 0
        # 列表栈: ("ul"|"ol", 计数器)
        self.lists: list[list] = []
        # 表格
        self.table_depth = 0
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.in_quote = 0

    # ---------------- 工具
    def _emit(self, s: str):
        self.buf.append(s)

    def _nl(self, n=1):
        """加换行（避免连续重复）"""
        cur = "".join(self.buf[-2:]) if self.buf else ""
        if cur.endswith("\n" * n):
            return
        self._emit("\n" * n)

    def _flush_cell(self):
        if self.cell is not None and self.row is not None:
            raw = "".join(self.cell)
            if "{IMG:" in raw:
                lines = []
                for ln in raw.splitlines():
                    ln = re.sub(r"[ \t\r\u00a0]+", " ", ln).strip()
                    if ln:
                        lines.append(ln)
                txt = "\n".join(lines)
            else:
                txt = raw.strip().replace("\n", " ")
                txt = re.sub(r"\s+", " ", txt)
            self.row.append(txt)
            self.cell = None

    # ---------------- 开始标签
    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in _SKIP_TAGS:
            self.skip += 1
            return
        if self.skip:
            return

        if t == "base":
            for k, v in attrs:
                if k.lower() == "href" and v:
                    self.base_url = v.strip()
            return

        if t == "img":
            if self.extract_images:
                src = ""
                for k, v in attrs:
                    if k.lower() == "src" and v:
                        src = v
                        break
                p = _save_img_src(src, self.base_url)
                if p:
                    self.img_count += 1
                    tag_line = f"{{IMG:{p}}}"
                    if self.cell is not None:
                        self.cell.append(f"\n{tag_line}\n")
                    else:
                        self._nl()
                        self._emit(tag_line + "\n")
            return

        if t == "br":
            if self.cell is not None:
                self.cell.append("\n")
            else:
                self._emit("\n")
            return
        if t == "hr":
            self._nl()
            self._emit("---\n")
            return
        if t == "pre":
            self.pre += 1
            self._nl()
            self._emit("```\n")
            return
        if t in _HEAD_TAGS:
            self._nl()
            self._emit("#" * _HEAD_TAGS[t] + " ")
            return
        if t in _BLOCK_TAGS:
            if self.cell is not None:
                self.cell.append("\n")
            else:
                self._nl()
            return
        if t == "blockquote":
            self.in_quote += 1
            self._nl()
            self._emit("> ")
            return
        if t == "ul":
            self._nl()
            self.lists.append(["ul", 0])
            return
        if t == "ol":
            self._nl()
            self.lists.append(["ol", 0])
            return
        if t == "li":
            self._nl()
            if self.lists:
                kind, cnt = self.lists[-1]
                if kind == "ol":
                    cnt += 1
                    self.lists[-1][1] = cnt
                    self._emit(f"{cnt}. ")
                else:
                    self._emit("- ")
            else:
                self._emit("- ")
            return
        if t == "table":
            self.table_depth += 1
            self._nl()
            self.rows = []
            return
        if t == "tr":
            self._flush_cell()
            self.row = []
            return
        if t in ("td", "th"):
            self._flush_cell()
            self.cell = []
            return
        if t in ("strong", "b"):
            self._emit("**")
            return
        if t in ("em", "i"):
            self._emit("*")
            return
        if t == "code" and not self.pre:
            self._emit("`")
            return

    # ---------------- 结束标签
    def handle_endtag(self, tag):
        t = tag.lower()
        if t in _SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return

        if t == "pre":
            self.pre = max(0, self.pre - 1)
            self._nl()
            self._emit("```\n")
            return
        if t in _HEAD_TAGS:
            self._nl()
            return
        if t in _BLOCK_TAGS:
            if self.cell is not None:
                self.cell.append("\n")
            else:
                self._nl()
            return
        if t == "blockquote":
            self.in_quote = max(0, self.in_quote - 1)
            self._nl()
            return
        if t in ("ul", "ol"):
            if self.lists:
                self.lists.pop()
            self._nl()
            return
        if t == "li":
            self._nl()
            return
        if t in ("td", "th"):
            self._flush_cell()
            return
        if t == "tr":
            self._flush_cell()
            if self.row is not None:
                self.rows.append(self.row)
                self.row = None
            return
        if t == "table":
            self._flush_cell()
            self._emit_table()
            self.table_depth = max(0, self.table_depth - 1)
            self._nl()
            return
        if t in ("strong", "b"):
            self._emit("**")
            return
        if t in ("em", "i"):
            self._emit("*")
            return
        if t == "code" and not self.pre:
            self._emit("`")
            return

    # ---------------- 文本
    def handle_data(self, data):
        if self.skip:
            return
        if self.cell is not None:
            self.cell.append(data)
            return
        if self.pre:
            self._emit(data)
            return
        # 普通文本：把 HTML 里的软换行/多余空白压成单空格
        s = re.sub(r"[ \t\r\n\u00a0]+", " ", data)
        if s.strip() == "" and (not self.buf or "".join(self.buf[-1:]).endswith(("\n", " "))):
            return
        self._emit(s)

    # ---------------- 表格输出
    def _emit_table(self):
        if not self.rows:
            return
        if any("{IMG:" in c for r in self.rows for c in r):
            out: list[str] = []
            for r in self.rows:
                for cell in r:
                    c = cell.strip()
                    if not c:
                        continue
                    lines = [ln.strip() for ln in c.splitlines() if ln.strip()]
                    if not lines:
                        continue
                    first_img = next(
                        (idx for idx, ln in enumerate(lines) if ln.startswith("{IMG:")),
                        len(lines),
                    )
                    for idx, ln in enumerate(lines):
                        if ln.startswith("{IMG:"):
                            out.append(ln)
                        elif idx < first_img:
                            out.append(ln if ln.startswith("[") else f"[B]{ln}")
                        else:
                            out.append(ln if ln.startswith("[") else f"[C]{ln}")
                    out.append("---")
            if out:
                self._emit("\n" + "\n".join(out) + "\n")
            return
        ncol = max(len(r) for r in self.rows)
        rows = [r + [""] * (ncol - len(r)) for r in self.rows]
        out = []
        out.append("| " + " | ".join(rows[0]) + " |")
        out.append("|" + "|".join(["---"] * ncol) + "|")
        for r in rows[1:]:
            out.append("| " + " | ".join(r) + " |")
        self._emit("\n" + "\n".join(out) + "\n")


_LATEX_MAP = {
    r"$\rightarrow$": "→", r"$\leftarrow$": "←",
    r"$\Rightarrow$": "⇒", r"$\Leftarrow$": "⇐",
    r"$\leftrightarrow$": "↔", r"$\uparrow$": "↑", r"$\downarrow$": "↓",
    r"$\le$": "≤", r"$\leq$": "≤", r"$\ge$": "≥", r"$\geq$": "≥",
    r"$\neq$": "≠", r"$\approx$": "≈", r"$\times$": "×",
    r"$\div$": "÷", r"$\pm$": "±", r"$\infty$": "∞",
    r"$\alpha$": "α", r"$\beta$": "β", r"$\gamma$": "γ", r"$\delta$": "δ",
    r"$\Delta$": "Δ", r"$\mu$": "μ", r"$\pi$": "π", r"$\sigma$": "σ",
    r"$\Sigma$": "Σ", r"$\omega$": "ω", r"$\Omega$": "Ω",
    r"$\circ$": "°", r"$\degree$": "°", r"$\cdot$": "·",
}

# 只保留单个字面量的裸反斜杠命令
_LATEX_BARE = [
    (re.compile(r"\\rightarrow\b"), "→"),
    (re.compile(r"\\leftarrow\b"), "←"),
    (re.compile(r"\\Rightarrow\b"), "⇒"),
    (re.compile(r"\\times\b"), "×"),
    (re.compile(r"\\pm\b"), "±"),
    (re.compile(r"\\leq?\b"), "≤"),
    (re.compile(r"\\geq?\b"), "≥"),
    (re.compile(r"\\neq\b"), "≠"),
]


def _postprocess(md: str) -> str:
    """
    HTML 转出来的 Markdown 后处理

    修正 Google Docs / AI 网页导出的两个典型毛病:
      1. 每个段落都被包成 <li><p>，导致出现大量【空的 - 行】
      2. 公式残留 $\\rightarrow$ 这类 LaTeX 记号
    """
    if not md:
        return md

    saved_imgs: list[str] = []
    def _save_img_line(m):
        saved_imgs.append(m.group(1))
        return f"\uE0E2IMG{len(saved_imgs) - 1}\uE0E3"

    md = re.sub(r"^[ \t]*(\{IMG:[^\n]+\})[ \t]*$", _save_img_line, md, flags=re.MULTILINE)

    # --- LaTeX -> Unicode
    for k, v in _LATEX_MAP.items():
        md = md.replace(k, v)
    for pat, v in _LATEX_BARE:
        md = pat.sub(v, md)
    # 剩下的 $...$ 包裹直接去壳（热敏纸上显示不了公式）
    md = re.sub(r"\$([^$\n]{1,40})\$", r"\1", md)

    lines = md.split("\n")
    out: list[str] = []
    pending_bullet = None      # 等待挂载内容的 "- "

    for ln in lines:
        stripped = ln.strip()

        # 纯项目符号行（后面没内容）-> 暂存，等真正内容来了再拼
        if stripped in ("-", "*", "+"):
            pending_bullet = "- "
            continue

        # 有内容的项目符号行
        m = re.match(r"^(\s*)[-*+]\s+(.*)$", ln)
        if m:
            indent, body = m.group(1), m.group(2).strip()
            if pending_bullet:
                body = body                   # 内容接上，保持一个项目符号
                pending_bullet = None
            if body:
                out.append(f"{indent}- {body}")
            continue

        # 普通行
        if pending_bullet:
            if stripped:
                out.append(pending_bullet + stripped)
                pending_bullet = None
            else:
                continue                      # 空行直接丢弃
            continue

        out.append(ln)

    # 连续空行压成一个
    squeezed: list[str] = []
    for ln in out:
        if not ln.strip() and squeezed and not squeezed[-1].strip():
            continue
        squeezed.append(ln)

    # 去头尾空行
    while squeezed and not squeezed[0].strip():
        squeezed.pop(0)
    while squeezed and not squeezed[-1].strip():
        squeezed.pop()

    res = "\n".join(squeezed)
    for idx, val in enumerate(saved_imgs):
        res = res.replace(f"\uE0E2IMG{idx}\uE0E3", val)
    return res


def html_to_markdown(html_str: str, base_url: str = "", extract_images: bool = True) -> str:
    """HTML -> Markdown 风格文本"""
    if not html_str:
        return ""
    p = _MD(base_url=base_url, extract_images=extract_images)
    try:
        p.feed(html_str)
        p.close()
    except Exception:
        pass
    txt = "".join(p.buf)
    txt = _html.unescape(txt)
    # 清理空白
    txt = re.sub(r"[ \t]+\n", "\n", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return _postprocess(txt.strip())


# ================================================================ 兜底自动分段
_SENT_END = "。！？；!?;"
_HARD_END = "。！？!?"


def auto_paragraph(text: str, soft=60, hard=120) -> str:
    """
    纯文本完全没有换行时的兜底：按句子重新分段

    只在原文【没有任何换行】时启用。规则:
      · 遇到 。！？ 且当前行已超过 soft 字     -> 断行
      · 当前行超过 hard 字，遇 ，、 也断行
      · 不动英文单词内部
    """
    if not text:
        return text
    if "\n" in text:
        return text

    out: list[str] = []
    cur = ""
    for ch in text:
        cur += ch
        n = len(cur)
        if ch in _HARD_END and n >= soft:
            out.append(cur.strip())
            cur = ""
        elif n >= hard and ch in "，、,：" :
            out.append(cur.strip())
            cur = ""
        elif n >= hard * 2:
            out.append(cur.strip())
            cur = ""
    if cur.strip():
        out.append(cur.strip())
    return "\n".join(x for x in out if x)


# ================================================================ 统一入口
def get_clipboard_image() -> list[str]:
    """读取剪贴板中的图片（截图或复制的图片文件），保存/返回正斜杠路径列表"""
    try:
        from PIL import ImageGrab
        item = ImageGrab.grabclipboard()
        if item is None:
            return []
        if isinstance(item, list):
            out: list[str] = []
            for p in item:
                if isinstance(p, str) and os.path.isfile(p) and p.lower().endswith(_IMG_EXTS):
                    out.append(p.replace("\\", "/"))
            return out
        p = _save_pil_to_cache(item)
        return [p] if p else []
    except Exception:
        return []


def get_best_text(prefer_html=True):
    """
    取剪贴板文本，优先用 HTML 格式（能还原段落与图片）

    返回 (text, source)
      source: "html" / "plain" / None
    """
    if prefer_html:
        h, src_url = get_html_with_meta()
        if h:
            md = html_to_markdown(h, base_url=src_url)
            if md and md.strip():
                return md, "html"

    t = get_plain()
    if t:
        # 纯文本完全没有换行时，按句子兜底分段
        if "\n" not in t and len(t) > 150:
            t = auto_paragraph(t)
        return t, "plain"
    return "", None


# ================================================================ 诊断入口
if __name__ == "__main__":
    try:
        import sys
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print("=" * 74)
    print("  剪贴板诊断")
    print("=" * 74)

    fmts = list_formats()
    print(f"  可用格式 ({len(fmts)}): {fmts}")

    plain = get_plain() or ""
    print(f"\n  纯文本长度: {len(plain)} 字符")
    print(f"  纯文本换行数: {plain.count(chr(10))}")

    h = get_html()
    print(f"\n  HTML 格式: {'有 ✔' if h else '无 ✘'}")
    if h:
        print(f"  HTML 长度: {len(h)} 字符")
        print(f"  HTML 片段前 400 字:")
        print("  " + repr(h[:400]))

    text, src = get_best_text()
    print()
    print("=" * 74)
    print(f"  最终取用: {src}  长度 {len(text)}  行数 {len(text.splitlines())}")
    print("=" * 74)
    for i, ln in enumerate(text.split("\n")[:35]):
        print(f"  [{i:>2}] {ln[:70]}")
    if len(text.split("\n")) > 35:
        print(f"  ... 还有 {len(text.split(chr(10)))-35} 行")

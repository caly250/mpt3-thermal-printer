# -*- coding: utf-8 -*-
"""
textdoc.py -- 热敏打印机文本排版引擎

把带标记的文本渲染成 576 点宽的位图，专为 80mm 热敏纸设计。

支持的标记语法（写在小票模板里很方便）:

    # 标题           居中 + 2倍大 + 加粗
    ## 副标题        居中 + 1.4倍 + 加粗
    ---              分隔线（整宽横线）
    ===              双线分隔
    普通文字          按当前对齐方式输出
    [C]文字          本行居中
    [L]文字          本行左对齐
    [R]文字          本行右对齐
    [B]文字          本行加粗
    [U]文字          本行下划线
    [S3]文字         本行 3 倍大
    [BR]             空一行
    {QR:内容}        二维码（居中）
    {BAR:内容}       条形码 CODE128（居中）
    {IMG:路径}       插入图片（按宽度自适应）
    {FEED:3}         走纸 3 行
    {CUT}            切纸

字号以「点」为单位，203 DPI 下 1pt ≈ 2.82px。
默认正文 9pt ≈ 26px，在 80mm 纸上大约 3.2mm 高，清晰易读。
"""
from __future__ import annotations

import os
import re
import sys

from PIL import Image, ImageDraw, ImageFont

# 打印机规格
DPI = 203.0
MM_PER_DOT = 25.4 / DPI
PT_TO_PX = DPI / 72.0            # 1pt = 2.8194 px

# 字体候选（按优先级）
FONT_REGULAR = ("msyh.ttc", "simhei.ttf", "simsun.ttc", "arial.ttf")
FONT_BOLD = ("msyhbd.ttc", "simhei.ttf", "arialbd.ttf", "arial.ttf")

FONT_DIR = "C:/Windows/Fonts"

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------- 字体加载
_font_cache: dict[tuple, ImageFont.FreeTypeFont] = {}


def get_font(px: int, bold: bool = False):
    """按像素大小取字体（带缓存）"""
    px = max(6, int(px))
    key = (px, bold)
    if key in _font_cache:
        return _font_cache[key]

    names = FONT_BOLD if bold else FONT_REGULAR
    for n in names:
        p = os.path.join(FONT_DIR, n)
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, px)
                _font_cache[key] = f
                return f
            except Exception:
                continue
    # 兜底
    try:
        f = ImageFont.load_default(size=px)
    except Exception:
        f = ImageFont.load_default()
    _font_cache[key] = f
    return f


def pt_to_px(pt: float) -> int:
    return max(6, int(round(pt * PT_TO_PX)))


def px_to_pt(px: int) -> float:
    return px / PT_TO_PX


# ---------------------------------------------------------------- Markdown 清洗
# 从 AI 网页 / 聊天窗口复制来的文字常带 Markdown 记号，
# 直接打到热敏纸上会露出 ** ### | - 这些符号，排版全乱。
# 这里把记号【转成】本编辑器的排版效果，只洗符号、不改内容。

_MD_FENCE = re.compile(r"^\s*(```|~~~)")                    # 代码围栏
_MD_HR = re.compile(r"^\s*([-*_])\s*(\1\s*){2,}$")          # --- *** ___
_MD_H = re.compile(r"^\s*(#{1,6})\s+(.*)$")                  # ### 标题
_MD_QUOTE = re.compile(r"^\s*>\s?")                          # > 引用
_MD_UL = re.compile(r"^(\s*)[-*+]\s+(.*)$")                  # - 无序列表
_MD_OL = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")              # 1. 有序列表
_MD_TABLE_SEP = re.compile(r"^\s*\|?[\s:\-|]+\|[\s:\-|]*$")  # |---|---|
_MD_TAG = re.compile(r"<[^>\n]{1,80}>")                      # <br> <div> 等标签
_MD_INLINE = [
    (re.compile(r"\*\*\*(.+?)\*\*\*"), r"\1"),   # ***粗斜***
    (re.compile(r"\*\*(.+?)\*\*"), r"\1"),       # **粗体**
    (re.compile(r"(?<!\w)__(.+?)__(?!\w)"), r"\1"),
    (re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)"), r"\1"),   # *斜体*
    (re.compile(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)"), r"\1"),
    (re.compile(r"~~(.+?)~~"), r"\1"),           # ~~删除线~~
    (re.compile(r"`([^`\n]+)`"), r"\1"),         # `代码`
    (re.compile(r"!\[([^\]]*)\]\([^)]*\)"), r"\1"),      # ![图](url)
    (re.compile(r"\[([^\]]+)\]\(([^)]+)\)"), r"\1 (\2)"),  # [文字](url)
    (re.compile(r"\[([^\]]+)\]\[[^\]]*\]"), r"\1"),      # [文字][ref]
]


def _md_inline(s: str) -> str:
    """清洗行内标记（加粗/斜体/代码/链接/标签）"""
    s = _MD_TAG.sub("", s)
    for pat, rep in _MD_INLINE:
        s = pat.sub(rep, s)
    return s.rstrip()


# ---------------------------------------------------------------- 排版标记保护
# ★ 为什么要保护
#   本编辑器的 [C] [R] [B] 等标记，会被 Markdown 的
#   "引用式链接"规则 [文字][引用] 误判。
#   例如 [R][B]合计 会被当成链接，[R] 被吃掉，只剩 "R合计"。
#
#   做法: 清洗前把标记换成私用区字符（U+E0xx），
#         这些字符绝不会匹配任何 Markdown 规则，清洗完再还原。

_LAYOUT_TAGS = ["[C]", "[L]", "[R]", "[B]", "[U]", "[BR]"] + \
               [f"[S{i}]" for i in range(1, 9)]

_TAG2CHAR = {t: chr(0xE0C0 + i) for i, t in enumerate(_LAYOUT_TAGS)}
_CHAR2TAG = {v: k for k, v in _TAG2CHAR.items()}

_TAG_PROTECT_RE = re.compile(r"\[(?:C|L|R|B|U|BR|S[1-8])\]")
_SPECIAL_BLOCK_RE = re.compile(r"^[ \t]*(\{(?:IMG|QR|BAR|FEED|CUT)(?::[^\n]*)?\})[ \t]*$", re.MULTILINE)


def _protect_layout_tags(text: str) -> str:
    """把排版标记换成私用区字符"""
    def _repl(m):
        return _TAG2CHAR.get(m.group(0), m.group(0))
    return _TAG_PROTECT_RE.sub(_repl, text)


def _restore_layout_tags(text: str) -> str:
    """把私用区字符换回排版标记"""
    if not text:
        return text
    out = []
    for ch in text:
        tag = _CHAR2TAG.get(ch)
        out.append(tag if tag else ch)
    return "".join(out)


# ---------------------------------------------------------------- 文本归一化
# ★ 从 AI 网页 / 聊天窗口复制文字时，换行往往【不是】 \n，
#   而是 Unicode 行分隔符 \u2028 / 段落分隔符 \u2029 等。
#   它们看着像回车，但 str.split("\n") 完全不认，结果全挤成一坨。
#   这里统一归一化，粘贴什么都能正确排版。

_LINE_SEP_MAP = {
    "\r\n": "\n",       # Windows
    "\r": "\n",         # 老式 Mac / 某些编辑器
    "\u2028": "\n",     # LINE SEPARATOR      ← AI 网页最爱用
    "\u2029": "\n",     # PARAGRAPH SEPARATOR ← 也是 AI 常用
    "\x0b": "\n",       # 垂直制表 VT
    "\x0c": "\n",       # 换页 FF
    "\x85": "\n",       # NEL (下一行)
    "\u0085": "\n",     # NEL 的 Unicode 写法
    "\u2028\u2028": "\n\n",
}

_SPACE_MAP = {
    "\u00a0": " ",      # NBSP 不换行空格
    "\u2007": " ",      # 数字空格
    "\u202f": " ",      # 窄不换行空格
    "\u2002": " ",      # en space
    "\u2003": " ",      # em space
    "\t": "    ",       # Tab -> 4 空格（热敏纸没有制表位）
}

# 零宽 / 不可见字符，直接删掉
_INVISIBLE = "\u200b\u200c\u200d\u2060\ufeff\u00ad\u180e"


def normalize_text(text: str) -> str:
    """
    把所有"看着像换行/空格但机器不认"的字符统一成标准形式

    这是粘贴外部文本（尤其 AI 网页）能正确排版的关键。
    """
    if not text:
        return text

    # 先处理 \r\n 组合，避免被后面单个 \r 拆分
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # 各种 Unicode 行分隔符 -> \n
    for k, v in _LINE_SEP_MAP.items():
        if k not in ("\r\n", "\r"):
            text = text.replace(k, v)

    # 各种异常空格 -> 普通空格 / 空格串
    for k, v in _SPACE_MAP.items():
        text = text.replace(k, v)

    # 删除零宽字符
    for ch in _INVISIBLE:
        text = text.replace(ch, "")

    # 全角空格保留（中文排版正常需要），但连续多个压成一个
    while "\u3000\u3000\u3000" in text:
        text = text.replace("\u3000\u3000\u3000", "\u3000\u3000")

    return text


def _md_split_row(line: str) -> list[str] | None:
    """把 | a | b | 拆成单元格；不是表格行返回 None"""
    s = line.strip()
    if not s.startswith("|"):
        return None
    cells = [c.strip() for c in s.strip("|").split("|")]
    if len(cells) < 2:
        return None
    return cells


def clean_markdown(text: str, table_width: int = 40) -> str:
    """
    把 Markdown 文本转成本编辑器能正确排版的纯文本

    转成什么:
      # 标题        -> 保持（编辑器本来就支持）
      **粗体**      -> 去掉符号（热敏纸不分粗细）
      ### 标题      -> ## / 标题（3级以上压平成 2 级）
      - 列表        -> · 列表
      1. 列表       -> 1. 列表（保留编号）
      > 引用        -> ｜引用
      | 表格 |      -> 空格对齐的纯文本表
      ``` 代码块    -> 去掉围栏，内容加等宽缩进
      ![图](url)    -> 图 alt
      [字](url)     -> 字 (url)
      <br> 等标签   -> 换行 / 删除
      ---           -> 保持（编辑器支持分隔线）
    """
    if not text:
        return text

    # ★ 第一步：归一化换行 / 空格（AI 复制来的 \u2028 等）
    text = normalize_text(text)

    # ★ 第一步半：保护 {IMG:...} / {QR:...} 等特殊块（路径含 _ 或 : 会被斜体/公式误伤）
    saved_blocks: list[str] = []
    def _save_block(m):
        saved_blocks.append(m.group(1))
        return f"\uE0E0SPEC{len(saved_blocks) - 1}\uE0E1"
    text = _SPECIAL_BLOCK_RE.sub(_save_block, text)

    # ★ 第二步：LaTeX / 数学记号 -> Unicode（AI 输出常见 $\\rightarrow$ x^{2} 等）
    try:
        import mathtext
        text = mathtext.convert_latex(text)
    except Exception:
        pass

    # ★ 第二步半：保护本编辑器的排版标记，别被 Markdown 规则误吃
    #   例如 [R][B]合计 会被当成"引用式链接 [文字][引用]"变成 "R合计"
    text = _protect_layout_tags(text)

    lines = text.split("\n")
    out: list[str] = []
    in_fence = False
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]

        # ---------- 代码围栏
        if _MD_FENCE.match(line):
            in_fence = not in_fence
            i += 1
            continue
        if in_fence:
            out.append("  " + line.rstrip())
            i += 1
            continue

        # ---------- 表格
        if (_md_split_row(line) is not None
                and i + 1 < n
                and _MD_TABLE_SEP.match(lines[i + 1])
                and "-" in lines[i + 1]):
            header = _md_split_row(line) or []
            i += 2                                  # 跳过表头 + 分隔行
            rows = [header]
            while i < n and _md_split_row(lines[i]) is not None:
                rows.append(_md_split_row(lines[i]) or [])
                i += 1
            out.extend(_render_md_table(rows, table_width))
            out.append("")
            continue
        # ---------- 分隔线
        if _MD_HR.match(line):
            out.append("---")
            i += 1
            continue

        # ---------- 标题
        m = _MD_H.match(line)
        if m:
            level = len(m.group(1))
            title = m.group(2).strip().rstrip("#").strip()
            if level == 1:
                out.append("# " + title)
            elif level == 2:
                out.append("## " + title)
            else:
                out.append("[B]" + title)           # 3级以上压平
            i += 1
            continue

        # ---------- 引用
        if _MD_QUOTE.match(line):
            body = _MD_QUOTE.sub("", line, count=1).strip()
            body = _md_inline(body)
            out.append("｜ " + body if body else "")
            i += 1
            continue

        # ---------- 无序列表
        m = _MD_UL.match(line)
        if m:
            indent = len(m.group(1)) // 2
            body = _md_inline(m.group(2).strip())
            out.append("  " * indent + "· " + body)
            i += 1
            continue

        # ---------- 有序列表
        m = _MD_OL.match(line)
        if m:
            indent = len(m.group(1)) // 2
            body = _md_inline(m.group(3).strip())
            out.append("  " * indent + m.group(2) + ". " + body)
            i += 1
            continue

        # ---------- 普通行：清行内标记
        out.append(_md_inline(line))
        i += 1

    # 去掉开头/结尾多余空行
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()

    # 连续空行压成一个（表格后常多出一行，热敏纸上很浪费）
    squeezed: list[str] = []
    for ln in out:
        if not ln.strip() and squeezed and not squeezed[-1].strip():
            continue
        squeezed.append(ln)
    out = squeezed

    # ★ 还原排版标记（[C] [R] [B] 等）和特殊块（{IMG:...} 等）
    res = _restore_layout_tags("\n".join(out))
    for idx, blk in enumerate(saved_blocks):
        res = res.replace(f"\uE0E0SPEC{idx}\uE0E1", blk)
    return res


def _render_md_table(rows: list[list[str]], width: int = 40) -> list[str]:
    """
    把表格渲染成热敏纸友好的纯文本

    热敏纸只有 72mm 宽（约 30 个汉字），宽表格必须竖排或压缩。
    策略：
      · 2 列            -> 「键: 值」逐行
      · 列多但每行矮     -> 空格对齐压缩
      · 实在太宽        -> 每条记录竖排成块
    """
    if not rows:
        return []
    # 单元格内可能还有 **粗体** `代码` 等，先统一清洗
    rows = [[_md_inline(c) for c in r] for r in rows]
    ncol = max(len(r) for r in rows)
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    header, body = rows[0], rows[1:]

    # ---- 2 列：键值对最清晰
    if ncol == 2:
        out = []
        for r in body:
            k = r[0].strip()
            v = r[1].strip()
            out.append(f"· {k}: {v}" if k else v)
        return out

    # ---- 估算总宽（汉字算 2）
    def w(s):
        return sum(2 if ord(c) > 127 else 1 for c in s)

    col_w = [max(w(r[c]) for r in rows) for c in range(ncol)]
    total = sum(col_w) + 2 * (ncol - 1)

    # ---- 能塞进 width：空格对齐
    if total <= width:
        out = []
        for idx, r in enumerate(rows):
            cells = []
            for c in range(ncol):
                pad = col_w[c] - w(r[c])
                cells.append(r[c] + " " * pad)
            out.append(" ".join(cells).rstrip())
            if idx == 0:
                out.append("-" * min(width, total))
        return out

    # ---- 太宽：竖排成记录块
    out = []
    for r in body:
        first = True
        for c in range(ncol):
            k = header[c].strip()
            v = r[c].strip()
            if not v:
                continue
            if first and not k:
                out.append(v)
            else:
                out.append(f"· {k}: {v}")
            first = False
        out.append("")
    return out


# ---------------------------------------------------------------- 行解析
LINE_RE = re.compile(r"^\[([A-Z0-9]+)\](.*)$")


class Element:
    """渲染元素"""
    def __init__(self, kind, **kw):
        self.kind = kind
        self.__dict__.update(kw)


def parse(text: str, base_pt: float = 9.0, align: str = "left",
          bold: bool = False, clean: bool = True) -> list[Element]:
    """
    把标记文本解析成元素列表

    base_pt : 正文字号（点）
    align   : 默认对齐
    bold    : 默认是否加粗
    clean   : 先清洗 Markdown 记号（默认 True，粘贴来的文字自动适配）
    """
    if clean:
        text = clean_markdown(text)
    else:
        # 即使不清洗 Markdown，也必须归一化换行符
        text = normalize_text(text)

    els: list[Element] = []
    for raw in text.split("\n"):
        line = raw.rstrip("\r")

        # --- 分隔线
        stripped = line.strip()
        if stripped and set(stripped) <= {"-"} and len(stripped) >= 3:
            els.append(Element("rule", double=False))
            continue
        if stripped and set(stripped) <= {"="} and len(stripped) >= 3:
            els.append(Element("rule", double=True))
            continue

        # --- 特殊块 {QR:...} {BAR:...} {IMG:...} {FEED:n} {CUT}
        m = re.match(r"^\s*\{([A-Z]+)(?::(.*))?\}\s*$", line)
        if m:
            tag = m.group(1)
            arg = m.group(2) or ""
            if tag == "QR":
                els.append(Element("qr", data=arg))
                continue
            if tag == "BAR":
                els.append(Element("bar", data=arg))
                continue
            if tag == "IMG":
                els.append(Element("img", path=arg))
                continue
            if tag == "FEED":
                try:
                    n = int(arg or 1)
                except ValueError:
                    n = 1
                els.append(Element("feed", n=max(1, n)))
                continue
            if tag == "CUT":
                els.append(Element("cut"))
                continue

        # --- 标题
        if line.startswith("## "):
            els.append(Element("text", text=line[3:], align="center",
                               pt=base_pt * 1.45, bold=True))
            continue
        if line.startswith("# "):
            els.append(Element("text", text=line[2:], align="center",
                               pt=base_pt * 2.0, bold=True))
            continue

        # --- 行内标记 [C] [L] [R] [B] [U] [S3]
        a, b, sz, und = align, bold, None, False
        rest = line
        while True:
            m2 = LINE_RE.match(rest)
            if not m2:
                break
            tag, rest = m2.group(1), m2.group(2)
            if tag == "C":
                a = "center"
            elif tag == "L":
                a = "left"
            elif tag == "R":
                a = "right"
            elif tag == "B":
                b = True
            elif tag == "U":
                und = True
            elif tag == "BR":
                els.append(Element("feed", n=1))
                rest = ""
                break
            elif tag.startswith("S") and tag[1:].isdigit():
                sz = base_pt * int(tag[1:])
            else:
                rest = "[" + tag + "]" + rest
                break

        if rest == "" and not line:
            els.append(Element("feed", n=1))
            continue

        # --- 行内标记剥离后，再识别标题（支持 [C]## 标题 这种写法）
        if rest.startswith("## "):
            els.append(Element("text", text=rest[3:], align="center",
                               pt=base_pt * 1.45, bold=True))
            continue
        if rest.startswith("# "):
            els.append(Element("text", text=rest[2:], align="center",
                               pt=base_pt * 2.0, bold=True))
            continue

        els.append(Element("text", text=rest, align=a,
                           pt=sz if sz else base_pt, bold=b, underline=und))

    return els


# ---------------------------------------------------------------- 渲染
def render(text: str, width: int = 576, base_pt: float = 9.0,
           align: str = "left", bold: bool = False,
           line_spacing: float = 1.32, margin: int = 4,
           max_rows: int = 0, paper_white: int = 255,
           clean: bool = True) -> Image.Image:
    """
    把标记文本渲染成灰度图（白底黑字）

    width      : 打印宽度（点），80mm 纸 = 576
    base_pt    : 正文字号（点）
    align      : 默认对齐
    bold       : 默认加粗
    line_spacing: 行距倍数
    margin     : 左右留白（点）
    max_rows   : 最大行数（0=不限）
    clean      : 先清洗 Markdown 记号（默认 True）

    返回 PIL.Image (mode="L")
    """
    els = parse(text, base_pt=base_pt, align=align, bold=bold, clean=clean)
    inner_w = width - margin * 2

    # ★ 字形安全: 把当前字体画不出的字符降级成安全等价写法
    #   （如 G⁺ -> G+、H₂O -> H2O、A ⇒ B -> A => B），避免打出方框乱码
    glyph_replaced: list[str] = []
    try:
        import glyphsafe
        cc = glyphsafe.get_checker(get_font(pt_to_px(base_pt)), "base")
        for el in els:
            if el.kind == "text" and getattr(el, "text", ""):
                new_t, rep = glyphsafe.replace_missing(el.text, checker=cc)
                if rep:
                    el.text = new_t
                    glyph_replaced.extend(rep)
    except Exception:
        pass

    # --- 第一遍: 计算总高度
    total_h = 0
    layout = []          # (element, x, y, extra)

    def text_h(px):
        f = get_font(px)
        asc, desc = f.getmetrics()
        return int((asc + desc) * line_spacing)

    y = 0
    for el in els:
        if el.kind == "text":
            px = pt_to_px(el.pt)
            # 自动换行
            f = get_font(px, getattr(el, "bold", False))
            lines = _wrap(el.text, f, inner_w)
            h = text_h(px) * max(1, len(lines))
            layout.append((el, y, lines, px))
            y += h
        elif el.kind == "rule":
            layout.append((el, y, None, None))
            y += 10 if not el.double else 14
        elif el.kind == "qr":
            layout.append((el, y, None, None))
            y += _qr_size(el.data, inner_w) + 8
        elif el.kind == "bar":
            layout.append((el, y, None, None))
            y += 90
        elif el.kind == "img":
            sz = _img_size(el.path, inner_w)
            layout.append((el, y, None, sz))
            y += (sz[1] + 8) if sz else 8
        elif el.kind == "feed":
            layout.append((el, y, None, None))
            y += text_h(pt_to_px(base_pt)) * el.n
        elif el.kind == "cut":
            layout.append((el, y, None, None))
            y += 8

    total_h = max(1, y)

    if max_rows and total_h > max_rows:
        total_h = max_rows

    # --- 第二遍: 绘制
    img = Image.new("L", (width, total_h), paper_white)
    d = ImageDraw.Draw(img)

    for el, y0, lines, extra in layout:
        if y0 >= total_h:
            break

        if el.kind == "text":
            px = extra
            f = get_font(px, getattr(el, "bold", False))
            lh = text_h(px)
            a = getattr(el, "align", "left")
            for i, ln in enumerate(lines):
                yy = y0 + i * lh
                if yy >= total_h:
                    break
                w = d.textlength(ln, font=f)
                if a == "center":
                    x = margin + max(0, (inner_w - w) / 2)
                elif a == "right":
                    x = margin + max(0, inner_w - w)
                else:
                    x = margin
                d.text((x, yy), ln, font=f, fill=0)
                if getattr(el, "underline", False):
                    uy = min(total_h - 1, yy + lh - 3)
                    d.line([(x, uy), (x + w, uy)], fill=0, width=max(1, px // 14))

        elif el.kind == "rule":
            w = 3 if el.double else 2
            d.line([(margin, y0 + 4), (width - margin, y0 + 4)], fill=0, width=w)
            if el.double:
                d.line([(margin, y0 + 9), (width - margin, y0 + 9)], fill=0, width=1)

        elif el.kind == "qr":
            _draw_qr(img, el.data, y0, width, inner_w, margin)

        elif el.kind == "bar":
            _draw_bar(d, el.data, y0, width, margin, total_h)

        elif el.kind == "img":
            if extra:
                _draw_img(img, el.path, y0, width, margin, extra)

    return img


# 避头标点：这些字符【不允许出现在行首】
_NO_LINE_START = set("，。、；：？！）】」』》〉〕］｝”’,.;:?!)]}>%‰℃°")
# 避尾标点：这些字符【不允许留在行尾】（开括号类）
_NO_LINE_END = set("（【「『《〈〔［｛“‘([{<")


def _wrap(text: str, font, max_w: float) -> list[str]:
    """
    按像素宽度自动换行（中英混排 + 标点避头尾）

    热敏纸上标点落在行首会比屏幕更刺眼，所以做了:
      · 避头: ，。、）等不放行首 -> 挤回上一行（溢出一点可接受）
      · 避尾: （「等不留行尾 -> 挪到下一行开头
      · 英文单词不拆开
    """
    if not text:
        return [""]
    if font.getlength(text) <= max_w:
        return [text]

    lines: list[str] = []
    cur = ""
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]

        # --- 英文/数字单词整体处理，避免拆断
        if ch.isascii() and (ch.isalnum() or ch in ".-_'@#&/+"):
            j = i
            while j < n and text[j].isascii() and (
                    text[j].isalnum() or text[j] in ".-_'@#&/+"):
                j += 1
            word = text[i:j]
            if font.getlength(cur + word) <= max_w:
                cur += word
            else:
                if cur:
                    lines.append(cur)
                    cur = ""
                # 单词本身超宽 -> 硬拆
                if font.getlength(word) > max_w:
                    for c in word:
                        if font.getlength(cur + c) <= max_w:
                            cur += c
                        else:
                            if cur:
                                lines.append(cur)
                            cur = c
                else:
                    cur = word
            i = j
            continue

        # --- 单个字符
        test = cur + ch
        if font.getlength(test) <= max_w:
            cur = test
            i += 1
            continue

        # 放不下，要换行
        # 避头：该字符不能放行首 -> 强行挤上去（允许轻微超出）
        if ch in _NO_LINE_START and cur:
            cur += ch
            lines.append(cur)
            cur = ""
            i += 1
            continue

        # 避尾：上一行末尾是开括号 -> 把它挪到下一行
        if cur and cur[-1] in _NO_LINE_END:
            moved = cur[-1]
            lines.append(cur[:-1])
            cur = moved + ch
            i += 1
            continue

        lines.append(cur)
        cur = ch
        i += 1

    if cur:
        lines.append(cur)

    # 清掉可能产生的空行
    return [x for x in lines if x != ""] or [""]


def _qr_image(data: str, inner_w: int):
    """
    生成二维码 PIL 图 + 目标尺寸

    注意: qrcode 的 make_image() 返回的图已被 box_size 放大过，
    必须按【模块数】重新计算尺寸，不能再乘一次 scale。
    """
    try:
        import qrcode
        q = qrcode.QRCode(border=1, box_size=1,
                          error_correction=qrcode.constants.ERROR_CORRECT_M)
        q.add_data(data or " ")
        q.make(fit=True)
        modules = q.modules_count + 2          # +2 为 border
        scale = max(2, min(8, inner_w // max(1, modules)))
        side = modules * scale
        qi = q.make_image(fill_color="black", back_color="white").convert("L")
        qi = qi.resize((side, side), Image.NEAREST)
        return qi, side
    except Exception:
        return None, 120


def _qr_size(data: str, max_w: int) -> int:
    _, side = _qr_image(data, max_w)
    return side


def _draw_qr(canvas, data: str, y0: int, width: int, inner_w: int, margin: int):
    qi, side = _qr_image(data, inner_w)
    if qi is None:
        return
    x = margin + max(0, (inner_w - side) // 2)
    canvas.paste(qi, (x, y0))


def _draw_bar(d, data: str, y0: int, width: int, margin: int, total_h: int = 0):
    """用 PIL 画 CODE128 条码（不依赖 python-barcode）"""
    try:
        codes = _code128_encode(data or "0")
        if not codes:
            raise ValueError("empty")
        avail = width - margin * 2
        total_units = sum(w for _, w in codes)
        unit = avail / max(1, total_units)      # 浮点，避免溢出
        bar_h = 70
        x = float(margin)
        for bit, w in codes:
            bw = w * unit
            if bit == 1:
                d.rectangle([int(x), y0, int(x + bw) - 1, y0 + bar_h], fill=0)
            x += bw
        # 下方文字
        f = get_font(20)
        tw = d.textlength(data, font=f)
        ty = y0 + bar_h + 4
        if total_h and ty + 26 > total_h:
            return
        d.text(((width - tw) / 2, ty), data, font=f, fill=0)
    except Exception:
        d.text((margin, y0), f"[BAR: {data}]", fill=0)


# --- CODE128B 编码表
_CODE128_PATTERNS = [
    "11011001100","11001101100","11001100110","10010011000","10010001100",
    "10001001100","10011001000","10011000100","10001100100","11001001000",
    "11001000100","11000100100","10110011100","10011011100","10011001110",
    "10111001100","10011101100","10011100110","11001110010","11001011100",
    "11001001110","11011100100","11001110100","11101101110","11101001100",
    "11100101100","11100100110","11101100100","11100110100","11100110010",
    "11011011000","11011000110","11000110110","10100011000","10001011000",
    "10001000110","10110001000","10001101000","10001100010","11010001000",
    "11000101000","11000100010","10110111000","10110001110","10001101110",
    "10111011000","10111000110","10001110110","11101110110","11010001110",
    "11000101110","11011101000","11011100010","11011101110","11101011000",
    "11101000110","11100010110","11101101000","11101100010","11100011010",
    "11101111010","11001000010","11110001010","10100110000","10100001100",
    "10010110000","10010000110","10000101100","10000100110","10110010000",
    "10110000100","10011010000","10011000010","10000110100","10000110010",
    "11000010010","11001010000","11110111010","11000010100","10001111010",
    "10100111100","10010111100","10010011110","10111100100","10011110100",
    "10011110010","11110100100","11110010100","11110010010","11011011110",
    "11011110110","11110110110","10101111000","10100011110","10001011110",
    "10111101000","10111100010","11110101000","11110100010","10111011110",
    "10111101110","11101011110","11110101110","11010000100","11010010000",
    "11010011100","1100011101011",
]


def _code128_encode(data: str):
    """CODE128B -> [(bit, width), ...]"""
    data = data.encode("ascii", "replace").decode("ascii")
    if not data:
        return []
    vals = [104]                                     # START B
    for ch in data:
        o = ord(ch)
        if 32 <= o <= 126:
            vals.append(o - 32)
        else:
            vals.append(0)
    chk = vals[0]
    for i, v in enumerate(vals[1:], 1):
        chk += v * i
    vals.append(chk % 103)
    vals.append(106)                                 # STOP

    out = []
    for v in vals:
        pat = _CODE128_PATTERNS[v]
        for bit in pat:
            out.append((int(bit), 1))
    return out


def _open_img_l(path: str) -> Image.Image:
    """打开图片并合成透明通道到纯白底，返回灰度图"""
    im = Image.open(path)
    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    if has_alpha:
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg.convert("L")
    return im.convert("L")


def _img_size(path: str, max_w: int):
    try:
        im = _open_img_l(path)
        if im.width > max_w:
            r = max_w / im.width
            return (max_w, max(1, int(im.height * r)))
        return (im.width, im.height)
    except Exception:
        return None


def _draw_img(canvas, path: str, y0: int, width: int, margin: int, size):
    try:
        im = _open_img_l(path)
        w, h = size
        if (im.width, im.height) != (w, h):
            im = im.resize((w, h), Image.LANCZOS)
        x = margin + max(0, (width - margin * 2 - w) // 2)
        canvas.paste(im, (x, y0))
    except Exception:
        pass


# ---------------------------------------------------------------- 快捷模板
TEMPLATES = {
    "空白": "",
    "购物小票": """# 喵喵便利店
## MIAO MIAO STORE
================================
[C]单号: {ORDER_NO}
[C]时间: {NOW}
--------------------------------
商品              数量      金额
--------------------------------
小鱼干              3      15.00
逗猫棒              1      29.90
猫薄荷              2      12.50
--------------------------------
[R][B]合计: 57.40
================================
{QR:ORDER:{ORDER_NO}}
[C]谢谢光临，欢迎再来喵~
""",
    "价格标签": """[C]# 特价
[C][S2]9.90
[C]元 / 包
--------------------------------
[C]小鱼干 50g
[C]原价 15.00
[C]2026-12-31 前有效
""",
    "二维码": """[C]## 扫码关注
{QR:https://github.com/}
[C]喵喵便利店
""",
    "条形码": """[C]## 商品条码
{BAR:ABC123456}
[C]SKU: ABC123456
""",
    "地址标签": """# 收件人
--------------------------------
[B]姓名: 喵酱
电话: 138-0000-0000
地址: 喵星省喵喵市
      鱼干路 88 号 3 单元 502
--------------------------------
[B]备注: 放门口喵~
""",
    "报表": """## 销售日报
[C]2026-10-15
================================
项目              数量      金额
--------------------------------
早餐              128    2560.00
午餐              246    7380.00
晚餐              312   12480.00
--------------------------------
[R][B]合计: 22420.00
================================
""",
}


if __name__ == "__main__":
    # 自测：渲染所有模板
    import time
    print("=" * 60)
    print("  textdoc 自测")
    print("=" * 60)
    os.makedirs("_td_out", exist_ok=True)
    for name, tpl in TEMPLATES.items():
        if not tpl:
            continue
        txt = tpl.replace("{ORDER_NO}", time.strftime("%Y%m%d%H%M%S")) \
                 .replace("{NOW}", time.strftime("%Y-%m-%d %H:%M"))
        im = render(txt, width=576, base_pt=9.0)
        p = f"_td_out/{name}.png"
        im.save(p)
        print(f"  {name:<10} {im.width}x{im.height}  "
              f"{im.height*MM_PER_DOT:.0f}mm -> {p}")
    print("\n完成")

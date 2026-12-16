# -*- coding: utf-8 -*-
"""
native.py -- 原生 ESC/POS 文本模式（用打印机内置字库）

★ 为什么需要它
  位图模式（GS v 0）把每个字画成点阵发过去:
    · 一份 60 行文档 = 380KB 数据，传输 30 秒
    · 笔画靠抖动模拟，细横线只打部分点 -> 看起来"没墨"
  原生文本模式直接发字符 + 控制指令:
    · 同样的文档 = 约 3KB，传输 1 秒以内
    · 字形由打印机字库生成，笔画实心、边缘锐利

  MPT-III 内置 ASCII(12×24) + GB18030 三级中文字库，正好能用。

支持的标记（和 textdoc 一致，尽量复用）:
    # 标题          居中 + 双倍宽高 + 加粗
    ## 副标题       居中 + 加粗
    --- / ===       分隔线
    [C] [L] [R]    对齐
    [B] [U]        加粗 / 下划线
    [S2]           双倍大小（S3=3倍，最多8）
    [BR]           空行
    {QR:内容}      二维码（原生命令 GS ( k）
    {BAR:内容}     条形码（原生命令 GS k）
    {FEED:n}       走纸 n 行
    {CUT}          切纸

不支持（自动降级为位图混合）:
    {IMG:路径}     图片
"""
from __future__ import annotations

import re
import sys

# ESC/POS 控制字节
ESC = b"\x1b"
GS = b"\x1d"
FS = b"\x1c"

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def enc(s: str) -> bytes:
    """中文用 GB18030（打印机内置字库就是它）"""
    return s.encode("gb18030", "replace")


# ================================================================ 指令
class Native:
    """原生 ESC/POS 文本构建器"""

    def __init__(self, width_chars: int = 48):
        self.b = bytearray()
        # 48 = 576 点 / 12 点（ASCII 字宽）
        self.width_chars = width_chars
        self.b += ESC + b"@"                       # 初始化
        self.b += ESC + b"t" + bytes([0])          # 代码页（GB 由 FS & 控制）
        self.b += FS + b"&"                        # 启用中文模式
        self._bold = False
        self._align = 0
        self._size = 0                             # GS ! 参数

    # ---------------- 基础控制
    def align(self, a="left"):
        m = {"left": 0, "center": 1, "right": 2}.get(a, 0)
        if m != self._align:
            self.b += ESC + b"a" + bytes([m])
            self._align = m
        return self

    def bold(self, on=True):
        if on != self._bold:
            self.b += ESC + b"E" + bytes([1 if on else 0])
            self._bold = on
        return self

    def underline(self, n=1):
        self.b += ESC + b"-" + bytes([max(0, min(2, n))])
        return self

    def size(self, w=1, h=1):
        """w/h: 1~8 倍（点阵字库放大）"""
        w = max(1, min(8, int(w)))
        h = max(1, min(8, int(h)))
        v = ((w - 1) << 4) | (h - 1)
        if v != self._size:
            self.b += GS + b"!" + bytes([v])
            self._size = v
        return self

    def reset_size(self):
        return self.size(1, 1)

    def text(self, s: str):
        self.b += enc(s)
        return self

    def line(self, s: str = ""):
        self.b += enc(s) + b"\n"
        return self

    def feed(self, n=1):
        if n > 0:
            self.b += ESC + b"d" + bytes([min(255, int(n))])
        return self

    def feed_dots(self, dots: int):
        while dots > 0:
            k = min(255, dots)
            self.b += ESC + b"J" + bytes([k])
            dots -= k
        return self

    def cut(self):
        self.b += GS + b"V" + bytes([66, 0])
        return self

    def density(self, max_dots=7, heat_time=120, heat_interval=2):
        """
        浓度控制 ESC 7 n1 n2 n3

        ★ 觉得字"没墨"就调这里:
            heat_time 越大越黑（默认 120 比位图模式的 80 更实）
            max_dots  加热点数上限（7 是常见值，可到 15+）
        """
        self.b += ESC + b"7" + bytes([
            max(1, min(255, int(max_dots))),
            max(3, min(255, int(heat_time))),
            max(0, min(255, int(heat_interval))),
        ])
        return self

    def speed(self, mmps=None):
        """打印速度（部分机型支持）"""
        if mmps is None:
            return self
        # GS ( K pL pH fn n   —— 厂商私有，保守起见不发
        return self

    # ---------------- 原生二维码
    def qr(self, data: str, module=6, ecc="m"):
        ecc_map = {"l": 48, "m": 49, "q": 50, "h": 51}
        e = ecc_map.get(ecc.lower(), 49)
        d = data.encode("utf-8")

        def cmd(cn, fn, payload=b""):
            body = bytes([cn, fn]) + payload
            l = len(body) + 2
            return GS + b"(k" + bytes([l % 256, l // 256]) + body

        self.b += cmd(49, 65, bytes([2]))                   # model 2
        self.b += cmd(49, 67, bytes([max(1, min(16, module))]))
        self.b += cmd(49, 69, bytes([e]))
        self.b += cmd(49, 80, bytes([0]) + d)               # 存数据
        self.b += cmd(49, 81, bytes([48]))                  # 打印
        return self

    # ---------------- 原生条形码
    def barcode(self, data: str, height=80, width=2, kind="code128"):
        types = {"upca": 65, "upce": 66, "ean13": 67, "ean8": 68,
                 "code39": 69, "itf": 70, "codabar": 71, "code93": 72,
                 "code128": 73}
        m = types.get(kind.lower(), 73)
        self.b += GS + b"h" + bytes([max(1, min(255, height))])
        self.b += GS + b"w" + bytes([max(2, min(6, width))])
        self.b += GS + b"H" + bytes([2])
        self.b += GS + b"f" + bytes([0])
        if m == 73:
            payload = ("{B" + data).encode("ascii", "replace")
        else:
            payload = data.encode("ascii", "replace")
        if len(payload) > 255:
            payload = payload[:255]
        self.b += GS + b"k" + bytes([m, len(payload)]) + payload
        return self

    def hr(self, double=False):
        """分隔线（用字符画，比位图省得多）"""
        ch = "=" if double else "-"
        self.b += enc(ch * self.width_chars) + b"\n"
        return self

    def build(self) -> bytes:
        return bytes(self.b)


# ================================================================ 转换器
# 行内标记: [C] [L] [R] [B] [U] [S2] [BR]
_LINE_TAG = re.compile(r"^\[([A-Z0-9]+)\](.*)$")
_SPECIAL = re.compile(r"^\s*\{([A-Z]+)(?::(.*))?\}\s*$")


# ================================================================ 字库覆盖检测
# GB18030 里 2 字节内的字符，打印机的内置字库通常都有字形；
# 4 字节（如 ²³₀ ℝ ⇒ ↔）多数便携机没有，打出来会变乱码。

def _native_len(ch: str) -> int:
    """字符在 GB18030 里的编码字节数；不可编码返回 99"""
    if ch in "\n\r\t":
        return 1
    if 0x20 <= ord(ch) <= 0x7E:
        return 1
    try:
        return len(ch.encode("gb18030"))
    except UnicodeEncodeError:
        return 99


def is_native_safe(text: str, max_bytes: int = 2) -> bool:
    """
    判断一段文本能否用【原生字库】安全打印

    True  = 全部字符都是 1~2 字节编码，打印机字库肯定有
    False = 含 4 字节扩展字符（上标/下标/黑板体/部分箭头），需走位图
    """
    for ch in text:
        if ch in "\n\r\t":
            continue
        if _native_len(ch) > max_bytes:
            return False
    return True


def unsafe_chars(text: str, max_bytes: int = 2) -> list[str]:
    """列出需要位图的字符（排障用）"""
    seen = []
    for ch in text:
        if ch in "\n\r\t":
            continue
        if _native_len(ch) > max_bytes and ch not in seen:
            seen.append(ch)
    return seen


def downgrade_for_native(text: str) -> tuple[str, list[str]]:
    """
    把原生字库打不了的字符降级成安全写法，让这一行仍能走原生模式

    例如:  G⁺ -> G+     H₂O -> H2O     A ⇒ B -> A => B     x ∈ ℝ -> x ∈ R

    返回 (新文本, 被降级的字符列表)

    好处: 上标/下标/黑板体这类"看起来没必要走位图"的符号，
          降级成普通写法后，整行仍能享受原生模式的快与实心。
    """
    try:
        import glyphsafe
        fb = glyphsafe.FALLBACK
    except Exception:
        fb = {}

    out: list[str] = []
    replaced: list[str] = []
    for ch in text:
        if ch in "\n\r\t":
            out.append(ch)
            continue
        if _native_len(ch) <= 2:
            out.append(ch)
            continue
        rep = fb.get(ch)
        if rep is not None:
            out.append(rep)
        if ch not in replaced:
            replaced.append(ch)
    return "".join(out), replaced


# ================================================================ 混合模式
def _render_line_bitmap(line_text: str, base_pt: float = 9.0,
                        width: int = 576, align: str = "left",
                        bold: bool = False) -> bytes:
    """把单行文字渲染成位图（供原生模式混用）"""
    import textdoc
    import imgpipe

    # 复用 textdoc 的渲染，但只渲染这一行
    gray = textdoc.render(line_text, width=width, base_pt=base_pt,
                          align=align, bold=bold, clean=False)
    dots = imgpipe.dither(gray, method="threshold", threshold=128)
    dots = imgpipe.trim_bottom_blank(dots)

    # GS v 0 光栅（按 64 行分带）
    import numpy as np
    arr = np.asarray(dots.convert("L"), dtype=np.uint8) < 128
    h, w = arr.shape
    wb = (w + 7) // 8
    padded = np.zeros((h, wb * 8), dtype=bool)
    padded[:, :w] = arr
    weights = np.array([128, 64, 32, 16, 8, 4, 2, 1], dtype=np.uint16)
    packed = (padded.reshape(h, wb, 8) * weights).sum(axis=2).astype(np.uint8)

    out = bytearray()
    band = 64
    for y0 in range(0, h, band):
        y1 = min(h, y0 + band)
        rows = y1 - y0
        out += GS + b"v0" + bytes([0, wb % 256, wb // 256,
                                    rows % 256, rows // 256])
        out += packed[y0:y1].tobytes()
    return bytes(out)


def text_to_hybrid(text: str, base_scale: int = 1, default_align="left",
                   density=(7, 120, 2), feed=0, cut=False,
                   width_chars: int = 48, base_pt: float = 9.0,
                   width_dots: int = 576, force_bitmap=False,
                   downgrade_enabled=True) -> tuple[bytes, dict]:
    """
    ★ 智能混合模式（三档策略）

    这是解决"原生字库没科学符号"的正确做法，按优先级:
      1. 全行都是常用字 -> 原生（最快、字形实心）
      2. 含上标/下标/黑板体/特殊箭头 -> 【降级】成安全写法后走原生
             G⁺ -> G+    H₂O -> H2O    ℝ -> R    ⇒ -> =>
         这样仍能享受原生的快与实心，且绝不打出方框
      3. 降级不掉的（如 ⊂、图片） -> 该行转位图（保真）

    downgrade_enabled : 是否允许降级（False 则严格保真、直接走位图）

    返回 (bytes, stats)
      stats: native_lines / bitmap_lines / degraded_chars / bitmap_chars
    """
    from textdoc import clean_markdown

    t = clean_markdown(text)
    n = Native(width_chars=width_chars)

    if density:
        n.density(*density)
    n.align(default_align)
    n.size(base_scale, base_scale)

    stats = {"native_lines": 0, "bitmap_lines": 0, "degraded_chars": [],
             "bitmap_chars": [], "total_bytes": 0}
    for raw in t.split("\n"):
        line = raw.rstrip("\r")
        s = line.strip()

        # ---------- 分隔线（原生字符画）
        if s and set(s) <= {"-"} and len(s) >= 3:
            n.hr(False)
            stats["native_lines"] += 1
            continue
        if s and set(s) <= {"="} and len(s) >= 3:
            n.hr(True)
            stats["native_lines"] += 1
            continue

        # ---------- 特殊块
        m = _SPECIAL.match(line)
        if m:
            tag, arg = m.group(1), (m.group(2) or "")
            if tag == "QR":
                n.align("center")
                n.qr(arg)
                n.line()
                n.align(default_align)
                stats["native_lines"] += 1
                continue
            if tag == "BAR":
                n.align("center")
                n.barcode(arg)
                n.line()
                n.align(default_align)
                stats["native_lines"] += 1
                continue
            if tag == "FEED":
                try:
                    k = int(arg or 1)
                except ValueError:
                    k = 1
                n.feed(k)
                continue
            if tag == "CUT":
                n.cut()
                continue
            if tag == "IMG":
                # 图片走位图
                try:
                    n.b += _render_line_bitmap(f"{{IMG:{arg}}}",
                                               base_pt=base_pt,
                                               width=width_dots)
                    stats["bitmap_lines"] += 1
                except Exception:
                    pass
                continue

        # ---------- 标题
        is_h1 = line.startswith("# ")
        is_h2 = line.startswith("## ")
        if is_h1 or is_h2:
            title = line[2:] if is_h1 else line[3:]
            if is_native_safe(title):
                n.align("center")
                n.bold(True)
                if is_h1:
                    n.size(max(2, base_scale * 2), max(3, base_scale * 3))
                else:
                    n.size(max(1, base_scale), max(2, base_scale * 2))
                n.line(title)
                n.reset_size()
                n.size(base_scale, base_scale)
                n.bold(False)
                n.align(default_align)
                stats["native_lines"] += 1
            else:
                # 标题含特殊符号 -> 位图
                n.b += _render_line_bitmap(
                    line, base_pt=base_pt * (2.0 if is_h1 else 1.45),
                    width=width_dots, align="center", bold=True)
                stats["bitmap_lines"] += 1
                stats["bitmap_chars"].extend(unsafe_chars(title))
            continue

        # ---------- 行内标记剥离
        a, b, sc, und = default_align, False, None, False
        rest = line
        while True:
            m2 = _LINE_TAG.match(rest)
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
                n.feed(1)
                rest = ""
                break
            elif tag.startswith("S") and tag[1:].isdigit():
                sc = max(1, min(8, int(tag[1:])))
            else:
                rest = "[" + tag + "]" + rest
                break

        # 空行
        if rest == "" and not line:
            n.line()
            continue

        # ---------- ★ 核心判断: 这一行能否原生打?
        #  策略: 优先把特殊符号【降级】成安全写法（G⁺->G+），
        #        这样仍能用原生模式；降级不了的才转位图。
        line_out = rest
        degraded: list[str] = []

        if not force_bitmap and not is_native_safe(rest):
            if downgrade_enabled:
                cand, degraded = downgrade_for_native(rest)
                if is_native_safe(cand):
                    line_out = cand
                    stats["degraded_chars"].extend(degraded)
                else:
                    degraded = []
            # 降级后仍不安全 -> 走位图
            if not is_native_safe(line_out):
                bad = unsafe_chars(rest)
                if bad:
                    stats["bitmap_chars"].extend(bad)
                pt = base_pt * (sc if sc else 1) * max(1, base_scale)
                n.b += _render_line_bitmap(rest, base_pt=pt,
                                           width=width_dots, align=a, bold=b)
                stats["bitmap_lines"] += 1
                continue
        elif force_bitmap:
            bad = unsafe_chars(rest)
            if bad:
                stats["bitmap_chars"].extend(bad)
            pt = base_pt * (sc if sc else 1) * max(1, base_scale)
            n.b += _render_line_bitmap(rest, base_pt=pt,
                                       width=width_dots, align=a, bold=b)
            stats["bitmap_lines"] += 1
            continue

        # 走原生
        n.align(a)
        if b:
            n.bold(True)
        if und:
            n.underline(1)
        if sc:
            n.size(max(1, sc * base_scale), max(1, sc * base_scale))
        n.line(line_out)
        if sc:
            n.reset_size()
            n.size(base_scale, base_scale)
        if b:
            n.bold(False)
        if und:
            n.underline(0)
        if a != default_align:
            n.align(default_align)
        stats["native_lines"] += 1

    if feed > 0:
        n.feed(feed)
    if cut:
        n.cut()

    out = n.build()
    stats["total_bytes"] = len(out)
    stats["bitmap_chars"] = list(dict.fromkeys(stats["bitmap_chars"]))
    return out, stats


def text_to_native(text: str, base_scale: int = 1, default_align="left",
                   density=(7, 120, 2), feed=0, cut=False,
                   width_chars: int = 48) -> bytes:
    """
    纯原生 ESC/POS 字节（不检测字库，全部用原生指令）

    注意: 若内容含 4 字节扩展字符（²³ ℝ ⇒ 等）会出现乱码，
          建议改用 text_to_hybrid()。
    """
    from textdoc import clean_markdown

    t = clean_markdown(text)
    n = Native(width_chars=width_chars)

    if density:
        n.density(*density)

    n.align(default_align)
    n.size(base_scale, base_scale)

    for raw in t.split("\n"):
        line = raw.rstrip("\r")

        # ---------- 分隔线
        s = line.strip()
        if s and set(s) <= {"-"} and len(s) >= 3:
            n.hr(False)
            continue
        if s and set(s) <= {"="} and len(s) >= 3:
            n.hr(True)
            continue

        # ---------- 特殊块
        m = _SPECIAL.match(line)
        if m:
            tag, arg = m.group(1), (m.group(2) or "")
            if tag == "QR":
                n.align("center")
                n.qr(arg)
                n.line()
                n.align(default_align)
                continue
            if tag == "BAR":
                n.align("center")
                n.barcode(arg)
                n.line()
                n.align(default_align)
                continue
            if tag == "FEED":
                try:
                    k = int(arg or 1)
                except ValueError:
                    k = 1
                n.feed(k)
                continue
            if tag == "CUT":
                n.cut()
                continue
            if tag == "IMG":
                # 图片不支持原生，跳过（提示用位图模式）
                continue

        # ---------- 标题
        if line.startswith("## "):
            n.align("center")
            n.bold(True)
            n.size(max(1, base_scale), max(2, base_scale * 2))
            n.line(line[3:])
            n.reset_size()
            n.size(base_scale, base_scale)
            n.bold(False)
            n.align(default_align)
            continue
        if line.startswith("# "):
            n.align("center")
            n.bold(True)
            n.size(max(2, base_scale * 2), max(3, base_scale * 3))
            n.line(line[2:])
            n.reset_size()
            n.size(base_scale, base_scale)
            n.bold(False)
            n.align(default_align)
            continue

        # ---------- 行内标记
        a, b, sc, und = default_align, False, None, False
        rest = line
        while True:
            m2 = _LINE_TAG.match(rest)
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
                n.feed(1)
                rest = ""
                break
            elif tag.startswith("S") and tag[1:].isdigit():
                sc = max(1, min(8, int(tag[1:])))
            else:
                rest = "[" + tag + "]" + rest
                break

        # 空行
        if rest == "" and not line:
            n.line()
            continue

        n.align(a)
        if b:
            n.bold(True)
        if und:
            n.underline(1)
        if sc:
            n.size(max(1, sc * base_scale), max(1, sc * base_scale))

        n.line(rest)

        # 复位
        if sc:
            n.reset_size()
            n.size(base_scale, base_scale)
        if b:
            n.bold(False)
        if und:
            n.underline(0)
        if a != default_align:
            n.align(default_align)

    if feed > 0:
        n.feed(feed)
    if cut:
        n.cut()

    return n.build()


# ================================================================ 混合模式判断
def has_image(text: str) -> bool:
    return bool(re.search(r"\{IMG:", text or ""))


def estimate_size(text: str) -> int:
    """粗估原生模式数据量"""
    return len(enc(text)) + 200


# ================================================================ 原生预览渲染
# ★ 预览必须和实际点阵字库【同尺寸】，否则屏幕上看到的大、打出来小
#   ESC/POS 内置 Font A 的真实点阵:
#     · ASCII  : 12 × 24 点
#     · 中文   : 24 × 24 点
#     · 行间距 : 30 点（ESC 2 默认）
#   80mm 纸 576 点宽 -> 一行 24 个汉字 或 48 个 ASCII 字符

DOT_CJK = 24        # 汉字点阵宽高
DOT_ASCII = 12      # ASCII 点阵宽
DOT_LINE = 30       # 行高（含行间距）
DOT_W = 576         # 打印宽度


def _char_dot_width(ch: str, scale: int = 1) -> int:
    """字符在原生字库里占多少点宽"""
    if ord(ch) < 128:
        return DOT_ASCII * scale
    return DOT_CJK * scale


def preview_native(text: str, base_scale: int = 1, default_align="left",
                   width_dots: int = DOT_W, downgrade_enabled=True,
                   max_rows: int = 0):
    """
    ★ 按原生点阵字库的真实尺寸渲染预览图

    这样编辑器里看到的宽高 = 打出来的实际宽高，不会"预览大、实际小"。

    返回 PIL.Image (mode="L")
    """
    from PIL import Image, ImageDraw
    from textdoc import clean_markdown, get_font

    t = clean_markdown(text)

    # 逐行处理，先算总高
    rows: list[dict] = []
    y = 0

    for raw in t.split("\n"):
        line = raw.rstrip("\r")
        s = line.strip()

        # 分隔线
        if s and set(s) <= {"-"} and len(s) >= 3:
            rows.append({"kind": "hr", "y": y, "double": False})
            y += DOT_LINE
            continue
        if s and set(s) <= {"="} and len(s) >= 3:
            rows.append({"kind": "hr", "y": y, "double": True})
            y += DOT_LINE
            continue

        # 特殊块
        m = _SPECIAL.match(line)
        if m:
            tag, arg = m.group(1), (m.group(2) or "")
            if tag == "QR":
                rows.append({"kind": "qr", "y": y, "data": arg})
                y += 150
                continue
            if tag == "BAR":
                rows.append({"kind": "bar", "y": y, "data": arg})
                y += DOT_LINE * 3
                continue
            if tag == "FEED":
                try:
                    k = int(arg or 1)
                except ValueError:
                    k = 1
                y += DOT_LINE * max(1, k)
                continue
            if tag == "CUT":
                continue
            if tag == "IMG":
                # 图片在原生模式走位图，预览按一行高度占位
                rows.append({"kind": "img", "y": y, "path": arg})
                y += DOT_LINE
                continue

        # 标题
        if line.startswith("# ") or line.startswith("## "):
            is_h1 = line.startswith("# ")
            title = line[2:] if is_h1 else line[3:]
            sc = max(2, base_scale * 2) if is_h1 else max(1, base_scale)
            hsc = max(3, base_scale * 3) if is_h1 else max(2, base_scale * 2)
            rows.append({"kind": "text", "y": y, "text": title,
                         "align": "center", "bold": True,
                         "w": sc, "h": hsc})
            y += DOT_LINE * hsc
            continue

        # 行内标记
        a, b, sc, und = default_align, False, None, False
        rest = line
        while True:
            m2 = _LINE_TAG.match(rest)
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
                y += DOT_LINE
                rest = ""
                break
            elif tag.startswith("S") and tag[1:].isdigit():
                sc = max(1, min(8, int(tag[1:])))
            else:
                rest = "[" + tag + "]" + rest
                break

        if rest == "" and not line:
            y += DOT_LINE
            continue

        # ★ 降级方案与实际打印保持一致
        text_out = rest
        if not is_native_safe(rest):
            if downgrade_enabled:
                cand, _ = downgrade_for_native(rest)
                if is_native_safe(cand):
                    text_out = cand
            if not is_native_safe(text_out):
                # 无法降级 -> 实际会走位图，预览按 24 点高占位
                rows.append({"kind": "bitmap_text", "y": y,
                             "text": rest, "align": a, "bold": b})
                y += DOT_LINE
                continue

        w = max(1, sc * base_scale) if sc else base_scale
        h = w
        # ★ 按点阵宽度自动折行（与实际打印一致）
        wrapped = _wrap_by_dots(text_out, w, width_dots)
        rows.append({"kind": "text", "y": y, "text": text_out,
                     "lines": wrapped,
                     "align": a, "bold": b, "w": w, "h": h,
                     "underline": und})
        y += DOT_LINE * h * max(1, len(wrapped))

    total_h = max(DOT_LINE, y)
    if max_rows and total_h > max_rows:
        total_h = max_rows

    img = Image.new("L", (width_dots, total_h), 255)
    d = ImageDraw.Draw(img)

    for r in rows:
        if r["y"] >= total_h:
            break
        k = r["kind"]

        if k == "hr":
            w = 3 if r["double"] else 2
            d.line([(4, r["y"] + 8), (width_dots - 4, r["y"] + 8)],
                   fill=0, width=w)
            if r["double"]:
                d.line([(4, r["y"] + 14), (width_dots - 4, r["y"] + 14)],
                       fill=0, width=1)

        elif k == "qr":
            try:
                import qrcode
                q = qrcode.QRCode(border=1, box_size=1)
                q.add_data(r["data"] or " ")
                q.make(fit=True)
                qi = q.make_image(fill_color="black",
                                  back_color="white").convert("L")
                side = min(150, width_dots - 20)
                qi = qi.resize((side, side), Image.NEAREST)
                x = (width_dots - side) // 2
                img.paste(qi, (x, r["y"]))
            except Exception:
                pass

        elif k == "bar":
            d.rectangle([20, r["y"] + 4, width_dots - 20, r["y"] + 70],
                        outline=0)

        elif k == "img":
            d.rectangle([4, r["y"], width_dots - 4, r["y"] + DOT_LINE - 4],
                        outline=180)

        elif k == "bitmap_text":
            # 实际用位图渲染，这里用同字号画（尺寸一致）
            px = pt_to_px_native(DOT_CJK)
            f = get_font(px, r["bold"])
            tw = f.getlength(r["text"])
            x = _align_x(r["align"], tw, width_dots)
            d.text((x, r["y"] + 2), r["text"], font=f, fill=0)

        elif k == "text":
            wmul, hmul = r["w"], r["h"]
            px = int(DOT_CJK * wmul * 0.92)
            f = get_font(max(6, px), r["bold"])
            lines = r.get("lines") or [r["text"]]

            for li, ln_text in enumerate(lines):
                ly = r["y"] + li * DOT_LINE * hmul + 2
                if ly >= total_h:
                    break
                tw = _dot_text_width(ln_text, wmul)
                x = _align_x(r["align"], tw, width_dots)
                _draw_grid_text(d, x, ly, ln_text, f,
                                wmul, hmul, bold=r["bold"])
                if r.get("underline"):
                    uy = min(total_h - 1, ly + DOT_LINE * hmul - 4)
                    d.line([(x, uy), (x + tw, uy)], fill=0, width=1)

    return img


def pt_to_px_native(dots: int) -> int:
    """点阵高度 -> PIL 字号（0.92 是让字形刚好填满格子）"""
    return max(6, int(dots * 0.92))


def _dot_text_width(text: str, scale: int) -> int:
    """按点阵格子算文本总宽"""
    return sum(_char_dot_width(ch, scale) for ch in text)


# 避头标点（不放行首）
_NO_HEAD = set("，。、；：？！）】」』》〉〕］｝”’,.;:?!)]}>%‰℃°")
# 避尾标点（不留行尾）
_NO_TAIL = set("（【「『《〈〔［｛“‘([{<")


def _wrap_by_dots(text: str, scale: int, width: int) -> list[str]:
    """
    按【点阵宽度】折行 —— 与打印机真实行为一致

    汉字占 24*scale 点、ASCII 占 12*scale 点，
    这样折出来的行数和实际打印完全相同。
    """
    if not text:
        return [""]

    lines: list[str] = []
    cur = ""
    cur_w = 0

    for ch in text:
        cw = _char_dot_width(ch, scale)

        if cur_w + cw <= width:
            cur += ch
            cur_w += cw
            continue

        # 放不下，需要换行
        # 避头：该字符不能放行首 -> 挤进当前行
        if ch in _NO_HEAD and cur:
            cur += ch
            lines.append(cur)
            cur, cur_w = "", 0
            continue

        # 避尾：上一行末尾是开括号 -> 挪到下一行
        if cur and cur[-1] in _NO_TAIL:
            moved = cur[-1]
            cur = cur[:-1]
            lines.append(cur)
            cur = moved + ch
            cur_w = _char_dot_width(moved, scale) + cw
            continue

        lines.append(cur)
        cur, cur_w = ch, cw

    if cur:
        lines.append(cur)
    return [x for x in lines if x != ""] or [""]


def _align_x(align: str, tw: float, width: int) -> float:
    if align == "center":
        return max(0, (width - tw) / 2)
    if align == "right":
        return max(0, width - tw - 4)
    return 4


def _draw_grid_text(d, x0, y0, text, font, wmul, hmul, bold=False):
    """
    按点阵格子逐字绘制，保证每个字符占位与真实字库一致

    汉字 24×wmul 点宽，ASCII 12×wmul 点宽 —— 这正是 ESC/POS 的真实行为。
    """
    x = x0
    for ch in text:
        cw = _char_dot_width(ch, wmul)
        # 字形居中放进格子
        try:
            gw = font.getlength(ch)
        except Exception:
            gw = cw
        gx = x + max(0, (cw - gw) / 2)
        d.text((gx, y0), ch, font=font, fill=0)
        if bold:
            # 模拟点阵加粗：右移一点再画一次
            d.text((gx + 1, y0), ch, font=font, fill=0)
        x += cw


# ================================================================ 自测
if __name__ == "__main__":
    import textdoc

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print("=" * 72)
    print("  原生文本模式 vs 位图模式 对比")
    print("=" * 72)

    txt = textdoc.TEMPLATES["购物小票"].replace("{ORDER_NO}", "T001") \
                                       .replace("{NOW}", "2026-10-27 22:20")

    native = text_to_native(txt)
    print(f"\n  原生文本模式: {len(native)} 字节")

    gray = textdoc.render(txt, width=576)
    import imgpipe
    dots = imgpipe.dither(gray, method="floyd")
    bmp = imgpipe.build_job(dots, feed=0, cut=False)
    print(f"  位图模式    : {len(bmp)} 字节")

    ratio = len(bmp) / max(1, len(native))
    print(f"\n  数据量比    : {ratio:.0f}x  (原生小 {ratio:.0f} 倍)")

    # 传输时间估算
    for name, size in (("原生", len(native)), ("位图", len(bmp))):
        n_pkt = (size + 99) // 100
        sec = n_pkt * 0.008
        print(f"  {name}传输时间(带响应chunk=100): {sec:.1f}s")

    print()
    print("=" * 72)
    print("  原生模式字节预览（前 80 字节）")
    print("=" * 72)
    print(f"  {native[:80].hex(' ')}")

    # 验证指令
    has_init = native[:2] == b"\x1b@"
    has_cn = b"\x1c&" in native
    heat_cmd = b"\x1b7"
    has_heat = heat_cmd in native
    print(f"\n  含初始化 ESC @ : {has_init}")
    print(f"  含中文模式 FS &: {has_cn}")
    print(f"  含浓度 ESC 7   : {has_heat}")

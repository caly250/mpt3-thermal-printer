# -*- coding: utf-8 -*-
"""
glyphsafe.py -- 字形安全检测 + 上标下标真渲染

★ 解决什么问题
  微软雅黑等中文字体【没有】这些字符的字形:
      ⁺⁻ ₀₁₂ ᵢⱼ ℝℕℤ ⇔⇒ ⊂ ⁱˣᵃ
  直接画出来就是豆腐块「口」，看起来像乱码。

★ 解法
  1. detect_missing()  : 运行时检测哪些字符当前字体画不出来
  2. replace_missing() : 把画不出的字符换成【安全的等价写法】
         G⁺      ->  G+      （上标加号降级成普通加号）
         H₂O     ->  H2O
         x ∈ ℝ   ->  x ∈ R
         A ⇒ B   ->  A => B
  3. draw_superscript() : 真正需要的上标（如科学计数法）用
       "缩小字号 + 上移基线" 渲染，不依赖 Unicode 上标字符

设计原则: 宁可降级成普通写法，也绝不打出方框。
"""
from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw, ImageFont

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ---------------------------------------------------------------- 降级映射
# 字符 -> 安全等价写法（只在字体缺字形时启用）
FALLBACK = {
    # 上标符号
    "⁺": "+", "⁻": "-", "⁼": "=", "⁽": "(", "⁾": ")",
    # 上标数字（雅黑有的也保留，缺的降级）
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    # 上标字母
    "ⁿ": "n", "ⁱ": "i", "ˣ": "x", "ᵃ": "a", "ᵇ": "b",
    "ᶜ": "c", "ᵈ": "d", "ᵉ": "e", "ᵍ": "g", "ʰ": "h",
    "ʲ": "j", "ᵏ": "k", "ˡ": "l", "ᵐ": "m", "ᵖ": "p",
    "ʳ": "r", "ˢ": "s", "ᵗ": "t", "ᵘ": "u", "ᵛ": "v",
    "ʷ": "w", "ʸ": "y", "ᶻ": "z",
    # 下标数字
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    # 下标符号字母
    "₊": "+", "₋": "-", "₌": "=", "₍": "(", "₎": ")",
    "ₐ": "a", "ₑ": "e", "ₕ": "h", "ᵢ": "i", "ⱼ": "j",
    "ₖ": "k", "ₗ": "l", "ₘ": "m", "ₙ": "n", "ₒ": "o",
    "ₚ": "p", "ᵣ": "r", "ₛ": "s", "ₜ": "t", "ᵤ": "u",
    "ᵥ": "v", "ₓ": "x",
    # 黑板体
    "ℝ": "R", "ℕ": "N", "ℤ": "Z", "ℚ": "Q", "ℂ": "C", "ℙ": "P",
    # 特殊箭头
    "⇒": "=>", "⇐": "<=", "⇔": "<=>", "↔": "<->", "↦": "|->",
    "⟶": "-->", "⟵": "<--", "⟹": "==>", "⟸": "<==",
    # 数学
    "⊂": "⊆", "⊃": "⊇", "∅": "∅", "∛": "3√", "∜": "4√",
    "⅓": "1/3", "⅔": "2/3", "¼": "1/4", "¾": "3/4",
    # 其他易缺
    "¶": "P", "†": "+", "‡": "++", "△": "△",
}

# 空白画布尺寸（检测用）
_CANVAS = 64


def _render(font, ch: str) -> bytes | None:
    img = Image.new("L", (_CANVAS, _CANVAS), 255)
    d = ImageDraw.Draw(img)
    try:
        d.text((8, 8), ch, font=font, fill=0)
    except Exception:
        return None
    return img.tobytes()


def _is_blank(data) -> bool:
    return data is None or min(data) == 255


class GlyphChecker:
    """
    字形检测器（带缓存）

    用法:
        gc = GlyphChecker(font)
        gc.ok("α")        -> True
        gc.ok("⁺")        -> False
    """

    def __init__(self, font):
        self.font = font
        self._cache: dict[str, bool] = {}
        # 豆腐块基准
        tofu = _render(font, "\uE000")
        self._tofu = None if _is_blank(tofu) else tofu

    def ok(self, ch: str) -> bool:
        if ch in self._cache:
            return self._cache[ch]
        if ch in "\n\r\t":
            self._cache[ch] = True
            return True
        if 0x20 <= ord(ch) <= 0x7E:
            self._cache[ch] = True
            return True
        data = _render(self.font, ch)
        if _is_blank(data):
            res = False
        elif self._tofu is not None and data == self._tofu:
            res = False
        else:
            res = True
        self._cache[ch] = res
        return res


# 全局缓存（按字体路径+大小）
_CHECKERS: dict[tuple, GlyphChecker] = {}


def get_checker(font, key=None) -> GlyphChecker:
    k = key if key is not None else id(font)
    if k not in _CHECKERS:
        _CHECKERS[k] = GlyphChecker(font)
    return _CHECKERS[k]


def missing_chars(text: str, font, key=None) -> list[str]:
    """列出当前字体画不出来的字符"""
    gc = get_checker(font, key)
    seen: list[str] = []
    for ch in text:
        if ch in seen:
            continue
        if not gc.ok(ch):
            seen.append(ch)
    return seen


def replace_missing(text: str, font=None, checker=None,
                    fallback=None) -> tuple[str, list[str]]:
    """
    把字体画不出的字符换成安全写法

    返回 (新文本, 被替换掉的字符列表)
    """
    fb = dict(FALLBACK)
    if fallback:
        fb.update(fallback)

    if checker is None and font is not None:
        checker = get_checker(font)

    out = []
    replaced = []
    for ch in text:
        if ch in "\n\r\t" or 0x20 <= ord(ch) <= 0x7E:
            out.append(ch)
            continue
        bad = False
        if checker is not None:
            bad = not checker.ok(ch)
        if bad:
            rep = fb.get(ch)
            if rep is not None:
                out.append(rep)
                if ch not in replaced:
                    replaced.append(ch)
            else:
                # 没有映射 -> 直接丢弃（总比打方框好）
                if ch not in replaced:
                    replaced.append(ch)
        else:
            out.append(ch)
    return "".join(out), replaced


# ================================================================ 真上标渲染
# 需要在没有 Unicode 上标字形时，用"缩小字号+上移基线"实现真上标
SUP_MAP = str.maketrans({
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    "⁺": "+", "⁻": "-", "⁼": "=", "⁽": "(", "⁾": ")",
    "ⁿ": "n", "ⁱ": "i", "ˣ": "x",
})

SUB_MAP = str.maketrans({
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "₊": "+", "₋": "-", "₌": "=", "₍": "(", "₎": ")",
})


def draw_text_with_scripts(draw, xy, text, font, fill=0,
                           sup_ratio=0.62, sup_dy=-0.42,
                           sub_ratio=0.62, sub_dy=0.16):
    """
    绘制文字，自动把 ² ³ ⁺ ₀ ₁ 等渲染成【真正的上标/下标】

    这样即使字体没有 Unicode 上标字形，也能正确显示。

    参数:
      sup_ratio : 上标字号比例
      sup_dy    : 上标相对基线的偏移（负=上移，按字号比例）
      返回 (绘制的总宽度, 结束x坐标)
    """
    x, y = xy
    base_size = font.size if hasattr(font, "size") else 24
    sup_font = None
    sub_font = None

    i = 0
    n = len(text)
    while i < n:
        ch = text[i]

        if ch in SUP_MAP:              # 上标
            if sup_font is None:
                sup_font = _resize_font(font, max(6, int(base_size * sup_ratio)))
            sub_txt = ch.translate(SUP_MAP)
            dy = int(base_size * sup_dy)
            draw.text((x, y + dy), sub_txt, font=sup_font, fill=fill)
            x += _len(sup_font, sub_txt)
            i += 1
            continue

        if ch in SUB_MAP:              # 下标
            if sub_font is None:
                sub_font = _resize_font(font, max(6, int(base_size * sub_ratio)))
            sub_txt = ch.translate(SUB_MAP)
            dy = int(base_size * sub_dy)
            draw.text((x, y + dy), sub_txt, font=sub_font, fill=fill)
            x += _len(sub_font, sub_txt)
            i += 1
            continue

        draw.text((x, y), ch, font=font, fill=fill)
        x += _len(font, ch)
        i += 1

    return x


def _len(font, s: str) -> float:
    try:
        return font.getlength(s)
    except Exception:
        try:
            return font.getsize(s)[0]
        except Exception:
            return len(s) * 10


def _resize_font(font, size: int):
    """按新字号重建字体（保留字体文件）"""
    try:
        path = getattr(font, "path", None)
        if path:
            return ImageFont.truetype(path, size)
    except Exception:
        pass
    try:
        return ImageFont.load_default()
    except Exception:
        return font


# ================================================================ 自测
if __name__ == "__main__":
    FONT_PATH = "C:/Windows/Fonts/msyh.ttc"
    font = ImageFont.truetype(FONT_PATH, 32)
    gc = GlyphChecker(font)

    print("=" * 74)
    print("  字形检测 + 降级 自测")
    print("=" * 74)

    tests = [
        "G⁺ 是革兰阳性",
        "H₂O 水分子",
        "E = mc²",
        "x ∈ ℝ 且 A ∪ B",
        "A ⇒ B",
        "温度 25℃",
        "α + β = γ",
        "普通中文没有特殊符号",
    ]

    for t in tests:
        bad = missing_chars(t, font)
        rep, replaced = replace_missing(t, checker=gc)
        print(f"\n  原文: {t}")
        print(f"  缺字形: {''.join(bad) if bad else '无'}")
        print(f"  降级后: {rep}")
        if replaced:
            print(f"  已替换: {''.join(replaced)}")

    print()
    print("=" * 74)
    print("  渲染对比图")
    print("=" * 74)
    os.makedirs("_md_out", exist_ok=True)
    for name, txt in (("before", tests[0] + "\n" + tests[3] + "\n" + tests[4]),
                      ("after", None)):
        pass

    def render_block(lines, fname):
        img = Image.new("L", (700, 40 * len(lines) + 20), 255)
        d = ImageDraw.Draw(img)
        y = 10
        for ln in lines:
            draw_text_with_scripts(d, (10, y), ln, font, 0)
            y += 40
        img.save(fname)
        return fname

    raw = [tests[0], tests[3], tests[4], "E = mc²"]
    fixed = [replace_missing(x, checker=gc)[0] for x in raw]
    p1 = render_block(raw, "_md_out/glyph_before.png")
    p2 = render_block(fixed, "_md_out/glyph_after.png")
    print(f"  修复前: {p1}")
    print(f"  修复后: {p2}")

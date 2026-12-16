# -*- coding: utf-8 -*-
"""
mathtext.py -- LaTeX / 数学记号 -> Unicode 纯文本

为什么需要:
  AI（ChatGPT / Claude / Gemini）输出数学内容时爱写 LaTeX:
      $\\rightarrow$    $\\alpha$    x^{2}    \\frac{a}{b}    \\sqrt{3}
  热敏打印机没有数学排版能力，这些原样打出来就是一串乱码。

本模块把它们转成能在热敏纸上正常显示的 Unicode 字符:
      $\\rightarrow$  ->  →
      $\\alpha$       ->  α
      x^{2}          ->  x²
      \\frac{a}{b}    ->  a/b
      \\sqrt{3}       ->  √3

用法:
  from mathtext import convert_latex
  s = convert_latex("$\\rightarrow$ 表示推导")
  # -> "→ 表示推导"
"""
from __future__ import annotations

import re

# ================================================================ 符号表
# 希腊字母
GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "θ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "varpi": "π", "rho": "ρ", "varrho": "ρ",
    "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    # 大写
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}

# 箭头
ARROWS = {
    "rightarrow": "→", "to": "→", "longrightarrow": "⟶",
    "leftarrow": "←", "gets": "←", "longleftarrow": "⟵",
    "leftrightarrow": "↔", "longleftrightarrow": "⟷",
    "Rightarrow": "⇒", "Longrightarrow": "⟹",
    "Leftarrow": "⇐", "Longleftarrow": "⟸",
    "Leftrightarrow": "⇔", "iff": "⇔", "Longleftrightarrow": "⟺",
    "uparrow": "↑", "downarrow": "↓", "Uparrow": "⇑", "Downarrow": "⇓",
    "nearrow": "↗", "searrow": "↘", "swarrow": "↙", "nwarrow": "↖",
    "mapsto": "↦", "hookrightarrow": "↪", "hookleftarrow": "↩",
    "rightleftharpoons": "⇌", "rightrightarrows": "⇉",
}

# 运算符 / 关系符
OPS = {
    "times": "×", "div": "÷", "pm": "±", "mp": "∓",
    "cdot": "·", "cdots": "⋯", "ldots": "…", "dots": "…",
    "ast": "∗", "star": "⋆", "circ": "∘", "bullet": "•",
    "oplus": "⊕", "ominus": "⊖", "otimes": "⊗", "oslash": "⊘",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥",
    "neq": "≠", "ne": "≠", "equiv": "≡", "approx": "≈",
    "sim": "∼", "simeq": "≃", "cong": "≅", "propto": "∝",
    "ll": "≪", "gg": "≫", "prec": "≺", "succ": "≻",
    "perp": "⊥", "parallel": "∥", "angle": "∠", "degree": "°",
    "prime": "′", "partial": "∂", "nabla": "∇",
    "infty": "∞", "emptyset": "∅", "varnothing": "∅",
    "forall": "∀", "exists": "∃", "nexists": "∄",
    "neg": "¬", "lnot": "¬", "land": "∧", "wedge": "∧",
    "lor": "∨", "vee": "∨",
    "in": "∈", "notin": "∉", "ni": "∋",
    "subset": "⊂", "supset": "⊃", "subseteq": "⊆", "supseteq": "⊇",
    "subsetneq": "⊊", "supsetneq": "⊋",
    "cup": "∪", "cap": "∩", "setminus": "∖",
    "sum": "Σ", "prod": "Π", "coprod": "∐",
    "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮",
    "therefore": "∴", "because": "∵",
    "square": "□", "blacksquare": "■", "triangle": "△",
    "checkmark": "✓", "dagger": "†", "ddagger": "‡",
    "S": "§", "P": "¶", "copyright": "©", "pounds": "£",
    "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋",
    "lceil": "⌈", "rceil": "⌉",
    "vert": "|", "Vert": "‖", "mid": "|",
}

# 集合 / 空心字母（Unicode 黑板体）
# 注意: 微软雅黑没有这些字形，会显示成方框，所以默认降级为普通大写字母
#       需要真黑板体时把 USE_BLACKBOARD 设为 True
USE_BLACKBOARD = False
BLACKBOARD = {
    "R": "ℝ", "N": "ℕ", "Z": "ℤ", "Q": "ℚ", "C": "ℂ", "P": "ℙ",
}
BLACKBOARD_FALLBACK = {
    "R": "R", "N": "N", "Z": "Z", "Q": "Q", "C": "C", "P": "P",
}

# 间距命令 -> 空格
SPACES = {
    ",": " ", ":": " ", ";": " ", "!": "", " ": " ",
    "quad": "  ", "qquad": "    ",
    "enspace": " ", "thinspace": " ", "medspace": " ",
    "thickspace": " ",
}

# 上标 / 下标映射
SUP = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴",
    "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    "+": "⁺", "-": "⁻", "=": "⁼", "(": "⁽", ")": "⁾",
    "n": "ⁿ", "i": "ⁱ", "x": "ˣ", "o": "ᵒ", "a": "ᵃ",
    "b": "ᵇ", "c": "ᶜ", "d": "ᵈ", "e": "ᵉ", "g": "ᵍ",
    "h": "ʰ", "j": "ʲ", "k": "ᵏ", "l": "ˡ", "m": "ᵐ",
    "p": "ᵖ", "r": "ʳ", "s": "ˢ", "t": "ᵗ", "u": "ᵘ",
    "v": "ᵛ", "w": "ʷ", "y": "ʸ", "z": "ᶻ",
    "A": "ᴬ", "B": "ᴮ", "D": "ᴰ", "E": "ᴱ", "G": "ᴳ",
    "H": "ᴴ", "I": "ᴵ", "J": "ᴶ", "K": "ᴷ", "L": "ᴸ",
    "M": "ᴹ", "N": "ᴺ", "O": "ᴼ", "P": "ᴾ", "R": "ᴿ",
    "T": "ᵀ", "U": "ᵁ", "V": "ⱽ", "W": "ᵂ",
    "'": "′", "′": "′",
}

SUB = {
    "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄",
    "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉",
    "+": "₊", "-": "₋", "=": "₌", "(": "₍", ")": "₎",
    "a": "ₐ", "e": "ₑ", "h": "ₕ", "i": "ᵢ", "j": "ⱼ",
    "k": "ₖ", "l": "ₗ", "m": "ₘ", "n": "ₙ", "o": "ₒ",
    "p": "ₚ", "r": "ᵣ", "s": "ₛ", "t": "ₜ", "u": "ᵤ",
    "v": "ᵥ", "x": "ₓ",
}

# 转义字符: \% \$ \# \& \_ \{ \}
ESCAPED = {
    "%": "%", "$": "$", "#": "#", "&": "&", "_": "_",
    "{": "{", "}": "}", "^": "^", "~": "~",
}

# 要把内容原样保留、只去壳的命令
WRAPPERS = {
    "text", "textrm", "textbf", "textit", "texttt", "mathrm",
    "mathbf", "mathit", "mathsf", "mathtt", "mathcal", "mathbb",
    "mathfrak", "boldsymbol", "operatorname", "boxed", "overline",
    "underline", "hat", "bar", "vec", "dot", "ddot", "tilde",
    "widehat", "widetilde", "underbrace", "overbrace", "tag",
}

# 完全删除的命令（无视觉意义）
DROPS = {
    "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr",
    "Bigl", "Bigr", "displaystyle", "textstyle", "scriptstyle",
    "limits", "nolimits", "nonumber", "notag", "hline", "centering",
    "label", "eqref", "ref", "hspace", "vspace", "hfill", "vfill",
    "newline", "linebreak", "par", "noindent", "indent",
}

# 根号上标变体
ROOT_SUP = {"3": "∛", "4": "∜"}


# ================================================================ 主转换
_CMD_RE = re.compile(r"\\([A-Za-z]+|.)")


def _sup_convert(s: str) -> str | None:
    """把字符串整体转上标；有不可转字符则返回 None"""
    out = []
    for ch in s:
        if ch in SUP:
            out.append(SUP[ch])
        elif ch.isspace():
            continue
        else:
            return None
    return "".join(out) or None


def _sub_convert(s: str) -> str | None:
    out = []
    for ch in s:
        if ch in SUB:
            out.append(SUB[ch])
        elif ch.isspace():
            continue
        else:
            return None
    return "".join(out) or None


def _brace_content(s: str, i: int) -> tuple[str | None, int]:
    """
    从 s[i] 开始解析一个 {...} 或单个字符
    返回 (内容, 结束位置)
    """
    n = len(s)
    while i < n and s[i].isspace():
        i += 1
    if i >= n:
        return None, i
    if s[i] == "{":
        depth = 0
        j = i
        while j < n:
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    return s[i + 1:j], j + 1
            j += 1
        return s[i + 1:], n            # 括号不闭合，取到末尾
    # 单字符
    if s[i] == "\\":
        m = _CMD_RE.match(s, i)
        if m:
            return m.group(0), m.end()
    return s[i], i + 1


def _strip_delimiters(t: str) -> str:
    """去掉 $...$ / $$...$$ / \\(...\\) / \\[...\\] 包裹"""
    t = re.sub(r"\$\$(.+?)\$\$", r"\1", t, flags=re.S)
    t = re.sub(r"(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)", r"\1", t, flags=re.S)
    t = re.sub(r"\\\[(.+?)\\\]", r"\1", t, flags=re.S)
    t = re.sub(r"\\\((.+?)\\\)", r"\1", t, flags=re.S)
    return t


def convert_latex(text: str) -> str:
    """
    LaTeX / 数学记号 -> Unicode 纯文本

    安全设计: 没有 LaTeX 迹象时【原样返回】，不会误伤正常文本。
    """
    if not text:
        return text

    # --- 快速判断: 没有任何 LaTeX 特征就直接返回
    if not re.search(r"[\\$]|\^\{|_\{", text):
        return text

    t = _strip_delimiters(text)

    # --- 结构性命令: \frac \sqrt
    t = _convert_frac(t)
    t = _convert_sqrt(t)

    # --- \mathbb{R} 之类
    def _bb(m):
        name = m.group(1).strip()
        if USE_BLACKBOARD:
            return BLACKBOARD.get(name, name)
        return BLACKBOARD_FALLBACK.get(name, name)

    t = re.sub(r"\\mathbb\{([^}]*)\}", _bb, t)

    # --- 角度符号优先处理（必须在上下标转换之前，否则会变成 ^(∘)）
    t = re.sub(r"\^\s*\{\s*\\(?:circ|degree|textdegree|omicron)\s*\}", "°", t)
    t = re.sub(r"\^\s*\\(?:circ|degree|textdegree)\b", "°", t)
    t = re.sub(r"\{\s*\\(?:circ|degree)\s*\}", "°", t)
    t = re.sub(r"\\(?:textdegree)\b", "°", t)

    # --- 上标 ^{...} 与下标 _{...}
    t = _convert_scripts(t)

    # --- 逐个命令替换
    def _repl(m):
        name = m.group(1)

        if name in SPACES:
            return SPACES[name]
        if name == "\\":
            return "\n"                     # \\ 换行
        if name in ESCAPED:
            return ESCAPED[name]            # \% \$ \# \& \_ \{ \}
        if name in DROPS:
            return ""
        if name in GREEK:
            return GREEK[name]
        if name in ARROWS:
            return ARROWS[name]
        if name in OPS:
            return OPS[name]
        if name in WRAPPERS:
            return ""                       # 壳去掉，内容后面会保留
        if name == "begin" or name == "end":
            return ""                       # 环境标记，内容保留
        # ★ 未知命令原样保留（保护 C:\demo\x 这类路径不被吃掉）
        return m.group(0)

    t = _CMD_RE.sub(_repl, t)

    # --- 清理残留的花括号（成对且无意义的）
    t = _clean_braces(t)

    # --- 收尾: 多余空格
    t = re.sub(r"[ \t]{3,}", "  ", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)

    return t.strip()


def _convert_frac(t: str) -> str:
    """\\frac{a}{b} -> a/b（复杂分子分母加括号）"""

    def _repl(m):
        num_raw, den_raw = m.group(1), m.group(2)
        num, den = num_raw.strip(), den_raw.strip()
        if len(num) > 1 and not num.startswith("("):
            num = f"({num})"
        if len(den) > 1 and not den.startswith("("):
            den = f"({den})"
        return f"{num}/{den}"

    pat = re.compile(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}")
    prev = None
    while prev != t:
        prev = t
        t = pat.sub(_repl, t)
    return t


def _convert_sqrt(t: str) -> str:
    """\\sqrt{x} -> √x ; \\sqrt[3]{x} -> ∛x"""

    def _repl(m):
        idx = m.group(1)
        body = m.group(2).strip()
        if idx is None:
            return "√" + (f"({body})" if len(body) > 1 else body)
        idx = idx.strip()
        root = ROOT_SUP.get(idx)
        if root:
            return root + (f"({body})" if len(body) > 1 else body)
        # 其他次数: 用上标
        sup = _sup_convert(idx)
        sym = sup if sup else f"^{idx}"
        return f"{sym}√" + (f"({body})" if len(body) > 1 else body)

    pat = re.compile(r"\\sqrt\s*(?:\[([^\]]*)\])?\s*\{([^{}]*)\}")
    prev = None
    while prev != t:
        prev = t
        t = pat.sub(_repl, t)
    return t


def _convert_scripts(t: str) -> str:
    """
    x^{2} -> x² ; x_{1} -> x₁
    不能整体转的（如 x^{n+1}）降级成 x^(n+1) / x_(n+1)
    """

    def _sup(m):
        body = m.group(1).strip()
        if not body:
            return ""
        conv = _sup_convert(body)
        return conv if conv is not None else f"^({body})"

    def _sub(m):
        body = m.group(1).strip()
        if not body:
            return ""
        conv = _sub_convert(body)
        return conv if conv is not None else f"_({body})"

    t = re.sub(r"\^\{([^{}]*)\}", _sup, t)
    t = re.sub(r"_\{([^{}]*)\}", _sub, t)

    # 无花括号的单个上标: x^2 -> x²
    def _bare_sup(m):
        conv = _sup_convert(m.group(1))
        return conv if conv is not None else m.group(0)

    def _bare_sub(m):
        conv = _sub_convert(m.group(1))
        return conv if conv is not None else m.group(0)

    t = re.sub(r"\^([0-9n+\-=()])", _bare_sup, t)
    t = re.sub(r"(?<![A-Za-z])_([0-9a-z+\-=()])", _bare_sub, t)
    return t


def _clean_braces(t: str) -> str:
    """
    清理残留花括号

    只在两个花括号【没有反斜杠命令前缀】且内容里没有别的花括号时才去掉，
    避免误伤还没转完的结构。
    """
    # 处理普通文本里被 LaTeX 带出来的孤立花括号
    t = re.sub(r"(?<![\\\w])\{([^{}\\\n]{1,60})\}", r"\1", t)
    # 剩下的成对空括号
    t = t.replace("{}", "")
    return t


# ================================================================ 自测
if __name__ == "__main__":
    try:
        import sys
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    CASES = [
        (r"$\rightarrow$", "→"),
        (r"$\leftarrow$", "←"),
        (r"$\Rightarrow$", "⇒"),
        (r"$\alpha$ + $\beta$ = $\gamma$", "α + β = γ"),
        (r"x^{2} + y^{2} = z^{2}", "x² + y² = z²"),
        (r"H_{2}O", "H₂O"),
        (r"\frac{a}{b}", "a/b"),
        (r"\frac{x+1}{y-2}", "(x+1)/(y-2)"),
        (r"\sqrt{3}", "√3"),
        (r"\sqrt[3]{8}", "∛8"),
        (r"$x \leq 5$", "x ≤ 5"),
        (r"$a \times b \div c$", "a × b ÷ c"),
        (r"$A \cup B \cap C$", "A ∪ B ∩ C"),
        (r"$x \in \mathbb{R}$", "x ∈ ℝ"),
        (r"$\sum_{i=0}^{n} i$", "Σᵢ₌₀ⁿ i"),
        (r"$\int_{0}^{1} f(x) dx$", "∫₀¹ f(x) dx"),
        (r"$\infty$", "∞"),
        (r"$\pm 5\%$", "± 5%"),
        (r"温度 25$^{\circ}$C", "温度 25°C"),
        (r"$\angle A = 90^{\circ}$", "∠ A = 90°"),
        (r"普通文本没有公式", r"普通文本没有公式"),
        # 未知命令原样保留，所以 Windows 路径不会被吃掉
        ("文件路径 C:\\Users\\x", "文件路径 C:\\Users\\x"),
        (r"$\text{如果} x > 0$", "如果 x > 0"),
        (r"$$E = mc^{2}$$", "E = mc²"),
        (r"\(a \neq b\)", "a ≠ b"),
        (r"$5 \cdots 10$", "5 ⋯ 10"),
        (r"$P \therefore Q$", "P ∴ Q"),
        (r"$\forall x \exists y$", "∀ x ∃ y"),
        (r"$\triangle ABC$", "△ ABC"),
        (r"$\checkmark$ 正确", "✓ 正确"),
    ]

    print("=" * 74)
    print("  LaTeX -> Unicode 转换测试")
    print("=" * 74)
    ok = 0
    fail = []
    for src, want in CASES:
        got = convert_latex(src)
        good = (got == want)
        if good:
            ok += 1
        else:
            fail.append((src, want, got))
        print(f"  [{'OK  ' if good else 'FAIL'}] {src!r:<44} -> {got!r}")
        if not good:
            print(f"         期望: {want!r}")

    print()
    print("=" * 74)
    print(f"  通过 {ok}/{len(CASES)}")
    if fail:
        print("  失败项:")
        for s, w, g in fail:
            print(f"    {s!r}  期望 {w!r}  实际 {g!r}")
    print("=" * 74)

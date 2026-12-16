# -*- coding: utf-8 -*-
"""
MPT-III 打印编辑器  (mpt3editor.py)

一个窗口搞定所有事，不用敲代码:
  · 左边输入内容（支持标记语法，有模板可选）
  · 右边实时预览（热敏出纸模拟效果）
  · 下方调参数（字号、对齐、浓度、抖动算法…）
  · 点「打印」直接出纸

启动:
  pythonw mpt3editor.py        (无控制台窗口)
  python  mpt3editor.py        (带控制台，便于看日志)

或用桌面快捷方式「MPT-III 打印编辑器」。
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# ---- 无控制台时也能正常跑
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import textdoc                                   # noqa: E402
import imgpipe                                   # noqa: E402

try:
    from PIL import Image, ImageTk
    PIL_OK = True
except ImportError:
    PIL_OK = False

APP_TITLE = "MPT-III 打印编辑器  ·  80mm 热敏"
DEFAULT_ADDR = "00:00:00:00:00:00"


# ==================================================================== 主窗口
class Editor(tk.Tk):
    def __init__(self, initial_file=None):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1320x860")
        self.minsize(1080, 700)

        # ---- 状态
        self.preview_img = None          # 当前渲染的灰度图
        self.preview_dots = None         # 抖动后的 1-bit 图
        self.tk_img = None
        self.printing = False
        self.busy = False

        # ---- 参数变量
        self.v_font = tk.DoubleVar(value=9.0)
        self.v_align = tk.StringVar(value="left")
        self.v_bold = tk.BooleanVar(value=False)
        self.v_spacing = tk.DoubleVar(value=1.32)
        self.v_dither = tk.StringVar(value="threshold")   # 文字用纯阈值最实心
        self.v_gamma = tk.DoubleVar(value=1.0)
        self.v_bright = tk.DoubleVar(value=1.0)
        self.v_contrast = tk.DoubleVar(value=1.0)
        self.v_sharpen = tk.DoubleVar(value=0.6)
        self.v_threshold = tk.IntVar(value=160)      # 阈值偏高 -> 笔画更实
        self.v_auto = tk.BooleanVar(value=False)
        self.v_bold_stroke = tk.BooleanVar(value=False)   # 笔画加粗（膨胀1点）
        self.v_heat = tk.BooleanVar(value=False)
        self.v_heat_dots = tk.IntVar(value=7)
        self.v_heat_time = tk.IntVar(value=120)      # 默认更实（解决"没墨"）
        self.v_heat_gap = tk.IntVar(value=2)
        self.v_native = tk.BooleanVar(value=False)   # 默认位图模式（完全自由，预览=实际）
        self.v_feed = tk.IntVar(value=0)
        self.v_cut = tk.BooleanVar(value=False)
        self.v_tear = tk.DoubleVar(value=0.0)
        self.v_keep_blank = tk.BooleanVar(value=False)
        self.v_autocrop = tk.BooleanVar(value=True)
        self.v_sim = tk.BooleanVar(value=True)
        self.v_zoom = tk.DoubleVar(value=1.0)
        self.v_status = tk.StringVar(value="就绪")
        self.v_len = tk.StringVar(value="—")

        self._build_ui()
        self._load_template("购物小票")
        if initial_file:
            self.after(120, lambda: self.load_path(initial_file))
        self.after(300, self.update_preview)

    # ---------------------------------------------------------- 载入外部文件
    def load_path(self, path):
        """
        载入外部文件到编辑器
          · 图片  -> 插入 {IMG:...}
          · PDF   -> 栅格化后插入（自动裁白边 + 智能缩放）
          · 文本  -> 直接载入内容
        """
        if not path or not os.path.exists(path):
            self.v_status.set(f"文件不存在: {path}")
            return
        low = path.lower()
        try:
            if low.endswith((".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff")):
                self.txt.delete("1.0", "end")
                self.txt.insert("1.0", f"{{IMG:{path}}}\n")
                self.v_status.set(f"已载入图片: {os.path.basename(path)}")
            elif low.endswith(".pdf"):
                img_path, info = self._pdf_to_image(path)
                self.txt.delete("1.0", "end")
                self.txt.insert("1.0", f"{{IMG:{img_path}}}\n")
                self.v_status.set(info)
            elif low.endswith(".bin"):
                self.v_status.set("这是 ESC/POS 数据文件，请用「仅转换」保存、用打印按钮发送")
            else:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    s = f.read()
                s = textdoc.clean_markdown(s)      # 文本文件也清洗（可能是 .md）
                self.txt.delete("1.0", "end")
                self.txt.insert("1.0", s)
                self.v_status.set(f"已载入文本: {os.path.basename(path)}")
            self.update_preview()
        except Exception as e:
            self.v_status.set(f"载入失败: {type(e).__name__}: {e}")

    def _pdf_to_image(self, path):
        """
        PDF -> 图片，带【智能适配】

        关键: 其他软件按 A4(210mm) 排版，直接压到 80mm 会让字缩成 1/3。
        这里先【裁掉页面白边】拿到真实内容框，再按内容宽度等比缩放，
        这样 80mm 纸上能得到尽可能大的字。
        """
        import pymupdf
        from PIL import Image, ImageChops

        doc = pymupdf.open(path)
        n = len(doc)
        # 用 203dpi 栅格化（与打印机 1:1）
        pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(203 / 72, 203 / 72),
                                colorspace=pymupdf.csRGB, alpha=False)
        raw = os.path.join(HERE, "_tmp_pdf_page.png")
        pix.save(raw)
        doc.close()

        im = Image.open(raw).convert("L")
        w0, h0 = im.size

        # --- 自动裁掉四周白边
        if self.v_autocrop.get():
            bg = Image.new("L", im.size, 255)
            diff = ImageChops.difference(im, bg)
            bbox = diff.getbbox()
            if bbox:
                # 留一点边距
                pad = 8
                bbox = (max(0, bbox[0] - pad), max(0, bbox[1] - pad),
                        min(im.width, bbox[2] + pad), min(im.height, bbox[3] + pad))
                im = im.crop(bbox)

        # --- 智能缩放
        inner = 576 - 4 * 2
        if im.width > inner:
            r = inner / im.width
            im = im.resize((inner, max(1, int(im.height * r))), Image.LANCZOS)

        out = os.path.join(HERE, "_tmp_pdf_page.png")
        im.save(out)

        msg = (f"已载入 PDF（共 {n} 页，取首页）: "
               f"{w0}x{h0} -> {im.width}x{im.height} 点"
               f" = {im.height * 0.1251:.0f}mm")
        if self.v_autocrop.get() and (im.size != (w0, h0)):
            msg += "  [已裁白边]"
        return out, msg

    # ---------------------------------------------------------- UI 构建
    def _build_ui(self):
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure("Head.TLabel", font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("Big.TButton", font=("Microsoft YaHei UI", 11, "bold"),
                        padding=(18, 10))

        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)

        # ============ 顶部工具条
        bar = ttk.Frame(root)
        bar.pack(fill="x", pady=(0, 8))

        ttk.Label(bar, text="模板:", style="Head.TLabel").pack(side="left")
        self.cb_tpl = ttk.Combobox(bar, state="readonly", width=14,
                                   values=list(textdoc.TEMPLATES.keys()))
        self.cb_tpl.set("购物小票")
        self.cb_tpl.pack(side="left", padx=(4, 14))
        self.cb_tpl.bind("<<ComboboxSelected>>",
                         lambda e: self._load_template(self.cb_tpl.get()))

        ttk.Button(bar, text="打开文本…", command=self.open_file).pack(side="left", padx=3)
        ttk.Button(bar, text="保存文本…", command=self.save_file).pack(side="left", padx=3)
        ttk.Button(bar, text="插入图片…", command=self.insert_image).pack(side="left", padx=3)
        ttk.Button(bar, text="清洗排版", command=self.clean_now).pack(side="left", padx=3)
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Button(bar, text="标记语法帮助", command=self.show_help).pack(side="left", padx=3)
        ttk.Checkbutton(bar, text="载入 PDF 时自动裁白边", variable=self.v_autocrop).pack(side="left", padx=(14, 0))

        # ============ 主体: 左编辑 右预览
        body = ttk.PanedWindow(root, orient="horizontal")
        body.pack(fill="both", expand=True)

        # ---- 左: 编辑器
        left = ttk.Frame(body)
        body.add(left, weight=1)

        head = ttk.Frame(left)
        head.pack(fill="x")
        ttk.Label(head, text="编辑区", style="Head.TLabel").pack(side="left")
        ttk.Label(head, text="  支持 # 标题 / --- 分隔线 / {QR:…} 二维码",
                  foreground="#777").pack(side="left")

        ef = ttk.Frame(left)
        ef.pack(fill="both", expand=True, pady=(4, 0))
        self.txt = tk.Text(ef, wrap="word", undo=True,
                           font=("Consolas", 11), padx=8, pady=6,
                           relief="solid", borderwidth=1)
        sb = ttk.Scrollbar(ef, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.txt.bind("<KeyRelease>", self._on_edit)
        # ★ 粘贴自动清洗：AI 网页复制来的 Markdown / \u2028 换行直接转成可排版文本
        self.txt.bind("<<Paste>>", self._on_paste)

        # ---- 右: 预览
        right = ttk.Frame(body)
        body.add(right, weight=1)

        rhead = ttk.Frame(right)
        rhead.pack(fill="x")
        ttk.Label(rhead, text="打印预览", style="Head.TLabel").pack(side="left")
        ttk.Label(rhead, textvariable=self.v_len,
                  foreground="#0a6", font=("Consolas", 10, "bold")).pack(side="left", padx=12)
        ttk.Checkbutton(rhead, text="模拟出纸", variable=self.v_sim,
                        command=self.update_preview).pack(side="right")
        ttk.Label(rhead, text="缩放").pack(side="right", padx=(10, 2))
        sc = ttk.Scale(rhead, from_=0.4, to=2.0, variable=self.v_zoom,
                       orient="horizontal", length=110, command=lambda e: self.update_preview())
        sc.pack(side="right")

        pf = ttk.Frame(right)
        pf.pack(fill="both", expand=True, pady=(4, 0))
        self.canvas = tk.Canvas(pf, bg="#d8d8dc", highlightthickness=0)
        vsb = ttk.Scrollbar(pf, orient="vertical", command=self.canvas.yview)
        hsb = ttk.Scrollbar(pf, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        pf.rowconfigure(0, weight=1)
        pf.columnconfigure(0, weight=1)

        # ============ 底部: 参数 + 按钮
        bottom = ttk.LabelFrame(root, text=" 打印参数 ", padding=10)
        bottom.pack(fill="x", pady=(8, 0))

        # --- 第1行: 文字排版
        r1 = ttk.Frame(bottom)
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="字号").pack(side="left")
        ttk.Spinbox(r1, from_=5, to=36, increment=0.5, width=5,
                    textvariable=self.v_font, command=self.update_preview).pack(side="left", padx=(3, 12))
        ttk.Label(r1, text="对齐").pack(side="left")
        for txt, val in (("左", "left"), ("中", "center"), ("右", "right")):
            ttk.Radiobutton(r1, text=txt, value=val, variable=self.v_align,
                            command=self.update_preview).pack(side="left")
        ttk.Checkbutton(r1, text="加粗", variable=self.v_bold,
                        command=self.update_preview).pack(side="left", padx=10)
        ttk.Label(r1, text="行距").pack(side="left")
        ttk.Spinbox(r1, from_=1.0, to=2.5, increment=0.05, width=5,
                    textvariable=self.v_spacing, command=self.update_preview).pack(side="left", padx=(3, 12))
        ttk.Label(r1, text="末尾走纸").pack(side="left")
        ttk.Spinbox(r1, from_=0, to=10, width=4,
                    textvariable=self.v_feed, command=self.update_preview).pack(side="left", padx=(3, 2))
        ttk.Label(r1, text="行").pack(side="left", padx=(0, 8))
        ttk.Label(r1, text="撕纸补偿").pack(side="left")
        ttk.Spinbox(r1, from_=0.0, to=30.0, increment=0.5, width=5,
                    textvariable=self.v_tear, command=self.update_preview).pack(side="left", padx=(3, 2))
        ttk.Label(r1, text="mm").pack(side="left", padx=(0, 8))
        ttk.Checkbutton(r1, text="切纸", variable=self.v_cut).pack(side="left")
        ttk.Checkbutton(r1, text="保留底部空白", variable=self.v_keep_blank,
                        command=self.update_preview).pack(side="left", padx=(10, 0))

        # --- 第2行: 图像处理
        r2 = ttk.Frame(bottom)
        r2.pack(fill="x", pady=2)
        ttk.Label(r2, text="抖动算法").pack(side="left")
        cb = ttk.Combobox(r2, state="readonly", width=11,
                          values=["floyd", "atkinson", "stucki", "sierra",
                                  "bayer", "threshold", "none"],
                          textvariable=self.v_dither)
        cb.pack(side="left", padx=(3, 12))
        cb.bind("<<ComboboxSelected>>", lambda e: self.update_preview())

        for label, var, lo, hi, inc in (
            ("亮度", self.v_bright, 0.3, 2.5, 0.05),
            ("对比", self.v_contrast, 0.3, 3.0, 0.05),
            ("伽马", self.v_gamma, 0.3, 3.0, 0.05),
            ("锐化", self.v_sharpen, 0.0, 3.0, 0.1),
        ):
            ttk.Label(r2, text=label).pack(side="left")
            ttk.Spinbox(r2, from_=lo, to=hi, increment=inc, width=5,
                        textvariable=var, command=self.update_preview).pack(side="left", padx=(3, 10))

        ttk.Checkbutton(r2, text="自动色阶", variable=self.v_auto,
                        command=self.update_preview).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(r2, text="笔画加粗", variable=self.v_bold_stroke,
                        command=self.update_preview).pack(side="left", padx=(0, 10))
        ttk.Label(r2, text="阈值").pack(side="left")
        ttk.Spinbox(r2, from_=80, to=230, increment=5, width=5,
                    textvariable=self.v_threshold,
                    command=self.update_preview).pack(side="left", padx=(3, 0))

        # --- 第3行: 浓度 + 按钮
        r3 = ttk.Frame(bottom)
        r3.pack(fill="x", pady=(4, 0))
        ttk.Checkbutton(r3, text="原生模式(实验·仅整数倍)", variable=self.v_native,
                        command=self._on_mode_change).pack(side="left")
        ttk.Separator(r3, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Checkbutton(r3, text="浓度微调", variable=self.v_heat).pack(side="left")
        ttk.Label(r3, text="加热点").pack(side="left", padx=(6, 2))
        ttk.Spinbox(r3, from_=1, to=15, width=4, textvariable=self.v_heat_dots).pack(side="left")
        ttk.Label(r3, text="时间").pack(side="left", padx=(6, 2))
        ttk.Spinbox(r3, from_=20, to=255, width=5, textvariable=self.v_heat_time).pack(side="left")
        ttk.Label(r3, text="间隔").pack(side="left", padx=(6, 2))
        ttk.Spinbox(r3, from_=0, to=30, width=4, textvariable=self.v_heat_gap).pack(side="left")

        self.btn_print = ttk.Button(r3, text="🖨  打印", style="Big.TButton",
                                    command=self.do_print)
        self.btn_print.pack(side="right", padx=4)
        ttk.Button(r3, text="刷新预览", command=self.update_preview).pack(side="right", padx=4)
        ttk.Button(r3, text="导出图片…", command=self.export_image).pack(side="right", padx=4)
        ttk.Button(r3, text="仅转换(不出纸)", command=self.convert_only).pack(side="right", padx=4)

        # ============ 状态栏
        st = ttk.Frame(root)
        st.pack(fill="x", pady=(6, 0))
        ttk.Label(st, textvariable=self.v_status, foreground="#333").pack(side="left")
        ttk.Label(st, text="80mm 纸 · 宽度固定 576 点 · 长度自适应",
                  foreground="#999").pack(side="right")

    # ---------------------------------------------------------- 模板/文件
    def _load_template(self, name):
        tpl = textdoc.TEMPLATES.get(name, "")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", tpl)
        self.update_preview()

    def open_file(self):
        p = filedialog.askopenfilename(
            title="打开文本",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")])
        if not p:
            return
        try:
            with open(p, "r", encoding="utf-8") as f:
                s = f.read()
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", s)
            self.v_status.set(f"已打开 {os.path.basename(p)}")
            self.update_preview()
        except Exception as e:
            messagebox.showerror("打开失败", str(e))

    def save_file(self):
        p = filedialog.asksaveasfilename(
            title="保存文本", defaultextension=".txt",
            filetypes=[("文本文件", "*.txt")])
        if not p:
            return
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.txt.get("1.0", "end-1c"))
            self.v_status.set(f"已保存 {os.path.basename(p)}")
        except Exception as e:
            messagebox.showerror("保存失败", str(e))

    def insert_image(self):
        p = filedialog.askopenfilename(
            title="选择图片",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"),
                       ("所有文件", "*.*")])
        if not p:
            return
        self.txt.insert("insert", f"\n{{IMG:{p}}}\n")
        self.update_preview()

    # ------------------------------------------------ 粘贴清洗
    def _on_paste(self, event=None):
        """
        ★ Ctrl+V 粘贴时自动清洗（四层处理）

        从 AI 网页 / 聊天窗口复制来的文字有四个坑:
          1. 纯文本里【换行符是 0 个】——段落只存在于剪贴板的 HTML 格式里
             所以必须优先读 HTML，否则 478 字会连成一整行
          2. LaTeX 数学记号 $\\rightarrow$ x^{2} \\frac{a}{b}
          3. Markdown 记号 **粗体** ### 表格
          4. 零宽字符 / NBSP / \\u2028 等隐形字符

        处理链: 剪贴板HTML -> 还原段落 -> LaTeX转Unicode -> Markdown清洗
        """
        raw_plain = ""
        source = None
        try:
            import cliphtml
            raw_plain, source = cliphtml.get_best_text()
        except Exception:
            # 退化到普通剪贴板
            try:
                raw_plain = self.clipboard_get()
                source = "plain"
            except Exception:
                return None          # 不是文本（可能是图片），走默认粘贴

        if not raw_plain:
            try:
                import cliphtml
                imgs = cliphtml.get_clipboard_image()
            except Exception:
                imgs = []
            if imgs:
                block = "\n".join(f"{{IMG:{p}}}" for p in imgs) + "\n"
                try:
                    self.txt.delete("sel.first", "sel.last")
                except tk.TclError:
                    pass
                self.txt.insert("insert", block)
                self.v_status.set(f"已粘贴 {len(imgs)} 张图片")
                self._on_edit()
                return "break"
            return None

        cleaned = textdoc.clean_markdown(raw_plain)

        # 替换选中内容；无选中则插入光标处
        try:
            self.txt.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        self.txt.insert("insert", cleaned)

        # --- 状态提示
        parts = []
        if source == "html":
            parts.append("从 HTML 还原段落")
        img_cnt = len(re.findall(r"^\s*\{IMG:", cleaned, re.MULTILINE))
        if img_cnt > 0:
            parts.append(f"提取图片 {img_cnt} 张")
        try:
            import mathtext
            if re.search(r"[\\$]|\^\{|_\{", raw_plain):
                parts.append("LaTeX 已转 Unicode")
        except Exception:
            pass
        if any(t in raw_plain for t in ("**", "###", "|", "```", "](")):
            parts.append("Markdown 已清洗")
        if "\u2028" in raw_plain or "\u2029" in raw_plain:
            parts.append("AI 换行符已修复")

        n_before = raw_plain.count("\n")
        n_after = cleaned.count("\n")
        if source == "html" and n_before > n_after:
            parts.append(f"段落 {n_after} 行")

        self.v_status.set("粘贴完成 · " + " · ".join(parts) if parts else "粘贴完成")

        self._on_edit()
        return "break"          # 阻止默认粘贴，避免重复

    def clean_now(self):
        """手动清洗整个编辑区（已粘贴的内容排版乱了就用这个）"""
        raw = self.txt.get("1.0", "end-1c")
        if not raw.strip():
            self.v_status.set("编辑区是空的")
            return
        cleaned = textdoc.clean_markdown(raw)
        if cleaned == raw:
            self.v_status.set("已经是干净文本，无需清洗")
            return
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", cleaned)
        self.update_preview()
        self.v_status.set("已清洗排版（Markdown 记号 + 异常换行已处理）")

    def show_help(self):
        win = tk.Toplevel(self)
        win.title("标记语法帮助")
        win.geometry("640x560")
        t = tk.Text(win, wrap="word", font=("Consolas", 11), padx=12, pady=10)
        t.pack(fill="both", expand=True)
        t.insert("1.0", """MPT-III 编辑器 · 标记语法速查
================================================

【标题】
  # 大标题            居中 + 2倍大 + 加粗
  ## 副标题           居中 + 1.45倍 + 加粗

【分隔线】
  ---                 细线
  ===                 双线

【行内标记】（写在行首，可叠加）
  [C]文字             本行居中
  [L]文字             本行左对齐
  [R]文字             本行右对齐
  [B]文字             本行加粗
  [U]文字             本行下划线
  [S2]文字            本行 2 倍大（S3 = 3倍…）
  [BR]                空一行

  可叠加，例如:  [R][B]合计: 57.40

【特殊块】（单独一行）
  {QR:https://...}    二维码（居中，自动定尺寸）
  {BAR:ABC123456}     条形码 CODE128（居中）
  {IMG:C:/a.png}      插入图片（按纸宽自适应）
  {FEED:3}            走纸 3 行
  {CUT}               切纸

【小提示】
  · 字号用下面的「字号」参数统一调，标题会按倍数放大
  · 中文用微软雅黑，英文数字也支持
  · 纸宽固定 80mm（576点），长度按内容自动延伸
  · 打印前一定要先看右边预览，省纸！
""")
        t.configure(state="disabled")

    # ---------------------------------------------------------- 渲染
    def _params(self):
        return dict(
            font=self.v_font.get(),
            align=self.v_align.get(),
            bold=self.v_bold.get(),
            spacing=self.v_spacing.get(),
            dither=self.v_dither.get(),
            gamma=self.v_gamma.get(),
            bright=self.v_bright.get(),
            contrast=self.v_contrast.get(),
            sharpen=self.v_sharpen.get(),
            threshold=self.v_threshold.get(),
            auto=self.v_auto.get(),
        )

    def _render(self):
        """渲染当前文本 -> (gray, dots)"""
        p = self._params()
        txt = self.txt.get("1.0", "end-1c")

        # ★ 混合模式下，预览必须用【原生点阵尺寸】渲染
        #   否则屏幕上看到的大、打出来小（原生字库 24 点 vs PIL 25 点）
        if self.v_native.get():
            try:
                import native as _nat
                base_scale = max(1, int(round(p["font"] / 9.0)))
                gray = _nat.preview_native(
                    txt, base_scale=base_scale, default_align=p["align"])
                dots = imgpipe.dither(gray, method="threshold", threshold=128)
                if not self.v_keep_blank.get():
                    dots = imgpipe.trim_bottom_blank(dots)
                return gray, dots
            except Exception as e:
                self.v_status.set(f"原生预览失败，回退位图: {e}")

        gray = textdoc.render(
            txt, width=576, base_pt=p["font"], align=p["align"],
            bold=p["bold"], line_spacing=p["spacing"], margin=4)

        # 图像增强（复用 imgpipe）
        from PIL import ImageEnhance, ImageOps
        g = gray
        if p["auto"]:
            g = ImageOps.autocontrast(g, cutoff=1)
        if p["bright"] != 1.0:
            g = ImageEnhance.Brightness(g).enhance(p["bright"])
        if p["contrast"] != 1.0:
            g = ImageEnhance.Contrast(g).enhance(p["contrast"])
        if p["gamma"] != 1.0:
            inv = 1.0 / max(0.01, p["gamma"])
            lut = [min(255, max(0, int(round(255.0 * ((i / 255.0) ** inv)))))
                   for i in range(256)]
            g = g.point(lut)
        if p["sharpen"] > 0:
            from PIL import ImageFilter
            g = g.filter(ImageFilter.UnsharpMask(
                radius=2, percent=int(p["sharpen"] * 100), threshold=3))

        dots = imgpipe.dither(g, method=p["dither"], threshold=p["threshold"])

        # ★ 笔画加粗: 膨胀黑点 1 像素，让字更实（解决"没墨"）
        if self.v_bold_stroke.get():
            from PIL import ImageFilter
            g2 = dots.convert("L")
            g2 = g2.filter(ImageFilter.MinFilter(3))     # 取最小=更黑
            dots = g2.point(lambda v: 0 if v < 200 else 255).convert("1")

        # ★ 与 build_job 保持一致: 裁掉底部空白行
        #   这样预览显示的长度 == 实际打印长度（打完立刻停）
        if not self.v_keep_blank.get():
            dots = imgpipe.trim_bottom_blank(dots)

        return g, dots

    def _on_edit(self, event=None):
        # 输入时延迟刷新，避免卡顿
        if hasattr(self, "_after_id") and self._after_id:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
        self._after_id = self.after(450, self.update_preview)

    def update_preview(self):
        if self.busy:
            return
        self.busy = True
        try:
            g, dots = self._render()
            self.preview_img = g
            self.preview_dots = dots

            if self.v_sim.get():
                show = imgpipe.simulate_thermal(dots)
            else:
                show = dots.convert("L")

            z = max(0.2, self.v_zoom.get())
            w = max(1, int(show.width * z))
            h = max(1, int(show.height * z))
            # 预览别太大，省内存
            if h > 12000:
                z2 = 12000 / show.height
                w = max(1, int(show.width * z2))
                h = 12000
            show = show.resize((w, h), Image.LANCZOS)

            self.tk_img = ImageTk.PhotoImage(show)
            self.canvas.delete("all")
            pad = 16
            self.canvas.create_rectangle(
                pad - 2, pad - 2, pad + w + 2, pad + h + 2,
                fill="white", outline="#aaa")
            self.canvas.create_image(pad, pad, anchor="nw", image=self.tk_img)
            self.canvas.configure(scrollregion=(0, 0, w + pad * 2, h + pad * 2))

            # ★ 用 dots.height（已裁剪空白）才是真实打印长度
            rows = dots.height
            mm = rows * textdoc.MM_PER_DOT
            trimmed = g.height - rows
            # 实际走纸 = 打印内容 + 末尾走纸 + 撕纸补偿
            extra_mm = (self.v_feed.get() * 30 * textdoc.MM_PER_DOT
                        + self.v_tear.get())
            total_mm = mm + extra_mm
            parts = [f"长度 {mm:.0f} mm", f"{rows} 行"]
            if trimmed > 0:
                parts.append(f"已裁空白 {trimmed*textdoc.MM_PER_DOT:.1f}mm")
            if extra_mm > 0:
                parts.append(f"+走纸 {extra_mm:.1f}mm → {total_mm:.0f}mm")
            else:
                parts.append("打完即停")
            self.v_len.set("  ·  ".join(parts))
            self.v_status.set(
                f"预览已更新 · 纸张 80mm · 打印宽 576 点 · "
                f"实际出纸 {total_mm:.0f}mm · 抖动 {self.v_dither.get()}")
        except Exception as e:
            self.v_status.set(f"渲染出错: {type(e).__name__}: {e}")
        finally:
            self.busy = False

    # ---------------------------------------------------------- 输出
    def _build_job(self):
        """
        把当前内容组装成 ESC/POS 字节

        ★ 两种模式:
          native=True  -> 原生文本模式（发字符指令，用打印机字库）
                         数据小 ~90 倍、字形实心不虚、传输快
          native=False -> 位图模式（GS v 0，逐点发送）
                         支持图片、任意字体，但慢且笔画发虚
        """
        txt = self.txt.get("1.0", "end-1c")
        use_native = self.v_native.get()

        # 有图片时强制走位图（原生模式无法打图）
        if use_native:
            try:
                import native as _nat
                if _nat.has_image(txt):
                    use_native = False
            except Exception:
                use_native = False
        if use_native:
            try:
                import native as _nat
                heat = None
                if self.v_heat.get():
                    heat = (self.v_heat_dots.get(),
                            self.v_heat_time.get(),
                            self.v_heat_gap.get())
                else:
                    # 默认用更实的加热参数（解决"没墨"）
                    heat = (7, 120, 2)

                # ★ 智能混合: 能原生的走原生，含特殊符号的行自动转位图
                out, st = _nat.text_to_hybrid(
                    txt,
                    base_scale=max(1, int(round(self.v_font.get() / 9.0))),
                    default_align=self.v_align.get(),
                    density=heat,
                    feed=self.v_feed.get(),
                    cut=self.v_cut.get(),
                    base_pt=self.v_font.get(),
                )
                if st["total_bytes"]:
                    msg = (f"混合模式 · 原生 {st['native_lines']} 行"
                           f" + 位图 {st['bitmap_lines']} 行"
                           f" · {st['total_bytes']} 字节")
                    if st["bitmap_chars"]:
                        msg += f" (特殊符号 {''.join(st['bitmap_chars'][:6])})"
                    self.v_status.set(msg)
                return out
            except Exception as e:
                self.v_status.set(f"原生模式失败，回退位图: {e}")

        # ---- 位图模式
        if self.preview_dots is None:
            self.update_preview()
        if self.preview_dots is None:
            return None
        heat = None
        if self.v_heat.get():
            heat = (self.v_heat_dots.get(), self.v_heat_time.get(),
                    self.v_heat_gap.get())
        return imgpipe.build_job(
            self.preview_dots, heat=heat,
            feed=self.v_feed.get(), cut=self.v_cut.get(),
            tear_mm=self.v_tear.get())

    def _on_mode_change(self):
        """切换模式的提示"""
        if self.v_native.get():
            self.v_status.set(
                "★ 混合模式：普通文字走原生字库（快·字实心），"
                "特殊符号(²³ ℝ ⇒)所在行自动转位图（保真）")
        else:
            self.v_status.set(
                "位图模式：全部逐点渲染，支持任意字体/图片，"
                "但数据量大、传输慢、细笔画可能发虚")
        self.update_preview()

    def convert_only(self):
        job = self._build_job()
        if not job:
            messagebox.showwarning("提示", "没有可转换的内容")
            return
        p = filedialog.asksaveasfilename(
            title="保存 ESC/POS 数据", defaultextension=".bin",
            filetypes=[("ESC/POS 数据", "*.bin"), ("所有文件", "*.*")])
        if not p:
            return
        try:
            with open(p, "wb") as f:
                f.write(job)
            messagebox.showinfo("完成",
                                f"已保存 {len(job)} 字节到\n{p}\n\n"
                                f"（未发送到打印机，未出纸）")
        except Exception as e:
            messagebox.showerror("保存失败", str(e))

    def export_image(self):
        if self.preview_dots is None:
            self.update_preview()
        p = filedialog.asksaveasfilename(
            title="导出预览图片", defaultextension=".png",
            filetypes=[("PNG 图片", "*.png")])
        if not p:
            return
        try:
            self.preview_dots.save(p)
            messagebox.showinfo("完成", f"已导出:\n{p}")
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    # ---------------------------------------------------------- 打印
    def do_print(self):
        if self.printing:
            return
        job = self._build_job()
        if not job:
            messagebox.showwarning("提示", "没有可打印的内容")
            return

        mm = (self.preview_dots.height * textdoc.MM_PER_DOT) if self.preview_dots else 0
        if not messagebox.askyesno(
                "确认打印",
                f"即将打印:\n\n"
                f"  纸张宽度: 80mm (576 点)\n"
                f"  打印长度: {mm:.0f} mm\n"
                f"  数据大小: {len(job)} 字节\n"
                f"  抖动算法: {self.v_dither.get()}\n\n"
                f"确认出纸吗？"):
            return

        self.printing = True
        self.btn_print.configure(state="disabled", text="正在打印…")
        self.v_status.set("正在连接打印机…")
        threading.Thread(target=self._print_worker, args=(job,), daemon=True).start()

    def _print_worker(self, job):
        ok, msg = False, ""
        try:
            # 优先走守护进程（快），否则直连
            try:
                import mpt3d
                if mpt3d.ping():
                    self._set_status("通过守护进程发送…")
                    ok = mpt3d.print_bytes(job, timeout=120)
                    msg = "守护进程发送完成" if ok else "守护进程返回失败"
                else:
                    ok, msg = self._direct_send(job)
            except Exception:
                ok, msg = self._direct_send(job)
        except Exception as e:
            ok, msg = False, f"{type(e).__name__}: {e}"
        self.after(0, lambda: self._print_done(ok, msg))

    def _direct_send(self, job):
        """直连 BLE 发送（较慢，但无需守护进程）"""
        import asyncio
        from mpt3 import BlePrinter

        self._set_status("直连打印机（首次连接可能需几秒）…")

        async def run():
            # ★ 安全参数: 小块 + 带响应 + 流控
            #   大块无响应会导致丢包，表现为文字挤压 + 末尾乱码
            p = BlePrinter(DEFAULT_ADDR, chunk=100,
                           response=True, verbose=False)
            if not await p.connect():
                return False, "无法连接打印机（试试先执行 mpt3.py unpair）"
            try:
                def prog(sent, total):
                    self._set_status(f"发送中… {sent*100//total}% "
                                     f"({sent}/{total} 字节)")

                await p.send(job, flow=True, progress=prog)
                return True, f"直连发送完成（{len(job)} 字节）"
            except Exception as e:
                return False, f"发送中断: {e}"
            finally:
                await p.disconnect()

        return asyncio.run(run())

    def _set_status(self, s):
        self.after(0, lambda: self.v_status.set(s))

    def _print_done(self, ok, msg):
        self.printing = False
        self.btn_print.configure(state="normal", text="🖨  打印")
        if ok:
            self.v_status.set(f"✓ {msg} · {time.strftime('%H:%M:%S')}")
            messagebox.showinfo("打印完成", f"{msg}\n\n看看打印机出纸了吗喵~")
        else:
            self.v_status.set(f"✗ {msg}")
            messagebox.showerror(
                "打印失败",
                f"{msg}\n\n"
                f"常见原因:\n"
                f"  · 打印机没开机 / 没纸\n"
                f"  · Windows 占用了蓝牙连接 → 运行 mpt3.py unpair\n"
                f"  · 被手机 APP 连着 → 断开手机")


# ==================================================================== 入口
def main():
    if not PIL_OK:
        import tkinter.messagebox as mb
        mb.showerror("缺少依赖", "需要 Pillow：pip install Pillow")
        return
    # 支持: pythonw mpt3editor.py "C:\某文件.pdf"
    arg = None
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            arg = a
            break
    app = Editor(initial_file=arg)
    app.mainloop()


if __name__ == "__main__":
    main()

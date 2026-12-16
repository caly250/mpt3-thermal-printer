# -*- coding: utf-8 -*-
"""
imgpipe.py -- 热敏打印机高保真图像处理流水线

MPT-III 硬件规格:
    打印宽度   576 点 (72mm 可打印区)
    分辨率     203 DPI  (8 dots/mm)
    色彩       1 bit —— 只有"打"和"不打"，没有灰度

核心问题: 一张彩色/灰度图要变成 1-bit 黑白，怎么转换损失最小?
本模块提供工业级方案:

    1. 高质量缩放    LANCZOS 重采样 + 保持长宽比
    2. 色调映射      伽马校正 / 亮度 / 对比度 / 自动色阶
    3. 锐化          USM 反锐化掩模（文字更清晰）
    4. 抖动算法      7 种可选，各有适用场景:
                     floyd    Floyd-Steinberg  照片首选，细节最丰富
                     atkinson Atkinson         对比强烈，复古风，高光更干净
                     stucki   Stucki           比 FS 更锐利
                     sierra   Sierra           轻量高质量
                     bayer    有序抖动          文字/线条图首选，无噪点
                     threshold 纯阈值         纯黑白图形，锐利边缘
                     none     直接二值化
    5. 热敏补偿      抖动 + 点扩散模拟，可预览"实际打印效果"
    6. 分带传输      大图切带，防止打印机缓冲溢出
    7. 浓度控制      ESC 7 加热参数（温度/时间/间隔）

用法:
  # 预览（不打印！）—— 强烈建议每次打印前先预览
  python imgpipe.py preview photo.jpg -o preview.png
  python imgpipe.py preview doc.pdf -o preview.png --dither bayer
  python imgpipe.py preview a.png -o p.png --compare     # 三联对比图

  # 生成 ESC/POS 二进制（不打印）
  python imgpipe.py escpos photo.jpg -o job.bin

  # 查看信息
  python imgpipe.py info photo.jpg
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

# ---------------------------------------------------------------- 常量
TARGET_WIDTH = 576          # 打印点宽度（80mm 纸 = 72mm 可打印区）
DPI = 203.0                 # 8 dots/mm
MM_PER_DOT = 25.4 / DPI     # 0.1251 mm
MAX_ROWS_PER_BAND = 64      # 分带高度（64 行 ≈ 4.6KB，防打印缓冲溢出）

# ---------------------------------------------------------------- 纸张规格
# 宽度【固定】，长度【自适应】(连续纸卷，无页长限制)
PAPER_PROFILES = {
    "80mm": {"width": 576, "paper_mm": 80.0, "printable_mm": 72.0,
             "desc": "80mm 热敏纸（标配，576 点）"},
    "58mm": {"width": 384, "paper_mm": 58.0, "printable_mm": 48.0,
             "desc": "58mm 热敏纸（小票机，384 点）"},
}
DEFAULT_PAPER = "80mm"


def paper_width(paper=DEFAULT_PAPER) -> int:
    return PAPER_PROFILES.get(paper, PAPER_PROFILES[DEFAULT_PAPER])["width"]

DITHER_METHODS = ["floyd", "atkinson", "stucki", "sierra",
                  "bayer", "threshold", "none"]

# 误差扩散核: (dx, dy, 权重)   dy>=0, dy==0 时 dx>0
KERNELS = {
    "atkinson": ((1, 0, 1 / 8), (2, 0, 1 / 8), (-1, 1, 1 / 8),
                 (0, 1, 1 / 8), (1, 1, 1 / 8), (0, 2, 1 / 8)),
    "stucki": ((1, 0, 8 / 42), (2, 0, 4 / 42),
               (-2, 1, 2 / 42), (-1, 1, 4 / 42), (0, 1, 8 / 42),
               (1, 1, 4 / 42), (2, 1, 2 / 42),
               (-2, 2, 1 / 42), (-1, 2, 2 / 42), (0, 2, 4 / 42),
               (1, 2, 2 / 42), (2, 2, 1 / 42)),
    "sierra": ((1, 0, 5 / 32), (2, 0, 3 / 32),
               (-2, 1, 2 / 32), (-1, 1, 4 / 32), (0, 1, 5 / 32),
               (1, 1, 4 / 32), (2, 1, 2 / 32),
               (-1, 2, 2 / 32), (0, 2, 3 / 32), (1, 2, 2 / 32)),
}

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def hr(t=""):
    print()
    print("=" * 68)
    if t:
        print("  " + t)
        print("=" * 68)


# ================================================================ 1. 载入
def load_pages(path, dpi=DPI, page=None):
    """
    载入图片或 PDF -> [PIL.Image (RGB)]
    PDF 按 dpi 栅格化（默认 203 DPI = 与打印机 1:1）
    """
    low = path.lower()

    if low.endswith(".pdf"):
        import pymupdf
        doc = pymupdf.open(path)
        idxs = range(len(doc)) if page is None else [page]
        out = []
        for i in idxs:
            p = doc[i]
            mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
            pix = p.get_pixmap(matrix=mat, colorspace=pymupdf.csRGB, alpha=False)
            out.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
        doc.close()
        return out

    img = Image.open(path)
    img = ImageOps.exif_transpose(img)      # 手机照片方向修正

    if low.endswith((".tif", ".tiff")) and getattr(img, "n_frames", 1) > 1:
        out = []
        for i in range(img.n_frames):
            img.seek(i)
            out.append(img.convert("RGB"))
        return out

    return [img.convert("RGB")]


# ================================================================ 2. 预处理
def prepare_gray(img, width=TARGET_WIDTH, upscale=False, scale=1.0,
                 align="center", rotate=0, invert=False,
                 gamma=1.0, brightness=1.0, contrast=1.0,
                 auto_level=False, sharpen=0.0, bg=255,
                 max_rows=0, fit_width=True):
    """
    把任意图片处理成"宽度正好 width 的灰度图"，长度按内容比例【自适应】

    宽度策略 (fit_width):
      True  (默认) = 宽度固定为 width，高度按原图长宽比自适应 —— 连续纸正确做法
      False        = 宽度固定，高度也固定（会拉伸变形）

    长度策略 (max_rows):
      0    = 不限长（连续纸卷，默认）
      >0   = 超过该行数时按比例缩小以适应（防止一次打出几米）

    参数:
      width       目标宽度（80mm 纸 = 576 点）
      upscale     True=小图也放大到满宽（默认 False，保持原生清晰度）
      scale       额外缩放倍数
      align       left / center / right（不足满宽时的对齐）
      rotate      旋转角度
      invert      反色
      gamma       伽马，>1 提亮，<1 压暗
      brightness  亮度倍数
      contrast    对比度倍数
      auto_level  自动色阶
      sharpen     USM 锐化强度 0~3
      bg          填充背景灰度
      max_rows    最大行数（0=不限）
    """
    if rotate:
        img = img.rotate(rotate, expand=True, fillcolor=(bg, bg, bg))

    gray = img.convert("L")

    # --- 缩放: 宽度锁定，高度按比例（长度自适应）
    ratio = width / gray.width
    if ratio < 1.0 or upscale:
        new_w = max(1, int(round(gray.width * ratio)))
        new_h = max(1, int(round(gray.height * ratio)))
        gray = gray.resize((new_w, new_h), Image.LANCZOS)

    # --- 长度上限保护（连续纸本身不限长，这里只是防止误打超长内容）
    if max_rows and gray.height > max_rows:
        shrink = max_rows / gray.height
        gray = gray.resize((max(1, int(gray.width * shrink)), max_rows),
                           Image.LANCZOS)

    # --- 色调
    if auto_level:
        gray = ImageOps.autocontrast(gray, cutoff=1)
    if brightness != 1.0:
        gray = ImageEnhance.Brightness(gray).enhance(brightness)
    if contrast != 1.0:
        gray = ImageEnhance.Contrast(gray).enhance(contrast)
    if gamma != 1.0:
        inv = 1.0 / max(0.01, gamma)
        lut = [min(255, max(0, int(round(255.0 * ((i / 255.0) ** inv)))))
               for i in range(256)]
        gray = gray.point(lut)
    if invert:
        gray = ImageOps.invert(gray)
    if sharpen > 0:
        gray = gray.filter(ImageFilter.UnsharpMask(
            radius=2, percent=int(sharpen * 100), threshold=3))

    # --- 补边到目标宽度
    if gray.width != width:
        canvas = Image.new("L", (width, gray.height), bg)
        if align == "left":
            x = 0
        elif align == "right":
            x = width - gray.width
        else:
            x = (width - gray.width) // 2
        canvas.paste(gray, (x, 0))
        gray = canvas

    return gray


# ================================================================ 3. 抖动
def _bayer_matrix(n=8):
    m = np.zeros((1, 1), dtype=np.int32)
    while m.shape[0] < n:
        m = np.block([[4 * m, 4 * m + 2],
                      [4 * m + 3, 4 * m + 1]])
    return ((m.astype(np.float32) + 0.5) / m.size)


_BAYER_CACHE = {}


def _diffuse(arr, kernel, serpentine=True, threshold=127.5):
    """
    通用误差扩散（Python 循环，慢但精确）

    约定: 返回 dots[y,x]=True 表示【打点】(输出黑)
          灰度 arr: 0=黑(要打), 255=白(不打)
    """
    h, w = arr.shape
    buf = arr.astype(np.float32).copy()
    dots = np.zeros((h, w), dtype=bool)
    for y in range(h):
        rev = serpentine and (y % 2 == 1)
        xs = range(w - 1, -1, -1) if rev else range(w)
        for x in xs:
            old = buf[y, x]
            dot = old < threshold              # 暗 -> 打点
            dots[y, x] = dot
            new = 0.0 if dot else 255.0        # 实际输出灰度
            err = old - new
            if err:
                for dx, dy, wt in kernel:
                    ddx = -dx if rev else dx
                    ny, nx = y + dy, x + ddx
                    if 0 <= ny < h and 0 <= nx < w:
                        buf[ny, nx] += err * wt
    return dots


def dither(gray, method="floyd", threshold=128, serpentine=True,
           bayer_size=8, gamma_comp=1.0):
    """
    灰度图 -> 1-bit 图 (mode "1")

    返回 PIL.Image (mode="1")，其中黑点 = 打印点
    """
    if gamma_comp != 1.0:
        g = np.asarray(gray, dtype=np.float32) / 255.0
        g = np.clip(g ** gamma_comp, 0, 1) * 255.0
        gray = Image.fromarray(g.astype(np.uint8), "L")

    method = method.lower()

    # --- 快路径: PIL 内置 Floyd-Steinberg (C 实现，最快最好)
    if method == "floyd":
        return gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG)

    # --- 有序抖动 (Bayer) —— 文字/线条首选
    if method == "bayer":
        if bayer_size not in _BAYER_CACHE:
            _BAYER_CACHE[bayer_size] = _bayer_matrix(bayer_size)
        mat = _BAYER_CACHE[bayer_size]
        arr = np.asarray(gray, dtype=np.float32)
        h, w = arr.shape
        reps_y = (h + bayer_size - 1) // bayer_size
        reps_x = (w + bayer_size - 1) // bayer_size
        tile = np.tile(mat, (reps_y, reps_x))[:h, :w]
        # 像素比阈值暗 -> 打点。arr=0(全黑) 恒打，arr=255(全白) 恒不打
        out = arr < (tile * 255.0)
        return Image.fromarray(np.where(out, 0, 255).astype(np.uint8), "L").convert("1")

    # --- 纯阈值
    if method in ("threshold", "none"):
        arr = np.asarray(gray)
        dots = arr < threshold                 # 暗 -> 打点
        return Image.fromarray(np.where(dots, 0, 255).astype(np.uint8), "L").convert("1")

    # --- 自定义误差扩散
    if method in KERNELS:
        arr = np.asarray(gray, dtype=np.float32)
        dots = _diffuse(arr, KERNELS[method], serpentine, threshold)
        return Image.fromarray(np.where(dots, 0, 255).astype(np.uint8), "L").convert("1")

    raise ValueError(f"未知抖动算法: {method}（可选: {', '.join(DITHER_METHODS)}）")


# ================================================================ 4. ESC/POS
def heat_control(max_dots=7, heat_time=80, heat_interval=2):
    """
    浓度控制: ESC 7 n1 n2 n3
      max_dots      最大加热点数 0~255 (越大越黑，但耗电/变慢)
      heat_time     加热时间 3~255 (单位 10us，越大越黑)
      heat_interval 加热间隔 0~255 (单位 10us，越大越淡)
    """
    return bytes([0x1B, 0x37,
                  max(0, min(255, max_dots)),
                  max(3, min(255, heat_time)),
                  max(0, min(255, heat_interval))])


def to_raster(img1, band_rows=0):
    """
    1-bit 图 -> GS v 0 光栅位图字节

    band_rows: 0 = 自动按 MAX_ROWS_PER_BAND (64 行) 分批

    ★ 为什么必须分带
      打印机固件接收缓冲通常只有几 KB。一条 GS v 0 若是几千行，
      数据量可达几十上百 KB，超出缓冲就丢包/错位，
      表现正是「文字挤在一起 + 末尾冒出乱码数字」。
      切成 64 行一批（576 点宽 ≈ 4.6KB）能让固件边收边打。
    """
    if img1.mode != "1":
        img1 = img1.convert("1")

    # 注意: PIL mode="1" 经 np.asarray 得到的是 bool，且 True 代表【白(255)】。
    # 必须先 convert("L") 拿到 0/255 的数值，再判断 <128 才是【黑=打点】。
    arr = np.asarray(img1.convert("L"), dtype=np.uint8) < 128   # True = 黑 = 打印
    h, w = arr.shape
    if w > TARGET_WIDTH:
        arr = arr[:, :TARGET_WIDTH]
        w = TARGET_WIDTH

    wb = (w + 7) // 8
    padded = np.zeros((h, wb * 8), dtype=bool)
    padded[:, :w] = arr
    weights = np.array([128, 64, 32, 16, 8, 4, 2, 1], dtype=np.uint16)
    packed = (padded.reshape(h, wb, 8) * weights).sum(axis=2).astype(np.uint8)

    if band_rows <= 0:
        band_rows = MAX_ROWS_PER_BAND

    out = bytearray()
    for y0 in range(0, h, band_rows):
        y1 = min(h, y0 + band_rows)
        band = packed[y0:y1]
        rows = band.shape[0]
        out += b"\x1d\x76\x30\x00"
        out += bytes([wb & 0xFF, (wb >> 8) & 0xFF,
                      rows & 0xFF, (rows >> 8) & 0xFF])
        out += band.tobytes()
    return bytes(out)


def feed_dots(n: int) -> bytes:
    """
    精确走纸 n 点（ESC J n，垂直运动单位 = 1 点 @203dpi）

    比用 "\\n" 精确得多 —— 一个换行 ≈ 30 点 ≈ 3.75mm，无法微调。
    这里可以精确到 0.125mm。单条指令上限 255 点，超出自动分块。
    """
    out = bytearray()
    n = max(0, int(n))
    while n > 0:
        k = min(255, n)
        out += b"\x1b\x4a" + bytes([k])       # ESC J n
        n -= k
    return bytes(out)


def mm_to_dots(mm: float) -> int:
    return int(round(mm / MM_PER_DOT))


def trim_bottom_blank(img1, keep=0):
    """
    裁掉底部全白行 —— 打完立刻停的关键

    文字排版的行高含行距余量，末尾通常有 2~3mm 空白。
    裁掉后打印机收完数据就停，不会多吐白纸。

    keep: 保留多少行空白（默认 0）
    """
    import numpy as np
    if img1.mode != "1":
        img1 = img1.convert("1")
    a = np.asarray(img1.convert("L"), dtype=np.uint8)
    if a.size == 0:
        return img1
    rows_dark = (a < 128).any(axis=1)          # 每行是否有黑点
    idx = np.nonzero(rows_dark)[0]
    if idx.size == 0:
        return img1                             # 全白，不动
    last = int(idx[-1]) + 1 + max(0, int(keep))
    last = min(last, a.shape[0])
    if last >= a.shape[0]:
        return img1
    return img1.crop((0, 0, img1.width, last))


def build_job(img1, heat=None, feed=0, cut=False, band_rows=0,
              tear_mm=0.0, cut_feed_mm=0.0, trim=True):
    """
    组装完整打印任务: 初始化 + 浓度 + 位图 + (可选)走纸 + (可选)切纸

    ★ 默认【打完立刻停】—— 末尾不走纸、不发切纸、自动裁掉空白行

    trim         : 自动裁掉底部全白行（默认 True，避免多吐白纸）
    feed         : 末尾走纸【行数】（默认 0）
    tear_mm      : 撕纸补偿，额外走纸【毫米】（默认 0，按需微调）
    cut          : 是否发切纸指令（便携机无切刀，指令可能引起额外走纸）
    cut_feed_mm  : 切纸前走纸（仅在 cut=True 时生效）
    """
    if trim:
        img1 = trim_bottom_blank(img1)

    d = bytearray()
    d += b"\x1b@"                       # ESC @ 初始化
    if heat:
        d += heat_control(*heat)
    d += to_raster(img1, band_rows)

    # --- 末尾走纸：默认 0，精确到点
    dots = 0
    if feed > 0:
        dots += int(round(feed * 30))   # 一个换行 ≈ 30 点
    if tear_mm > 0:
        dots += mm_to_dots(tear_mm)
    if cut and cut_feed_mm > 0:
        dots += mm_to_dots(cut_feed_mm)
    if dots > 0:
        d += feed_dots(dots)

    if cut:
        d += b"\x1d\x56\x42\x00"        # GS V 0 全切
    return bytes(d)


# ================================================================ 5. 热敏模拟
def simulate_thermal(img1, bloom=0.8, darkness=1.0):
    """
    模拟热敏实际出纸效果（点扩散/晕染）
    用于预览，避免浪费纸张
    """
    a = np.asarray(img1.convert("L"), dtype=np.float32)
    # 打印点 = 黑(0)，纸 = 白(255)
    if bloom > 0:
        im = Image.fromarray(a.astype(np.uint8), "L")
        im = im.filter(ImageFilter.GaussianBlur(radius=bloom))
        a = np.asarray(im, dtype=np.float32)
    if darkness != 1.0:
        a = np.clip(a * darkness, 0, 255)
    # 加一点纸纹噪点，更真实
    rng = np.random.default_rng(42)
    a = np.clip(a + rng.normal(0, 3.0, a.shape), 0, 255)
    return Image.fromarray(a.astype(np.uint8), "L")


def render_preview(gray, img1, paper=DEFAULT_PAPER, title=None,
                   show_ruler=True, show_source=True, zoom=1,
                   max_display_rows=2400):
    """
    ★ 打印预览模式 ★

    生成一张"模拟出纸效果"的预览图，包含:
      · 80mm 纸卷的真实比例（含左右留白）
      · 实际打印长度标注（mm）
      · 刻度尺
      · 原图 / 抖动后 / 热敏模拟 对比

    这是打印前确认效果、避免浪费纸张的关键工具。

    返回 PIL.Image
    """
    from PIL import ImageDraw, ImageFont

    prof = PAPER_PROFILES.get(paper, PAPER_PROFILES[DEFAULT_PAPER])
    paper_w_dots = prof["width"]
    printable_mm = prof["printable_mm"]

    def font(sz):
        for n in ("msyh.ttc", "simhei.ttf", "arial.ttf"):
            try:
                return ImageFont.truetype(f"C:/Windows/Fonts/{n}", sz)
            except Exception:
                continue
        return ImageFont.load_default()

    # 打印长度
    rows = img1.height
    length_mm = rows * MM_PER_DOT

    # --- 缩放策略: 太长就整体缩小显示
    scale = 2 * zoom
    disp_h = rows * scale
    if disp_h > max_display_rows:
        scale = max(1, max_display_rows / rows)
        disp_h = int(rows * scale)

    # --- 三个面板
    panels = []
    if show_source:
        panels.append(("原图 (灰度)", gray))
    panels.append(("抖动后 1-bit", img1.convert("L")))
    panels.append(("热敏模拟 (实际效果)", simulate_thermal(img1)))

    panel_imgs = []
    for t, im in panels:
        ph = max(1, int(im.height * scale))
        r = im.resize((max(1, int(im.width * scale)), ph), Image.NEAREST)
        panel_imgs.append((t, r))

    # --- 画布尺寸
    pad = 24
    head_h = 96
    gap = 28
    total_w = pad * 2 + sum(im.width for _, im in panel_imgs) + gap * (len(panel_imgs) - 1)
    total_h = head_h + disp_h + pad + (60 if show_ruler else 0)
    sheet = Image.new("RGB", (total_w, total_h), (238, 238, 242))
    d = ImageDraw.Draw(sheet)

    # --- 标题栏
    d.rectangle([0, 0, total_w, head_h - 12], fill=(45, 48, 60))
    t1 = title or "打印预览  Print Preview"
    d.text((pad, 14), t1, font=font(26), fill=(255, 255, 255))
    info = (f"{paper} 纸  |  打印宽 {printable_mm:.0f}mm ({paper_w_dots} 点)  "
            f"|  长度 {length_mm:.0f}mm 自适应  |  {rows} 行")
    d.text((pad, 50), info, font=font(17), fill=(180, 190, 205))

    # --- 面板
    x = pad
    for t, im in panel_imgs:
        y = head_h
        # 纸底（白）
        d.rectangle([x - 2, y - 2, x + im.width + 1, y + im.height + 1],
                    fill=(255, 255, 255), outline=(150, 152, 160))
        sheet.paste(im.convert("RGB"), (x, y))
        # 面板标题
        d.text((x, head_h - 14), t, font=font(15), fill=(90, 95, 110))
        x += im.width + gap

    # --- 长度刻度尺（贴在第一个面板左侧）
    if show_ruler and panel_imgs:
        rx = pad - 8
        y0 = head_h
        y1 = head_h + disp_h
        d.line([(rx, y0), (rx, y1)], fill=(120, 125, 140), width=1)
        step_mm = 10
        step_dots = step_mm / MM_PER_DOT * scale
        n = int(length_mm // step_mm) + 1
        for i in range(n):
            yy = y0 + i * step_dots
            if yy > y1:
                break
            long_tick = (i % 5 == 0)
            d.line([(rx - (10 if long_tick else 5), yy), (rx, yy)],
                   fill=(120, 125, 140), width=1)
            if long_tick and i:
                d.text((2, yy - 8), f"{i*step_mm}", font=font(12),
                       fill=(120, 125, 140))

    return sheet


def preview_sheet(original_gray, img1, compare=True, zoom=1):
    """
    生成预览图: [原图灰度 | 抖动后 | 热敏模拟]
    """
    g = original_gray
    b = img1.convert("L")
    s = simulate_thermal(img1)

    panels = [("1. Source (576 dots)", g),
              ("2. Dithered 1-bit", b),
              ("3. Thermal simulation", s)] if compare else \
             [("Dithered", b), ("Thermal simulation", s)]

    scale = 2 * zoom
    imgs = []
    for title, im in panels:
        big = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
        imgs.append((title, big))

    W = sum(im.width for _, im in imgs) + 20 * (len(imgs) + 1)
    H = max(im.height for _, im in imgs) + 60
    sheet = Image.new("RGB", (W, H), (245, 245, 248))
    from PIL import ImageDraw
    draw = ImageDraw.Draw(sheet)

    x = 20
    for title, im in imgs:
        sheet.paste(im.convert("RGB"), (x, 45))
        draw.rectangle([x - 1, 44, x + im.width, 45 + im.height], outline=(120, 120, 130))
        draw.text((x, 22), title, fill=(30, 30, 40))
        x += im.width + 20
    return sheet


# ================================================================ 6. CLI
def main():
    ap = argparse.ArgumentParser(
        description="热敏打印机高保真图像处理流水线",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    ap.add_argument("cmd", choices=["preview", "escpos", "info", "dithers", "papers"])
    ap.add_argument("input", nargs="?")
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--paper", default=DEFAULT_PAPER,
                    choices=list(PAPER_PROFILES.keys()) + ["custom"],
                    help="纸张规格（宽度固定，长度自适应）")
    ap.add_argument("--width", type=int, default=TARGET_WIDTH,
                    help="仅 --paper custom 时生效")
    ap.add_argument("--max-rows", type=int, default=0,
                    help="最大行数保护（0=不限长，连续纸默认）")
    ap.add_argument("--dither", default="floyd", choices=DITHER_METHODS)
    ap.add_argument("--threshold", type=int, default=128)
    ap.add_argument("--gamma", type=float, default=1.0)
    ap.add_argument("--brightness", type=float, default=1.0)
    ap.add_argument("--contrast", type=float, default=1.0)
    ap.add_argument("--sharpen", type=float, default=0.0)
    ap.add_argument("--auto-level", action="store_true")
    ap.add_argument("--upscale", action="store_true")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--rotate", type=float, default=0)
    ap.add_argument("--invert", action="store_true")
    ap.add_argument("--align", default="center", choices=["left", "center", "right"])
    ap.add_argument("--page", type=int, default=None, help="PDF 页码 (0起)")
    ap.add_argument("--zoom", type=int, default=1, help="预览放大倍数")
    ap.add_argument("--no-ruler", action="store_true", help="预览不显示刻度尺")
    ap.add_argument("--no-source", action="store_true", help="预览不显示原图对比")
    ap.add_argument("--heat", default=None,
                    help="浓度 max_dots,heat_time,heat_interval 如 7,80,2")
    ap.add_argument("--cut", action="store_true",
                    help="发送切纸指令（默认不发，避免额外走纸）")
    ap.add_argument("--feed", type=int, default=0,
                    help="末尾走纸行数（默认 0 = 打完立刻停）")
    ap.add_argument("--tear", type=float, default=0.0,
                    help="撕纸补偿 mm（默认 0，按需微调）")
    ap.add_argument("--keep-blank", action="store_true",
                    help="保留底部空白行（默认自动裁掉）")
    a = ap.parse_args()

    if a.cmd == "papers":
        hr("纸张规格（宽度固定 / 长度自适应）")
        for k, v in PAPER_PROFILES.items():
            mark = "  <- 默认" if k == DEFAULT_PAPER else ""
            print(f"  {k:<8} {v['desc']}{mark}")
            print(f"           纸宽 {v['paper_mm']}mm  可打印 {v['printable_mm']}mm  "
                  f"{v['width']} 点")
        print()
        print("  长度: 自适应（连续纸卷，无页长限制）")
        return

    if a.cmd == "dithers":
        hr("可用抖动算法")
        desc = {
            "floyd": "Floyd-Steinberg  照片首选，细节最丰富（推荐）",
            "atkinson": "Atkinson     高光更干净，复古 Mac 风格",
            "stucki": "Stucki       比 FS 更锐利，边缘更清楚",
            "sierra": "Sierra       轻量，质量接近 FS",
            "bayer": "Bayer 有序   文字/线条/表格首选，无随机噪点",
            "threshold": "纯阈值       纯黑白图形，边缘最锐利",
            "none": "无抖动       等同纯阈值",
        }
        for k in DITHER_METHODS:
            print(f"  {k:<12} {desc[k]}")
        return

    if not a.input:
        print("需要输入文件")
        return

    hr(f"载入 {a.input}")
    pages = load_pages(a.input, page=a.page)
    print(f"  共 {len(pages)} 页/帧")
    for i, p in enumerate(pages):
        print(f"    第{i}页: {p.width}x{p.height} px")

    heat = None
    if a.heat:
        heat = tuple(int(x) for x in a.heat.split(","))

    for i, page in enumerate(pages):
        print(f"\n  处理第 {i} 页 ...")
        width = paper_width(a.paper) if a.paper != "custom" else a.width
        gray = prepare_gray(page, width=width, upscale=a.upscale, scale=a.scale,
                            align=a.align, rotate=a.rotate, invert=a.invert,
                            gamma=a.gamma, brightness=a.brightness,
                            contrast=a.contrast, auto_level=a.auto_level,
                            sharpen=a.sharpen, max_rows=a.max_rows)
        img1 = dither(gray, method=a.dither, threshold=a.threshold)
        black = np.asarray(img1.convert("L")) < 128
        pct = black.mean() * 100
        rows = img1.height
        length_mm = rows * MM_PER_DOT
        prof = PAPER_PROFILES.get(a.paper, {})
        print(f"    纸张     : {a.paper}  (宽 {prof.get('printable_mm','?')}mm "
              f"/ {width} 点, 长度自适应)")
        print(f"    灰度图   : {gray.width}x{gray.height}")
        print(f"    抖动后   : {img1.width}x{img1.height}  1-bit")
        print(f"    黑点占比 : {pct:.1f}%")
        print(f"    打印长度 : {length_mm:.1f} mm  (约 {length_mm/1000*1.5:.1f} 秒)")
        print(f"    数据量   : {rows * ((width+7)//8) + 8} 字节 (位图)")

        if a.cmd == "info":
            continue

        base = a.out or "preview.png"
        if len(pages) > 1:
            root, ext = os.path.splitext(base)
            base = f"{root}_p{i}{ext}"

        if a.cmd == "preview":
            sheet = render_preview(
                gray, img1, paper=a.paper,
                title=f"打印预览  #{i}" if len(pages) > 1 else "打印预览  Print Preview",
                show_ruler=not a.no_ruler, show_source=not a.no_source,
                zoom=a.zoom)
            sheet.save(base)
            print(f"    -> 打印预览已保存: {base}")
            print(f"       ({sheet.width}x{sheet.height} px, "
                  f"{'含原图对比' if not a.no_source else '仅出纸效果'})")
        elif a.cmd == "escpos":
            job = build_job(img1, heat=heat, cut=a.cut,
                            feed=a.feed, tear_mm=a.tear,
                            trim=not a.keep_blank)
            with open(base, "wb") as f:
                f.write(job)
            print(f"    -> ESC/POS 数据已保存: {base}  ({len(job)} 字节)")

    hr("完成")
    print("  提示: 先 preview 确认效果，再打印，避免浪费纸张")


if __name__ == "__main__":
    main()

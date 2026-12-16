# -*- coding: utf-8 -*-
"""
mpt3bridge.py -- 把 MPT-III 变成 Windows「真打印机」的桥接服务

原理（三层，全部验证过）:

    ┌──────────────┐   打印    ┌────────────────────┐
    │ Word / 记事本 │ ───────> │ MPT-III Thermal     │  ← Windows 打印队列
    │ 浏览器 / 看图 │          │ (虚拟打印机)         │
    └──────────────┘          └─────────┬──────────┘
                                        │ 文件端口直写（零弹窗）
                                        v
                              ┌────────────────────┐
                              │ spool/job.pdf      │  ← 自动落盘
                              └─────────┬──────────┘
                                        │ 本程序监视
                                        v
                              ┌────────────────────┐
                              │ 203DPI 栅格化       │
                              │ 576 点 + 抖动       │
                              │ 热敏优化            │
                              └─────────┬──────────┘
                                        │ BLE (常驻连接)
                                        v
                                   ┌─────────┐
                                   │ MPT-III │
                                   └─────────┘

用法:
  python mpt3bridge.py install          安装虚拟打印机（无需管理员）
  python mpt3bridge.py uninstall        卸载
  python mpt3bridge.py status           查看状态
  python mpt3bridge.py watch            启动桥接（默认干跑，不出纸）
  python mpt3bridge.py watch --live     启动桥接（真打印！）
  python mpt3bridge.py convert x.pdf    只转换，生成预览和 .bin（不打印）
  python mpt3bridge.py test             生成测试页（不打印）

设计原则:
  · 默认【干跑】—— 不看到 --live 绝不出纸
  · 转换与传输解耦 —— 可先 convert 看预览，满意再打印
  · 常驻 BLE 连接 —— 单次打印 10ms 而非 5s
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SPOOL_DIR = os.path.join(HERE, "spool")
DONE_DIR = os.path.join(SPOOL_DIR, "done")
PREVIEW_DIR = os.path.join(SPOOL_DIR, "preview")
INBOX_DIR = os.path.join(SPOOL_DIR, "inbox")      # 弹窗用的稳定副本
PORT_FILE = os.path.join(SPOOL_DIR, "job.pdf")
PRINTER_NAME = "MPT-III Thermal"

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# pythonw (无控制台) 自启时 stdout/stderr 是 None，print 会崩 —— 重定向到日志
if sys.stdout is None or sys.stderr is None:
    _logf = open(os.path.join(HERE, "bridge_nogui.log"), "a", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = _logf
    if sys.stderr is None:
        sys.stderr = _logf


def hr(t=""):
    print()
    print("=" * 70)
    if t:
        print("  " + t)
        print("=" * 70)


# ============================================================ PowerShell 辅助
def ps(script: str, timeout=120):
    """执行 PowerShell 片段，返回 (rc, stdout, stderr)"""
    p = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, timeout=timeout)
    out = p.stdout.decode("utf-8", "replace")
    err = p.stderr.decode("utf-8", "replace")
    return p.returncode, out, err


# ============================================================ 安装 / 卸载
def install():
    hr("安装虚拟打印机")
    os.makedirs(SPOOL_DIR, exist_ok=True)
    os.makedirs(DONE_DIR, exist_ok=True)
    os.makedirs(PREVIEW_DIR, exist_ok=True)

    print(f"  打印机名 : {PRINTER_NAME}")
    print(f"  端口文件 : {PORT_FILE}")

    # 端口名 = 文件路径（本地端口支持路径，实现零弹窗直写）
    script = f'''
$ErrorActionPreference = "Stop"
$port = "{PORT_FILE}"
$prn  = "{PRINTER_NAME}"
$log  = @()

if (Get-PrinterPort -Name $port -ErrorAction SilentlyContinue) {{
  $log += "port: already exists"
}} else {{
  Add-PrinterPort -Name $port
  $log += "port: created"
}}

if (Get-Printer -Name $prn -ErrorAction SilentlyContinue) {{
  $log += "printer: already exists"
}} else {{
  Add-Printer -Name $prn -DriverName "Microsoft Print To PDF" -PortName $port
  $log += "printer: created"
}}

$p = Get-Printer -Name $prn
$log += ("port   = " + $p.PortName)
$log += ("driver = " + $p.DriverName)
$log += ("status = " + $p.PrinterStatus)
$log -join "`n"
'''
    rc, out, err = ps(script)
    print()
    for line in (out or err).strip().splitlines():
        print("  " + line)

    if rc != 0:
        print("\n  [!] 安装失败")
        return False

    print()
    print("  [OK] 安装完成！")
    print()
    print("  现在任何软件都能打印到它:")
    print(f"    文件 > 打印 > 选择「{PRINTER_NAME}」> 打印")
    print()
    print("  然后启动桥接服务接住这些任务:")
    print("    python mpt3bridge.py watch --live")
    return True


def uninstall():
    hr("卸载虚拟打印机")
    script = f'''
$ErrorActionPreference = "SilentlyContinue"
$port = "{PORT_FILE}"
$prn  = "{PRINTER_NAME}"
$log  = @()
Get-PrintJob -PrinterName $prn | Remove-PrintJob
if (Get-Printer -Name $prn) {{ Remove-Printer -Name $prn; $log += "printer removed" }}
else {{ $log += "printer not found" }}
if (Get-PrinterPort -Name $port) {{ Remove-PrinterPort -Name $port; $log += "port removed" }}
else {{ $log += "port not found" }}
$log -join "`n"
'''
    rc, out, err = ps(script)
    for line in (out or err).strip().splitlines():
        print("  " + line)
    print("\n  (spool 目录保留，可手动删除)")


def status():
    hr("桥接状态")
    script = f'''
$prn = "{PRINTER_NAME}"
$p = Get-Printer -Name $prn -ErrorAction SilentlyContinue
if ($p) {{
  "printer : INSTALLED"
  "  port   = " + $p.PortName
  "  driver = " + $p.DriverName
  "  status = " + $p.PrinterStatus
}} else {{
  "printer : NOT INSTALLED"
}}
$j = Get-PrintJob -PrinterName $prn -ErrorAction SilentlyContinue
if ($j) {{ "queue   : " + @($j).Count + " job(s)" }} else {{ "queue   : empty" }}
'''
    rc, out, err = ps(script)
    for line in (out or err).strip().splitlines():
        print("  " + line)

    print()
    print(f"  spool 目录 : {SPOOL_DIR}")
    if os.path.isdir(SPOOL_DIR):
        files = [f for f in os.listdir(SPOOL_DIR)
                 if os.path.isfile(os.path.join(SPOOL_DIR, f))]
        print(f"  待处理文件 : {len(files)}")
        for f in files:
            sz = os.path.getsize(os.path.join(SPOOL_DIR, f))
            print(f"      {f}  ({sz} 字节)")
    else:
        print("  待处理文件 : (目录不存在)")

    # 守护进程是否在跑
    try:
        import mpt3d
        alive = mpt3d.ping()
        print(f"  打印守护进程: {'运行中' if alive else '未运行'}")
    except Exception:
        print("  打印守护进程: (无法检测)")


# ============================================================ 转换
def convert_pdf(pdf_path, dither="floyd", preview=True, out_bin=None,
                gamma=1.0, sharpen=1.0, auto_level=True, contrast=1.0,
                brightness=1.0, threshold=128, scale=1.0, heat=None,
                paper="80mm", max_rows=0, preview_zoom=1,
                preview_source=True, quiet=False,
                tear_mm=0.0, feed=0, cut=False, trim=True):
    """
    PDF/图片 -> 1-bit 位图 -> ESC/POS 字节

    宽度固定 (80mm = 576 点)，长度自适应（连续纸卷）

    ★ 默认【打完立刻停】: 末尾不走纸、不发切纸、自动裁掉底部空白行
    tear_mm : 撕纸补偿（mm），想让纸多出来一点方便撕时用
    feed    : 末尾走纸行数（默认 0）
    cut     : 是否发切纸指令（默认 False）

    返回 (escpos_bytes, info_list)
    """
    import numpy as np
    from PIL import Image
    import imgpipe

    width = imgpipe.paper_width(paper)
    pages = imgpipe.load_pages(pdf_path)
    all_jobs = []
    infos = []

    for i, page in enumerate(pages):
        gray = imgpipe.prepare_gray(
            page, width=width, scale=scale,
            gamma=gamma, brightness=brightness, contrast=contrast,
            auto_level=auto_level, sharpen=sharpen, max_rows=max_rows)
        img1 = imgpipe.dither(gray, method=dither, threshold=threshold)
        black = (np.asarray(img1.convert("L")) < 128)
        pct = float(black.mean() * 100)
        rows = img1.height
        length_mm = rows * imgpipe.MM_PER_DOT
        infos.append({
            "page": i, "width": img1.width, "rows": rows,
            "black_pct": round(pct, 1),
            "length_mm": round(length_mm, 1),
        })
        if preview:
            os.makedirs(PREVIEW_DIR, exist_ok=True)
            sheet = imgpipe.render_preview(
                gray, img1, paper=paper,
                title=f"打印预览  #{i}  ({os.path.basename(pdf_path)})",
                show_source=preview_source, zoom=preview_zoom)
            name = f"preview_p{i}.png" if len(pages) > 1 else "preview.png"
            path = os.path.join(PREVIEW_DIR, name)
            sheet.save(path)
            infos[-1]["preview"] = path
        all_jobs.append(imgpipe.build_job(
            img1, heat=heat, feed=feed, cut=cut,
            tear_mm=tear_mm, trim=trim))

    data = b"".join(all_jobs)
    if out_bin:
        with open(out_bin, "wb") as f:
            f.write(data)
    return data, infos


def cmd_convert(args):
    hr(f"转换 {args.input}")
    t0 = time.perf_counter()
    data, infos = convert_pdf(
        args.input, dither=args.dither, preview=True,
        out_bin=args.out, gamma=args.gamma, sharpen=args.sharpen,
        auto_level=not args.no_auto_level, contrast=args.contrast,
        brightness=args.brightness, threshold=args.threshold,
        scale=args.scale, paper=args.paper, max_rows=args.max_rows,
        preview_zoom=args.zoom,
        tear_mm=args.tear, feed=args.feed, cut=args.cut)
    dt = time.perf_counter() - t0

    for inf in infos:
        print(f"  第{inf['page']}页: {inf['width']}x{inf['rows']} 点  "
              f"黑点 {inf['black_pct']}%  长 {inf['length_mm']}mm")
        if "preview" in inf:
            print(f"          预览 -> {inf['preview']}")
    print(f"\n  合计 {len(data)} 字节  ({len(infos)} 页)")
    print(f"  转换耗时 {dt*1000:.0f} ms")
    if args.out:
        print(f"  ESC/POS -> {args.out}")
    print("\n  [未打印] 确认预览满意后，用 watch --live 发送")


# ============================================================ 桥接监视
def launch_editor(path):
    """
    打开打印编辑器并载入文件 —— 实现「打印前自动弹预览」

    这是模拟佳能等厂商驱动的预览体验:
    外部软件打印 -> 弹出编辑器 + 预览 -> 用户点「打印」才出纸
    """
    editor = os.path.join(HERE, "mpt3editor.py")
    pyw = r"pythonw.exe"
    py = r"python.exe"
    exe = pyw if os.path.exists(pyw) else py
    try:
        subprocess.Popen([exe, editor, path], cwd=HERE,
                         creationflags=0x00000008)   # DETACHED_PROCESS
        return True
    except Exception as e:
        print(f"  [!] 无法启动编辑器: {e}")
        return False


def watch(live=False, dither="floyd", interval=1.0, keep_files=True,
          gamma=1.0, sharpen=1.0, auto_level=True, contrast=1.0,
          brightness=1.0, threshold=128, scale=1.0, max_pages=10,
          paper="80mm", max_rows=0, preview_zoom=1, preview_source=True,
          require_confirm=False, skip_existing=False, popup=False,
          tear_mm=0.0, feed=0, cut=False, trim=True):
    """
    监视 spool 目录，把新出现的 PDF 转成 ESC/POS 并发送

    require_confirm=True 时，即使 --live 也会先停下来等回车确认（最省纸）
    skip_existing=True 时忽略启动前已存在的文件
    popup=True 时自动打开编辑器窗口预览（像佳能那样）
    """
    # 行缓冲，保证重定向到文件时日志也能实时看到
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    hr("MPT-III 桥接服务")
    mode = "【真打印 LIVE】" if live else "【预览模式 PREVIEW，不出纸】"
    if popup:
        mode += "  + 自动弹窗预览"
    print(f"  模式     : {mode}")
    print(f"  监视目录 : {SPOOL_DIR}")
    print(f"  端口文件 : {PORT_FILE}")
    print(f"  纸张     : {paper} (宽度固定, 长度自适应)")
    print(f"  抖动算法 : {dither}")
    print(f"  预览目录 : {PREVIEW_DIR}")
    if not live:
        print()
        print("  ⚠ 预览模式：只转换并生成预览图，绝不会出纸")
        print("    确认无误后加 --live 才会真打印")
    elif require_confirm:
        print()
        print("  ⚠ 每次打印前会暂停，按回车才真正出纸")
    print()
    print("  按 Ctrl+C 停止")
    print("-" * 70)

    os.makedirs(SPOOL_DIR, exist_ok=True)
    os.makedirs(DONE_DIR, exist_ok=True)
    os.makedirs(PREVIEW_DIR, exist_ok=True)

    # 延迟导入，避免干跑时也去连打印机
    sender = None
    if live:
        try:
            import mpt3d
            if not mpt3d.ping():
                print("  [!] 打印守护进程未运行。请另开一个窗口执行:")
                print("        python mpt3d.py serve")
                print("      或直接用直连模式（较慢但可用）")
            else:
                sender = mpt3d
                print("  [OK] 已连接打印守护进程（常驻 BLE 连接）")
        except Exception as e:
            print(f"  [!] 无法连接守护进程: {e}")

    seen = {}
    # 默认【处理】启动时已存在的文件（用户可能先打印、后启动桥接）
    # --skip-existing 可改为忽略它们
    if skip_existing:
        for f in os.listdir(SPOOL_DIR):
            p = os.path.join(SPOOL_DIR, f)
            if os.path.isfile(p):
                seen[f] = os.path.getmtime(p)
        print(f"  (已忽略启动时存在的 {len(seen)} 个文件)")
    else:
        existing = [f for f in os.listdir(SPOOL_DIR)
                    if os.path.isfile(os.path.join(SPOOL_DIR, f))]
        if existing:
            print(f"  发现启动前已存在的 {len(existing)} 个文件，将立即处理")

    processed = 0
    try:
        while True:
            time.sleep(interval)
            try:
                names = [f for f in os.listdir(SPOOL_DIR)
                         if os.path.isfile(os.path.join(SPOOL_DIR, f))]
            except OSError:
                continue

            for name in names:
                path = os.path.join(SPOOL_DIR, name)
                low = name.lower()
                if not low.endswith((".pdf", ".png", ".jpg", ".jpeg",
                                     ".bmp", ".tif", ".tiff", ".webp")):
                    continue
                try:
                    mtime = os.path.getmtime(path)
                    size = os.path.getsize(path)
                except OSError:
                    continue
                if size == 0:
                    continue                      # 还在写入
                if seen.get(name) == mtime:
                    continue                      # 已处理

                # 等文件稳定（打印驱动可能还在写）
                time.sleep(0.4)
                try:
                    if os.path.getsize(path) != size:
                        continue
                except OSError:
                    continue

                seen[name] = mtime
                print(f"\n[{time.strftime('%H:%M:%S')}] 发现任务: {name} ({size} 字节)")

                try:
                    data, infos = convert_pdf(
                        path, dither=dither, preview=True, gamma=gamma,
                        sharpen=sharpen, auto_level=auto_level,
                        contrast=contrast, brightness=brightness,
                        threshold=threshold, scale=scale, paper=paper,
                        max_rows=max_rows, preview_zoom=preview_zoom,
                        preview_source=preview_source,
                        tear_mm=tear_mm, feed=feed, cut=cut, trim=trim)
                except Exception as e:
                    print(f"  [!] 转换失败: {type(e).__name__}: {e}")
                    continue

                total_rows = sum(i["rows"] for i in infos)
                total_mm = total_rows * 0.1251
                for inf in infos:
                    print(f"    第{inf['page']}页: {inf['width']}x{inf['rows']}点  "
                          f"黑点{inf['black_pct']}%  长{inf['length_mm']}mm")
                    if "preview" in inf:
                        print(f"           预览: {inf['preview']}")

                if popup:
                    # ★ 弹窗模式: 打开编辑器让用户预览并决定是否打印
                    #   绝不自动发送，避免与编辑器里的打印按钮重复出纸
                    print(f"  [弹窗] 已转换 {len(data)} 字节，"
                          f"共 {total_rows} 行 ({total_mm:.0f}mm)")
                    # 先做稳定副本，避免随后归档导致编辑器读不到文件（竞态）
                    stable = os.path.join(INBOX_DIR,
                                          f"{time.strftime('%H%M%S')}_{name}")
                    try:
                        os.makedirs(INBOX_DIR, exist_ok=True)
                        shutil.copy2(path, stable)
                    except Exception as e:
                        print(f"  [!] 副本创建失败，直接用原文件: {e}")
                        stable = path
                    if launch_editor(stable):
                        print(f"         已打开编辑器窗口（载入 {os.path.basename(stable)}）")
                        print("         在里面确认预览后点「🖨 打印」")
                    else:
                        print("         编辑器启动失败，请手动打开 mpt3editor.py")
                elif not live:
                    print(f"  [预览] 已转换 {len(data)} 字节，"
                          f"共 {total_rows} 行 ({total_mm:.0f}mm)")
                    print(f"         未发送。查看预览图确认效果后，"
                          f"用 --live 真打印")
                else:
                    if require_confirm:
                        try:
                            if sys.stdin is None:
                                # 无控制台（自启模式）：不能问，保守起见跳过
                                ans = "n"
                            else:
                                ans = input(f"  → 打印 {total_mm:.0f}mm？"
                                            f"[Enter=打印 / n=跳过] ").strip().lower()
                        except EOFError:
                            ans = "n"
                        if ans == "n":
                            print("  已跳过（未出纸）")
                            if keep_files:
                                dst = os.path.join(
                                    DONE_DIR, f"{time.strftime('%H%M%S')}_SKIP_{name}")
                                try:
                                    shutil.move(path, dst)
                                except Exception:
                                    pass
                            continue
                    try:
                        if sender:
                            ok = sender.print_bytes(data, timeout=120)
                            print(f"  [{'OK' if ok else '失败'}] 已发送 {len(data)} 字节")
                        else:
                            import asyncio
                            from mpt3 import BlePrinter
                            async def _direct(d):
                                p = BlePrinter(chunk=100, response=True, verbose=False)
                                if not await p.connect():
                                    return False
                                try:
                                    await p.send(d, flow=True)
                                    return True
                                finally:
                                    await p.disconnect()
                            ok = asyncio.run(_direct(data))
                            print(f"  [{'OK' if ok else '失败'}] 直连发送 {len(data)} 字节")
                    except Exception as e:
                        print(f"  [!] 发送失败: {type(e).__name__}: {e}")

                # 归档
                if keep_files:
                    dst = os.path.join(DONE_DIR,
                                       f"{time.strftime('%H%M%S')}_{name}")
                    try:
                        shutil.move(path, dst)
                        print(f"  已归档 -> {dst}")
                    except Exception as e:
                        print(f"  [!] 归档失败: {e}")
                else:
                    try:
                        os.remove(path)
                    except Exception:
                        pass

                processed += 1

    except KeyboardInterrupt:
        print(f"\n\n已停止。本次共处理 {processed} 个任务。")


# ============================================================ 测试页
def make_test_page():
    """生成一张测试页 PDF 放进 spool（模拟外部软件打印）"""
    from PIL import Image, ImageDraw, ImageFont

    W, H = 1728, 1200        # A6 @ 203dpi 左右
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    def font(sz, bold=False):
        names = ("msyhbd.ttc", "msyh.ttc", "simhei.ttf") if bold else \
                ("msyh.ttc", "simhei.ttf", "arial.ttf")
        for n in names:
            try:
                return ImageFont.truetype(f"C:/Windows/Fonts/{n}", sz)
            except Exception:
                continue
        return ImageFont.load_default()

    d.text((60, 50), "MPT-III 虚拟打印机测试", font=font(72, True), fill="black")
    d.text((60, 150), "MPT-III Virtual Printer Test", font=font(36), fill=(70, 70, 70))
    d.line([(60, 210), (W - 60, 210)], fill="black", width=4)

    y = 250
    lines = [
        f"时间   : {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "来源   : Windows 打印队列",
        "链路   : Print-to-PDF -> 576dot -> BLE",
        "算法   : Floyd-Steinberg + 热敏优化",
    ]
    for t in lines:
        d.text((60, y), t, font=font(30), fill="black")
        y += 46

    # 渐变条
    y += 20
    d.text((60, y), "灰阶渐变测试:", font=font(28), fill="black")
    y += 44
    for x in range(60, W - 60):
        v = int(255 * (x - 60) / (W - 120))
        d.line([(x, y), (x, y + 90)], fill=(v, v, v))
    y += 110

    # 灰阶阶梯
    d.text((60, y), "灰阶阶梯:", font=font(28), fill="black")
    y += 44
    for i in range(11):
        v = int(255 * i / 10)
        x0 = 60 + i * 130
        d.rectangle([x0, y, x0 + 120, y + 90], fill=(v, v, v))
        d.text((x0 + 40, y + 100), str(v), font=font(20), fill="black")
    y += 150

    # 细线测试
    d.text((60, y), "细线分辨率测试 (1/2/3 px):", font=font(28), fill="black")
    y += 44
    for w, xx in ((1, 60), (2, 460), (3, 860)):
        for i in range(0, 300, 6):
            d.line([(xx + i, y), (xx + i, y + 70)], fill="black", width=w)
    y += 90

    d.text((60, y + 20), "如果这些文字清晰、渐变平滑 —— 桥接工作正常喵~",
           font=font(30, True), fill="black")

    out = os.path.join(SPOOL_DIR, "test_page.pdf")
    os.makedirs(SPOOL_DIR, exist_ok=True)
    img.save(out, "PDF", resolution=203.0)
    return out


def cmd_test(args):
    hr("生成测试页")
    p = make_test_page()
    sz = os.path.getsize(p)
    print(f"  已生成: {p}  ({sz} 字节)")
    print()
    print("  这就是模拟『其他软件打印过来』的文件。")
    print("  启动桥接处理它:")
    print("    python mpt3bridge.py watch          # 干跑（先看效果）")
    print("    python mpt3bridge.py watch --live   # 真打印")
    print()
    print("  或直接转换看预览:")
    print(f"    python mpt3bridge.py convert \"{p}\"")


# ============================================================ main
def main():
    ap = argparse.ArgumentParser(
        description="MPT-III 虚拟打印机桥接",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("install", help="安装虚拟打印机")
    sub.add_parser("uninstall", help="卸载虚拟打印机")
    sub.add_parser("status", help="查看状态")

    w = sub.add_parser("watch", help="启动桥接服务（默认预览模式，不出纸）")
    w.add_argument("--live", action="store_true",
                   help="真打印（不加则只生成预览）")
    w.add_argument("--confirm", action="store_true",
                   help="每次打印前暂停等回车确认（最省纸）")
    w.add_argument("--popup", action="store_true",
                   help="★ 自动弹出编辑器窗口预览（像佳能那样，最直观）")
    w.add_argument("--paper", default="80mm", choices=["80mm", "58mm"],
                   help="纸张规格（宽度固定，长度自适应）")
    w.add_argument("--dither", default="floyd",
                   choices=["floyd", "atkinson", "stucki", "sierra",
                            "bayer", "threshold", "none"])
    w.add_argument("--interval", type=float, default=1.0)
    w.add_argument("--gamma", type=float, default=1.0)
    w.add_argument("--sharpen", type=float, default=1.0)
    w.add_argument("--contrast", type=float, default=1.0)
    w.add_argument("--brightness", type=float, default=1.0)
    w.add_argument("--threshold", type=int, default=128)
    w.add_argument("--scale", type=float, default=1.0)
    w.add_argument("--max-rows", type=int, default=0,
                   help="最大行数保护（0=不限长）")
    w.add_argument("--zoom", type=int, default=1, help="预览放大倍数")
    w.add_argument("--no-source", action="store_true",
                   help="预览不含原图对比")
    w.add_argument("--no-auto-level", action="store_true")
    w.add_argument("--delete", action="store_true", help="处理完删除而非归档")
    w.add_argument("--skip-existing", action="store_true",
                   help="忽略启动前已存在的文件")
    w.add_argument("--tear", type=float, default=0.0,
                   help="撕纸补偿 mm（默认 0 = 打完立刻停）")
    w.add_argument("--feed", type=int, default=0,
                   help="末尾走纸行数（默认 0）")
    w.add_argument("--cut", action="store_true",
                   help="发送切纸指令（默认不发）")
    w.add_argument("--keep-blank", action="store_true",
                   help="保留底部空白行（默认自动裁掉）")

    c = sub.add_parser("convert", help="只转换+预览（不打印）")
    c.add_argument("input")
    c.add_argument("-o", "--out", default=None, help="输出 .bin 路径")
    c.add_argument("--paper", default="80mm", choices=["80mm", "58mm"])
    c.add_argument("--dither", default="floyd",
                   choices=["floyd", "atkinson", "stucki", "sierra",
                            "bayer", "threshold", "none"])
    c.add_argument("--gamma", type=float, default=1.0)
    c.add_argument("--sharpen", type=float, default=1.0)
    c.add_argument("--contrast", type=float, default=1.0)
    c.add_argument("--brightness", type=float, default=1.0)
    c.add_argument("--threshold", type=int, default=128)
    c.add_argument("--scale", type=float, default=1.0)
    c.add_argument("--max-rows", type=int, default=0)
    c.add_argument("--zoom", type=int, default=1)
    c.add_argument("--no-auto-level", action="store_true")
    c.add_argument("--tear", type=float, default=0.0,
                   help="撕纸补偿 mm（默认 0 = 打完立刻停）")
    c.add_argument("--feed", type=int, default=0, help="末尾走纸行数")
    c.add_argument("--cut", action="store_true", help="发送切纸指令")

    sub.add_parser("test", help="生成测试页 PDF")

    a = ap.parse_args()
    if not a.cmd:
        ap.print_help()
        return

    if a.cmd == "install":
        install()
    elif a.cmd == "uninstall":
        uninstall()
    elif a.cmd == "status":
        status()
    elif a.cmd == "watch":
        watch(live=a.live, dither=a.dither, interval=a.interval,
              keep_files=not a.delete, gamma=a.gamma, sharpen=a.sharpen,
              auto_level=not a.no_auto_level, contrast=a.contrast,
              brightness=a.brightness, threshold=a.threshold, scale=a.scale,
              paper=a.paper, max_rows=a.max_rows, preview_zoom=a.zoom,
              preview_source=not a.no_source,
              require_confirm=a.confirm,
              skip_existing=a.skip_existing,
              popup=a.popup,
              tear_mm=a.tear, feed=a.feed, cut=a.cut,
              trim=not a.keep_blank)
    elif a.cmd == "convert":
        cmd_convert(a)
    elif a.cmd == "test":
        cmd_test(a)


if __name__ == "__main__":
    main()

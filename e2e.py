# -*- coding: utf-8 -*-
"""
e2e.py -- 端到端性能剖析 + 大包可靠性验证

回答两个问题:
  1. 一次完整打印任务，时间到底花在哪里? (连接? 传输? 还是机芯走纸?)
  2. chunk=512 无响应写入，数据会不会丢? (会不会打出乱码/缺行)

用法: python e2e.py
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mpt3 import BlePrinter, Pos, DEFAULT_ADDR, receipt_page   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def split_timing(t0, t1, t2, t3, nbytes):
    print(f"    连接       : {t1-t0:>7.3f} s")
    print(f"    传输       : {t2-t1:>7.3f} s   ({nbytes} 字节)")
    print(f"    断开       : {t3-t2:>7.3f} s")
    print(f"    ------------------------------")
    print(f"    主机侧合计 : {t3-t0:>7.3f} s")


async def run_once(chunk, response, data, label):
    p = BlePrinter(DEFAULT_ADDR, chunk=chunk, response=response, verbose=False)
    t0 = time.perf_counter()
    if not await p.connect():
        print(f"  [{label}] 连接失败")
        return None
    t1 = time.perf_counter()
    try:
        await p.send(data, delay=0.0)
    except Exception as e:
        print(f"  [{label}] 发送失败: {e}")
        await p.disconnect()
        return None
    t2 = time.perf_counter()
    await p.disconnect()
    t3 = time.perf_counter()
    print(f"\n  [{label}]  chunk={chunk}  {'带响应' if response else '无响应'}"
          f"  数据={len(data)}字节")
    split_timing(t0, t1, t2, t3, len(data))
    return t3 - t0


async def main():
    print("=" * 72)
    print("  端到端性能剖析  &  大包可靠性验证")
    print("=" * 72)

    # ---------- 1. 时间都花在哪 ----------
    print("\n" + "=" * 72)
    print("  1. 一次真实小票打印：时间花在哪?")
    print("=" * 72)
    data = receipt_page()
    print(f"\n  小票数据: {len(data)} 字节 (含文字+条码+二维码)")
    print("\n  --- 保守配置: chunk=100 带响应 ---")
    await run_once(100, True, data, "保守")
    await asyncio.sleep(1.0)
    print("\n  --- 激进配置: chunk=512 无响应 ---")
    await run_once(512, False, data, "激进")

    # ---------- 2. 大包可靠性 ----------
    print("\n" + "=" * 72)
    print("  2. 大包可靠性验证 (打一张 40 行的大页，检查是否缺行/乱码)")
    print("=" * 72)
    big = Pos().init().align("left")
    for i in range(1, 41):
        big.line(f"LINE {i:03d}  " + "#" * (i % 20))
    big.feed(3).cut()
    bigdata = big.build()
    print(f"\n  大页数据: {len(bigdata)} 字节 / 40 行（每行都带编号，方便数行数）")

    print("\n  --- chunk=512 无响应 (最快) ---")
    await run_once(512, False, bigdata, "大页-激进")
    await asyncio.sleep(1.5)

    # ---------- 3. 图片吞吐 ----------
    print("\n" + "=" * 72)
    print("  3. 位图吞吐 (576 点宽 = 满宽)")
    print("=" * 72)
    try:
        from PIL import Image
        img = Image.new("L", (576, 800), 255)
        px = img.load()
        for y in range(800):
            for x in range(576):
                if (x // 8 + y // 8) % 2 == 0:
                    px[x, y] = 0
        img.save("_bench_pattern.png")
        p = Pos().init().align("center").image("_bench_pattern.png", width=576)
        imgdata = p.build()
        print(f"\n  位图数据: {len(imgdata)} 字节 (576x800 棋盘格)")
        print("  (这张会真的打出来，约 100mm 长)")
        await run_once(512, False, imgdata, "位图")
    except Exception as e:
        print(f"  图片测试跳过: {e}")

    print("\n" + "=" * 72)
    print("  说明")
    print("=" * 72)
    print("  · 主机侧耗时 = 连接 + 传输 + 断开")
    print("  · 打印机【出纸时间】不计在内: 机芯 50~80mm/s，打 100mm 约 1.3~2s")
    print("  · 若传输耗时 << 出纸耗时，说明瓶颈在机芯，换语言毫无意义")


if __name__ == "__main__":
    asyncio.run(main())

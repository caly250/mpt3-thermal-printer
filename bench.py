# -*- coding: utf-8 -*-
"""
bench.py -- MPT-III BLE 链路吞吐量基准测试

目的: 用实测数据回答"Python 是不是太慢了 / 该不该换低级语言"。

技巧: 用重复的 ESC @ (初始化指令) 当载荷 —— 它不产生任何打印输出，
      所以可以放心地灌几万字节而【不消耗纸张】。

用法: python bench.py
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mpt3 import BlePrinter, DEFAULT_ADDR          # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

N_BYTES = 20480          # 每次测试灌 20 KB


def payload(n):
    """n 字节的 ESC @ 重复流（无打印输出）"""
    return (b"\x1b@" * (n // 2 + 1))[:n]


async def one(p, chunk, response, n=N_BYTES):
    """跑一次，返回 (字节/秒, 耗时, 错误)"""
    data = payload(n)
    try:
        t0 = time.perf_counter()
        for i in range(0, n, chunk):
            await p.client.write_gatt_char(p.write_char, data[i:i + chunk],
                                           response=response)
        dt = time.perf_counter() - t0
        return (n / dt if dt > 0 else 0.0), dt, None
    except Exception as e:
        return 0.0, 0.0, f"{type(e).__name__}: {e or '(空)'}"


async def main():
    print("=" * 70)
    print("  MPT-III BLE 吞吐量基准测试")
    print(f"  载荷: {N_BYTES} 字节 ESC @ 重复流（不打印，不耗纸）")
    print("=" * 70)

    p = BlePrinter(DEFAULT_ADDR, response=True, verbose=False)
    t0 = time.perf_counter()
    if not await p.connect():
        print("  连接失败")
        return
    t_conn = time.perf_counter() - t0
    print(f"\n  连接耗时: {t_conn:.2f} s")
    print(f"  写特征  : {p.write_char.uuid}")
    print(f"  最大 PDU: (见下)")

    results = []
    print()
    print("  {:<10} {:<10} {:>10} {:>10}   {}".format(
        "chunk", "模式", "耗时(s)", "速率(KB/s)", "备注"))
    print("  " + "-" * 66)

    for response in (True, False):
        mode = "带响应" if response else "无响应"
        for chunk in (20, 100, 180, 244, 400, 512):
            rate, dt, e = await one(p, chunk, response)
            if e:
                print("  {:<10} {:<10} {:>10} {:>10}   {}".format(
                    chunk, mode, "-", "-", "失败: " + e[:34]))
                continue
            results.append((rate, chunk, mode))
            print("  {:<10} {:<10} {:>10.2f} {:>10.1f}   {}".format(
                chunk, mode, dt, rate / 1024, ""))
            await asyncio.sleep(0.3)

    print()
    print("=" * 70)
    print("  结论")
    print("=" * 70)
    if results:
        best = max(results)
        print(f"  最快配置: chunk={best[1]}  模式={best[2]}  ->  {best[0]/1024:.1f} KB/s")

        # 典型业务量估算
        print()
        print("  典型数据量传输耗时估算（按最快配置）:")
        cases = [
            ("纯文字小票 (2 KB)", 2048),
            ("含条码+二维码小票 (4 KB)", 4096),
            ("576 宽位图 · 半张 A4 (约 30 KB)", 30720),
            ("576 宽位图 · 整张 (约 57 KB)", 58368),
        ]
        for name, size in cases:
            sec = size / best[0]
            print(f"    {name:<34} {sec:>7.2f} s")

        print()
        print("  参考: 打印机机芯本身 50~80 mm/s，打印 100mm 小票约需 1.3~2 s。")
        if best[0] / 1024 > 8:
            print("  => BLE 链路速度【快于】机芯走纸速度，不是瓶颈。")
        else:
            print("  => BLE 链路可能是瓶颈（尤其打印图片时）。")

    await p.disconnect()


if __name__ == "__main__":
    asyncio.run(main())

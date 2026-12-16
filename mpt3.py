# -*- coding: utf-8 -*-
"""
mpt3.py -- MPT-III (PRT/普瑞特 80mm 便携热敏打印机) Python 驱动

支持 BLE (低功耗蓝牙) 与 串口/蓝牙SPP 两种连接，直接发送 ESC/POS 指令。

  ┌─ 为什么需要这个脚本 ──────────────────────────────────────────┐
  │ MPT-III 用的是 BLE 私有 GATT 服务 (e7810a71 / 000018f0)，      │
  │ Windows 没有对应的通用打印机驱动，所以"能连上但不是打印机"。   │
  │ 本脚本绕过 Windows 打印子系统，直接跟设备对话。                │
  └──────────────────────────────────────────────────────────────┘

用法:
  python mpt3.py scan                    扫描附近的 MPT-III
  python mpt3.py unpair                  解除 Windows 配对(解决"僵尸连接")
  python mpt3.py dump                    枚举 GATT，找可写特征
  python mpt3.py test                    打印自检页
  python mpt3.py text "你好喵~"           打印一行文字
  python mpt3.py qr "https://x.com"      打印二维码
  python mpt3.py barcode "ABC123"        打印条形码
  python mpt3.py image photo.png         打印图片
  python mpt3.py receipt                 打印一张示例小票
  python mpt3.py serial COM3             用串口打印自检页
  python mpt3.py list                    列出串口

通用选项:
  --addr XX:XX:..   BLE 地址 (默认 00:00:00:00:00:00)
  --chunk N         BLE 每包字节数 (默认 100)
  --no-response     用 write-without-response (更快)
  --copies N        打印份数
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time

DEFAULT_ADDR = "00:00:00:00:00:00"

# ------------------------------------------------------------------ 已知 UUID
# 国产 BLE 热敏打印机两大阵营
SERVICE_UUIDS = [
    "e7810a71-73ae-499d-8c15-faa9aef0c3f2",   # 阵营A 服务
    "000018f0-0000-1000-8000-00805f9b34fb",   # 阵营B 服务 (常见于 PRT/Xprinter)
]
WRITE_UUIDS = [
    "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",   # 阵营A 写特征
    "e7810a72-73ae-499d-8c15-faa9aef0c3f2",   # 阵营A 通知特征(有些机型可写)
    "00002af1-0000-1000-8000-00805f9b34fb",   # 阵营B 写特征
    "0000ff01-0000-1000-8000-00805f9b34fb",
    "0000ffe1-0000-1000-8000-00805f9b34fb",
    "0000ff02-0000-1000-8000-00805f9b34fb",
]
NOTIFY_UUIDS = [
    "e7810a72-73ae-499d-8c15-faa9aef0c3f2",
    "00002af0-0000-1000-8000-00805f9b34fb",
    "0000ff01-0000-1000-8000-00805f9b34fb",
]

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ESC, GS = b"\x1b", b"\x1d"


def hr(t=""):
    if t:
        print()
        print("=" * 66)
        print("  " + t)
        print("=" * 66)
    else:
        print("-" * 66)


def enc(s: str) -> bytes:
    """中文用 GB18030（国产热敏机内置字库就是它）"""
    return s.encode("gb18030", "replace")


# ==================================================================== ESC/POS
class Pos:
    """ESC/POS 指令构造器 —— 链式调用，最后 .build() 取字节"""

    def __init__(self):
        self.b = bytearray()

    # --- 基础
    def init(self):
        self.b += ESC + b"@"
        return self

    def raw(self, d: bytes):
        self.b += d
        return self

    def text(self, s: str):
        self.b += enc(s)
        return self

    def line(self, s: str = ""):
        self.b += enc(s) + b"\n"
        return self

    def feed(self, n=1):
        self.b += b"\n" * n
        return self

    def cut(self, partial=False):
        self.b += GS + b"V" + (b"\x01" if partial else b"\x42") + b"\x00"
        return self

    # --- 排版
    def align(self, a="left"):
        m = {"left": 0, "center": 1, "right": 2}[a]
        self.b += ESC + b"a" + bytes([m])
        return self

    def bold(self, on=True):
        self.b += ESC + b"E" + bytes([1 if on else 0])
        return self

    def underline(self, n=1):
        self.b += ESC + b"-" + bytes([n])
        return self

    def size(self, w=1, h=1):
        """w/h: 1~8 倍"""
        w = max(1, min(8, w))
        h = max(1, min(8, h))
        self.b += GS + b"!" + bytes([((w - 1) << 4) | (h - 1)])
        return self

    def reset_size(self):
        self.b += GS + b"!" + b"\x00"
        return self

    def font(self, a=True):
        self.b += ESC + b"M" + bytes([0 if a else 1])
        return self

    def inverse(self, on=True):
        self.b += GS + b"B" + bytes([1 if on else 0])
        return self

    def upside_down(self, on=True):
        self.b += ESC + b"{" + bytes([1 if on else 0])
        return self

    def line_spacing(self, n=30):
        self.b += ESC + b"3" + bytes([n])
        return self

    def default_line_spacing(self):
        self.b += ESC + b"2"
        return self

    def left_margin(self, n=0):
        self.b += GS + b"L" + bytes([n % 256, n // 256])
        return self

    def print_width(self, n=576):
        self.b += GS + b"W" + bytes([n % 256, n // 256])
        return self

    # --- 条形码
    def barcode(self, data: str, kind="code128", height=80, width=2,
                hri=True, hri_font="a", hri_below=True):
        """
        kind: code128 / code39 / ean13 / ean8 / upca / itf / codabar
        """
        types = {"upca": 65, "upce": 66, "ean13": 67, "ean8": 68,
                 "code39": 69, "itf": 70, "codabar": 71, "code93": 72,
                 "code128": 73}
        m = types.get(kind.lower())
        if m is None:
            raise ValueError(f"不支持的条码类型: {kind}")

        self.b += GS + b"h" + bytes([max(1, min(255, height))])   # 高度
        self.b += GS + b"w" + bytes([max(2, min(6, width))])      # 条宽
        self.b += GS + b"H" + bytes([2 if hri_below else 1])      # HRI 位置
        self.b += GS + b"f" + bytes([0 if hri_font == "a" else 1])  # HRI 字体

        if m == 73:      # CODE128 需要 {B 前缀
            payload = ("{B" + data).encode("ascii", "replace")
        else:
            payload = data.encode("ascii", "replace")
        if len(payload) > 255:
            raise ValueError("条码数据过长")
        self.b += GS + b"k" + bytes([m, len(payload)]) + payload
        return self

    # --- 二维码
    def qr(self, data: str, module=6, ecc="m", model=2):
        """module: 1~16 (点大小); ecc: l/m/q/h"""
        ecc_map = {"l": 48, "m": 49, "q": 50, "h": 51}
        e = ecc_map.get(ecc.lower(), 49)
        d = data.encode("utf-8")
        ln = len(d) + 3

        def cmd(cn, fn, payload=b""):
            body = bytes([cn, fn]) + payload
            l = len(body) + 2
            return GS + b"(k" + bytes([l % 256, l // 256]) + body

        self.b += cmd(49, 65, bytes([model]))                     # 选 model
        self.b += cmd(49, 67, bytes([max(1, min(16, module))]))   # 模块大小
        self.b += cmd(49, 69, bytes([e]))                         # 纠错级别
        self.b += cmd(49, 80, bytes([0]) + d)                     # 存数据
        self.b += cmd(49, 81, bytes([48]))                        # 打印
        return self

    # --- 位图
    def image(self, path_or_img, width=None, threshold=128, dither=False):
        """打印图片 (GS v 0 光栅位图)"""
        from PIL import Image, ImageOps
        img = path_or_img
        if isinstance(img, str):
            img = Image.open(img)
        img = img.convert("L")
        if width:
            r = width / img.width
            img = img.resize((width, max(1, int(img.height * r))), Image.LANCZOS)
        img = ImageOps.invert(img)
        if dither:
            img = img.convert("1")
        else:
            img = img.point(lambda p: 255 if p > (255 - threshold) else 0, mode="1")
        w, h = img.size
        wb = (w + 7) // 8
        data = bytearray()
        px = img.load()
        for y in range(h):
            for xb in range(wb):
                byte = 0
                for bit in range(8):
                    x = xb * 8 + bit
                    if x < w and px[x, y]:
                        byte |= 0x80 >> bit
                data.append(byte)
        self.b += GS + b"v0" + bytes([0, wb % 256, wb // 256, h % 256, h // 256]) + bytes(data)
        return self

    # --- 状态查询
    def query_status(self):
        self.b += ESC + b"v"        # 返回 1 字节状态
        return self

    def build(self) -> bytes:
        return bytes(self.b)


# ==================================================================== BLE 驱动
class BlePrinter:
    def __init__(self, addr=DEFAULT_ADDR, chunk=100, response=False, verbose=True):
        self.addr = addr
        self.chunk = chunk
        self.response = response
        self.verbose = verbose
        self.client = None
        self.write_char = None
        self.notify_char = None

    def log(self, *a):
        if self.verbose:
            print(*a)

    # -------------------------------------------------- 扫描
    @staticmethod
    async def scan(timeout=8.0, find_printers=True):
        from bleak import BleakScanner
        print(f"  BLE 扫描 {timeout:.0f}s ...")
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        rows = []
        for addr, (dev, adv) in found.items():
            name = dev.name or adv.local_name or ""
            uuids = [str(u).lower() for u in (getattr(adv, "service_uuids", None) or [])]
            isp = bool(name.upper().startswith(("MPT", "PRT", "HPRT", "RPP"))) or \
                  any(u.startswith(("e7810a71", "000018f0")) for u in uuids)
            rows.append({"addr": addr, "name": name, "rssi": getattr(adv, "rssi", None),
                         "uuids": uuids, "printer": isp})
        rows.sort(key=lambda r: (not r["printer"], -(r["rssi"] or -999)))
        for r in rows:
            if find_printers and not r["printer"]:
                continue
            tag = "  <<< 打印机!" if r["printer"] else ""
            print(f"    {r['addr']}  {(r['name'] or '(无名)'):<24} rssi={r['rssi']}{tag}")
            if r["printer"] and r["uuids"]:
                print(f"        广播服务: {', '.join(r['uuids'])}")
        printers = [r for r in rows if r["printer"]]
        if not printers:
            print("    未发现打印机。请确认: ①开机 ②未与手机APP连接 ③在广播范围")
        return printers

    # -------------------------------------------------- 连接
    async def connect(self, retries=3):
        from bleak import BleakClient, BleakScanner

        for i in range(1, retries + 1):
            self.log(f"  [{i}/{retries}] 连接 {self.addr} ...")
            try:
                dev = await BleakScanner.find_device_by_address(self.addr, timeout=10.0)
                target = dev if dev is not None else self.addr
                if dev is not None:
                    self.log(f"        已发现: {dev.name} rssi={getattr(dev,'rssi',None)}")
                else:
                    self.log("        扫描未见，直接按地址连接...")

                client = BleakClient(target, timeout=25.0)
                await client.connect()
                self.client = client
                self.log(f"        [OK] 已连接")
                await self._discover()
                return True
            except Exception as e:
                self.log(f"        [失败] {type(e).__name__}: {e or '(空)'}")
                await asyncio.sleep(1.5)
        self.log("  连接失败。若设备显示'已配对'，请先执行:  python mpt3.py unpair")
        return False

    async def _discover(self):
        """找可写特征；先按已知 UUID 命中，否则扫描全部"""
        cli = self.client
        try:
            svcs = list(cli.services)
        except Exception as e:
            self.log(f"        读取服务失败: {e}")
            svcs = []

        if self.verbose and svcs:
            self.log("        --- GATT 服务 ---")
            for s in svcs:
                self.log(f"        [服务] {s.uuid}")
                for c in s.characteristics:
                    self.log(f"            {c.uuid}  ({','.join(c.properties)})")

        # 1) 已知 UUID 优先
        all_chars = [(s.uuid, c) for s in svcs for c in s.characteristics]
        for want in WRITE_UUIDS:
            for su, c in all_chars:
                if str(c.uuid).lower() == want and \
                   any(p in c.properties for p in ("write", "write-without-response")):
                    self.write_char = c
                    break
            if self.write_char:
                break
        # 2) 任意可写特征
        if self.write_char is None:
            for su, c in all_chars:
                if any(p in c.properties for p in ("write", "write-without-response")):
                    self.write_char = c
                    break
        # 3) 通知特征
        for want in NOTIFY_UUIDS:
            for su, c in all_chars:
                if str(c.uuid).lower() == want and \
                   any(p in c.properties for p in ("notify", "indicate")):
                    self.notify_char = c
                    break
            if self.notify_char:
                break

        if self.write_char:
            self.log(f"        写特征: {self.write_char.uuid}")
            if "write-without-response" in self.write_char.properties and \
               "write" not in self.write_char.properties:
                self.response = False
            self.log(f"        写入模式: {'带响应' if self.response else '无响应'}")
        else:
            self.log("        [X] 没有找到可写特征！")
        return self.write_char is not None

    # -------------------------------------------------- 发送
    async def send(self, data: bytes, delay=None, flow=True, progress=None):
        """
        分块发送 ESC/POS 数据（带流控，防丢包）

        ★ 为什么必须流控
          打印机固件缓冲有限（通常几 KB）。BLE 无响应写入不等待确认，
          灌太快就会丢包 -> 位图指令头丢失 -> 后面的数据被当文字打出来，
          表现就是「文字挤在一起 + 末尾冒乱码」。

        参数:
          delay    : 每包间隔秒数。None = 按 chunk 自动估算
          flow     : 是否启用流控（检查连接状态、自动降速）
          progress : 进度回调 fn(已发字节, 总字节)
        """
        if self.client is None or self.write_char is None:
            raise RuntimeError("未连接或无写特征")

        total = len(data)
        if total == 0:
            return 0

        # --- 自动估算包间隔
        if delay is None:
            delay = self._auto_delay()

        n = 0
        sent = 0
        fails = 0

        for i in range(0, total, self.chunk):
            part = data[i:i + self.chunk]

            # --- 流控: 发之前确认链路还在
            if flow and not self.client.is_connected:
                self.log("        [!] 链路断开，停止发送")
                raise RuntimeError(
                    f"链路在 {sent}/{total} 字节处断开（数据会不完整）")

            try:
                await self.client.write_gatt_char(
                    self.write_char, part, response=self.response)
                fails = 0
            except Exception as e:
                fails += 1
                if fails >= 3:
                    raise RuntimeError(
                        f"连续 {fails} 次写入失败（已发 {sent}/{total} 字节）: {e}")
                # 退避重试同一包
                self.log(f"        [!] 第 {i//self.chunk} 包失败，重试 ({fails}/3)")
                await asyncio.sleep(0.15)
                continue

            sent += len(part)
            n += 1

            if progress and (n % 20 == 0 or sent == total):
                try:
                    progress(sent, total)
                except Exception:
                    pass

            if delay:
                await asyncio.sleep(delay)

        # --- 发完后再等一会儿，让打印机把缓冲吐完再断开
        if flow:
            await asyncio.sleep(self._drain_time(total))

        self.log(f"        已发送 {total} 字节 / {n} 包 "
                 f"(chunk={self.chunk}, {'带响应' if self.response else '无响应'}, "
                 f"间隔 {delay*1000:.1f}ms)")
        return n

    def _auto_delay(self) -> float:
        """
        按块大小自动估算安全的包间隔

        BLE 无响应写入实际吞吐约 15~25 KB/s，但打印机固件处理更慢。
        按经验取 chunk/8000 秒（即约 8KB/s 的有效速率），再给下限 6ms:
          chunk=64  -> 8ms
          chunk=100 -> 12.5ms
          chunk=180 -> 22.5ms
          chunk=244 -> 30.5ms
          chunk=512 -> 64ms -> 封顶 40ms（此时应改用更小 chunk）
        """
        if self.response:
            return 0.008          # 带响应自带 ACK，几乎不用额外等
        return max(0.006, min(0.040, self.chunk / 8000.0))

    def _drain_time(self, total_bytes: int) -> float:
        """发完后等打印机吐完缓冲的时间"""
        # 打印机机芯 50~80mm/s，576 点宽位图约 72 字节/行
        rows = max(1, total_bytes // 72)
        mm = rows * 0.1251
        # 至少 0.3s，最多 5s
        return max(0.3, min(5.0, mm / 60.0 + 0.3))

    async def disconnect(self):
        if self.client:
            try:
                await self.client.disconnect()
                self.log("        已断开")
            except Exception:
                pass
            self.client = None


# ==================================================================== 解除配对
async def unpair(addr=DEFAULT_ADDR):
    """用 WinRT 解除 Windows 配对 —— 解决 'connection_status=1 但无 GATT 服务' 僵尸连接"""
    hr("解除 Windows 蓝牙配对")
    try:
        from winrt.windows.devices.bluetooth import BluetoothLEDevice
    except ImportError:
        print("  [!] 需要 winrt:  pip install winrt-Windows.Devices.Bluetooth")
        return False
    try:
        dev = await BluetoothLEDevice.from_bluetooth_address_async(
            int(addr.replace(":", ""), 16))
        if dev is None:
            print("  设备对象为空 —— 可能已不在系统里（那就已经不用解除了）")
            return True
        print(f"  设备: {dev.name}   已配对: {dev.device_information.pairing.is_paired}")
        if not dev.device_information.pairing.is_paired:
            print("  本来就没配对，无需操作。")
            return True
        r = await dev.device_information.pairing.unpair_async()
        print(f"  unpair_async -> {r}")
        print("  [OK] 已解除配对。现在 Python 可以独占连接了。")
        return True
    except Exception as e:
        print(f"  [!] 失败: {type(e).__name__}: {e}")
        print("      备选: 设置 > 蓝牙和其他设备 > MPT-III > 删除设备（手动）")
        return False


async def pair(addr=DEFAULT_ADDR):
    hr("重新配对")
    try:
        from winrt.windows.devices.bluetooth import BluetoothLEDevice
        dev = await BluetoothLEDevice.from_bluetooth_address_async(
            int(addr.replace(":", ""), 16))
        if dev is None:
            print("  找不到设备")
            return
        p = dev.device_information.pairing
        print(f"  已配对={p.is_paired} 可配对={p.can_pair}")
        if p.is_paired:
            print("  已经是配对状态。")
            return
        r = await p.pair_async()
        print(f"  pair_async -> status={int(r.status)}")
    except Exception as e:
        print(f"  [!] {type(e).__name__}: {e}")


async def dump(addr=DEFAULT_ADDR, chunk=100):
    hr(f"GATT 枚举 {addr}")
    p = BlePrinter(addr, chunk=chunk)
    if await p.connect():
        if p.notify_char:
            try:
                await p.client.start_notify(
                    p.notify_char, lambda _c, d: print(f"        [通知] {d.hex()}"))
                print(f"        已订阅通知: {p.notify_char.uuid}")
            except Exception as e:
                print(f"        订阅通知失败: {e}")
        hr("结论")
        if p.write_char:
            print(f"  ✔ 可写特征: {p.write_char.uuid}")
            print(f"  ✔ 可以打印了！试试:  python mpt3.py test")
        else:
            print("  ✘ 没有可写特征。")
        await p.disconnect()
    return p


# ==================================================================== 打印
async def print_bytes(data: bytes, addr=DEFAULT_ADDR, chunk=100,
                      response=False, copies=1, keep=False):
    p = BlePrinter(addr, chunk=chunk, response=response)
    if not await p.connect():
        return False
    try:
        for i in range(copies):
            if copies > 1:
                print(f"  第 {i+1}/{copies} 份")
            await p.send(data)
            await asyncio.sleep(0.4)
        return True
    except Exception as e:
        print(f"  [!] 发送失败: {type(e).__name__}: {e}")
        return False
    finally:
        if not keep:
            await p.disconnect()


def test_page() -> bytes:
    p = Pos().init()
    p.align("center").size(2, 2).bold(True)
    p.line("MPT-III")
    p.reset_size().bold(False)
    p.line("Python ESC/POS Test")
    p.size(1, 1)
    hr_line = "-" * 32
    p.line(hr_line)
    p.align("left")
    p.line(f"时间 : {time.strftime('%Y-%m-%d %H:%M:%S')}")
    p.line("链路 : BLE GATT")
    p.line("驱动 : mpt3.py")
    p.feed(1)
    p.align("center").line("你好，喵~ (=^w^=)")
    p.qr("https://github.com/", module=5)
    p.feed(2).cut()
    return p.build()


def receipt_page() -> bytes:
    p = Pos().init()
    p.align("center").size(2, 2).bold(True).line("喵喵便利店")
    p.reset_size().bold(False).line("MIAO MIAO STORE")
    p.line("=" * 32)
    p.align("left")
    p.line(f"单号: {time.strftime('%Y%m%d%H%M%S')}")
    p.line(f"时间: {time.strftime('%Y-%m-%d %H:%M')}")
    p.line("-" * 32)
    p.line("商品            数量    金额")
    p.line("-" * 32)
    items = [("小鱼干", 3, 15.00), ("逗猫棒", 1, 29.90),
             ("猫薄荷", 2, 12.50), ("毛线球", 5, 9.90)]
    total = 0.0
    for name, qty, price in items:
        amt = qty * price
        total += amt
        p.line(f"{name:<12} {qty:>4}  {amt:>8.2f}")
    p.line("-" * 32)
    p.align("right").bold(True).size(1, 2)
    p.line(f"合计: {total:.2f}")
    p.reset_size().bold(False).align("left")
    p.feed(1)
    p.align("center")
    p.barcode(time.strftime("%Y%m%d%H%M"), kind="code128", height=70, width=2)
    p.feed(1)
    p.qr(f"ORDER:{time.strftime('%Y%m%d%H%M%S')}|AMT:{total:.2f}", module=5)
    p.feed(1)
    p.line("谢谢光临，欢迎再来喵~")
    p.feed(2).cut()
    return p.build()


# ==================================================================== 串口
def serial_print(data: bytes, port="COM3", baud=9600):
    hr(f"串口打印 {port} @ {baud}")
    try:
        import serial
    except ImportError:
        print("  [!] 需要 pyserial:  pip install pyserial")
        return False
    try:
        with serial.Serial(port, baud, timeout=1.0, write_timeout=5.0) as sp:
            sp.write(data)
            sp.flush()
            time.sleep(0.5)
        print(f"  [OK] 已发送 {len(data)} 字节")
        return True
    except Exception as e:
        print(f"  [!] 失败: {type(e).__name__}: {e}")
        return False


def list_ports():
    hr("可用串口")
    try:
        from serial.tools import list_ports as lp
    except ImportError:
        print("  需要 pyserial")
        return
    found = list(lp.comports())
    if not found:
        print("  (无)")
        return
    for p in found:
        bt = "  <<< 蓝牙 SPP" if "BTHENUM" in (p.hwid or "").upper() else ""
        print(f"  {p.device:<8} {p.description or '':<34}{bt}")
        print(f"           {p.hwid}")


# ==================================================================== 状态查询
async def status(addr=DEFAULT_ADDR, chunk=100):
    """订阅通知特征 + 发送实时状态查询，验证链路是双向的"""
    hr("打印机状态查询")
    p = BlePrinter(addr, chunk=chunk, response=True)
    if not await p.connect():
        return
    got = []

    def on_notify(_c, data):
        b = bytes(data)
        got.append(b)
        print(f"    [通知] {b.hex()}   ({len(b)} 字节)")

    try:
        print("  订阅通知特征...")
        for s in p.client.services:
            for c in s.characteristics:
                if any(x in c.properties for x in ("notify", "indicate")):
                    try:
                        await p.client.start_notify(c, on_notify)
                        print(f"    ✔ {c.uuid}")
                    except Exception as e:
                        print(f"    ✘ {c.uuid}: {e}")
        await asyncio.sleep(0.5)

        print("\n  发送实时状态查询 (DLE EOT n)...")
        names = {1: "打印机状态", 2: "脱机状态", 3: "错误状态", 4: "纸张传感器"}
        for n, nm in names.items():
            print(f"    -> DLE EOT {n}  ({nm})")
            try:
                await p.client.write_gatt_char(
                    p.write_char, b"\x10\x04" + bytes([n]), response=True)
            except Exception as e:
                print(f"       写入失败: {e}")
            await asyncio.sleep(0.6)

        print("\n  发送 ESC/POS 状态回传 (ESC v)...")
        try:
            await p.client.write_gatt_char(p.write_char, b"\x1bv", response=True)
        except Exception as e:
            print(f"       写入失败: {e}")
        await asyncio.sleep(1.0)

        hr("结果")
        if got:
            print(f"  收到 {len(got)} 条回传 —— 链路是【双向】的，打印机活着喵！")
            for b in got:
                print(f"    {b.hex()}")
            print("\n  状态字节含义 (DLE EOT 1):")
            print("    bit0=1 打印机在线   bit3=1 离线")
        else:
            print("  未收到回传。")
            print("  (很多机型状态回传走 notify，若订阅成功却无数据，")
            print("   说明固件不发状态 —— 但这不影响打印功能)")
    finally:
        await p.disconnect()


# ==================================================================== main
async def amain():
    ap = argparse.ArgumentParser(
        description="MPT-III 便携热敏打印机 Python 驱动",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="test",
                    choices=["scan", "dump", "unpair", "pair", "test", "text",
                             "qr", "barcode", "image", "receipt", "serial", "list",
                             "raw", "status"])
    ap.add_argument("arg", nargs="?", help="文字/图片路径/串口号")
    ap.add_argument("--addr", default=DEFAULT_ADDR)
    ap.add_argument("--chunk", type=int, default=100)
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--copies", type=int, default=1)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--response", dest="use_response", action="store_true",
                   default=True, help="带响应写入（更可靠，默认）")
    g.add_argument("--no-response", dest="use_response", action="store_false",
                   help="无响应写入（更快，但可能丢包）")
    ap.add_argument("--keep", action="store_true", help="打印后不断开")
    a = ap.parse_args()

    print("=" * 66)
    print("  MPT-III  便携热敏打印机驱动  (PRT/普瑞特 80mm)")
    print(f"  {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 66)

    if a.cmd == "scan":
        await BlePrinter.scan(10.0)
        return
    if a.cmd == "list":
        list_ports()
        return
    if a.cmd == "unpair":
        await unpair(a.addr)
        return
    if a.cmd == "pair":
        await pair(a.addr)
        return
    if a.cmd == "dump":
        await dump(a.addr, a.chunk)
        return
    if a.cmd == "status":
        await status(a.addr, a.chunk)
        return

    # 需要构造数据
    if a.cmd == "test":
        data = test_page()
    elif a.cmd == "receipt":
        data = receipt_page()
    elif a.cmd == "text":
        if not a.arg:
            print("用法: python mpt3.py text \"内容\"")
            return
        data = Pos().init().align("left").line(a.arg).build()
    elif a.cmd == "qr":
        if not a.arg:
            print("用法: python mpt3.py qr \"内容\"")
            return
        data = Pos().init().align("center").qr(a.arg, module=6).build()
    elif a.cmd == "barcode":
        if not a.arg:
            print("用法: python mpt3.py barcode \"ABC123\"")
            return
        data = Pos().init().align("center").barcode(a.arg, height=90, width=2)\
            .build()
    elif a.cmd == "image":
        if not a.arg:
            print("用法: python mpt3.py image 图片.png")
            return
        print(f"  载入图片: {a.arg}")
        data = Pos().init().align("center").image(a.arg, width=576).build()
    elif a.cmd == "raw":
        if not a.arg:
            print("用法: python mpt3.py raw \"hex:1b40...\"")
            return
        s = a.arg[4:] if a.arg.startswith("hex:") else a.arg
        data = bytes.fromhex(s.replace(" ", ""))
    else:
        return

    print(f"  数据长度: {len(data)} 字节")

    if a.cmd == "serial":
        port = a.arg or "COM3"
        serial_print(data, port, a.baud)
        return

    ok = await print_bytes(data, a.addr, a.chunk, a.use_response, a.copies, a.keep)
    if ok:
        print("\n  [OK] 已发送完毕，看看打印机出纸了吗喵~")


if __name__ == "__main__":
    try:
        asyncio.run(amain())
    except KeyboardInterrupt:
        print("\n中断")

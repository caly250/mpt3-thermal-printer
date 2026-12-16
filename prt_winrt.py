# -*- coding: utf-8 -*-
"""
prt_winrt.py -- 用 Windows 原生 WinRT 蓝牙栈直接驱动 MPT-III BLE 打印机

为什么不用 bleak:
  设备已被 Windows 配对(Paired=True)，Windows 会接管连接并缓存 GATT。
  bleak 的 connect() 在这种"已配对"状态下会超时。而 WinRT 原生栈可以:
    - 强制 UNCACHED 服务发现 (绕过空缓存)
    - GattSession.maintain_connection 保持链路 (打印机不会休眠掉线)
    - 直接 write_value_with_result_async 发送 ESC/POS 数据

用法:
  python prt_winrt.py dump              # 枚举 GATT (强制非缓存)
  python prt_winrt.py print             # 打印测试页
  python prt_winrt.py print --text "内容"
  python prt_winrt.py watch             # 监视连接状态
  python prt_winrt.py unpair            # 解除配对 (让 bleak 能用)
  python prt_winrt.py pair              # 重新配对
"""
import asyncio
import sys
import time

ADDR = "00:00:00:00:00:00"

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def hr(t):
    print()
    print("=" * 70)
    print("## " + t)
    print("=" * 70)


def err(e):
    print(f"    [!] {type(e).__module__}.{type(e).__name__}: {e!r}")
    if getattr(e, "args", None):
        print(f"        args={e.args!r}")


# ------------------------------------------------------------------ helpers
def addr_to_int(a):
    return int(a.replace(":", "").replace("-", ""), 16)


async def get_device(retries=3):
    from winrt.windows.devices.bluetooth import BluetoothLEDevice
    for i in range(retries):
        try:
            dev = await BluetoothLEDevice.from_bluetooth_address_async(addr_to_int(ADDR))
            if dev is not None:
                return dev
            print(f"    第{i+1}次: from_bluetooth_address_async 返回 None")
        except Exception as e:
            print(f"    第{i+1}次获取设备失败:")
            err(e)
        await asyncio.sleep(1.5)
    return None


async def make_session(dev):
    """建立 GattSession 并保持连接 —— 这是 BLE 打印稳定性的关键"""
    from winrt.windows.devices.bluetooth.genericattributeprofile import GattSession
    try:
        session = await GattSession.from_device_id_async(dev.device_id)
        session.maintain_connection = True
        # 等链路真正建立
        for _ in range(20):
            if int(session.session_status) == 1:   # 1 = 已连接
                break
            await asyncio.sleep(0.25)
        return session
    except Exception as e:
        print("    GattSession 创建失败:")
        err(e)
        return None


async def get_services(dev, uncached=True):
    from winrt.windows.devices.bluetooth import BluetoothCacheMode
    mode = BluetoothCacheMode.UNCACHED if uncached else BluetoothCacheMode.CACHED
    try:
        res = await dev.get_gatt_services_async(mode)
        return list(res.services)
    except Exception as e:
        print("    get_gatt_services_async 失败:")
        err(e)
        return []


async def get_chars(svc, uncached=True):
    from winrt.windows.devices.bluetooth import BluetoothCacheMode
    mode = BluetoothCacheMode.UNCACHED if uncached else BluetoothCacheMode.CACHED
    try:
        res = await svc.get_characteristics_async(mode)
        return list(res.characteristics)
    except Exception as e:
        print(f"      枚举特征失败 ({svc.uuid}):")
        err(e)
        return []


def to_buffer(data: bytes):
    from winrt.windows.storage.streams import DataWriter
    w = DataWriter()
    w.write_bytes(bytes(data))
    return w.detach_buffer()


# 属性位
P_WRITE = 8
P_WRITE_NR = 4
P_NOTIFY = 16
P_INDICATE = 32


async def find_writable(dev):
    """返回 (characteristic, 是否需要response)"""
    svcs = await get_services(dev)
    if not svcs:
        return None, None, []
    cands = []
    for s in svcs:
        for c in await get_chars(s):
            p = int(c.characteristic_properties)
            if p & (P_WRITE | P_WRITE_NR):
                cands.append((s.uuid, c, p))
    if not cands:
        return None, None, svcs
    # 优先常见打印特征
    prefer = ["00002af1-0000-1000-8000-00805f9b34fb",
              "e7810a72-73ae-499d-8c15-faa9aef0c3f2",
              "0000ff01-0000-1000-8000-00805f9b34fb",
              "0000ffe1-0000-1000-8000-00805f9b34fb"]
    for p in prefer:
        for su, c, pf in cands:
            if str(c.uuid).lower() == p:
                return c, not (pf & P_WRITE), svcs
    su, c, pf = cands[0]
    return c, not (pf & P_WRITE), svcs


# ------------------------------------------------------------------ commands
async def cmd_dump():
    hr("设备状态")
    dev = await get_device()
    if dev is None:
        print("  [!] 拿不到设备对象。请确认打印机开机，且已在系统蓝牙里配对。")
        return None, None
    di = dev.device_information
    print(f"  名称        : {dev.name}")
    print(f"  连接状态    : {int(dev.connection_status)}  (1=已连接 0=未连接)")
    print(f"  已配对      : {di.pairing.is_paired}")
    print(f"  可配对      : {di.pairing.can_pair}")
    print(f"  DeviceId    : {dev.device_id}")

    print("\n  建立 GattSession 并保持连接...")
    session = await make_session(dev)
    if session:
        print(f"  session_status = {int(session.session_status)}  (1=已连接)")
        print(f"  max_pdu_size   = {session.max_pdu_size}")
    await asyncio.sleep(1.0)

    hr("GATT 服务 (UNCACHED 强制发现)")
    svcs = await get_services(dev, uncached=True)
    if not svcs:
        print("  仍未发现服务。再试一次 CACHED...")
        svcs = await get_services(dev, uncached=False)
    if not svcs:
        print("  [X] 服务列表为空。")
        print("      说明链路虽显示'已连接'，但 GATT 层拿不到东西。")
        print("      常见原因: 打印机固件在未收到特定握手时不暴露服务 / 链路是假的(僵尸连接)。")
        return dev, session

    writable = []
    notify = []
    for s in svcs:
        print(f"\n  [服务] {s.uuid}")
        for c in await get_chars(s):
            p = int(c.characteristic_properties)
            tags = []
            if p & P_WRITE:
                tags.append("Write")
                writable.append((s.uuid, c, True))
            if p & P_WRITE_NR:
                tags.append("WriteNR")
                writable.append((s.uuid, c, False))
            if p & P_NOTIFY:
                tags.append("Notify")
                notify.append((s.uuid, c))
            if p & P_INDICATE:
                tags.append("Indicate")
                notify.append((s.uuid, c))
            mark = "   <<< 可写!" if ("Write" in tags or "WriteNR" in tags) else ""
            print(f"      [特征] {c.uuid}   ({'/'.join(tags) or p}){mark}")

    hr("结论")
    if writable:
        print("  可写特征:")
        for su, c, resp in writable:
            print(f"    {c.uuid}   service={su}  response={resp}")
    else:
        print("  没有可写特征。")
    if notify:
        print("  通知特征:")
        for su, c in notify:
            print(f"    {c.uuid}")
    return dev, session


async def cmd_print(text=None):
    dev, session = await cmd_dump()
    if dev is None:
        return
    hr("查找可写特征并发送数据")
    ch, resp, svcs = await find_writable(dev)
    if ch is None:
        print("  [X] 没有可写特征，无法打印。")
        return
    print(f"  使用特征: {ch.uuid}  response={resp}")

    if text is None:
        data = build_test_page()
    else:
        data = b"\x1b@" + b"\x1b!\x00" + (text + "\n\n\n").encode("gb18030", "replace")

    print(f"  数据 {len(data)} 字节，分块发送...")
    chunk = 180
    ok = 0
    for i in range(0, len(data), chunk):
        part = data[i:i + chunk]
        try:
            res = await ch.write_value_with_result_async(to_buffer(part))
            st = int(res.status) if res is not None else -1
            if st != 0:
                print(f"    [警告] 块 {i//chunk} 状态={st} (0=成功)")
            else:
                ok += 1
        except Exception as e:
            print(f"    [错误] 块 {i//chunk} 写入异常:")
            err(e)
            break
        await asyncio.sleep(0.02)
    print(f"  完成: {ok} 个块成功发送。")
    if session:
        try:
            session.maintain_connection = False
        except Exception:
            pass


async def cmd_watch(seconds=30):
    hr(f"监视连接状态 {seconds}s")
    dev = await get_device()
    if dev is None:
        return
    for i in range(seconds):
        try:
            st = int(dev.connection_status)
        except Exception:
            st = -1
        bar = "#" * (i % 20)
        print(f"  [{i:02d}s] connection_status={st} {bar}")
        await asyncio.sleep(1.0)


async def cmd_unpair():
    hr("解除配对 (让 bleak 等标准工具能连接)")
    dev = await get_device()
    if dev is None:
        return
    p = dev.device_information.pairing
    print(f"  当前 已配对={p.is_paired}")
    try:
        r = await p.unpair_async()
        print(f"  unpair_async -> {r}")
        print("  [OK] 已解除配对。现在 Windows 不再占用连接，bleak 可以直连。")
    except Exception as e:
        print("  解除配对失败:")
        err(e)


async def cmd_pair():
    hr("重新配对")
    dev = await get_device()
    if dev is None:
        return
    p = dev.device_information.pairing
    print(f"  当前 已配对={p.is_paired} 可配对={p.can_pair}")
    if p.is_paired:
        print("  已经是配对状态。")
        return
    try:
        from winrt.windows.devices.enumeration import DevicePairingKinds
        r = await p.pair_async()
        print(f"  pair_async -> status={int(r.status)}")
    except Exception as e:
        print("  配对失败:")
        err(e)


def build_test_page():
    ESC, GS = b"\x1b", b"\x1d"
    d = bytearray()
    d += ESC + b"@"
    d += ESC + b"a\x01"
    d += ESC + b"!\x30"
    d += "MPT-III\n".encode("gb18030")
    d += ESC + b"!\x00"
    d += "Windows WinRT BLE\n".encode("gb18030")
    d += b"-" * 32 + b"\n"
    d += ESC + b"a\x00"
    d += "Time : ".encode() + time.strftime("%Y-%m-%d %H:%M:%S").encode() + b"\n"
    d += "Stack: WinRT GattSession\n".encode()
    d += b"\n"
    d += ESC + b"a\x01"
    d += "Hello nya~ (=^w^=)\n".encode("gb18030")
    d += b"\n\n\n"
    d += GS + b"V\x42\x00"
    return bytes(d)


async def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "dump"
    print("=" * 70)
    print("  MPT-III  BLE 打印机 (WinRT 原生栈)")
    print("=" * 70)
    if cmd == "dump":
        await cmd_dump()
    elif cmd == "print":
        t = None
        if "--text" in sys.argv:
            i = sys.argv.index("--text")
            t = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
        await cmd_print(t)
    elif cmd == "watch":
        await cmd_watch()
    elif cmd == "unpair":
        await cmd_unpair()
    elif cmd == "pair":
        await cmd_pair()
    else:
        print(__doc__)


if __name__ == "__main__":
    asyncio.run(main())

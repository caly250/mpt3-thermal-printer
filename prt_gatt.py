# -*- coding: utf-8 -*-
"""
prt_gatt.py -- MPT-III BLE 打印机 GATT 深度枚举 + 打印测试

用法:
  python prt_gatt.py dump  [地址]        # 详细枚举 GATT（带重试+完整报错）
  python prt_gatt.py test  [地址]        # 发一张 ESC/POS 测试页
  python prt_gatt.py scan                # 快速找 MPT-III
  python prt_gatt.py winrt               # 用 WinRT 原生栈枚举（排除 bleak 因素）

默认地址 00:00:00:00:00:00
"""
import asyncio
import sys
import time
import traceback

DEFAULT_ADDR = "00:00:00:00:00:00"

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
    """打印异常的全部信息（bleak 有些异常 str() 是空的）"""
    print(f"    类型: {type(e).__module__}.{type(e).__name__}")
    m = str(e)
    print(f"    str(): {m!r}")
    if getattr(e, "args", None):
        print(f"    args : {e.args!r}")
    for attr in ("winerror", "errno", "hresult", "message"):
        v = getattr(e, attr, None)
        if v is not None:
            print(f"    {attr}: {v!r}")
    tb = traceback.format_exc()
    if tb and "NoneType: None" not in tb:
        print("    --- traceback ---")
        for line in tb.rstrip().splitlines()[-8:]:
            print("    " + line)


# ================================================================ 扫描
async def scan(timeout=8.0):
    from bleak import BleakScanner
    print(f"  扫描 {timeout:.0f}s ...")
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    hits = []
    for addr, (dev, adv) in found.items():
        name = dev.name or adv.local_name or ""
        uuids = [str(u).lower() for u in (getattr(adv, "service_uuids", None) or [])]
        rec = {
            "address": addr, "name": name,
            "rssi": getattr(adv, "rssi", None),
            "uuids": uuids,
            "mfg": {str(k): v.hex() for k, v in (adv.manufacturer_data or {}).items()},
        }
        if name.upper().startswith("MPT") or "18f0" in uuids or any("e7810a71" in u for u in uuids):
            hits.append(rec)
    if not hits:
        print("  未找到 MPT-III（列出全部以便排查）:")
        for addr, (dev, adv) in found.items():
            print(f"    {addr}  {dev.name or '(无名)'}  rssi={getattr(adv,'rssi',None)}")
        return None
    for h in hits:
        print(f"  ★ {h['address']}  {h['name']}  rssi={h['rssi']}")
        print(f"      服务: {h['uuids']}")
        print(f"      厂商数据: {h['mfg']}")
    return hits[0]["address"]


# ================================================================ 连接（多策略）
async def connect_with_retry(address, tries=4):
    from bleak import BleakClient, BleakScanner

    last = None
    for i in range(1, tries + 1):
        print(f"  --- 尝试 {i}/{tries} 连接 {address} ---")
        try:
            dev = await BleakScanner.find_device_by_address(address, timeout=12.0)
            if dev is None:
                print("      未在扫描中定位到设备，直接用地址连接...")
                target = address
            else:
                print(f"      已定位: {dev.name} rssi={getattr(dev,'rssi',None)}")
                target = dev
            client = BleakClient(target, timeout=25.0)
            await client.connect()
            print(f"      [OK] 已连接: {client.is_connected}")
            return client
        except Exception as e:
            print("      [失败]")
            err(e)
            last = e
            await asyncio.sleep(2.0)
    print("  所有尝试均失败。")
    return None


# ================================================================ GATT 枚举
async def dump(address):
    hr(f"GATT 枚举: {address}")
    client = await connect_with_retry(address)
    if client is None:
        print("\n  [!] 无法连接。可能原因:")
        print("      1) Windows 已占用该 BLE 连接 -> 到 设置>蓝牙和其他设备 里先【删除设备】再试")
        print("      2) 打印机已被手机 APP 连着 -> 断开手机 APP")
        print("      3) 打印机休眠 -> 按一下走纸键唤醒")
        return None
    try:
        hr("服务与特征")
        writable = []
        notify = []
        for svc in client.services:
            print(f"\n  [服务] {svc.uuid}   {svc.description or ''}")
            for ch in svc.characteristics:
                p = ",".join(ch.properties)
                tag = ""
                if "write" in ch.properties or "write-without-response" in ch.properties:
                    tag += "  <<< 可写"
                    writable.append((svc.uuid, ch.uuid, ch.properties))
                if "notify" in ch.properties or "indicate" in ch.properties:
                    tag += "  <<< 通知"
                    notify.append((svc.uuid, ch.uuid, ch.properties))
                print(f"      [特征] {ch.uuid}")
                print(f"              属性: {p}{tag}")
                for d in getattr(ch, "descriptors", []):
                    print(f"              [描述符] {d.uuid}")
        hr("结论")
        if writable:
            print("  可写特征（发送 ESC/POS 数据用这些）:")
            for s, c, p in writable:
                print(f"    {c}   (服务 {s}, {','.join(p)})")
            print("\n  推荐首选: 00002af1-0000-1000-8000-00805f9b34fb 或 e7810a72-...")
        else:
            print("  未发现可写特征！")
        if notify:
            print("\n  通知特征（读回打印机状态）:")
            for s, c, p in notify:
                print(f"    {c}")
        return client
    except Exception as e:
        print("  [!] 枚举过程中出错:")
        err(e)
        try:
            await client.disconnect()
        except Exception:
            pass
        return None


# ================================================================ ESC/POS
def build_test_page():
    ESC, GS = b"\x1b", b"\x1d"
    d = bytearray()
    d += ESC + b"@"                    # 初始化
    d += ESC + b"a\x01"                # 居中
    d += ESC + b"!\x30"                # 双倍宽高
    d += "MPT-III\n".encode("gb18030")
    d += ESC + b"!\x00"                # 恢复正常
    d += "Python BLE Test\n".encode("gb18030")
    d += b"-" * 32 + b"\n"
    d += ESC + b"a\x00"                # 左对齐
    d += "Time: ".encode() + time.strftime("%Y-%m-%d %H:%M:%S").encode() + b"\n"
    d += "Link: BLE GATT\n".encode()
    d += b"\n" + ESC + b"a\x01"
    d += "Hello nya~ (=^w^=)\n".encode("gb18030")
    d += b"\n\n\n"
    d += GS + b"V\x42\x00"             # 切纸(全切)
    return bytes(d)


async def test_print(address, chunk=180):
    hr(f"打印测试页: {address}")
    client = await dump(address)
    if client is None:
        return
    try:
        # 挑一个可写特征
        write_ch = None
        write_resp = True
        prefer = ["00002af1-0000-1000-8000-00805f9b34fb",
                  "e7810a72-73ae-499d-8c15-faa9aef0c3f2"]
        cands = []
        for svc in client.services:
            for ch in svc.characteristics:
                if "write" in ch.properties or "write-without-response" in ch.properties:
                    cands.append(ch)
        for p in prefer:
            for ch in cands:
                if str(ch.uuid).lower() == p:
                    write_ch = ch
                    break
            if write_ch:
                break
        if write_ch is None and cands:
            write_ch = cands[0]
        if write_ch is None:
            print("  [!] 没有可写特征，无法打印")
            return

        if "write-without-response" in write_ch.properties and "write" not in write_ch.properties:
            write_resp = False
        print(f"\n  使用特征: {write_ch.uuid}  (response={write_resp})")

        data = build_test_page()
        print(f"  数据长度: {len(data)} 字节，分 {chunk} 字节/包发送...")
        for i in range(0, len(data), chunk):
            await client.write_gatt_char(write_ch, data[i:i + chunk], response=write_resp)
            await asyncio.sleep(0.02)
        print("  [OK] 数据已全部发送！看看打印机出纸了吗喵~")
        await asyncio.sleep(1.0)
    except Exception as e:
        print("  [!] 打印失败:")
        err(e)
    finally:
        try:
            await client.disconnect()
            print("  已断开连接。")
        except Exception:
            pass


# ================================================================ WinRT 原生
async def winrt_dump(address):
    hr(f"WinRT 原生栈枚举: {address}")
    try:
        from winrt.windows.devices.bluetooth import BluetoothLEDevice
        from winrt.windows.devices.enumeration import DeviceInformation
    except ImportError as e:
        print("  [!] winrt 不可用:")
        err(e)
        return
    try:
        dev = await BluetoothLEDevice.from_bluetooth_address_async(
            int(address.replace(":", ""), 16))
        if dev is None:
            print("  [!] from_bluetooth_address_async 返回 None")
            return
        print(f"  设备: {dev.name}  连接状态: {dev.connection_status}")
        print(f"  已配对: {dev.device_information.pairing.is_paired}")
        print(f"  可配对: {dev.device_information.pairing.can_pair}")
        print(f"  DeviceId: {dev.device_id}")
        hr("GATT 服务 (WinRT)")
        res = await dev.get_gatt_services_async()
        for s in res.services:
            print(f"\n  [服务] {s.uuid}")
            try:
                cr = await s.get_characteristics_async()
                for c in cr.characteristics:
                    print(f"      [特征] {c.uuid}  属性={c.characteristic_properties}")
            except Exception as e:
                print(f"      枚举特征失败: {e}")
    except Exception as e:
        print("  [!] WinRT 枚举失败:")
        err(e)


# ================================================================ main
async def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "dump"
    addr = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_ADDR

    print("=" * 70)
    print("  MPT-III BLE 打印机工具")
    print("=" * 70)

    if cmd == "scan":
        a = await scan(10.0)
        if a:
            print(f"\n  找到打印机: {a}")
    elif cmd == "dump":
        c = await dump(addr)
        if c:
            try:
                await c.disconnect()
            except Exception:
                pass
    elif cmd == "test":
        await test_print(addr)
    elif cmd == "winrt":
        await winrt_dump(addr)
    else:
        print(f"未知命令: {cmd}")
        print(__doc__)


if __name__ == "__main__":
    asyncio.run(main())

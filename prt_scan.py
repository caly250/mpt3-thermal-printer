# -*- coding: utf-8 -*-
"""
prt_scan.py  --  便携热敏打印机 (MPT-III / ESC-POS) 连接侦察工具

用法:
  python prt_scan.py                 # 全量扫描: BLE + 经典蓝牙 + 串口
  python prt_scan.py --ble-only
  python prt_scan.py --classic-only
  python prt_scan.py gatt <BLE地址>   # 枚举该设备的 GATT 服务/特征
  python prt_scan.py probe COM3       # 往串口发 ESC/POS 自检
  python prt_scan.py json             # 输出 JSON (供程序调用)

依赖: bleak (BLE), winrt-* (经典蓝牙), pyserial (串口)
"""
import argparse
import asyncio
import json
import re
import sys
import time

# ---------------------------------------------------------------- console utf8
def _fix_console():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

_fix_console()

# 疑似打印机的关键词 (用于高亮)
PRINTER_HINTS = re.compile(
    r"MPT|PRT|HPRT|PRINTER|PRT-|THERMAL|POS|RECEIPT|LABEL|BTP|XP-|GP-|"
    r"宸芯|鹭岛|热敏|打印|LX|SPP|BLUETOOTH PRINTER|RPP|HM-|ZK-",
    re.IGNORECASE,
)


def hr(title):
    print()
    print("=" * 68)
    print("## " + title)
    print("=" * 68)


def safe(v):
    try:
        return str(v)
    except Exception:
        return "<unprintable>"


# ============================================================ 1. BLE (低功耗)
async def scan_ble(timeout=8.0):
    """用 bleak 扫描 BLE 广播。返回 list[dict]"""
    out = []
    try:
        from bleak import BleakScanner
    except ImportError:
        print("  [!] 未安装 bleak，跳过 BLE 扫描 (pip install bleak)")
        return out

    print(f"  BLE 扫描中... {timeout:.0f}s  (请确保打印机已开机且在配对/广播状态)")
    try:
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    except TypeError:
        # 老版本 bleak 无 return_adv
        devs = await BleakScanner.discover(timeout=timeout)
        for d in devs:
            out.append({"address": d.address, "name": d.name or "", "rssi": getattr(d, "rssi", None),
                        "services": [], "manufacturer": {}, "source": "ble"})
        return out
    except Exception as e:
        print(f"  [!] BLE 扫描失败: {safe(e)}")
        return out

    for addr, (dev, adv) in found.items():
        uuids = [str(u) for u in (getattr(adv, "service_uuids", None) or [])]
        mfg = {}
        try:
            for k, v in (adv.manufacturer_data or {}).items():
                mfg[str(k)] = v.hex()
        except Exception:
            pass
        out.append({
            "address": addr,
            "name": (dev.name or adv.local_name or ""),
            "rssi": getattr(adv, "rssi", None) if getattr(adv, "rssi", None) is not None else getattr(dev, "rssi", None),
            "services": uuids,
            "manufacturer": mfg,
            "source": "ble",
        })
    out.sort(key=lambda x: (x["rssi"] is None, -(x["rssi"] or -999)))
    return out


def print_ble(devs):
    if not devs:
        print("  (未发现任何 BLE 广播设备)")
        print("  -> 说明打印机当前没有 BLE 广播，或它用的是【经典蓝牙 SPP】")
        return
    print(f"  共发现 {len(devs)} 个 BLE 设备:\n")
    print("  {:<3} {:<38} {:<22} {:>5}  {}".format("#", "地址", "名称", "RSSI", "广播服务"))
    print("  " + "-" * 100)
    for i, d in enumerate(devs, 1):
        hit = "  <<< 疑似打印机" if PRINTER_HINTS.search(d["name"] or "") else ""
        svc = ",".join(s[:8] for s in d["services"][:4]) or "-"
        print("  {:<3} {:<38} {:<22} {:>5}  {}{}".format(
            i, d["address"], (d["name"] or "(无名)")[:22], d["rssi"] if d["rssi"] is not None else "-", svc, hit))


# ============================================================ 2. 经典蓝牙
async def scan_classic(timeout=14.0):
    """用 WinRT DeviceWatcher 做经典蓝牙查询 —— 与 Windows'添加设备'同一底层栈"""
    out = []
    try:
        from winrt.windows.devices.enumeration import DeviceInformation
        from winrt.windows.devices.bluetooth import BluetoothDevice
    except ImportError as e:
        print(f"  [!] winrt 不可用，跳过经典蓝牙扫描: {safe(e)}")
        return out

    loop = asyncio.get_running_loop()
    try:
        selector = BluetoothDevice.get_device_selector()
    except Exception:
        try:
            selector = BluetoothDevice.get_device_selector_from_pairing_state(False)
        except Exception as e:
            print(f"  [!] 无法构造蓝牙选择器: {safe(e)}")
            return out

    print(f"  经典蓝牙查询中... {timeout:.0f}s")
    try:
        watcher = DeviceInformation.create_watcher(selector)
    except Exception as e:
        print(f"  [!] 创建 DeviceWatcher 失败: {safe(e)}")
        return out

    seen = {}

    def _add(args):
        try:
            name = args.name or ""
            props = {}
            try:
                for k in args.properties:
                    try:
                        props[str(k)] = safe(args.properties[k])
                    except Exception:
                        pass
            except Exception:
                pass
            addr = props.get("System.Devices.Aep.DeviceAddress", "") or props.get("System.Devices.Aep.Bluetooth.Address", "")
            cod = props.get("System.Devices.Aep.Bluetooth.Cod", "")
            paired = props.get("System.Devices.Aep.IsPaired", "")
            connected = props.get("System.Devices.Aep.IsConnected", "")
            seen[args.id] = {
                "id": args.id, "name": name, "address": addr,
                "class_of_device": cod, "paired": paired, "connected": connected,
                "kind": safe(getattr(args, "kind", "")),
                "source": "classic",
            }
        except Exception:
            pass

    try:
        watcher.add_added(_add)
        watcher.add_updated(_add)
    except Exception as e:
        print(f"  [!] 注册事件失败: {safe(e)}")
        return out

    try:
        watcher.start()
    except Exception as e:
        print(f"  [!] 启动查询失败: {safe(e)}")
        return out

    await asyncio.sleep(timeout)
    try:
        watcher.stop()
    except Exception:
        pass

    out = list(seen.values())
    out.sort(key=lambda x: (not PRINTER_HINTS.search(x["name"] or ""), x["name"] or "zzz"))
    return out


def print_classic(devs):
    if not devs:
        print("  (经典蓝牙查询未发现任何设备)")
        return
    print(f"  共发现 {len(devs)} 个蓝牙设备:\n")
    print("  {:<3} {:<20} {:<16} {:<8} {:<8} {}".format("#", "名称", "地址", "已配对", "已连接", "COD"))
    print("  " + "-" * 100)
    for i, d in enumerate(devs, 1):
        hit = "  <<< 疑似打印机" if PRINTER_HINTS.search(d["name"] or "") else ""
        print("  {:<3} {:<20} {:<16} {:<8} {:<8} {}{}".format(
            i, (d["name"] or "(无名)")[:20], d["address"] or "-",
            safe(d["paired"])[:6], safe(d["connected"])[:6], d["class_of_device"] or "-", hit))


# ============================================================ 3. 串口
def scan_ports():
    out = []
    try:
        from serial.tools import list_ports
        for p in list_ports.comports():
            out.append({
                "device": p.device, "description": p.description or "",
                "hwid": p.hwid or "", "vid": p.vid, "pid": p.pid,
                "manufacturer": p.manufacturer or "",
            })
    except ImportError:
        try:
            import serial
            out = [{"device": d, "description": "", "hwid": ""} for d in serial.tools.list_ports.comports()]
        except Exception:
            pass
    return out


def print_ports(ports):
    if not ports:
        print("  (无串口)")
        return
    for p in ports:
        bt = "  <<< 蓝牙 SPP 虚拟串口" if ("BTHENUM" in p["hwid"].upper() or "蓝牙" in p["description"]) else ""
        print("  {:<8} {:<34} {}{}".format(p["device"], p["description"][:34], p["hwid"][:60], bt))


# ============================================================ 4. GATT 枚举
async def gatt_dump(address, timeout=20.0):
    try:
        from bleak import BleakClient
    except ImportError:
        print("  [!] 需要 bleak")
        return
    print(f"  连接 {address} ...")
    try:
        async with BleakClient(address, timeout=timeout) as client:
            print(f"  已连接: {client.is_connected}")
            for svc in client.services:
                print(f"\n  [服务] {svc.uuid}  {svc.description or ''}")
                for ch in svc.characteristics:
                    props = ",".join(ch.properties)
                    mark = "   <== 可写入!" if ("write" in ch.properties or "write-without-response" in ch.properties) else ""
                    print(f"      [特征] {ch.uuid}  ({props}){mark}")
                    if "notify" in ch.properties or "indicate" in ch.properties:
                        print(f"              ^ 支持通知")
    except Exception as e:
        print(f"  [!] 连接/枚举失败: {safe(e)}")


# ============================================================ 5. 串口自检
def probe_serial(port, baud=9600):
    import serial
    print(f"  打开 {port} @ {baud} ...")
    try:
        with serial.Serial(port, baud, timeout=1.0, write_timeout=2.0) as sp:
            init = b"\x1b\x40"                      # ESC @  初始化
            txt = "\n  *** PRT SCAN TEST ***\n\n".encode("ascii", "replace")
            sp.write(init + txt + b"\n\n\n")
            sp.flush()
            time.sleep(0.3)
            print("  [OK] 已发送 ESC/POS 自检数据")
    except Exception as e:
        print(f"  [!] 失败: {safe(e)}")


# ============================================================ main
async def main():
    ap = argparse.ArgumentParser(description="MPT-III / ESC-POS 打印机侦察工具")
    ap.add_argument("cmd", nargs="?", default="scan",
                    choices=["scan", "gatt", "probe", "json"])
    ap.add_argument("arg", nargs="?", help="gatt 用 BLE 地址 / probe 用 COM 口")
    ap.add_argument("--ble-only", action="store_true")
    ap.add_argument("--classic-only", action="store_true")
    ap.add_argument("--timeout", type=float, default=8.0)
    ap.add_argument("--baud", type=int, default=9600)
    args = ap.parse_args()

    print("=" * 68)
    print("  MPT-III / ESC-POS 打印机连接侦察")
    print("  " + time.strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 68)

    if args.cmd == "gatt":
        if not args.arg:
            print("用法: python prt_scan.py gatt <BLE地址>")
            return
        hr("GATT 服务枚举")
        await gatt_dump(args.arg)
        return

    if args.cmd == "probe":
        if not args.arg:
            print("用法: python prt_scan.py probe COM3")
            return
        hr("串口 ESC/POS 自检")
        probe_serial(args.arg, args.baud)
        return

    ble, classic, ports = [], [], []

    if not args.classic_only:
        hr("1. BLE (低功耗蓝牙) 广播扫描")
        ble = await scan_ble(args.timeout)
        print_ble(ble)

    if not args.ble_only:
        hr("2. 经典蓝牙查询 (Windows '添加设备' 同款底层)")
        classic = await scan_classic(max(args.timeout + 6, 14.0))
        print_classic(classic)

    hr("3. 串口 / 蓝牙虚拟串口")
    ports = scan_ports()
    print_ports(ports)

    hr("4. 结论")
    if ble:
        print(f"  BLE 设备 {len(ble)} 个。若打印机在其中 -> 它是 BLE 设备，")
        print(f"  请用:  python prt_scan.py gatt <它的地址>   来枚举可写特征。")
    if classic:
        print(f"  经典蓝牙设备 {len(classic)} 个。")
    if not ble and not classic:
        print("  两种扫描都没发现设备。")
        print("  -> 请确认: ①打印机已开机 ②进入了配对/广播模式(通常长按 FEED 键到指示灯闪烁)")
        print("  -> 若仍无: 该机型可能需要厂商 APP 才能激活蓝牙 (BLE 私有配对)")

    if args.cmd == "json":
        print()
        print(json.dumps({"ble": ble, "classic": classic, "ports": ports},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n中断")

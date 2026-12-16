# -*- coding: utf-8 -*-
"""
mpt3d.py -- MPT-III 打印守护进程 (常驻连接)

为什么需要它:
  实测发现 BLE【连接建立】耗时 1~7 秒，而【数据传输】只要几毫秒。
  每次打印都重新连接 = 99% 的时间浪费在握手上。

  本守护进程常驻保持 BLE 连接，打印任务走本地 socket 投递，
  单次打印从 ~5 秒降到 ~10 毫秒。

架构:
   你的程序 --(本地 TCP 127.0.0.1:9527)--> mpt3d 守护进程 --(BLE)--> 打印机

用法:
  python mpt3d.py serve                 前台启动守护进程
  python mpt3d.py send "要打印的文字"     投递一个任务
  python mpt3d.py send --file x.bin      投递二进制 ESC/POS 数据
  python mpt3d.py ping                   检查守护进程是否活着
  python mpt3d.py stat                   查看运行统计

Python 代码里这样用:
    import mpt3d
    mpt3d.print_text("你好喵~")
    mpt3d.print_bytes(b"\\x1b@...")
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mpt3 import BlePrinter, Pos, DEFAULT_ADDR, test_page, receipt_page  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HOST = "127.0.0.1"
PORT = 9527
MAGIC = b"MPT3"

# 协议: MAGIC(4) + 长度(4, big-endian) + 载荷
# 特殊指令: 载荷以 b"\x00CMD" 开头 -> JSON 命令
#   正常打印: 载荷就是裸 ESC/POS 字节


# ==================================================================== 服务端
class PrintDaemon:
    def __init__(self, addr=DEFAULT_ADDR, chunk=100, response=True, dry=False):
        self.addr = addr
        self.chunk = chunk
        self.response = response
        self.dry = dry            # True = 干跑: 不连打印机、不发送，只验证协议与分块
        self.printer: BlePrinter | None = None
        self.server: asyncio.AbstractServer | None = None
        self.lock = asyncio.Lock()          # 串行化打印，避免交错
        self.stats = {
            "started": time.time(),
            "jobs": 0, "bytes": 0, "errors": 0,
            "reconnects": 0,
            "last_job": None,
            "total_print_ms": 0.0,
        }
        self._stop = False

    # ------------------------------------------------ 连接管理
    async def ensure_connected(self) -> bool:
        if self.dry:
            return True
        if self.printer and self.printer.client and self.printer.client.is_connected:
            return True
        if self.printer:
            try:
                await self.printer.disconnect()
            except Exception:
                pass
        self.log("连接打印机...")
        t0 = time.perf_counter()
        p = BlePrinter(self.addr, chunk=self.chunk,
                       response=self.response, verbose=False)
        ok = await p.connect(retries=3)
        dt = time.perf_counter() - t0
        if ok:
            self.printer = p
            self.stats["reconnects"] += 1
            self.log(f"已连接 (耗时 {dt:.2f}s)")
            return True
        self.log(f"连接失败 (耗时 {dt:.2f}s)")
        return False

    async def keepalive(self):
        """后台保活: 定期确认链路还在"""
        while not self._stop:
            await asyncio.sleep(10.0)
            try:
                if self.printer and self.printer.client:
                    if not self.printer.client.is_connected:
                        self.log("链路已断，准备重连")
                        self.printer = None
            except Exception:
                self.printer = None

    # ------------------------------------------------ 打印
    async def do_print(self, data: bytes) -> tuple[bool, str, float]:
        async with self.lock:
            t0 = time.perf_counter()
            if self.dry:
                # 干跑: 只做分块与统计，绝不接触打印机
                dt = (time.perf_counter() - t0) * 1000
                self.stats["jobs"] += 1
                self.stats["bytes"] += len(data)
                self.stats["last_job"] = time.strftime("%H:%M:%S")
                self.stats["total_print_ms"] += dt
                npkt = (len(data) + self.chunk - 1) // self.chunk
                self.log(f"[DRY-RUN] 收到 {len(data)} 字节 -> 会分成 {npkt} 包 "
                         f"(未发送到打印机)")
                return True, f"dry-run ok ({len(data)}B/{npkt}pkt)", dt
            if not await self.ensure_connected():
                self.stats["errors"] += 1
                return False, "无法连接打印机", 0.0
            try:
                await self.printer.send(data, flow=True)
                dt = (time.perf_counter() - t0) * 1000
                self.stats["jobs"] += 1
                self.stats["bytes"] += len(data)
                self.stats["last_job"] = time.strftime("%H:%M:%S")
                self.stats["total_print_ms"] += dt
                self.log(f"打印 {len(data)} 字节，耗时 {dt:.0f} ms")
                return True, f"ok ({dt:.0f} ms)", dt
            except Exception as e:
                self.stats["errors"] += 1
                # 链路可能已坏，下次重连
                self.printer = None
                self.log(f"打印失败: {type(e).__name__}: {e}")
                return False, f"{type(e).__name__}: {e}", 0.0

    def log(self, *a):
        print(f"[{time.strftime('%H:%M:%S')}] " + " ".join(str(x) for x in a), flush=True)

    # ------------------------------------------------ 网络服务
    async def handle(self, reader: asyncio.StreamReader,
                     writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        try:
            hdr = await asyncio.wait_for(reader.readexactly(4), timeout=10)
            if hdr != MAGIC:
                writer.write(b"ERR bad magic")
                await writer.drain()
                return
            raw = await asyncio.wait_for(reader.readexactly(4), timeout=10)
            (n,) = struct.unpack(">I", raw)
            if n > 8 * 1024 * 1024:
                writer.write(b"ERR payload too large")
                await writer.drain()
                return
            payload = await asyncio.wait_for(reader.readexactly(n), timeout=60) if n else b""

            # --- 控制指令
            if payload.startswith(b"\x00CMD"):
                cmd = json.loads(payload[4:].decode("utf-8"))
                op = cmd.get("op")
                if op == "ping":
                    resp = {"ok": True, "alive": True}
                elif op == "stat":
                    s = dict(self.stats)
                    s["uptime_s"] = round(time.time() - s["started"], 1)
                    s["connected"] = bool(self.printer and self.printer.client
                                          and self.printer.client.is_connected)
                    resp = {"ok": True, "stats": s}
                elif op == "test":
                    ok, msg, ms = await self.do_print(test_page())
                    resp = {"ok": ok, "msg": msg}
                elif op == "receipt":
                    ok, msg, ms = await self.do_print(receipt_page())
                    resp = {"ok": ok, "msg": msg}
                elif op == "text":
                    d = Pos().init().align("left").line(cmd.get("text", ""))\
                        .feed(3).cut().build()
                    ok, msg, ms = await self.do_print(d)
                    resp = {"ok": ok, "msg": msg}
                elif op == "qr":
                    d = Pos().init().align("center")\
                        .qr(cmd.get("text", ""), module=6).feed(3).cut().build()
                    ok, msg, ms = await self.do_print(d)
                    resp = {"ok": ok, "msg": msg}
                elif op == "reconnect":
                    self.printer = None
                    ok = await self.ensure_connected()
                    resp = {"ok": ok}
                elif op == "quit":
                    resp = {"ok": True}
                    self._stop = True
                    # 真正关掉监听（否则 quit 只是停了保活，服务还在跑）
                    if self.server is not None:
                        self.server.close()
                else:
                    resp = {"ok": False, "msg": f"未知指令 {op}"}
                body = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                writer.write(b"OK" + struct.pack(">I", len(body)) + body)
                await writer.drain()
            else:
                # --- 裸 ESC/POS 数据
                ok, msg, ms = await self.do_print(payload)
                body = json.dumps({"ok": ok, "msg": msg, "bytes": len(payload)},
                                  ensure_ascii=False).encode("utf-8")
                writer.write(b"OK" + struct.pack(">I", len(body)) + body)
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        except Exception as e:
            self.log(f"连接处理异常: {type(e).__name__}: {e}")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def run(self):
        print("=" * 70)
        print("  MPT-III 打印守护进程" + ("   [干跑模式 DRY-RUN]" if self.dry else ""))
        print(f"  监听   : {HOST}:{PORT}")
        print(f"  打印机 : {self.addr}")
        print(f"  分块   : {self.chunk} 字节, "
              f"{'带响应' if self.response else '无响应'}")
        if self.dry:
            print("  ⚠ 干跑模式: 不会连接打印机，也不会出纸")
        print("=" * 70)
        if not self.dry:
            await self.ensure_connected()
        ka = asyncio.create_task(self.keepalive())
        server = await asyncio.start_server(self.handle, HOST, PORT)
        self.server = server
        self.log(f"就绪。等待打印任务 (Ctrl+C 退出)")
        try:
            async with server:
                await server.serve_forever()
        except asyncio.CancelledError:
            pass
        finally:
            self._stop = True
            ka.cancel()
            if self.printer:
                await self.printer.disconnect()
            self.log("已退出")


# ==================================================================== 客户端
def _send(payload: bytes, timeout=90) -> dict:
    with socket.create_connection((HOST, PORT), timeout=timeout) as s:
        s.sendall(MAGIC + struct.pack(">I", len(payload)) + payload)
        # 读响应
        hdr = s.recv(2)
        if hdr != b"OK":
            raise RuntimeError(f"守护进程返回异常: {hdr!r}")
        raw = b""
        while len(raw) < 4:
            chunk = s.recv(4 - len(raw))
            if not chunk:
                raise RuntimeError("响应被截断")
            raw += chunk
        (n,) = struct.unpack(">I", raw)
        body = b""
        while len(body) < n:
            chunk = s.recv(n - len(body))
            if not chunk:
                break
            body += chunk
        return json.loads(body.decode("utf-8"))


def cmd(payload: bytes) -> dict:
    return _send(b"\x00CMD" + json.dumps(payload, ensure_ascii=False).encode("utf-8"))


# ---- 供其他 Python 程序调用的简洁 API
def print_bytes(data: bytes, timeout=90) -> bool:
    """把裸 ESC/POS 字节交给守护进程打印"""
    r = _send(bytes(data), timeout=timeout)
    return bool(r.get("ok"))


def print_text(text: str) -> bool:
    return bool(cmd({"op": "text", "text": text}).get("ok"))


def print_qr(text: str) -> bool:
    return bool(cmd({"op": "qr", "text": text}).get("ok"))


def print_test() -> bool:
    return bool(cmd({"op": "test"}).get("ok"))


def ping() -> bool:
    try:
        return bool(cmd({"op": "ping"}).get("alive"))
    except Exception:
        return False


def stat() -> dict:
    return cmd({"op": "stat"}).get("stats", {})


# ==================================================================== CLI
def main():
    ap = argparse.ArgumentParser(description="MPT-III 打印守护进程 / 客户端")
    ap.add_argument("cmd", nargs="?", default="serve",
                    choices=["serve", "send", "ping", "stat", "test",
                             "receipt", "qr", "reconnect", "quit", "bench"])
    ap.add_argument("arg", nargs="?", help="文字内容 / 文件路径")
    ap.add_argument("--file", help="从文件读取 ESC/POS 字节")
    ap.add_argument("--addr", default=DEFAULT_ADDR)
    ap.add_argument("--chunk", type=int, default=512)
    ap.add_argument("--response", action="store_true", default=False)
    ap.add_argument("--dry", action="store_true",
                    help="干跑模式: 不连打印机、不出纸，仅验证协议与分块")
    a = ap.parse_args()

    if a.cmd == "serve":
        d = PrintDaemon(a.addr, a.chunk, a.response, dry=a.dry)
        try:
            asyncio.run(d.run())
        except KeyboardInterrupt:
            print("\n已停止")
        return

    # ---------------- 客户端命令
    try:
        if a.cmd == "ping":
            print("守护进程存活" if ping() else "守护进程未运行")
        elif a.cmd == "stat":
            s = stat()
            if not s:
                print("守护进程未运行")
            else:
                print("=" * 50)
                print("  守护进程统计")
                print("=" * 50)
                print(f"  运行时长   : {s.get('uptime_s', 0):.0f} s")
                print(f"  已连接     : {s.get('connected')}")
                print(f"  任务数     : {s.get('jobs')}")
                print(f"  累计字节   : {s.get('bytes')}")
                print(f"  错误数     : {s.get('errors')}")
                print(f"  重连次数   : {s.get('reconnects')}")
                print(f"  最近任务   : {s.get('last_job')}")
                j = s.get('jobs', 0)
                if j:
                    print(f"  平均耗时   : {s.get('total_print_ms',0)/j:.0f} ms/次")
        elif a.cmd == "test":
            print("已提交测试页" if print_test() else "失败")
        elif a.cmd == "receipt":
            print("已提交小票" if cmd({"op": "receipt"}).get("ok") else "失败")
        elif a.cmd == "qr":
            print("已提交二维码" if print_qr(a.arg or "hello") else "失败")
        elif a.cmd == "reconnect":
            print("已重连" if cmd({"op": "reconnect"}).get("ok") else "重连失败")
        elif a.cmd == "quit":
            cmd({"op": "quit"})
            print("已通知守护进程退出")
        elif a.cmd == "send":
            if a.file:
                with open(a.file, "rb") as f:
                    data = f.read()
                print(f"从文件读入 {len(data)} 字节")
            elif a.arg:
                from mpt3 import Pos
                data = Pos().init().align("left").line(a.arg).feed(3).cut().build()
            else:
                print("用法: python mpt3d.py send \"文字\"  或  --file x.bin")
                return
            t0 = time.perf_counter()
            ok = print_bytes(data)
            dt = (time.perf_counter() - t0) * 1000
            print(f"{'成功' if ok else '失败'}  端到端 {dt:.0f} ms")
        elif a.cmd == "bench":
            # 对比: 守护进程 vs 直连
            print("对比测试: 守护进程路径 vs 每次直连")
            print("-" * 50)
            from mpt3 import Pos
            data = Pos().init().align("left").line("bench").feed(3).cut().build()
            n = 5
            t0 = time.perf_counter()
            for _ in range(n):
                print_bytes(data)
            via_daemon = (time.perf_counter() - t0) / n * 1000

            async def direct():
                from mpt3 import BlePrinter
                p = BlePrinter(verbose=False, chunk=100, response=True)
                if not await p.connect():
                    return None
                await p.send(data, flow=True)
                await p.disconnect()
                return True

            t0 = time.perf_counter()
            r = asyncio.run(direct())
            via_direct = (time.perf_counter() - t0) * 1000
            print(f"  守护进程 (常驻连接) : {via_daemon:>8.1f} ms/次")
            print(f"  每次直连           : {via_direct:>8.1f} ms/次")
            if via_daemon > 0:
                print(f"  提速               : {via_direct/via_daemon:>8.1f} x")
    except ConnectionRefusedError:
        print("连接被拒 —— 守护进程没在跑。先执行:  python mpt3d.py serve")
    except Exception as e:
        print(f"失败: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()

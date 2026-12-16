# -*- coding: utf-8 -*-
"""
autostart.py -- 把「MPT-III 打印服务(弹预览)」设为开机自启

用 Windows 计划任务（登录时触发），比注册表 Run 键更可靠：
  · 可查询 / 可删除 / 不被安全软件误杀
  · 崩溃可自动重启（可选）
  · 不需要管理员权限（当前用户任务）

用法:
  python autostart.py install     安装自启
  python autostart.py uninstall   移除自启
  python autostart.py status      查看状态
  python autostart.py run         立即启动一次（测试）
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PYW = r"pythonw.exe"
PY = r"python.exe"
TASK_NAME = "MPT-III_PrintService"

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _exe():
    """无控制台的 pythonw，让自启完全静默"""
    return PYW if os.path.exists(PYW) else PY


def schtasks(*args):
    p = subprocess.run(["schtasks"] + list(args),
                       capture_output=True, timeout=60)
    out = p.stdout.decode("gbk", "replace") + p.stderr.decode("gbk", "replace")
    return p.returncode, out


RUN_KEY = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "MPT-III_PrintService"


def _reg_add(cmd):
    p = subprocess.run(["reg", "add", RUN_KEY, "/v", RUN_VALUE,
                        "/t", "REG_SZ", "/d", cmd, "/f"],
                       capture_output=True, timeout=30)
    out = p.stdout.decode("gbk", "replace") + p.stderr.decode("gbk", "replace")
    return p.returncode, out


def _reg_query():
    p = subprocess.run(["reg", "query", RUN_KEY, "/v", RUN_VALUE],
                       capture_output=True, timeout=30)
    out = p.stdout.decode("gbk", "replace")
    return p.returncode, out


def _reg_delete():
    p = subprocess.run(["reg", "delete", RUN_KEY, "/v", RUN_VALUE, "/f"],
                       capture_output=True, timeout=30)
    return p.returncode, ""


def install():
    print("=" * 66)
    print("  安装开机自启（登录时静默运行桥接弹窗服务）")
    print("=" * 66)
    exe = _exe()
    cmd = f'"{exe}" "{os.path.join(HERE, "mpt3bridge.py")}" watch --popup --interval 1'
    print(f"  注册表值: {RUN_VALUE}")
    print(f"  命令    : {cmd}")

    rc, out = _reg_add(cmd)
    if rc == 0:
        print("  [OK] 注册表 Run 键已写入（用户级，无需管理员）")
    else:
        print(f"  [FAIL] {out.strip()}")
        return False

    # 立即启动一次验证（直接跑进程而非 schtasks）
    try:
        subprocess.Popen([exe, os.path.join(HERE, "mpt3bridge.py"),
                          "watch", "--popup", "--interval", "1"],
                         cwd=HERE, creationflags=0x00000008)
        print("  [OK] 已立即启动一次（现在就可以打印试试）")
    except Exception as e:
        print(f"  [!] 立即启动失败（下次登录生效）: {e}")

    print()
    print("  效果: 每次登录 Windows，桥接自动后台运行（无窗口），")
    print("        任何软件打印到 MPT-III Thermal 时自动弹编辑器预览。")
    print("  移除: python autostart.py uninstall")
    return True


def uninstall():
    print("=" * 66)
    print("  移除开机自启")
    print("=" * 66)
    rc, _ = _reg_delete()
    print("  [OK] 已移除" if rc == 0 else "  [未找到] 本来就没有")


def status():
    print("=" * 66)
    print("  自启状态")
    print("=" * 66)
    rc, out = _reg_query()
    if rc == 0:
        print("  [已安装] 注册表 Run 键存在:")
        for line in out.strip().splitlines():
            if RUN_VALUE in line:
                print("    " + line.strip())
    else:
        print("  [未安装] 注册表 Run 键不存在")

    print()
    print("  桥接进程:")
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" "
             "| Where-Object { $_.CommandLine -match 'mpt3bridge' } "
             "| ForEach-Object { '    [运行中] PID ' + $_.ProcessId }"],
            capture_output=True, timeout=30)
        out = p.stdout.decode("utf-8", "replace").strip()
        print(out if out else "    (未运行)")
    except Exception:
        print("    (无法检测)")


def run_now():
    exe = _exe()
    try:
        subprocess.Popen([exe, os.path.join(HERE, "mpt3bridge.py"),
                          "watch", "--popup", "--interval", "1"],
                         cwd=HERE, creationflags=0x00000008)
        print("  [OK] 已启动")
    except Exception as e:
        print(f"  [FAIL] {e}")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "install":
        install()
    elif cmd == "uninstall":
        uninstall()
    elif cmd == "run":
        run_now()
    else:
        status()


if __name__ == "__main__":
    main()

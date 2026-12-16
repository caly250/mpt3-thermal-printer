# -*- coding: utf-8 -*-
"""
install_shortcuts.py -- 创建桌面快捷方式，双击即用，不用敲代码

创建:
  1. 「MPT-III 打印编辑器」  —— 主程序（打开编辑器窗口）
  2. 「MPT-III 打印服务」    —— 后台桥接（预览模式，接住虚拟打印机任务）
  3. 「MPT-III 打印服务(自动出纸)」—— 后台桥接（真打印模式）
  4. 「MPT-III 测试页」      —— 生成一张测试页到编辑器
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PYW = r"pythonw.exe"
PY = r"python.exe"

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def desktop_dir():
    """获取真实桌面路径（兼容 OneDrive 重定向）"""
    try:
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x0010
        ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf)
        if buf.value and os.path.isdir(buf.value):
            return buf.value
    except Exception:
        pass
    d = os.path.join(os.path.expanduser("~"), "Desktop")
    return d


def make_shortcut(link_path, target, arguments, workdir, icon, desc):
    """用 PowerShell 创建 .lnk"""
    ps = f'''
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut("{link_path}")
$sc.TargetPath = "{target}"
$sc.Arguments = "{arguments}"
$sc.WorkingDirectory = "{workdir}"
$sc.IconLocation = "{icon}"
$sc.Description = "{desc}"
$sc.Save()
'''
    p = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        capture_output=True, timeout=60)
    return p.returncode == 0


def main():
    print("=" * 66)
    print("  创建桌面快捷方式")
    print("=" * 66)

    desk = desktop_dir()
    print(f"  桌面目录: {desk}")

    py = PYW if os.path.exists(PYW) else PY
    pyc = PY
    print(f"  Python  : {py}")
    print()

    icon = f"{py},0"
    items = [
        ("MPT-III 打印编辑器.lnk", py, "mpt3editor.py", HERE, icon,
         "打开 MPT-III 打印编辑器（80mm 热敏）"),
        ("MPT-III 打印服务(弹预览).lnk", pyc,
         "mpt3bridge.py watch --popup", HERE, icon,
         "★ 推荐：接住打印任务后自动弹窗预览（像佳能那样）"),
        ("MPT-III 打印服务(只预览).lnk", pyc, "mpt3bridge.py watch", HERE, icon,
         "后台桥接：只生成预览图，绝不出纸"),
        ("MPT-III 打印服务(自动出纸).lnk", pyc,
         "mpt3bridge.py watch --live --confirm", HERE, icon,
         "后台桥接：接住任务并打印（每次会先确认）"),
    ]

    ok = 0
    for name, target, args, wd, ic, desc in items:
        link = os.path.join(desk, name)
        if make_shortcut(link, target, args, wd, ic, desc):
            print(f"  [OK]   {name}")
            ok += 1
        else:
            print(f"  [FAIL] {name}")

    # --- 开始菜单
    sm = os.path.join(os.environ.get("APPDATA", ""),
                      r"Microsoft\Windows\Start Menu\Programs")
    if os.path.isdir(sm):
        folder = os.path.join(sm, "MPT-III 打印机")
        try:
            os.makedirs(folder, exist_ok=True)
            for name, target, args, wd, ic, desc in items:
                if make_shortcut(os.path.join(folder, name), target, args, wd, ic, desc):
                    pass
            print(f"\n  [OK]   开始菜单: {folder}")
        except Exception as e:
            print(f"\n  [!] 开始菜单创建失败: {e}")

    print()
    print("=" * 66)
    print(f"  完成: {ok}/{len(items)} 个快捷方式")
    print("=" * 66)
    print()
    print("  双击桌面的「MPT-III 打印编辑器」即可开始喵~")


if __name__ == "__main__":
    main()

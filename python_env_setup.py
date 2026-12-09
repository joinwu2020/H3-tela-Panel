# -*- coding: utf-8 -*-
"""H3 Panel 環境安裝（由 安裝環境.bat 呼叫）。

1. 檢查目前的 Python：3.10 以上、有 tkinter。不符合就下載官方 Python 3.12 安裝到本資料夾 python\\，
   再用那個 Python 重新執行本腳本。
2. 安裝 requirements.txt 的套件（官方 PyPI → 失敗改清華鏡像）。
3. 驗證每個套件都能載入。

只用 Python 標準函式庫。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCAL_PY = HERE / "python" / "python.exe"
PYVER = "3.12.8"
PY_URLS = [
    f"https://www.python.org/ftp/python/{PYVER}/python-{PYVER}-amd64.exe",
    f"https://mirrors.huaweicloud.com/python/{PYVER}/python-{PYVER}-amd64.exe",
]
PIP_MIRRORS = [None, "https://pypi.tuna.tsinghua.edu.cn/simple"]
CHECK = {"tkinterdnd2": "tkinterdnd2", "numpy": "numpy", "pillow": "PIL", "requests": "requests"}


def say(msg: str = "") -> None:
    print(msg, flush=True)


def has_tk() -> bool:
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def download(urls: list[str], dst: Path) -> bool:
    for u in urls:
        say(f"  下載：{u}")
        try:
            with urllib.request.urlopen(u, timeout=60) as r, open(dst, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        print(f"\r  {done * 100 // total:3d}%  {done >> 20} / {total >> 20} MB", end="", flush=True)
            print()
            if dst.stat().st_size > 20 << 20:
                return True
        except Exception as e:  # noqa: BLE001
            print()
            say(f"  失敗（{e}），換下一個來源")
    return False


def install_python() -> Path:
    """Official installer, per-user, into .\\python, no PATH change, with tcl/tk."""
    say(f"[1/3] 安裝 Python {PYVER}（含 tkinter）到 {HERE / 'python'} ...")
    inst = Path(tempfile.gettempdir()) / f"h3panel-python-{PYVER}.exe"
    if not download(PY_URLS, inst):
        raise SystemExit("[錯誤] 下載 Python 失敗，請檢查網路，或自行到 python.org 安裝 3.10 以上版本（勾選 tcl/tk）後重跑。")
    say("  安裝中（約 1 分鐘，不會更動系統 PATH）...")
    r = subprocess.run([str(inst), "/quiet", "InstallAllUsers=0", f"TargetDir={HERE / 'python'}", "PrependPath=0",
                        "Include_tcltk=1", "Include_pip=1", "Include_launcher=0", "Include_test=0", "Include_doc=0",
                        "Shortcuts=0", "AssociateFiles=0"])
    inst.unlink(missing_ok=True)
    if not LOCAL_PY.is_file():
        raise SystemExit(f"[錯誤] Python 安裝失敗（代碼 {r.returncode}）。若電腦已裝過同版本 {PYVER}，"
                         "請先在「設定 → 應用程式」移除，或改裝其他 3.10 以上版本後重跑。")
    return LOCAL_PY


def pip_install() -> bool:
    req = HERE / "requirements.txt"
    say(f"[2/3] 安裝套件：{', '.join(CHECK)} ...")
    for mirror in PIP_MIRRORS:
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(req)]
        if mirror:
            say("  官方來源失敗，改用鏡像 ...")
            cmd += ["-i", mirror]
        if subprocess.run(cmd).returncode == 0:
            return True
    return False


def verify() -> bool:
    say("[3/3] 驗證 ...")
    ok = True
    import importlib
    for pkg, mod in {"tkinter": "tkinter", **CHECK}.items():
        try:
            importlib.import_module(mod)
            say(f"  OK   {pkg}")
        except Exception as e:  # noqa: BLE001
            ok = False
            say(f"  缺少 {pkg}（{e}）")
    return ok


def main() -> int:
    say("=" * 60)
    say("  H3 Panel 環境安裝")
    say("=" * 60)
    say(f"目前 Python：{sys.executable}  ({sys.version.split()[0]})")

    good = sys.version_info >= (3, 10) and has_tk()
    if not good:
        why = "版本低於 3.10" if sys.version_info < (3, 10) else "沒有 tkinter（例如精簡版 / 嵌入版 Python）"
        say(f"  這個 Python 不能用：{why}")
        py = LOCAL_PY if LOCAL_PY.is_file() else install_python()
        say(f"  改用 {py} 繼續 ...")
        return subprocess.run([str(py), str(Path(__file__).resolve())]).returncode
    say("[1/3] Python 可以使用（3.10 以上，有 tkinter）")

    if not pip_install():
        say("[錯誤] 套件安裝失敗，請檢查網路後重跑。")
        return 1
    if not verify():
        return 1
    say()
    say("=" * 60)
    say("  完成！之後雙擊「啟動H3Panel.bat」開啟程式。")
    say("=" * 60)
    return 0


if __name__ == "__main__":
    if os.name == "nt":
        os.system("")                      # enable ANSI / \r progress in the console
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    sys.exit(main())

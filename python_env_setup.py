# -*- coding: utf-8 -*-
"""H3 Panel 環境安裝（由 pythonSetup.bat 呼叫）。

1. 檢查目前的 Python：3.10 以上、有 tkinter。不符合就下載官方 Python 3.12 安裝到本資料夾 python\\，
   再用那個 Python 重新執行本腳本。
2. 安裝 requirements.txt 的套件（官方 PyPI → 失敗改清華鏡像）。
3. 驗證每個套件都能載入。
4. 選用：字幕燒錄外掛（plugins\\prompt_subtitle_burner.pyw）的 Whisper 套件；有 NVIDIA 顯卡時一併裝 GPU 用的 DLL。
   失敗不影響面板本體。

只用 Python 標準函式庫。
"""
from __future__ import annotations

import os
import shutil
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
SUB_CHECK = {"faster-whisper": "faster_whisper", "ctranslate2": "ctranslate2", "opencc": "opencc"}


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


def pip_install(name: str = "requirements.txt") -> bool:
    req = HERE / name
    for mirror in PIP_MIRRORS:
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(req)]
        if mirror:
            say("  官方來源失敗，改用鏡像 ...")
            cmd += ["-i", mirror]
        if subprocess.run(cmd).returncode == 0:
            return True
    return False


def verify(mods: dict[str, str]) -> bool:
    ok = True
    import importlib
    importlib.invalidate_caches()          # packages were installed by a child process just now
    for pkg, mod in mods.items():
        try:
            importlib.import_module(mod)
            say(f"  OK   {pkg}")
        except Exception as e:  # noqa: BLE001
            ok = False
            say(f"  缺少 {pkg}（{e}）")
    return ok


def ask(question: str) -> bool:
    """Enter = yes; no console input (scripted run) = no."""
    try:
        return input(f"{question} [Y/n] ").strip().lower() not in ("n", "no")
    except EOFError:
        return False


def nvidia_gpu() -> bool:
    exe = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    try:
        r = subprocess.run([exe, "-L"], capture_output=True, text=True, errors="replace", timeout=20)
        return r.returncode == 0 and "GPU" in r.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def install_subtitle() -> bool:
    """Optional Whisper packages for the subtitle plugin. Never fails the panel setup."""
    say()
    say("[選用] 字幕燒錄外掛 prompt_subtitle_burner 的 Whisper 套件（語音對齊 / 語音轉字幕，約 150 MB）")
    say("  不裝也能用：解析提示詞、預覽、AI 修正 / 翻譯、燒錄字幕。")
    if not ask("  要安裝嗎？"):
        say("  略過。之後要裝，重新執行「pythonSetup.bat」即可。")
        return True
    if not pip_install("requirements-subtitle.txt") or not verify(SUB_CHECK):
        say("  [警告] Whisper 套件沒有裝好，面板本體不受影響；檢查網路後重跑「pythonSetup.bat」。")
        return False
    if os.name == "nt" and nvidia_gpu():
        say("  偵測到 NVIDIA 顯卡。用 GPU 跑 Whisper 還需要 cuBLAS / cuDNN（下載約 1.2 GB）；不裝就在工具裡把裝置改成 cpu。")
        if ask("  要安裝 GPU 用的 DLL 嗎？") and not pip_install("requirements-subtitle-gpu.txt"):
            say("  [警告] GPU 用的 DLL 沒有裝好，請先在工具裡把裝置改成 cpu，或重跑「pythonSetup.bat」。")
            return False
    say("  Whisper 可以使用（第一次執行時會自動下載模型，large-v3 約 3 GB）。")
    return True


def check_ffmpeg() -> None:
    missing = [n for n in ("ffmpeg", "ffprobe", "ffplay") if not shutil.which(n)]
    if missing:
        say(f"  [提醒] PATH 裡找不到 {'、'.join(missing)}，影片外掛需要它們；"
            "請裝 FFmpeg 並加入 PATH，或把 exe 放進 plugins 資料夾。")
    else:
        say("  OK   ffmpeg / ffprobe / ffplay")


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

    say(f"[2/3] 安裝套件：{', '.join(CHECK)} ...")
    if not pip_install():
        say("[錯誤] 套件安裝失敗，請檢查網路後重跑。")
        return 1
    say("[3/3] 驗證 ...")
    if not verify({"tkinter": "tkinter", **CHECK}):
        return 1
    check_ffmpeg()
    install_subtitle()
    say()
    say("=" * 60)
    say("  完成！之後雙擊「H3Panel.bat」開啟程式。")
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

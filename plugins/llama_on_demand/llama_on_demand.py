# -*- coding: utf-8 -*-
"""llama.cpp 按需啟動代理（H3 Panel 外掛：plugins/llama_on_demand） —— 對外是固定的 OpenAI 相容 API，有請求才啟動 llama-server，用完就關。

Tela Studio / T8 / 任何 OpenAI 相容程式都只要填：
    Base URL : http://127.0.0.1:1235/v1/chat/completions
    模型名稱 : llama_on_demand.json 裡 models 的名稱（「拉取」按鈕可列出）
    API Key  : 留空

用法：
    python llama_on_demand.py            # 啟動（第一次會產生 llama_on_demand.json 讓你填）
    python llama_on_demand.py --check    # 只檢查設定與檔案
只用 Python 標準函式庫，不需要 pip 安裝任何東西。
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import shlex
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "llama_on_demand.json"
LOG_FILE = HERE / "llama_on_demand_server.log"
NOWIN = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

DEFAULT_CONFIG = {
    "listen_host": "127.0.0.1",
    "listen_port": 1235,
    "api_key": "",
    "llama_server": "",
    "idle_seconds": 0,
    "load_timeout": 600,
    "gguf_dir": "",
    "default_model": "qwen-vl",
    "models": {
        "qwen-vl": {
            "model": "",
            "mmproj": "",
            "ctx": 16384,
            "ngl": 99,
            "moe_cpu": 0,
            "args": ""
        }
    }
}
# 這些參數由代理管理，寫在 args 裡會被忽略
LOCKED = {"-m", "--model", "--mmproj", "-mm", "--host", "--port", "--alias", "-a", "--api-key"}


def local_ips() -> list[str]:
    """IPv4 addresses of this machine (LAN first), for the settings page and for telling local clients apart."""
    ips: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.255.255", 1))      # no packet is sent; picks the outgoing interface
            ips.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        ips += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    return [ip for i, ip in enumerate(ips) if ip not in ips[:i] and not ip.startswith("127.")]


def log(msg: str) -> None:
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def load_config() -> dict:
    if not CONFIG_FILE.is_file():
        CONFIG_FILE.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"已產生設定檔：{CONFIG_FILE}（請在網頁設定頁填寫）")
    cfg = {**DEFAULT_CONFIG, **json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))}
    return cfg


def save_config(cfg: dict) -> None:
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


def scan_dir(folder: str) -> dict:
    d = Path(str(folder or "").strip().strip('"'))
    if not d.is_dir():
        return {"models": [], "mmproj": [], "error": f"資料夾不存在：{d}"}
    files = sorted(str(f) for f in d.rglob("*.gguf"))
    return {"models": [f for f in files if "mmproj" not in Path(f).name.lower()],
            "mmproj": [f for f in files if "mmproj" in Path(f).name.lower()], "error": ""}


def pick_path(kind: str, initial: str = "") -> str:
    """Windows 原生選取視窗（檔案或資料夾）；其他系統回傳空字串。"""
    if os.name != "nt":
        return ""
    init = str(initial or "").replace("'", "''")
    if kind == "folder":
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $f=New-Object System.Windows.Forms.FolderBrowserDialog; "
              f"$f.SelectedPath='{init}'; $w=New-Object System.Windows.Forms.Form -Property @{{TopMost=$true}}; "
              "if($f.ShowDialog($w) -eq 'OK'){[Console]::Out.Write($f.SelectedPath)}")
    else:
        flt = "llama-server|llama-server.exe|exe|*.exe" if kind == "exe" else "GGUF|*.gguf"
        ps = ("Add-Type -AssemblyName System.Windows.Forms; $f=New-Object System.Windows.Forms.OpenFileDialog; "
              f"$f.Filter='{flt}'; $f.InitialDirectory='{init}'; "
              "$w=New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
              "if($f.ShowDialog($w) -eq 'OK'){[Console]::Out.Write($f.FileName)}")
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NOWIN)
    return r.stdout.strip()


def gguf_info(path: str) -> dict:
    """Read architecture / layer count / expert count from a GGUF header (first shard of a split model).
    Only the metadata at the start of the file is read, never the weights."""
    import struct
    info = {"arch": "", "blocks": 0, "experts": 0, "experts_used": 0}
    sizes = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return info
            f.read(4)                                         # version (3)
            n_tensors, n_kv = struct.unpack("<QQ", f.read(16))

            def rstr():
                n = struct.unpack("<Q", f.read(8))[0]
                return f.read(n).decode("utf-8", "replace")

            def skip(t):
                if t == 8:
                    f.seek(struct.unpack("<Q", f.read(8))[0], 1)
                elif t == 9:
                    it, n = struct.unpack("<IQ", f.read(12))
                    if it == 8:
                        for _ in range(n):
                            f.seek(struct.unpack("<Q", f.read(8))[0], 1)
                    elif it in sizes:
                        f.seek(sizes[it] * n, 1)
                    else:
                        for _ in range(n):
                            skip(it)
                else:
                    f.seek(sizes[t], 1)

            def rnum(t):
                fmt = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q",
                       12: "<d"}[t]
                return struct.unpack(fmt, f.read(sizes[t]))[0]

            for _ in range(n_kv):
                key = rstr()
                t = struct.unpack("<I", f.read(4))[0]
                if key == "general.architecture" and t == 8:
                    info["arch"] = rstr()
                elif key.endswith(".block_count") and t in sizes and t != 7:
                    info["blocks"] = int(rnum(t))
                elif key.endswith(".expert_count") and t in sizes and t != 7:
                    info["experts"] = int(rnum(t))
                elif key.endswith(".expert_used_count") and t in sizes and t != 7:
                    info["experts_used"] = int(rnum(t))
                else:
                    skip(t)
                if info["arch"] and info["blocks"] and info["experts"]:
                    break
    except (OSError, struct.error, KeyError):
        pass
    return info


def moe_args(m: dict, user_args: list[str]) -> list[str]:
    """MoE offload by percentage: keep the expert weights of the first N% of layers in system RAM
    (llama.cpp --n-cpu-moe N); attention / shared weights stay on the GPU. 100 % = --cpu-moe."""
    pct = max(0, min(100, int(m.get("moe_cpu") or 0)))
    if not pct or any(a.split("=", 1)[0] in ("--n-cpu-moe", "-ncmoe", "--cpu-moe", "-cmoe") for a in user_args):
        return []
    if pct >= 100:
        return ["--cpu-moe"]
    info = gguf_info(m.get("model", ""))
    if not info["experts"]:
        log("⚠ 這個 GGUF 不是 MoE 模型，MoE 百分比不套用")
        return []
    n = max(1, round(info["blocks"] * pct / 100)) if info["blocks"] else 0
    if not n:
        return []
    log(f"  MoE：{info['blocks']} 層中前 {n} 層的專家權重放到 CPU（{pct}%）")
    return ["--n-cpu-moe", str(n)]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def resolve_exe(path: str) -> Path:
    p = Path(str(path).strip().strip('"'))
    if p.is_dir():
        for n in ("llama-server.exe", "llama-server"):
            if (p / n).is_file():
                return p / n
    if p.is_file():
        return p
    raise RuntimeError(f"找不到 llama-server：{p}")


def split_args(text: str) -> list[str]:
    toks = [t.strip('"') for t in shlex.split(str(text or "").replace("\n", " "), posix=(os.name != "nt"))]
    out, skip = [], False
    for i, t in enumerate(toks):
        if skip:
            skip = False
            continue
        if t.split("=", 1)[0] in LOCKED:
            log(f"⚠ 略過由代理管理的參數：{t}")
            skip = "=" not in t and i + 1 < len(toks) and not toks[i + 1].startswith("-")
            continue
        out.append(t)
    return out


class Manager:
    """一次只跑一個 llama-server；換模型時先關舊的。"""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.name = ""
        self.users = 0
        self.starting = False
        self.timer: threading.Timer | None = None

    def running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def acquire(self, name: str, cfg: dict) -> int:
        with self.cond:
            while self.starting or (self.running() and self.name != name and self.users):
                self.cond.wait(1.0)   # 別的模型還在用 → 排隊
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self.users += 1
            if self.running() and self.name == name:
                return self.port
            self._stop_locked()
            self.starting = True
        try:
            port = self._start(name, cfg)
        except BaseException:
            with self.cond:
                self.users -= 1
                self._stop_locked()
                raise
        finally:
            with self.cond:
                self.starting = False
                self.cond.notify_all()
        return port

    def release(self, cfg: dict) -> None:
        with self.cond:
            self.users = max(0, self.users - 1)
            if not self.users:
                idle = int(cfg.get("idle_seconds") or 0)
                if idle <= 0:
                    self._stop_locked()
                else:
                    self.timer = threading.Timer(idle, self.idle_stop)
                    self.timer.daemon = True
                    self.timer.start()
            self.cond.notify_all()

    def idle_stop(self) -> None:
        with self.cond:
            if not self.users:
                self._stop_locked()
            self.cond.notify_all()

    def _start(self, name: str, cfg: dict) -> int:
        m = cfg["models"][name]
        exe = resolve_exe(cfg["llama_server"])
        if not Path(m["model"]).is_file():
            raise RuntimeError(f"找不到 GGUF：{m['model']}")
        port = free_port()
        cmd = [str(exe), "-m", m["model"], "--host", "127.0.0.1", "--port", str(port), "--alias", name,
               "-c", str(int(m.get("ctx") or 16384)), "-ngl", str(int(m.get("ngl", 99))), "--jinja"]
        if m.get("mmproj"):
            if not Path(m["mmproj"]).is_file():
                raise RuntimeError(f"找不到 mmproj：{m['mmproj']}")
            cmd += ["--mmproj", m["mmproj"]]
        extra = split_args(m.get("args", ""))
        cmd += moe_args(m, extra) + extra
        logf = open(LOG_FILE, "w", encoding="utf-8", errors="replace")
        logf.write(" ".join(cmd) + "\n")
        logf.flush()
        log(f"▶ 啟動 llama-server：{name}")
        env = dict(os.environ, PATH=str(exe.parent) + os.pathsep + os.environ.get("PATH", ""))
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, cwd=str(exe.parent), env=env,
                                creationflags=NOWIN)
        with self.cond:
            self.proc, self.port, self.name = proc, port, name
        t0, deadline = time.monotonic(), time.monotonic() + int(cfg.get("load_timeout") or 600)
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server 啟動失敗（退出碼 {proc.returncode}）：{tail()}")
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                c.request("GET", "/health")
                if c.getresponse().status == 200:
                    log(f"✓ 模型就緒（{time.monotonic() - t0:.1f} 秒）")
                    return port
            except OSError:
                pass
            time.sleep(0.5)
        raise RuntimeError(f"載入超過 {cfg.get('load_timeout')} 秒：{tail()}")

    def _stop_locked(self) -> None:
        if self.timer:
            self.timer.cancel()
            self.timer = None
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            log(f"■ 關閉 llama-server（{self.name}），釋放顯存")
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    def stop(self) -> None:
        with self.cond:
            self._stop_locked()
            self.cond.notify_all()


def tail(n: int = 800) -> str:
    try:
        return LOG_FILE.read_text(encoding="utf-8", errors="replace")[-n:].strip()
    except OSError:
        return ""


MGR = Manager()
def ui_html() -> str:
    f = HERE / "llama_on_demand.html"
    return f.read_text(encoding="utf-8") if f.is_file() else "<h1>缺少 llama_on_demand.html</h1>"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 安靜一點
        pass

    def _json(self, code: int, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")  # Tela 設定頁會跨埠檢查狀態
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, code: int, msg: str) -> None:
        self._json(code, {"error": {"message": msg, "type": "llama_on_demand"}})

    def _local(self) -> bool:
        ip = self.client_address[0]
        return ip.startswith("127.") or ip in ("::1", "localhost") or ip in local_ips()

    def _guard(self, path: str, cfg: dict) -> bool:
        """LAN clients may only use the OpenAI API (/v1, /health); settings, file pickers and unload stay local-only.
        With api_key set, LAN clients must send it as `Authorization: Bearer <key>`."""
        if self._local():
            return True
        if not (path.startswith("/v1") or path == "/health"):
            self._error(403, "設定頁與管理 API 只開放本機使用")
            return False
        key = str(cfg.get("api_key") or "")
        if key and path != "/health" and self.headers.get("Authorization", "") != f"Bearer {key}":
            self._error(401, "API key 錯誤")
            return False
        return True

    def do_GET(self):
        cfg = load_config()
        path = self.path.split("?")[0].rstrip("/")
        if not self._guard(path, cfg):
            return
        if path in ("", "/ui"):
            data = ui_html().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        if path == "/api/config":
            return self._json(200, {**cfg, "lan_ips": local_ips()})
        if path == "/api/check":
            try:
                exe = str(resolve_exe(cfg["llama_server"]))
            except RuntimeError as exc:
                exe = "✗ " + str(exc)
            rows = {n: {k: (Path(m[k]).is_file() if m.get(k) else None) for k in ("model", "mmproj")}
                    for n, m in cfg["models"].items()}
            return self._json(200, {"exe": exe, "models": rows})
        if path == "/api/status":
            return self._json(200, {"loaded": MGR.name if MGR.running() else None, "users": MGR.users,
                                    "starting": MGR.starting, "log": tail(3000)})
        if path.endswith("/models"):
            return self._json(200, {"object": "list", "data": [
                {"id": n, "object": "model", "owned_by": "llama.cpp"} for n in cfg["models"]]})
        if path == "/health":
            return self._json(200, {"status": "ok", "loaded": MGR.name if MGR.running() else None})
        self._error(404, "not found")

    def do_POST(self):
        cfg = load_config()
        path = self.path.split("?")[0].rstrip("/")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b"{}"
        if not self._guard(path, cfg):
            return
        if path == "/unload":
            MGR.stop()
            return self._json(200, {"ok": True})
        if path.startswith("/api/"):
            try:
                req = json.loads(body or b"{}")
            except ValueError:
                return self._error(400, "invalid json")
            if path == "/api/config":
                req.pop("lan_ips", None)
                new = {**DEFAULT_CONFIG, **req}
                if not new.get("models"):
                    return self._error(400, "至少要有一個模型")
                if new.get("default_model") not in new["models"]:
                    new["default_model"] = next(iter(new["models"]))
                save_config(new)
                return self._json(200, {"ok": True})
            if path == "/api/gguf_info":
                return self._json(200, gguf_info(req.get("path", "")))
            if path == "/api/scan":
                return self._json(200, scan_dir(req.get("dir", "")))
            if path == "/api/pick":
                return self._json(200, {"path": pick_path(req.get("kind", "file"), req.get("initial", ""))})
            return self._error(404, "not found")
        if not path.startswith("/v1/"):
            return self._error(404, "not found")
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            return self._error(400, "請求不是有效的 JSON")
        name = str(payload.get("model") or "")
        if name not in cfg["models"]:
            name = cfg.get("default_model") if cfg.get("default_model") in cfg["models"] else next(iter(cfg["models"]))
        payload["model"] = name
        t0 = time.monotonic()
        try:
            port = MGR.acquire(name, cfg)
        except Exception as exc:  # noqa: BLE001
            log(f"✗ {exc}")
            return self._error(503, str(exc))
        try:
            data = json.dumps(payload).encode("utf-8")
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=None)
            conn.request("POST", self.path, body=data, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            self.send_response(resp.status)
            ctype = resp.getheader("Content-Type", "application/json")
            self.send_header("Content-Type", ctype)
            if payload.get("stream"):
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                while chunk := resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536):
                    self.wfile.write(f"{len(chunk):X}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            else:
                out = resp.read()
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            log(f"  {name} 回應 {resp.status}（{time.monotonic() - t0:.1f} 秒）")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            try:
                self._error(502, f"轉送失敗：{exc}")
            except OSError:
                pass
        finally:
            MGR.release(cfg)


def check(cfg: dict) -> bool:
    ok = True
    try:
        log(f"llama-server：{resolve_exe(cfg['llama_server'])} ✓")
    except RuntimeError as exc:
        log(f"✗ {exc}")
        ok = False
    for n, m in cfg["models"].items():
        for key in ("model", "mmproj"):
            if m.get(key):
                good = Path(m[key]).is_file()
                ok &= good
                log(f"[{n}] {key}: {m[key]} {'✓' if good else '✗ 找不到'}")
    return ok


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只檢查設定檔路徑")
    ap.add_argument("--no-browser", action="store_true", help="啟動時不開設定頁")
    args = ap.parse_args()
    cfg = load_config()
    good = check(cfg)
    if args.check:
        sys.exit(0 if good else 1)
    host, port = cfg["listen_host"], int(cfg["listen_port"])
    try:
        srv = ThreadingHTTPServer((host, port), Handler)
    except OSError as exc:
        if host not in ("127.0.0.1", "0.0.0.0", "localhost") and host not in local_ips():
            log(f"✗ 這台電腦沒有 IP {host}（目前有：{', '.join(local_ips()) or '無'}），請到設定頁改監聽位址。")
        else:
            log(f"埠 {port} 已被使用：代理可能已經在執行，這個視窗直接結束。（{exc}）")
        return
    log(f"代理已啟動：http://{host}:{port}/v1/chat/completions")
    if host not in ("0.0.0.0", "localhost") and not host.startswith("127."):
        # Bound to one LAN IP only: also listen on loopback so the settings page and H3 Panel keep working.
        try:
            lo = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            threading.Thread(target=lo.serve_forever, daemon=True).start()
            log(f"本機：http://127.0.0.1:{port}/v1/chat/completions")
        except OSError as exc:
            log(f"✗ 127.0.0.1:{port} 無法監聽（{exc}），設定頁請改用 http://{host}:{port}/")
    if host not in ("127.0.0.1", "localhost"):
        lan = local_ips() if host == "0.0.0.0" else [host]
        for ip in lan:
            log(f"區域網路：http://{ip}:{port}/v1" + ("（需 API key）" if cfg.get("api_key") else "（未設 API key）"))
        log("區域網路只能用 /v1 API；設定頁只能在本機開。Windows 防火牆可能需要允許 Python 的連入。")
    log(f"設定頁：http://127.0.0.1:{port}/")
    if not args.no_browser:
        threading.Timer(0.8, lambda: __import__("webbrowser").open(f"http://127.0.0.1:{port}/")).start()
    idle = int(cfg.get("idle_seconds") or 0)
    log(f"模型：{', '.join(cfg['models'])}（預設 {cfg.get('default_model')}）；"
        + ("用完立即關閉" if idle <= 0 else f"閒置 {idle} 秒後關閉"))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        MGR.stop()


if __name__ == "__main__":
    main()

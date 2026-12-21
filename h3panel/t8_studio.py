# -*- coding: utf-8 -*-
"""T8 Prompt Studio inside H3 Panel: every T8 node (H3, H3 Image, Music 3, YuE2, Qwen Image 2.1, HappyWan,
MOSS Image) with its own form. Port of joinwu2020/T8-Prompt-Studio (Gradio) to Tk.

LLM: the API set in Settings → 提示詞優化 (llama_on_demand for local GGUF). The node code is loaded from your
node folder through t8_bridge (same stubs), so updating the node updates this tab.
"""
from __future__ import annotations

import importlib
import inspect
import json
import threading
from typing import Any, Callable

from . import t8_bridge as tb

# ---------------------------------------------------------------- loading


def mods(s: dict) -> dict[str, Any]:
    return tb._boot(s)


def load(name: str):
    """Optional node module (None when this node version has no such file)."""
    try:
        return importlib.import_module(f"{tb.PKG}.{name}")
    except Exception:  # noqa: BLE001
        return None


def opt(mod, name: str, fallback):
    """Option list from a node constant (dict → values), with a fallback for older nodes."""
    if mod is not None and hasattr(mod, name):
        v = getattr(mod, name)
        return list(v.values()) if isinstance(v, dict) else (list(v) if isinstance(v, (list, tuple)) else v)
    return fallback


def default(fn, name: str, options=None, fallback=None):
    """Default value of a node parameter, so the form starts like the ComfyUI node."""
    try:
        d = inspect.signature(fn).parameters[name].default
    except (KeyError, TypeError, ValueError):
        d = inspect.Parameter.empty
    if d is inspect.Parameter.empty or d is None:
        d = fallback
    if options is not None:
        options = list(options)
        if d not in options:
            d = fallback if fallback in options else (options[0] if options else None)
    return d


# ---------------------------------------------------------------- request capture (preview without sending)

_TL = threading.local()


class _PreviewStop(Exception):
    pass


def _install_capture() -> None:
    import requests
    if getattr(requests.Session.request, "_t8studio", False):
        return
    orig = requests.Session.request

    def request(self, method, url, *args, **kwargs):
        cap = getattr(_TL, "cap", None)
        body = kwargs.get("json")
        if cap is not None and str(method).upper() == "POST" and isinstance(body, dict) and "messages" in body:
            cap["payloads"].append(body)
            if cap["dry"]:
                raise _PreviewStop()
        return orig(self, method, url, *args, **kwargs)

    request._t8studio = True
    request._h3panel = getattr(orig, "_h3panel", False)
    requests.Session.request = request


def render_payloads(payloads: list) -> str:
    if not payloads:
        return "（沒有攔截到請求）"
    out = []
    for n, pl in enumerate(payloads, 1):
        out.append(f"{'═' * 12} 第 {n} 次請求 | model={pl.get('model')} | temperature={pl.get('temperature')} {'═' * 12}")
        img = 0
        for m in pl.get("messages", []):
            out.append(f"\n────── [{m.get('role', '?')}] ──────")
            c = m.get("content")
            if isinstance(c, str):
                out.append(c)
                continue
            for part in c or []:
                kind = part.get("type")
                if kind == "text":
                    out.append(part.get("text", ""))
                elif kind in ("image_url", "input_image"):
                    img += 1
                    out.append(f"[圖片 {img}：base64 已省略]")
                else:
                    out.append(f"[{kind}：資料已省略]")
        out.append("")
    return "\n".join(out)


def run(s: dict, fn: Callable[[dict, dict], Any], dry: bool = False) -> tuple[Any, str]:
    """Boot the node, build the provider from Settings, run fn(mods, provider_kwargs) and capture what was sent.
    dry=True stops at the first LLM request (nothing is sent, no tokens used)."""
    if not dry:
        tb.lod_ensure(str(s.get("t8_api_base") or ""))
    with tb._LOCK:
        tb._CUR.clear()
        tb._CUR.update(s)
        tb._CUR["_extra_body"] = None
        raw = str(s.get("t8_api_extra") or "").strip()
        if raw:
            try:
                val = json.loads(raw)
            except ValueError:
                raise tb.T8Error("t8_bad_extra")
            if not isinstance(val, dict):
                raise tb.T8Error("t8_bad_extra")
            tb._CUR["_extra_body"] = val
        tb._install_extra_body()       # also turns thinking off / raises max_tokens for local servers
        m = mods(s)
        prov = tb._provider(s, m)
        _install_capture()
        _TL.cap = {"dry": dry, "payloads": []}
        try:
            try:
                result = fn(m, prov)
            except _PreviewStop:
                result = None
            except Exception:
                if dry and _TL.cap["payloads"]:
                    result = None
                else:
                    raise
            return result, render_payloads(list(_TL.cap["payloads"]))
        finally:
            _TL.cap = None


def call(fn, **kw):
    return tb._call(fn, **kw)


def image(path: str):
    return tb._image(path) if path else None


def gallery(paths: list[str], limit: int, key: str = "reference_image_{i}"):
    arrs = [tb._image(p) for p in (paths or [])[:limit] if p]
    return {key.format(i=i): a for i, a in enumerate(arrs)} or None


# ---------------------------------------------------------------- case templates (T8 非官方模板庫)

def templates() -> tuple[str, list[dict]]:
    ct = load("case_templates")
    if ct is None:
        return "", []
    return ct.NO_CASE_TEMPLATE, list(ct.CASE_TEMPLATES)


def template_info(label: str, prompt: str = "", target: str = "h3") -> tuple[str, str, str]:
    """→ (說明文字, 推薦輸入, 模板指令)"""
    ct = load("case_templates")
    if ct is None:
        return "", "", ""
    t = ct.get_case_template(label)
    if t is None:
        return "不使用 T8 案例，只套用核心規則。", "", ""
    kind = {"case": "案例", "community_skill": "社區 Skill"}.get(t.get("template_kind"), "")
    anchors = "\n".join(f"  {i}. {a}" for i, a in enumerate(t.get("required_anchors") or [], 1))
    info = (f"{t['label']}　（{kind}）\n\n用途：{t.get('summary', '')}\n\n輸入格式：{t.get('input_format', '')}"
            + (f"\n\n結構錨點（依序實現）：\n{anchors}" if anchors else ""))
    try:
        instr = ct.resolve_case_template(label, target, prompt or "")
    except Exception:  # noqa: BLE001
        instr = ""
    return info, t.get("recommended_input", ""), instr

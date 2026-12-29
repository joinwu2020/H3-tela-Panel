# -*- coding: utf-8 -*-
"""Runs `tela refmod`: shared by the RefMod tab (single, whole folder) and the one-click character in the image tab."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Callable

from PIL import Image

from . import core


def command(s, items, concept, desc, dtype, name):
    """items: [(path, size suffix)]"""
    cmd = [core.tela_exe(s), "refmod", "--models", core.ascii_path(str(core.models_dir(s)), s)]
    if s.get("text_encoder"):
        cmd += ["--text-encoder", s["text_encoder"]]
    for p, size in items:
        cmd += ["--ref", core.ascii_path(p, s) + size]
    if concept:
        cmd += ["--concept", concept]
    if desc:
        cmd += ["--description", desc]
    return cmd + ["--dtype", dtype, "--name", name, "-o", name]


def folder(s) -> Path:
    d = core.models_dir(s) / "refmods"
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_name(label: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", label.strip()).strip("._")


def compile_to(s, dst: Path, items, concept: str, dtype: str) -> None:
    """Build items into dst. tela gets an ASCII name, the finished file is then renamed (any language works)."""
    name = "tmp_" + hashlib.md5(dst.stem.encode("utf-8")).hexdigest()[:12]
    tmp, tail = folder(s) / f"{name}.safetensors", []
    tmp.unlink(missing_ok=True)
    try:
        cmd = command(s, items, concept, "", dtype, name)
        exe = Path(cmd[0])
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=core.TELA_FLAGS, env=core.tela_env(),
                             cwd=str(exe.parent) if exe.is_file() else None)
        core._read_lines(p.stdout, tail.append)
        if p.wait() or not tmp.is_file():
            raise OSError("\n    ".join(t for t in tail[-6:] if t.strip()) or "tela refmod")
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def from_sheet(s, job: dict, name: str, log: Callable[[str], None]) -> Path:
    """Cut a finished multi-view sheet and bake all its views into one RefMod; never overwrites an existing one."""
    from . import sheets
    kind = sheets.usable(job)
    if not kind:
        raise OSError("not a multi-view sheet of this panel")
    # real pictures of the animal / object / place go first: they are the truth, the drawn views only fill the gaps
    items = [(p, ":1mp") for p in job["values"].get("pics") or []]
    for f in sheets.cut(job["out"], kind, sheets.folder(job)):
        with Image.open(f) as im:
            items.append((f, f":{min(1.0, im.width * im.height / 1e6):.2f}mp"))      # no upsizing of small panels
    stem = file_name(name) or Path(job["out"]).stem
    dst, n = folder(s) / f"{stem}.safetensors", 2
    while dst.exists():
        dst, n = folder(s) / f"{stem}_{n}.safetensors", n + 1
    log(f"— RefMod: {len(items)} views → {dst.name} —")
    compile_to(s, dst, items, "" if kind == "scene6" else "object" if kind in sheets.SUBJECT else "character", "bf16")
    return dst

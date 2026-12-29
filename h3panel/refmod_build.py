# -*- coding: utf-8 -*-
"""Runs `tela refmod`: shared by the RefMod tab (single, whole folder) and the multi-view sheets of the image tab."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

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


def from_sheet(s, rec: dict, name: str = "") -> Path:
    """Bake the accepted views of a sheet into one RefMod; never overwrites an existing one."""
    from . import sheets
    kind = sheets.usable(rec)
    if not kind:
        raise OSError("not a multi-view sheet of this panel")
    sheets.views(rec)
    # real pictures of the animal / object / place go first: they are the truth, the drawn views only fill the gaps
    items = [(p, ":1mp") for p in rec["values"].get("pics") or [] if Path(p).is_file()]
    for f in sheets.chosen(rec):
        with Image.open(f) as im:
            items.append((str(f), f":{min(1.0, im.width * im.height / 1e6):.2f}mp"))      # no upsizing of small panels
    if not items:
        raise OSError("no view selected")
    stem = file_name(name or sheets.title(rec)) or Path(rec["out"]).stem
    dst, n = folder(s) / f"{stem}.safetensors", 2
    while dst.exists():
        dst, n = folder(s) / f"{stem}_{n}.safetensors", n + 1
    compile_to(s, dst, items, "" if sheets.cat(kind) in sheets.PLACES else "object" if sheets.cat(kind) in sheets.SUBJECT else "character", "bf16")
    sheets.set_state(rec, built=str(dst))
    return dst

# -*- coding: utf-8 -*-
"""RefMod compiler: `tela refmod` bakes pictures / a clip / a voice into a reusable latent (.safetensors in
models/refmods). Preview: the sources before compiling, and what a compiled RefMod really contains. Use the result in the Multi-ref and Viggle tabs (RefMod field). Same flags as Tela-H3-Studio v0.4.8."""
import random
import re
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from h3panel import core
from h3panel import charsheet as cs
from h3panel import refmod_view as rv
from h3panel.widgets import FileList, ScrollFrame, enable_drop, model_picker, open_path

ORDER = 47
TITLE_KEY = "tab_refmod"


class CharacterTab(ttk.Frame):
    """Reference picture → full-body front → 2 x 2 sheets → 8 full-size views → one RefMod."""

    def __init__(self, master, app, on_built):
        super().__init__(master, padding=12)
        self.app, self.t, self.on_built = app, app.t, on_built
        self.builder, self.sel, self.busy = None, set(), False
        self.columnconfigure(1, weight=1)
        ttk.Label(self, text=self.t("ch_hint"), foreground="#666", wraplength=1000, justify="left").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.name, self.desc = tk.StringVar(), tk.StringVar()
        self.engine = tk.StringVar(value="ideo")
        self.mp = tk.StringVar(value="1")
        self.seed = tk.StringVar(value="-1")
        ttk.Label(self, text=self.t("ch_name")).grid(row=1, column=0, sticky="w", padx=(0, 8))
        row = ttk.Frame(self)
        row.grid(row=1, column=1, sticky="ew", pady=3)
        self.name_box = ttk.Combobox(row, textvariable=self.name, width=24)
        self.name_box.pack(side="left")
        self.name_box.configure(postcommand=self._names)
        self.name_box.bind("<<ComboboxSelected>>", lambda e: self.load())
        self.name_box.bind("<FocusOut>", lambda e: self.load())
        for text, val in (("Ideogram 4.6", "ideo"), ("H3 Image", "img")):
            ttk.Radiobutton(row, text=text, value=val, variable=self.engine).pack(side="left", padx=(12, 0))
        ttk.Label(row, text="seed").pack(side="left", padx=(14, 4))
        ttk.Entry(row, textvariable=self.seed, width=12).pack(side="left")
        ttk.Label(row, text=self.t("ch_mp")).pack(side="left", padx=(14, 4))
        ttk.Combobox(row, textvariable=self.mp, values=["0.5", "1", "2"], width=5, state="readonly").pack(side="left")
        ttk.Label(self, text=self.t("ch_desc")).grid(row=2, column=0, sticky="nw", padx=(0, 8), pady=3)
        self.text = tk.Text(self, height=2, wrap="word", font=("TkDefaultFont", 10))
        self.text.grid(row=2, column=1, sticky="ew", pady=3)
        bar = ttk.Frame(self)
        bar.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 2))
        self.btns = []
        for i, (key, fn) in enumerate((("ch_pick", self.pick_ref), ("ch_all", self.run_all), ("ch_s1", self.run_base),
                                       ("ch_s2", self.run_sheets), ("ch_s3", self.run_views), ("ch_s4", self.compile))):
            b = ttk.Button(bar, text=self.t(key), command=fn)
            b.grid(row=0, column=i, padx=(0, 5))
            self.btns.append(b)
        bar2 = ttk.Frame(self)
        bar2.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.stop_btn = ttk.Button(bar2, text="■ " + self.t("ch_stop"), command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(0, 5))
        for key, fn in (("ch_redo", self.redo), ("ch_folder", self.open_dir), ("ch_prompt", self.copy_prompt)):
            b = ttk.Button(bar2, text=self.t(key), command=fn)
            b.pack(side="left", padx=(0, 5))
            if key == "ch_redo":
                self.btns.append(b)
        self.msg = ttk.Label(self, text="", foreground="#06c", wraplength=1000, justify="left")
        self.msg.grid(row=5, column=0, columnspan=2, sticky="w")
        self.gal = rv.Gallery(self, lambda it: open_path(it["path"]) if it.get("path") else None, on_click=self.toggle)
        self.gal.grid(row=6, column=0, columnspan=2, sticky="nsew", pady=(4, 0))
        self.rowconfigure(6, weight=1, minsize=300)
        enable_drop(self.gal.cv, lambda paths: paths and self.use_ref(paths[0]))
        self.show()

    # ---- state
    def _names(self):
        self.name_box["values"] = sorted(p.name for p in cs.ROOT.iterdir() if p.is_dir()) if cs.ROOT.is_dir() else []

    def load(self):
        n = cs.slug(self.name.get())
        if self.busy or not n or n == getattr(self, "_shown", ""):
            return
        self._shown = n
        st = cs.load_state(n)
        if st:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", st.get("desc", ""))
            self.engine.set(st.get("engine", "ideo"))
        self.sel.clear()
        self.show()

    def _begin(self):
        n = cs.slug(self.name.get())
        if not n:
            self.say(self.t("ch_need_name"), "#c00")
            return None
        self.name.set(n)
        self._shown = n
        cs.save_state(n, {**cs.load_state(n), "desc": self.text.get("1.0", "end").strip(), "engine": self.engine.get()})
        return cs.Builder(self.app.queue, self.app.settings, n, self.engine.get(),
                          lambda k: self.app.call_soon(lambda: (self.say(self.t("ch_working", what=self.t("cv_" + k))), self.show())))

    def say(self, text, color="#06c"):
        self.msg.configure(text=text, foreground=color)

    def _seed(self):
        try:
            v = int(self.seed.get())
        except ValueError:
            v = -1
        return v if v > 0 else random.randint(1, 2**31 - 1)

    def _go(self, steps):
        """steps(builder) in a thread; pictures appear as they are finished."""
        if self.busy:
            return
        b = self._begin()
        if not b:
            return
        self.busy, self.builder = True, b
        for x in self.btns:
            x.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.say(self.t("ch_working", what=""))

        def work():
            text, color = self.t("ch_done"), "#080"
            try:
                r = steps(b)
                text = r or text
            except cs.Stopped:
                text, color = self.t("ch_stopped"), "#c60"
            except Exception as e:  # noqa: BLE001
                text, color = core.error_text(self.t, e), "#c00"

            def fin():
                self.busy, self.builder = False, None
                for x in self.btns:
                    x.configure(state="normal")
                self.stop_btn.configure(state="disabled")
                self.say(text, color)
                self.show()
            self.app.call_soon(fin)
        threading.Thread(target=work, daemon=True).start()

    def stop(self):
        if self.builder:
            self.builder.cancel()

    # ---- steps
    def _ref_ok(self):
        if (cs.folder(self.name.get() or "_") / "ref.png").is_file():
            return True
        self.say(self.t("err_char_ref"), "#c00")
        return False

    def run_base(self):
        if self._ref_ok():
            d, seed = self.text.get("1.0", "end").strip(), self._seed()
            self._go(lambda b: (b.emit("base"), b.base(d, seed))[1])

    def pick_ref(self):
        f = filedialog.askopenfilename(parent=self, filetypes=[("PNG / WebP / JPG", "*.png *.webp *.jpg *.jpeg")],
                                       initialdir=str(core.output_dir(self.app.settings)))
        if f:
            self.use_ref(f)

    def use_ref(self, f):
        if not cs.slug(self.name.get()):                       # name it after the file when nothing was typed
            self.name.set(cs.slug(Path(f).stem) or "character")
        if Path(f).suffix.lower() in core.EXT["image"]:
            self._go(lambda b: (b.set_reference(f), self.t("ch_ref_ok"))[1])

    def _need(self, pattern):
        d = cs.folder(self.name.get() or "_")
        if any(d.glob(pattern)):
            return True
        self.say(self.t("ch_need_prev"), "#c00")
        return False

    def run_sheets(self):
        if self._need("base.png"):
            seed = self._seed()
            self._go(lambda b: b.sheets(seed))

    def run_views(self):
        if self._need("cell_*.png"):
            seed = self._seed()
            self._go(lambda b: b.views(seed))

    def redo(self):
        """New attempt for the marked views only."""
        if not self.sel:
            return self.say(self.t("ch_need_sel"), "#c00")
        keys, seed = list(self.sel), random.randint(1, 2**31 - 1)
        if self._need("cell_*.png"):
            self._go(lambda b: b.views(seed, keys))

    def run_all(self):
        """Everything that is still missing, then compile."""
        d = cs.folder(self.name.get() or "_")
        desc, seed, mp = self.text.get("1.0", "end").strip(), self._seed(), self.mp.get()
        if not (d / "base.png").is_file() and not self._ref_ok():
            return

        def steps(b):
            if not (b.dir / "base.png").is_file():
                b.emit("base")
                b.base(desc, seed)
            for kind in cs.SHEETS:
                if not all((b.dir / f"cell_{v[0]}.png").is_file() for v in cs.VIEWS if v[1] == kind):
                    b.sheets(seed, kind)
            left = [v[0] for v in cs.VIEWS if not (b.dir / f"view_{v[0]}.png").is_file()]
            b.views(seed, left)
            return self._compile(b, mp, desc, [])
        self._go(steps)

    def compile(self):
        if self._need("cell_*.png"):
            mp, desc, skip = self.mp.get(), self.text.get("1.0", "end").strip(), list(self.sel)
            self._go(lambda b: self._compile(b, mp, desc, skip))

    def _compile(self, b, mp, desc, skip):
        """`tela refmod` with every view that is not marked."""
        files = [p for v in cs.VIEWS if v[0] not in skip for p in [b.picture(v[0])] if p]
        if not files:
            raise RuntimeError(self.t("ch_need_prev"))
        while self.app.queue.current and not b.stop:           # both need the GPU
            time.sleep(0.3)
        if b.stop:
            raise cs.Stopped
        self.app.queue.serve.stop()
        b.emit("compile")
        s = self.app.settings
        cmd = refmod_command(s, [(str(f), f":{mp}mp") for f in files], "character", desc[:300], "bf16", b.name)
        lines = [core.command_preview(cmd)]
        exe = Path(cmd[0])
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=core.TELA_FLAGS, env=core.tela_env(), cwd=str(exe.parent) if exe.is_file() else None)
        core._read_lines(p.stdout, lines.append)
        if p.wait():
            raise RuntimeError("\n".join(lines[-6:]))
        out = core.models_dir(s) / "refmods" / f"{b.name}.safetensors"
        self.app.call_soon(lambda: self.on_built(out, lines))
        return self.t("ch_built", name=out.name, n=len(files))

    # ---- view
    def toggle(self, it):
        k = it.get("key")
        if k and not self.busy and k not in ("ref", "base"):
            self.sel ^= {k}
            self.show()

    def show(self):
        n = cs.slug(self.name.get())
        d = cs.folder(n) if n else None
        items = []
        todo = [("ref", d / "ref.png"), ("base", d / "base.png")] if d else []
        if d and any(d.glob("cell_*.png")):
            todo = []
            for key, *_ in cs.VIEWS:
                p = next((q for q in (d / f"view_{key}.png", d / f"cell_{key}.png") if q.is_file()), None)
                if p:
                    todo.append((key, p))
        for key, p in todo:
            if not p.is_file():
                continue
            try:
                fr = rv.media_frames(str(p), "", box=520)
            except OSError:
                continue
            raw = p.name.startswith("cell_")
            items.append({"key": key, "path": str(p), "frames": fr, "mark": "#ff5a4d" if key in self.sel else "",
                          "caption": self.t("cv_" + key) + (self.t("ch_raw") if raw else "")})
        self.gal.show(items, self.t("ch_empty"))

    def open_dir(self):
        d = cs.folder(self.name.get()) if cs.slug(self.name.get()) else cs.ROOT
        d.mkdir(parents=True, exist_ok=True)
        open_path(str(d))

    def copy_prompt(self):
        self.clipboard_clear()
        self.clipboard_append(cs.video_prompt())
        self.say(self.t("ch_copied"))


def refmod_command(s, items, concept, desc, dtype, name):
    """items: [(path, size suffix)]"""
    cmd = [core.tela_exe(s), "refmod", "--models", core.ascii_path(str(core.models_dir(s)), s)]
    if s.get("text_encoder"):
        cmd += ["--text-encoder", s["text_encoder"]]
    for p, size in items:
        cmd += ["--ref", core.ascii_path(p, s) + size]
    cmd += ["--concept", concept]
    if desc:
        cmd += ["--description", desc]
    return cmd + ["--dtype", dtype, "--name", name, "-o", name]


class RefModTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.t = app, app.t
        self.columnconfigure(1, weight=1)
        r = 0
        ttk.Label(self, text=self.t("rm_hint"), foreground="#666", wraplength=900, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(0, 8))
        r += 1
        ttk.Label(self, text=self.t("rm_items")).grid(row=r, column=0, sticky="nw", padx=(0, 8))
        self.items = FileList(self, "media", self.t, on_change=self.show_sources)
        self.items.grid(row=r, column=1, sticky="ew", pady=3)
        r += 1
        self.name = tk.StringVar()
        self.concept = tk.StringVar(value="character")
        self.desc = tk.StringVar()
        self.dtype = tk.StringVar(value="bf16")
        for key, w in (("rm_name", ttk.Entry(self, textvariable=self.name, width=30)),
                       ("rm_concept", ttk.Combobox(self, textvariable=self.concept, state="readonly", width=14,
                                                  values=["character", "object", "scene", "motion", "audio"])),
                       ("rm_desc", ttk.Entry(self, textvariable=self.desc)),
                       ("rm_dtype", ttk.Combobox(self, textvariable=self.dtype, state="readonly", width=8,
                                                values=["bf16", "f16", "f32"]))):
            ttk.Label(self, text=self.t(key)).grid(row=r, column=0, sticky="w", padx=(0, 8))
            w.grid(row=r, column=1, sticky="ew" if key == "rm_desc" else "w", pady=3)
            r += 1
        bar = ttk.Frame(self)
        bar.grid(row=r, column=1, sticky="w", pady=6)
        self.btn = ttk.Button(bar, text=self.t("rm_build"), command=self.build)
        self.btn.pack(side="left")
        ttk.Button(bar, text=self.t("rm_open_dir"), command=lambda: open_path(str(self.rdir()))).pack(side="left", padx=6)
        self.msg = ttk.Label(bar, text="", foreground="#06c")
        self.msg.pack(side="left", padx=8)
        r += 1
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.grid(row=r, column=0, columnspan=3, sticky="nsew", pady=(6, 0))
        self.rowconfigure(r, weight=1, minsize=300)
        box = ttk.LabelFrame(pw, text=self.t("rm_preview"), padding=6)
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(0, 4))
        ttk.Label(row, text=self.t("rm_pick")).pack(side="left", padx=(0, 4))
        self.pick = model_picker(row, "refmod", self.show_refmod)
        self.pick.configure(width=20)
        self.hd = ttk.Button(row, text=self.t("rm_hd"), command=self.decode_hd, state="disabled")
        self.hd.pack(side="right", padx=(6, 0))
        self.src_btn = ttk.Button(row, text=self.t("rm_sources"), command=self.show_sources)
        self.src_btn.pack(side="right", padx=(6, 0))
        self.pick.pack(side="left", fill="x", expand=True)
        self.pinfo = ttk.Label(box, text="", foreground="#06c", justify="left")
        self.pinfo.pack(fill="x")
        self.pinfo.bind("<Configure>", lambda e: self.pinfo.configure(wraplength=max(120, e.width - 6)))
        self.gal = rv.Gallery(box, lambda it: it.get("path") and open_path(it["path"]))
        self.gal.pack(fill="both", expand=True, pady=(4, 0))
        lf = ttk.LabelFrame(pw, text=self.t("rm_log"), padding=4)
        sb = ttk.Scrollbar(lf, orient="vertical")
        sb.pack(side="right", fill="y")
        self.log = tk.Text(lf, height=8, width=40, bg="#111", fg="#ddd", font=("Consolas", 9), yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True)
        sb.configure(command=self.log.yview)
        pw.add(box, weight=3)
        pw.add(lf, weight=1)
        self.refmod, self.req = "", 0
        self.show_sources()

    def rdir(self) -> Path:
        d = core.models_dir(self.app.settings) / "refmods"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- preview
    def _load(self, work, done):
        """work() in a thread, done(result) on the UI thread unless something newer was asked for meanwhile."""
        self.req += 1
        n = self.req

        def run():
            try:
                res = work()
            except Exception as e:  # noqa: BLE001 - a broken file only shows its message
                res = e
            self.app.call_soon(lambda: n == self.req and done(res))
        threading.Thread(target=run, daemon=True).start()

    def show_sources(self):
        """The files that will be compiled."""
        if not hasattr(self, "gal"):
            return
        self.refmod = ""
        self.hd.configure(state="disabled")
        files = self.items.get()
        self.pinfo.configure(text=self.t("rm_src_info", n=len(files)) if files else "")
        if not files:
            self.req += 1
            return self.gal.show([], self.t("rm_empty"))
        s = self.app.settings

        def work():
            out, ff = [], core._ff_tool("ffmpeg", s)
            for i, p in enumerate(files, 1):
                it = {"caption": f"{i}. {Path(p).name}", "path": p, "frames": []}
                if Path(p).suffix.lower() in core.EXT["audio"]:
                    it["text"] = "♪ " + self.t("rm_audio")
                else:
                    try:
                        it["frames"] = rv.media_frames(p, ff, seconds=core.probe_duration(p, s))
                    except Exception as e:  # noqa: BLE001
                        it["text"] = str(e)
                out.append(it)
            return out
        self._load(work, lambda r: self.gal.show(r if isinstance(r, list) else [], str(r)))

    def _hd_file(self, path: str, i: int, kind: str) -> Path:
        st = Path(path).stat()
        ext = ".png" if kind == "image" else ".mp4"
        return core.DATA / "refmod_preview" / f"{Path(path).stem}_{int(st.st_mtime)}_{st.st_size}_{i}{ext}"

    def show_refmod(self, path: str):
        """The content of a compiled RefMod: full pictures when they were decoded before, else the quick projection."""
        self.refmod = path
        self.gal.show([], self.t("rm_loading"))
        s = self.app.settings

        def work():
            out, mem = [], rv.members(path)
            for i, m in enumerate(mem):
                size = f"{m['w'] * 16}x{m['h'] * 16}" if m["w"] else ""
                it = {"caption": f"{i + 1}. {m['name']}  {size}", "frames": []}
                if m["kind"] == "audio":
                    it["text"] = "♪ " + self.t("rm_audio")
                else:
                    hd = self._hd_file(path, i, m["kind"])
                    if hd.is_file():
                        it["path"] = str(hd)
                        it["frames"] = rv.media_frames(str(hd), core._ff_tool("ffmpeg", s), box=1024 if len(mem) == 1 else 640,
                                                       seconds=core.probe_duration(str(hd), s))
                    it["frames"] = it["frames"] or rv.quick_frames(path, m["tensor"])
                out.append(it)
            return mem, out

        def done(r):
            if isinstance(r, Exception):
                self.pinfo.configure(text="")
                self.hd.configure(state="disabled")
                return self.gal.show([], self.t("rm_bad") + f"\n{r}")
            mem, items = r
            n = {k: sum(m["kind"] == k for m in mem) for k in ("image", "video", "audio")}
            rows = sum(m["t"] * m["h"] * m["w"] // 4 for m in mem)
            info = self.t("rm_info", name=Path(path).stem, img=n["image"], vid=n["video"], aud=n["audio"], tok=rows)
            desc = next((m["description"] for m in mem if m["description"]), "")
            pics = [x for x, m in zip(items, mem) if m["kind"] != "audio"]
            left = any(not x.get("path") for x in pics)
            self.pinfo.configure(text=info + (f"\n{desc}" if desc else "") + ("\n" + self.t("rm_quick") if left else ""))
            self.hd.configure(state="normal" if left else "disabled")
            self.gal.show(items)
        self._load(work, done)

    def decode_hd(self):
        """`tela decode` every picture / clip of the RefMod back to full resolution (kept in data/refmod_preview)."""
        path, s = self.refmod, self.app.settings
        if not path:
            return
        if self.app.queue.current:
            self.msg.configure(text=self.t("rm_busy"), foreground="#c00")
            return
        try:
            core.need_tela(s, (0, 6, 0))
        except core.JobError as e:
            self.msg.configure(text=core.error_text(self.t, e), foreground="#c00")
            return
        self.hd.configure(state="disabled")
        self.btn.configure(state="disabled")
        self.msg.configure(text=self.t("rm_decoding"), foreground="#06c")
        self.log.delete("1.0", "end")

        def line(x):
            self.app.call_soon(lambda: (self.log.insert("end", x + "\n"), self.log.see("end")))

        def work():
            ok = True
            try:
                self.app.queue.serve.stop()                    # a resident tela serve would hold the VRAM
                for i, m in enumerate(rv.members(path)):
                    if m["kind"] == "audio":
                        continue
                    out = self._hd_file(path, i, m["kind"])
                    if out.is_file():
                        continue
                    out.parent.mkdir(parents=True, exist_ok=True)
                    lat, tmp = out.parent / "tmp_latent.safetensors", out.parent / f"tmp_out{out.suffix}"
                    tmp.unlink(missing_ok=True)
                    rv.write_latent(path, m["tensor"], str(lat))
                    cmd = core.decode_command([core.ascii_path(str(lat), s)], core.ascii_path(str(out.parent), s) + "/" + tmp.name, s)
                    line(" ".join(cmd) + "\n")
                    exe = Path(cmd[0])
                    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         creationflags=core.TELA_FLAGS, env=dict(core.tela_env(), TELA_OVERWRITE="1"),
                                         cwd=str(exe.parent) if exe.is_file() else None)
                    core._read_lines(p.stdout, line)
                    rc = p.wait()
                    lat.unlink(missing_ok=True)
                    if rc or not tmp.is_file():
                        ok = False
                        break
                    tmp.replace(out)
            except Exception as e:  # noqa: BLE001
                ok = False
                line(str(e))

            def fin():
                self.btn.configure(state="normal")
                self.msg.configure(text=self.t("rm_hd_ok" if ok else "rm_hd_fail"), foreground="#080" if ok else "#c00")
                if self.refmod == path:
                    self.show_refmod(path)
            self.app.call_soon(fin)
        threading.Thread(target=work, daemon=True).start()

    def build(self):
        items = self.items.get()
        name = re.sub(r"[^\w.-]+", "_", self.name.get().strip()).strip("._")
        if not items or not name:
            self.msg.configure(text=self.t("rm_need"), foreground="#c00")
            return
        s = self.app.settings
        plain = core.EXT["video"] + core.EXT["audio"]
        cmd = refmod_command(s, [(it, "" if Path(it).suffix.lower() in plain else ":1mp") for it in items],
                             self.concept.get(), self.desc.get().strip(), self.dtype.get(), name)
        self.btn.configure(state="disabled")
        self.msg.configure(text=self.t("rm_running"), foreground="#06c")
        self.log.delete("1.0", "end")
        self.log.insert("end", " ".join(cmd) + "\n\n")

        def work():
            exe = Path(cmd[0])
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     creationflags=core.TELA_FLAGS, env=core.tela_env(),
                                     cwd=str(exe.parent) if exe.is_file() else None)
                core._read_lines(p.stdout, lambda ln: self.app.call_soon(lambda ln=ln: self.log.insert("end", ln + "\n")))
                rc = p.wait()
            except Exception as e:  # noqa: BLE001
                rc, err = -1, str(e)
                self.app.call_soon(lambda: self.log.insert("end", err + "\n"))
            ok = rc == 0
            self.app.call_soon(lambda: (self.btn.configure(state="normal"),
                                        self.msg.configure(text=self.t("rm_ok" if ok else "rm_fail"),
                                                           foreground="#080" if ok else "#c00"),
                                        ok and self._built(name)))

        threading.Thread(target=work, daemon=True).start()


    def _built(self, name: str):
        """Show the new RefMod right after compiling."""
        f = self.rdir() / f"{name}.safetensors"
        if f.is_file():
            self.pick.set(f.name)
            self.show_refmod(str(f))


def build(parent, app):
    nb = ttk.Notebook(parent)
    nb.pack(fill="both", expand=True)
    pages = []
    for key in ("rm_page_char", "rm_page_raw"):
        sf = ScrollFrame(nb)
        nb.add(sf, text=app.t(key))
        pages.append(sf)
    raw = RefModTab(pages[1].inner, app)
    raw.pack(fill="both", expand=True)

    def built(path, lines):
        raw.log.delete("1.0", "end")
        raw.log.insert("end", "\n".join(lines))
        raw._built(path.stem)
    char = CharacterTab(pages[0].inner, app, built)
    char.pack(fill="both", expand=True)
    return nb

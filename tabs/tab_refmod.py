# -*- coding: utf-8 -*-
"""RefMod compiler: `tela refmod` bakes pictures / a clip / a voice into a reusable latent (.safetensors in
models/refmods). Preview: the sources before compiling, and what a compiled RefMod really contains. Use the result in the Multi-ref and Viggle tabs (RefMod field). Same flags as Tela-H3-Studio v0.4.8."""
import re
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from h3panel import core
from h3panel import refmod_build as rb
from h3panel import refmod_view as rv
from h3panel import sheets
from h3panel.widgets import FileList, enable_drop, model_picker, open_path

ORDER = 47
TITLE_KEY = "tab_refmod"


def picture_sets(folder: Path, merge: bool) -> list[tuple[str, list[Path]]]:
    """[(name, pictures)]: one RefMod per picture, named after the file. merge: A_1.png, A_side.png… join A.png."""
    sets: dict[str, list[Path]] = {}
    for p in sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in core.EXT["image"]),
                    key=lambda p: (len(p.stem), p.name.lower())):
        parts = p.stem.split("_")
        owner = next((k for n in range(len(parts) - 1, 0, -1) if (k := "_".join(parts[:n])) in sets), "") if merge else ""
        sets.setdefault(owner or p.stem, []).append(p)
    return sorted(sets.items())


class RefModTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app, self.t = app, app.t
        self.columnconfigure(1, weight=1)
        r = 0
        ttk.Label(self, text=self.t("rm_hint"), foreground="#666", wraplength=900, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(0, 8))
        r += 1
        ttk.Label(self, text=self.t("rm_sheet")).grid(row=r, column=0, sticky="w", padx=(0, 8))
        sb = ttk.Frame(self)                             # multi-view sheets made in the image / Ideogram tabs
        sb.grid(row=r, column=1, sticky="ew", pady=3)
        self._sheets = []
        self.sheet_box = ttk.Combobox(sb, state="readonly", width=44, postcommand=self.list_sheets)
        self.sheet_box.pack(side="left")
        ttk.Button(sb, text=self.t("rm_sheet_load"), command=self.load_sheet).pack(side="left", padx=6)
        self.sheet_msg = ttk.Label(sb, text="", foreground="#06c")
        self.sheet_msg.pack(side="left", padx=4)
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
        bx = ttk.LabelFrame(self, text=self.t("rm_batch"), padding=8)      # one RefMod per picture
        bx.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(4, 6))
        bx.columnconfigure(1, weight=1)
        r += 1
        self.b_dir = tk.StringVar(value=str(app.settings.get("rm_batch_dir") or ""))
        ttk.Label(bx, text=self.t("rm_batch_dir")).grid(row=0, column=0, sticky="w", padx=(0, 8))
        e = ttk.Entry(bx, textvariable=self.b_dir)
        e.grid(row=0, column=1, sticky="ew", pady=2)
        enable_drop(e, lambda ps: ps and self.b_dir.set(ps[0]))
        ttk.Button(bx, text="…", width=3, command=lambda: self.b_dir.set(filedialog.askdirectory() or self.b_dir.get())).grid(
            row=0, column=2, padx=4)
        bb = ttk.Frame(bx)
        bb.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.b_btn = ttk.Button(bb, text=self.t("rm_batch_go"), command=self.batch)
        self.b_btn.pack(side="left")
        self.b_stop = ttk.Button(bb, text=self.t("rm_batch_stop"), command=lambda: self.stop_evt.set(), state="disabled")
        self.b_stop.pack(side="left", padx=6)
        self.b_extra, self.b_over = tk.BooleanVar(value=False), tk.BooleanVar(value=False)
        ttk.Checkbutton(bb, text=self.t("rm_batch_extra"), variable=self.b_extra).pack(side="left", padx=6)
        ttk.Checkbutton(bb, text=self.t("rm_batch_over"), variable=self.b_over).pack(side="left", padx=6)
        self.b_msg = ttk.Label(bx, text=self.t("rm_batch_hint"), foreground="#666", wraplength=880, justify="left")
        self.b_msg.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.stop_evt = threading.Event()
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

    # ---- multi-view sheets from the image tabs
    def list_sheets(self):
        self._sheets = [h for h in self.app.queue.history if h.get("mode") in ("img", "ideo") and sheets.usable(h)]
        self.sheet_box["values"] = [Path(h["out"]).name for h in self._sheets]

    def load_sheet(self):
        """Cut the chosen (or the latest) sheet and put its single views into the material list."""
        want = self.sheet_box.get()
        self.list_sheets()
        rec = next((h for h in self._sheets if Path(h["out"]).name == want), self._sheets[0] if self._sheets else None)
        if rec is None:
            self.sheet_msg.configure(text=self.t("sheet_none"), foreground="#c00")
            return
        self.sheet_box.set(Path(rec["out"]).name)
        self.sheet_msg.configure(text=self.t("sheet_loading"), foreground="#06c")

        def work():
            try:
                items, err = [i for i in sheets.tiles(rec, self.t) if not i["off"]], ""
            except Exception as e:  # noqa: BLE001
                items, err = [], str(e)
            self.app.call_soon(lambda: done(items, err))

        def done(items, err):
            if err:
                self.sheet_msg.configure(text=err, foreground="#c00")
                return
            self.items.set([i["path"] for i in items])
            self.name.set(Path(rec["out"]).stem)
            self.concept.set("character")
            self.desc.set(sheets.strip(rec["values"]["prompt"])[:300])
            self.sheet_msg.configure(text=self.t("rm_sheet_ok", n=len(items)), foreground="#080")

        threading.Thread(target=work, daemon=True).start()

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
                view = Path(p).parent.parent in (core.TEMP / "views", core.DATA / "sheets")
                it = {"caption": f"{i}. " + (sheets.view_label(self.t, Path(p).stem) if view else Path(p).name), "path": p, "frames": []}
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
        return core.TEMP / "refmod_preview" / f"temp_{Path(path).stem}_{int(st.st_mtime)}_{st.st_size}_{i}{ext}"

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
        """`tela decode` every picture / clip of the RefMod back to full resolution (kept in Temp/refmod_preview)."""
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
        cmd = rb.command(s, [(it, "" if Path(it).suffix.lower() in plain else ":1mp") for it in items],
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

    # ---- a whole folder of pictures
    def batch(self):
        text = self.b_dir.get().strip().strip('"')
        folder = Path(text)
        sets = picture_sets(folder, self.b_extra.get()) if text and folder.is_dir() else []
        if not sets:
            self.b_msg.configure(text=self.t("rm_batch_need"), foreground="#c00")
            return
        s = self.app.settings
        s["rm_batch_dir"] = str(folder)
        s.save()
        rdir, dtype, concept, over = self.rdir(), self.dtype.get(), self.concept.get(), self.b_over.get()
        self.stop_evt.clear()
        self.btn.configure(state="disabled")
        self.b_btn.configure(state="disabled")
        self.b_stop.configure(state="normal")
        self.log.delete("1.0", "end")

        def line(ln):
            self.app.call_soon(lambda: (self.log.insert("end", ln + "\n"), self.log.see("end")))

        def work():
            done, skip, failed, last = 0, 0, [], ""
            for i, (label, pics) in enumerate(sets, 1):
                if self.stop_evt.is_set():
                    break
                self.app.call_soon(lambda i=i, label=label: self.b_msg.configure(
                    text=self.t("rm_batch_run", i=i, n=len(sets), name=label), foreground="#06c"))
                try:
                    dst = rdir / (rb.file_name(label) + ".safetensors")
                    if dst.is_file() and not over and dst.stat().st_mtime >= max(p.stat().st_mtime for p in pics):
                        skip += 1
                        continue
                    rb.compile_to(s, dst, [(str(p), ":1mp") for p in pics], concept, dtype)
                    done, last = done + 1, str(dst)
                    line(f"[{i}/{len(sets)}] ✓ {label}  ({len(pics)})")
                except Exception as e:  # noqa: BLE001 - one bad picture must not stop the rest
                    failed.append(label)
                    line(f"[{i}/{len(sets)}] ✗ {label}\n    {e}")
            if failed:
                line(self.t("rm_batch_failed", n=len(failed)) + "、".join(failed))

            def fin():
                self.btn.configure(state="normal")
                self.b_btn.configure(state="normal")
                self.b_stop.configure(state="disabled")
                self.b_msg.configure(text=self.t("rm_batch_done", done=done, skip=skip, fail=len(failed)),
                                     foreground="#c00" if failed else "#080")
                if last:
                    self._built(Path(last).stem)
            self.app.call_soon(fin)
        threading.Thread(target=work, daemon=True).start()

    def _built(self, name: str):
        """Show the new RefMod right after compiling."""
        f = self.rdir() / f"{name}.safetensors"
        if f.is_file():
            self.pick.set(f.name)
            self.show_refmod(str(f))


def build(parent, app):
    tab = RefModTab(parent, app)
    tab.pack(fill="both", expand=True)
    return tab

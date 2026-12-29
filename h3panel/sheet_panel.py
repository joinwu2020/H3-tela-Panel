# -*- coding: utf-8 -*-
"""Multi-view sheets inside the image / Ideogram tabs.

1. queue the sheets (one, or a whole list), 2. go through them: drop, redraw or replace single views, 3. build the RefMods.
Nothing is built before the user says so; choices are kept next to the views, so a restart loses nothing.
"""
from __future__ import annotations

import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import colours, core, png_prompt, sheets
from . import refmod_build as rb

RED, GREEN, BLUE, GREY = "#c00", "#080", "#06c", "#888"


class SheetPanel(ttk.Frame):
    def __init__(self, form) -> None:
        super().__init__(form)
        self.form, self.app, self.t, self.h3 = form, form.app, form.t, form.mode == "img"
        self.rec, self._recs = None, []
        self.ids, self.shapes = list(sheets.SETS), ["auto", *sheets.SHAPES]

        a = self._row()
        ttk.Label(a, text=self.t("sheet_tpl")).pack(side="left")
        self.box = self._combo(a, [self.t("sheet_off"), *(self.t("sheet_" + k) for k in self.ids)], 30)
        self.box.bind("<<ComboboxSelected>>", lambda _e: self._picked())
        self.count = self._combo(a, [self.t(f"sheet_n{n}") for n in sheets.COUNTS], 14)
        ttk.Button(a, text=self.t("prompt_clear"), command=form.clear_prompt).pack(side="left")
        a = self._row()
        ttk.Label(a, text=self.t("sheet_style")).pack(side="left")
        self.styles = list(sheets.STYLES)
        self.style = self._combo(a, [self.t("style_" + k) for k in self.styles], 26)
        last = self.app.settings.get("sheet_style")
        self.style.current(self.styles.index(last) if last in self.styles else 0)
        self.style.bind("<<ComboboxSelected>>", lambda _e: self._keep_style())
        ttk.Label(a, text=self.t("sheet_shape")).pack(side="left")
        self.shape = self._combo(a, [self.t("shape_" + k) for k in self.shapes], 16)
        self.shape.configure(state="normal")                   # own proportions may be typed, e.g. 4:3
        ttk.Label(a, text=self.t("sheet_colours")).pack(side="left")
        self.paint = ttk.Entry(a, width=22)
        self.paint.pack(side="left", padx=6)
        b = self._row()                                        # second row: nothing is cut off in a small window
        if self.h3:
            ttk.Label(b, text=self.t("oc_name")).pack(side="left")
            self.name = ttk.Entry(b, width=14)
            self.name.pack(side="left", padx=6)
            ttk.Label(b, text=self.t("oc_mp")).pack(side="left")
            self.mp = self._combo(b, core.MP_TIERS, 4)
            self.mp.set("8")
            ttk.Button(b, text=self.t("oc_go"), command=self.generate).pack(side="left")
            ttk.Button(b, text=self.t("oc_list"), command=self.generate_list).pack(side="left", padx=6)
        ttk.Button(b, text=self.t("sheet_apply"), command=self.apply).pack(side="left")
        ttk.Button(b, text=self.t("pp_btn"), command=self.load_prompt).pack(side="left", padx=6)
        self.msg = ttk.Label(self, text=self.t("oc_hint" if self.h3 else "sheet_hint"), foreground=GREY, justify="left")
        self.msg.pack(fill="x", pady=(0, 3))
        self.bind("<Configure>", lambda e: self.msg.configure(wraplength=max(200, e.width - 10)))
        c = self._row()
        self.btn = ttk.Button(c, text=self.t("sheet_show"), command=self.toggle)
        self.btn.pack(side="left")
        self.bar = ttk.Frame(c)
        ttk.Button(self.bar, text="◀", width=3, command=lambda: self.step(-1)).pack(side="left", padx=(6, 0))
        self.pick = ttk.Combobox(self.bar, state="readonly", width=34, postcommand=self.refresh)
        self.pick.bind("<<ComboboxSelected>>", lambda _e: self.show(self._recs[self.pick.current()]))
        self.pick.pack(side="left", padx=4)
        ttk.Button(self.bar, text="▶", width=3, command=lambda: self.step(1)).pack(side="left")
        ttk.Button(self.bar, text=self.t("sheet_folder"), command=self._folder).pack(side="left", padx=6)
        if self.h3:
            self.b_one = ttk.Button(self.bar, text=self.t("sv_build"), command=lambda: self.build([self.rec]))
            self.b_one.pack(side="left")
            self.b_all = ttk.Button(self.bar, text=self.t("sv_build_all"), command=self.build_all)
            self.b_all.pack(side="left", padx=6)
        self.body = ttk.Frame(self)
        h = ttk.Frame(self.body)
        h.pack(fill="x", pady=(0, 2))
        ttk.Button(h, text=self.t("tmp_clear"), command=self.clear_temp).pack(side="right")
        ttk.Button(h, text=self.t("tmp_open"), command=self._open_temp).pack(side="right", padx=4)
        ttk.Label(h, text=self.t("sv_help" if self.h3 else "sv_help_ideo"), foreground=GREY).pack(side="left")
        self.gal = sheets.Gallery(self.body, lambda it: self._open(it["path"]), on_click=self._toggle_view, on_menu=self._menu)
        self.gal.cv.configure(height=400)
        self.gal.pack(fill="both", expand=True)
        self._before = None                                    # ratio, size … as they were before a template
        self._enable()
        self.app.on_event(self._event)

    # ---- small helpers
    def _row(self):
        f = ttk.Frame(self)
        f.pack(fill="x", pady=(0, 4))
        return f

    @staticmethod
    def _combo(master, values, width):
        c = ttk.Combobox(master, state="readonly", width=width, values=values, height=20)
        c.current(0)
        c.pack(side="left", padx=6)
        return c

    def say(self, key: str, color: str = BLUE, **kw) -> None:
        self.msg.configure(text=self.t(key, **kw), foreground=color)

    @staticmethod
    def _open(path) -> None:
        from .widgets import open_path
        open_path(str(path))

    def _folder(self) -> None:
        if self.rec:
            self._open(sheets.folder(self.rec))

    def _open_temp(self) -> None:
        core.TEMP.mkdir(exist_ok=True)
        self._open(core.TEMP)

    def clear_temp(self) -> None:
        q = self.app.queue
        if any(core.is_preview(j.get("values") or {}) for j in [*q.jobs, *([q.current] if q.current else [])]):
            return self.say("tmp_busy", RED)
        size = core.temp_size()
        if not messagebox.askokcancel(self.t("app_title"), self.t("tmp_ask", mb=f"{size / 1e6:.0f}"), parent=self):
            return
        left = core.clear_temp()
        self.rec = None
        self.pick.set("")
        self.refresh()
        self.gal.show([], self.t("sheet_none"))
        self.say("tmp_left" if left else "tmp_done", RED if left else GREEN, n=left, mb=f"{size / 1e6:.0f}")

    def _refit(self) -> None:
        from .widgets import refit
        refit(self)

    def _problem(self, kind: str, pics: list, desc: str) -> str:
        """People are designed from words; animals, objects and places may use pictures (image tab)."""
        if pics and (sheets.cat(kind) not in sheets.SUBJECT or not self.h3):
            return "sheet_no_pics"
        return "" if desc or pics else "sheet_need_desc"

    # ---- 1. generate
    def _off(self) -> bool:
        return self.box.current() <= 0

    def _enable(self) -> None:
        for w, on in ((self.count, "readonly"), (self.style, "readonly"), (self.shape, "normal"), (self.paint, "normal")):
            w.configure(state="disabled" if self._off() else on)

    def _picked(self) -> None:
        """「不使用」takes a template out of the prompt box again and brings the old ratio and size back."""
        self._enable()
        if not self._off():
            return
        text = self.form.prompt.get("1.0", "end-1c")
        if sheets.layout_of(text):
            self.form.prompt.delete("1.0", "end")
            self.form.prompt.insert("1.0", sheets.strip(text))
            for k, v in (self._before or {"ratio": "3:4" if self.h3 else "auto"}).items():
                self.form.widgets[k].set(v)
            self.form._toggle_adv(init=True)
        self._before = None
        self.say("sheet_off_ok", GREEN)

    def follow_prompt(self) -> None:
        """The menu shows what the prompt box really holds (form restored at start, taken from the history, …)."""
        kind = sheets.layout_of(self.form.prompt.get("1.0", "end"))
        self.box.current(self.ids.index(sheets.cat(kind)) + 1 if kind else 0)
        if kind:
            self.count.current(sheets.COUNTS.index(int(kind.split("|")[1])))
        self._enable()

    def _ready(self) -> bool:
        """A type is chosen and the typed proportions make sense."""
        if self._off():
            self.say("sheet_pick", RED)
            return False
        try:
            self._ratio()
        except core.JobError:
            self.say("err_ratio", RED, name=self.shape.get())
            return False
        return True

    def _input(self):
        kind, pics = self._kind(), self.form.widgets["pics"].get()
        return kind, pics, sheets.strip(self.form.prompt.get("1.0", "end"))

    def _choice(self):
        labels = list(self.shape["values"])
        shape = self.shape.get().strip()
        return (self.ids[self.box.current() - 1], sheets.COUNTS[self.count.current()],
                self.shapes[labels.index(shape)] if shape in labels else shape or "auto")

    def _style(self) -> str:
        return self.styles[self.style.current()]

    def _keep_style(self) -> None:
        """One style for the whole production: remembered over restarts."""
        self.app.settings["sheet_style"] = self._style()
        self.app.settings.save()

    def _colours(self, pics: list, desc: str) -> str:
        """The 配色 field, else read from the reference pictures, else (robots and suits only) a hint against bare grey metal."""
        text = self.paint.get().strip()
        kind = sheets.cat(self._kind())
        if text or pics:                                       # fur, feathers, skin and places: the picture itself says it best
            return text or ("" if kind in sheets.LIVING or kind in sheets.PLACES else colours.of(pics))
        named = re.search(r"[紅红赤橙黃黄金綠绿青藍蓝紫粉白黑灰銀银銅铜褐棕]|red|gold|blue|green|white|black|grey|gray|silver|yellow|orange|"
                          r"purple|pink|brown", desc, re.I)
        return "two or three vivid contrasting paint colours" if kind in ("mech", "suit") and not named else ""

    def _kind(self) -> str:
        return sheets.kind_of(*self._choice())

    def _ratio(self) -> str:
        return sheets.ratio(*self._choice())

    def apply(self) -> None:
        """Template into the prompt box, for the normal 加入佇列."""
        if not self._ready():
            return
        kind, pics, desc = self._input()
        bad = self._problem(kind, pics, desc)
        if bad:
            return self.say(bad, RED)
        w = self.form.widgets
        if not self._before:
            self._before = {k: w[k].get() for k in (("ratio", "mp") if self.h3 else ("ratio", "ideo_mp", "task"))}
        self.form.prompt.delete("1.0", "end")
        self.form.prompt.insert("1.0", sheets.build(kind, desc, len(pics), self._style(), self._colours(pics, desc)))
        w["ratio"].set(self._ratio())
        w["mp" if self.h3 else "ideo_mp"].set("8" if self.h3 else "4")
        if not self.h3:
            w["task"].set("t2i")
        self.form._toggle_adv(init=True)
        self.say("sheet_ready", GREEN)

    def load_prompt(self, path: str = "") -> None:
        path = path or filedialog.askopenfilename(filetypes=[("PNG / JPG / WebP", "*.png *.jpg *.jpeg *.webp"), ("*", "*.*")])
        if not path:
            return
        text = png_prompt.read(path)
        if text:
            self.form.prompt.delete("1.0", "end")
            self.form.prompt.insert("1.0", text)
        self.say("pp_ok" if text else "pp_none", GREEN if text else RED, name=Path(path).name)

    def _submit(self, values: dict) -> bool:
        try:
            self.app.queue.submit(self.form.mode, values)
            return True
        except core.JobError as e:
            self.form._err(e)
            return False

    def generate(self) -> None:
        if not self._ready():
            return
        kind, pics, desc = self._input()
        bad = self._problem(kind, pics, desc)
        if bad:
            return self.say(bad, RED)
        self.form.save_state()
        name = self.name.get().strip()
        if self._queue(kind, name, desc, pics):
            v = self.app.queue.jobs[-1] if self.app.queue.jobs else self.app.queue.current or {}
            steps = ((v.get("plan") or {}).get("req") or {}).get("steps", "")
            self.say("oc_queued", name=name or "-", model=Path(self.form.ckpt_path() or "-").name, steps=steps,
                     paint=self._colours(pics, desc) or "-")

    def _queue(self, kind, name, desc, pics) -> bool:
        return self._submit({**self.form.values(), "refmods": [], "prompt": sheets.build(kind, desc, len(pics), self._style(), self._colours(pics, desc)), "pics": pics,
                             "ratio": self._ratio(), "mp": self.mp.get(), "count": 1, "upscaler": "off",
                             "sheet_name": name})

    def generate_list(self, path: str = "") -> None:
        """TXT / CSV, one subject per line: name,description. All of them use the chosen template."""
        if not self._ready():
            return
        path = path or filedialog.askopenfilename(filetypes=[("TXT / CSV", "*.txt *.csv"), ("*", "*.*")])
        if not path:
            return
        rows = sheets.read_list(path)
        if not rows:
            return self.say("oc_list_bad", RED)
        kind = self._kind()
        if not messagebox.askokcancel(self.t("app_title"), self.t("oc_list_ask", n=len(rows), kind=self.box.get()) + "\n\n"
                                      + "、".join(n for n, _ in rows[:20]) + ("…" if len(rows) > 20 else ""), parent=self):
            return
        n = 0
        for name, desc in rows:
            if not self._queue(kind, name, desc, []):
                break
            n += 1
        self.say("oc_list_ok", n=n)

    # ---- 2. look and adjust
    def refresh(self) -> None:
        self._recs = [r for r in self.app.queue.history if r.get("mode") == self.form.mode and sheets.usable(r)]
        self.pick["values"] = [("✓ " if sheets.state(r).get("built") else "　") + sheets.title(r) for r in self._recs]
        i = next((i for i, r in enumerate(self._recs) if self.rec and r["out"] == self.rec["out"]), -1)
        if i >= 0:
            self.pick.current(i)

    def step(self, d: int) -> None:
        self.refresh()
        if self._recs:
            i = self.pick.current()
            self.show(self._recs[max(0, min(len(self._recs) - 1, i + d)) if i >= 0 else 0])

    def toggle(self) -> None:
        if self.body.winfo_manager():
            self.body.pack_forget()
            self.bar.pack_forget()
            self.btn.configure(text=self.t("sheet_show"))
            return self._refit()
        self.refresh()
        if self._recs:
            self.show(self.rec or self._recs[0])
        else:
            self.say("sheet_none", RED)

    def show(self, rec: dict) -> None:
        self.rec = rec
        self.btn.configure(text=self.t("sheet_hide"))
        self.bar.pack(side="left")
        self.body.pack(fill="both", expand=True)
        self.refresh()
        self.gal.show([], self.t("sheet_loading"))
        self._refit()

        def work():
            try:
                items, note = sheets.tiles(rec, self.t), ""
            except Exception as e:  # noqa: BLE001 - a preview must never disturb the form
                items, note = [], str(e)
            self.app.call_soon(lambda: self.rec is rec and self.gal.show(items, note))
        threading.Thread(target=work, daemon=True).start()

    def _toggle_view(self, it: dict) -> None:
        """Single click: leave this view out of the RefMod, or take it back."""
        if self.h3:
            it["off"] = not it.get("off")
            sheets.set_state(self.rec, off=[i["view"] for i in self.gal.items if i.get("off")], built="")
            self.gal.show(self.gal.items)
            self.refresh()

    def _menu(self, it: dict, x: int, y: int) -> None:
        if not self.h3:
            return
        m = tk.Menu(self, tearoff=0)
        part = it["view"].startswith("part_")
        if part:
            m.add_command(label=self.t("sv_part_drop"), command=lambda: (sheets.drop_part(self.rec, it["view"]), self.show(self.rec)))
        else:
            m.add_command(label=self.t("sv_redo"), command=lambda: self.redo(it["view"]))
        m.add_command(label=self.t("sv_region"), command=lambda: self.pick_region(it["view"]))
        if sheets.cat(sheets.usable(self.rec)) in sheets.SUBJECT:
            m.add_command(label=self.t("sv_replace"), command=lambda: self.replace(it["view"]))
        if sheets.cat(sheets.usable(self.rec)) in ("mech", "suit", "person"):
            m.add_command(label=self.t("sv_upper"), command=lambda: (sheets.crop_upper(self.rec, it["view"]), self.show(self.rec)))
        if sheets.backup(self.rec, it["view"]).is_file():
            m.add_command(label=self.t("sv_undo"), command=lambda: (sheets.undo(self.rec, it["view"]), self.show(self.rec)))
        m.add_separator()
        m.add_command(label=self.t("sv_open"), command=lambda: self._open(it["path"]))
        m.tk_popup(x, y)

    def redo(self, view: str) -> None:
        """Draw one view again; the other views of the same sheet are the references."""
        rec = self.rec
        prompt, pics, ratio = sheets.single(rec, view)
        if self._submit({**self.form.values(), "refmods": [], "prompt": prompt, "pics": pics, "ratio": ratio, "mp": "4", "count": 1,
                         "seed": -1, "upscaler": "off", "view_of": [rec["out"], view]}):
            self.say("sv_redo_q", name=self.t("sv_" + view))

    def pick_region(self, view: str):
        """Rectangle on the picture that was clicked. The part becomes an extra view, or fills the detail view of the template."""
        from .region_pick import RegionPicker
        rec = self.rec
        files = sheets.views(rec)
        label = lambda v: sheets.view_label(self.t, v)         # noqa: E731
        src = [(label(f.stem), str(f)) for f in files]
        src += [(Path(p).name, p) for p in rec["values"].get("pics") or [] if Path(p).is_file()]
        detail = view in sheets.DETAIL or view.startswith("part_")          # these show a part of the large view
        targets = [(self.t("rp_new"), "")] + [(self.t("rp_into", name=label(f.stem)), f.stem) for f in files]

        def done(path, box, redraw, target):
            part = sheets.region(rec, path, box)
            if target:
                sheets.put(rec, target, part)
            else:
                target = sheets.add_part(rec, part)
            self.show(rec)                                     # the exact cut-out is there at once
            self.say("sv_part_ok", GREEN, name=label(target))
            if redraw and self._submit({**self.form.values(), "mp": "4", "count": 1, "seed": -1, "upscaler": "off",
                                        **sheets.sharpen_job(rec, part), "view_of": [rec["out"], target], "same_as": part}):
                self.say("sv_redo_q", name=label(target))
        return RegionPicker(self, self.t, self.t("rp_title", name=label(view)), src, done,
                            start=0 if detail else [f.stem for f in files].index(view), targets=targets, target=view if detail else "")

    def replace(self, view: str, path: str = "") -> None:
        path = path or filedialog.askopenfilename(filetypes=[("PNG / JPG / WebP", "*.png *.jpg *.jpeg *.webp")])
        if path:
            sheets.put(self.rec, view, path)
            self.show(self.rec)

    def _event(self, kind: str, job: dict) -> None:
        if kind != "finished" or job.get("mode") != self.form.mode:
            return
        v = job.get("values") or {}
        if v.get("view_of"):
            out, view = v["view_of"]
            rec = next((r for r in self.app.queue.history if r["out"] == out), None)
            if job.get("status") != "done" or not rec:
                return self.say("oc_fail", RED, err=str(job.get("error") or job.get("status"))[:300])
            name = sheets.view_label(self.t, view)
            if v.get("same_as"):                               # a sharpened part must still show what was framed
                if not Path(v["same_as"]).is_file() or not sheets.same_picture(v["same_as"], job["out"]):
                    return self.say("sv_part_kept", RED, name=name)
                if view.startswith("part_") and view not in (sheets.state(rec).get("extra") or []):
                    return None                                # removed in the meantime
            sheets.put(rec, view, job["out"], drawn=not v.get("same_as"))
            self.say("sv_redo_ok", GREEN, name=name)
            if self.rec and self.rec["out"] == out:
                self.show(rec)
        elif sheets.usable(job):
            left = sum(1 for j in self.app.queue.jobs if (j.get("values") or {}).get("sheet_name") is not None)
            self.say("oc_check" if self.h3 else "oc_check_ideo", GREEN, name=sheets.title(job), left=left)
            self.show(next((r for r in self.app.queue.history if r["out"] == job["out"]), job))
        elif v.get("sheet_name") is not None:
            self.say("oc_fail", RED, err=str(job.get("error") or job.get("status"))[:300])

    # ---- 3. build
    def build_all(self) -> None:
        self.refresh()
        todo = [r for r in reversed(self._recs) if (r.get("values") or {}).get("sheet_name") is not None
                and not sheets.state(r).get("built") and sheets.chosen(r)]
        if not todo:
            return self.say("sv_all_none", RED)
        if messagebox.askokcancel(self.t("app_title"), self.t("sv_all_ask", n=len(todo)) + "\n\n"
                                  + "\n".join(sheets.title(r) for r in todo[:25]) + ("\n…" if len(todo) > 25 else ""), parent=self):
            self.build(todo)

    def build(self, recs: list[dict]) -> None:
        if not recs or not recs[0]:
            return
        single = self.name.get().strip() if len(recs) == 1 and not (recs[0]["values"].get("sheet_name") or "") else ""
        for b in (self.b_one, self.b_all):
            b.configure(state="disabled")
        s = self.app.settings

        def work():
            done, bad = [], []
            for i, r in enumerate(recs, 1):
                self.app.call_soon(lambda i=i, r=r: self.say("sv_building", i=i, n=len(recs), name=sheets.title(r)))
                try:
                    done.append(rb.from_sheet(s, r, single).name)
                except Exception as e:  # noqa: BLE001 - go on with the other ones
                    bad.append(f"{sheets.title(r)}: {e}")

            def fin():
                for b in (self.b_one, self.b_all):
                    b.configure(state="normal")
                self.refresh()
                if bad:
                    self.say("oc_fail", RED, err=" / ".join(bad)[:400])
                else:
                    self.say("oc_done", GREEN, name="、".join(done[:8]) + ("…" if len(done) > 8 else ""))
            self.app.call_soon(fin)
        threading.Thread(target=work, daemon=True).start()

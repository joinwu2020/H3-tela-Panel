# -*- coding: utf-8 -*-
"""Music video tab: the shared settings (a ModeForm) with the list of windows below. The work itself is in mv.py."""
from __future__ import annotations

import copy
import hashlib
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import core, mv, mv_cast
from .widgets import ModeForm, open_path

RED, GREEN, BLUE, GREY = "#c00", "#080", "#06c", "#888"
FPS = core.FPS


def clock(frame: float) -> str:
    s = frame / FPS
    return f"{int(s // 60)}:{s % 60:05.2f}"


class MvForm(ModeForm):
    def __init__(self, master, app) -> None:
        super().__init__(master, app, "mv")

    def defaults(self) -> dict:
        """The setup that was tested for lip-sync: Pika 6 steps and the dance LoRAs that are installed."""
        v = core.default_values("mv")
        have = core.scan_models(self.app.settings).get("loras", [])
        v.update(preset="pika6", loras=[[hit, st, "auto"] for name, st in core.MV_LORAS for hit in [core.find_lora(have, name)] if hit])
        return v

    def load_state(self) -> None:
        self.set_values(core.load_json(core.DATA / "form_mv.json", None) or self.defaults())
        self.refresh_saved()

    def reset(self) -> None:
        self.set_values(self.defaults())

    def values(self) -> dict:
        return {**super().values(), "mv": self.mv.m}

    def set_values(self, v: dict) -> None:
        self.mv.m = {}                                         # so that a new window length does not touch the old list
        super().set_values(mv_cast.from_old(v))
        self.mv.restore(v.get("mv"))

    def load_job(self, r: dict) -> None:
        """Back from the history: the whole page as it was. Runs of older versions did not keep it: what they know."""
        v, film = r["values"], None
        if v.get("form"):
            new = copy.deepcopy(v["form"])
        else:
            job, now = v.get("mv_job") or {}, self.values()
            base = now if job.get("song") == now["song"] else core.default_values("mv")
            new = {**base, **{k: v[k] for k in core.default_values("ref") if k in v and k in base and k not in ("prompt", "pics", "seconds")},
                   **{k: v[k] for k in ("checkpoint", "preset", "loras", "prompt_neg") if k in v},
                   **{k: x for k, x in job.items() if k not in ("rests", "total")}}
            if base is not now:                                # the pictures that are nobody are the places
                who = {c[0] for c in job.get("cast") or []}
                new["sets"] = [[p, ""] for p in v.get("pics") or [] if p not in who]
        if r.get("status") == "done" and v.get("mv_run") == "film" and Path(r["out"]).is_file():
            film = {"out": r["out"], "seed": r.get("seed", 0)}
            for h in self.app.queue.history:                   # upscaled already: not again for new subtitles
                w = h.get("values") or {}
                if w.get("mv_run") == "up" and h.get("status") == "done" and w["mv_m"]["film"].get("out") == r["out"]:
                    film["up"] = {"out": h["out"], "spec": w["upscaler"]}
                    break
        if (new.get("mv") or {}).get("rows"):
            new["mv"] = {**new["mv"], "film": film or {}}
        self.set_values({**new, "seed": r.get("seed", -1)})
        self.mv.test = ""
        self.save_state()
        if not v.get("form"):
            self.app.status(self.t("old_job_part"))

    def submit(self) -> None:
        self.mv.render_song()

    def show_cmd(self) -> None:
        s = self.app.settings
        try:
            v = self.mv.job(None)
            plan = core.build_plan("ref", v, s, core.output_dir(s) / "mv_preview.mp4", max(0, int(v.get("seed") or 0)))
            self.app.show_text(self.t("show_cmd"), core.command_preview(core.render_command(plan, s)) + ("" if int(v.get("seed") or 0) > 0 else "\n\n" + self.t("cmd_note_seed")))
        except core.JobError as e:
            self._err(e)


class MvPanel(ttk.Frame):
    def __init__(self, form) -> None:
        super().__init__(form)
        self.form, self.app, self.t = form, form.app, form.t
        self.m: dict = {}                                     # see mv.analyse
        self.busy, self._filling, self._i, self._later, self.test = False, False, -1, None, ""
        self._lacking = False
        self._stage: list = []                                 # who and where per window, see mv.on_screen
        self._last = 0.0                                      # time of the last queued run

        a = ttk.Frame(self)
        a.pack(fill="x")
        for key, fn in (("mv_cut", self.analyse), ("mv_play", self.play), ("mv_try", self.render_some),
                        ("mv_song", self.put_song), ("mv_open", self.open_clip)):
            ttk.Button(a, text=self.t(key), command=fn).pack(side="left", padx=(0, 6))
        self.msg = ttk.Label(self, text=self.t("mv_hint"), foreground=GREY, justify="left")
        self.msg.pack(fill="x", pady=4)
        self.bind("<Configure>", lambda e: self.msg.configure(wraplength=max(200, e.width - 10)))
        self.cv = tk.Canvas(self, height=54, highlightthickness=0, background="#1b1f24")
        self.cv.pack(fill="x")
        self.cv.bind("<Button-1>", self._click_wave)
        self.cv.bind("<Configure>", lambda _e: self._draw())

        box = ttk.Frame(self)
        box.pack(fill="both", expand=True, pady=(4, 0))
        cols = (("n", 40), ("t", 140), ("shot", 110), ("who", 110), ("set", 110), ("lyr", 240), ("act", 240))
        self.tv = ttk.Treeview(box, columns=[c for c, _ in cols], show="headings", height=8, selectmode="extended")
        for c, w in cols:
            wide = c in ("lyr", "act")
            self.tv.heading(c, text=self.t("mv_c_" + c))
            self.tv.column(c, width=w, minwidth=80 if wide else w, stretch=wide, anchor="center" if c in ("n", "t") else "w")
        sb = ttk.Scrollbar(box, command=self.tv.yview)
        self.tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tv.pack(side="left", fill="both", expand=True)
        self.tv.bind("<<TreeviewSelect>>", lambda _e: self._show())

        e = ttk.Frame(self)
        e.pack(fill="x", pady=(6, 0))
        ttk.Label(e, text=self.t("mv_c_shot")).pack(side="left")
        self.shot = ttk.Combobox(e, state="readonly", width=14, values=[self.t("mv_shot_" + k) for k in mv.SHOTS])
        self.shot.pack(side="left", padx=(4, 10))
        self.shot.bind("<<ComboboxSelected>>", lambda _e: self._set_shot())
        ttk.Label(e, text=self.t("mv_c_who")).pack(side="left")
        self.who = ttk.Combobox(e, state="readonly", width=18)
        self.who.pack(side="left", padx=(4, 10))
        self.who.bind("<<ComboboxSelected>>", lambda _e: self._set_who())
        ttk.Label(e, text=self.t("mv_c_act")).pack(side="left")
        ttk.Label(e, text=self.t("mv_act_hint"), foreground=GREY).pack(side="right")
        self.act = tk.StringVar()
        ttk.Entry(e, textvariable=self.act).pack(side="left", padx=4, fill="x", expand=True)
        self.act.trace_add("write", lambda *_: self._set_act())
        p = ttk.Frame(self)
        p.pack(fill="x", pady=(6, 2))
        self.p_lab = ttk.Label(p, text=self.t("mv_prompt"))
        self.p_lab.pack(side="left")
        ttk.Button(p, text=self.t("mv_auto"), command=self._auto).pack(side="right")
        q = ttk.Frame(self)
        q.pack(fill="x")
        self.tx = tk.Text(q, height=8, wrap="word", undo=True, font=("Microsoft JhengHei UI", 10))
        s2 = ttk.Scrollbar(q, command=self.tx.yview)
        self.tx.configure(yscrollcommand=s2.set)
        s2.pack(side="right", fill="y")
        self.tx.pack(side="left", fill="both", expand=True)
        self.tx.bind("<<Modified>>", self._typed)
        self.tx.bind("<<Paste>>", self._pasted)

        for key in ("prompt_mode", "light", "scene_note"):     # the automatic prompt follows the settings
            form.widgets[key].trace_add("write", lambda *_: self._soon())
        form.widgets["window"].trace_add("write", lambda *_: self._relay())
        self.cast, self.sets = form.widgets["cast"], form.widgets["sets"]
        self.cast.on_change = self._cast_changed
        self.sets.on_change = self._soon
        self.sets.picked = lambda: mv_cast.spec_of(self.picked())
        self._cast_changed()
        self._text = ("",)
        form.prompt.bind("<<Modified>>", self._prompt_changed)
        self.app.on_event(self._event)

    # ---- state
    def rows(self) -> list[dict]:
        return self.m.get("rows") or []

    def restore(self, m) -> None:
        self.m = m if isinstance(m, dict) and m.get("rows") else {}      # lists of older versions had another layout
        self.fill(0)
        self._relay()

    def _relay(self) -> None:
        """Another window length: the same song in other windows; shots and actions stay at their time."""
        win = self.form.widgets["window"].get()
        if self.rows() and win.isdigit() and win != self.m["win"]:
            old, kept = self.rows(), self.m.setdefault("kept_sets", {})
            kept[self.m["win"]] = self.sets.get()
            mv.lay_out(self.m, win)
            was = dict(kept.get(win) or [])                    # a length used before: the windows as they were
            for r in self.sets.rows:                           # the sets stay at their part of the song as well
                r["var"].set(was[r["path"]] if r["path"] in was else mv_cast.remap(r["var"].get(), old, self.rows()))
            self.fill(0)
            self._soon()

    def _prompt_changed(self, _e=None) -> None:
        if self.form.prompt.edit_modified():                   # typed, pasted, dropped or loaded
            self.form.prompt.edit_modified(False)
            self._soon()

    def _called(self, i: int, kind: str) -> str:
        """男1, 女2, 動物3 …: the number is that of <Subject N> and <Picture N>."""
        return f"{self.t('mv_kind_' + kind) if kind else self.t('f_cast')}{i + 1}"

    def _people(self) -> list:
        return mv_cast.people({"cast": self.cast.get()})

    def _cast_changed(self) -> None:
        cast = self._people()
        self.sets.number_from(len(cast) + 1)
        self._who = ["", *(c[0] for c in cast), *([mv_cast.ALL] if len(cast) > 1 else [])]
        self.who.configure(values=[self.t("mv_who_auto"), *(f"{self._called(i, k)}  {Path(p).stem}" for i, (p, k) in enumerate(cast)),
                                   *([self.t("mv_who_all")] if len(cast) > 1 else [])])
        self._check_kinds()
        self._soon()

    def _check_kinds(self) -> None:
        """The lyrics name a voice that no character has."""
        marks = {x[2] for x in self.m.get("sung") or [] if len(x) > 2}
        cast = self._people()
        lacks = [k for k in sorted(marks - {"", "all"}) if mv_cast.voice(cast, k) is None] if cast else []
        if lacks:
            self.say("mv_no_kind", RED, kind=" / ".join(k if k.isdigit() else self.t("mv_kind_" + k) for k in lacks))
        elif self._lacking:
            self.say("mv_hint", GREY)
        self._lacking = bool(lacks)

    def _soon(self) -> None:
        if self._later:
            self.after_cancel(self._later)
        self._later = self.after(300, self._follow)

    def say(self, key: str, color: str = BLUE, **kw) -> None:
        self.msg.configure(text=self.t(key, **kw), foreground=color)

    def picked(self) -> list[int]:
        return [int(x) for x in self.tv.selection()]

    def folder(self) -> Path:
        v = self.form.widgets
        key = hashlib.sha1((v["song"].get() + "|" + v["voice"].get()).encode("utf-8")).hexdigest()[:10]
        return core.DATA / "mv" / key

    # ---- list
    def _row(self, n: int) -> tuple:
        r, parts = self.rows()[n], self._parts()
        cast, sets = self._people(), self.sets.get()
        who, place = self._stage[n] if n < len(self._stage) else ([], -1)
        names = "" if r["shot"] == "scene" else " + ".join(self._called(i, cast[i][1]) for i in who if i < len(cast))
        place = f"{self.t('mv_set')}{len(cast) + place + 1}  {Path(sets[place][0]).stem}" if 0 <= place < len(sets) else ""
        words = " / ".join(x for t, x in self.m["lines"] if r["a"] <= t * FPS < r["b"])
        return n + 1, f"{clock(r['a'])} – {clock(r['b'])}", self.t("mv_shot_" + r["shot"]), names, place, words, \
            self.t("mv_by_hand") if r["prompt"] else \
            self.t("mv_part", n=min(n + 1, len(parts))) if parts else r["act"]

    def _plan(self) -> None:
        self._stage = mv.on_screen(self.m, {"cast": self.cast.get(), "sets": self.sets.get()}) if self.rows() else []

    def fill(self, select: int = 0) -> None:
        self._plan()
        self.tv.delete(*self.tv.get_children())
        for n in range(len(self.rows())):
            self.tv.insert("", "end", iid=str(n), values=self._row(n))
        if select < len(self.rows()):
            self.tv.selection_set(str(select))
            self.tv.see(str(select))
        self._show()

    def refresh_rows(self) -> None:
        self._plan()
        for n in range(len(self.rows())):
            self.tv.item(str(n), values=self._row(n))

    # ---- picture of the song
    def _draw(self) -> None:
        c, W, H = self.cv, self.cv.winfo_width(), 54
        c.delete("all")
        wave, total = self.m.get("wave") or [], self.m.get("total") or 0
        if not wave or not total or W < 50:
            return
        total = max(total, self.rows()[-1]["b"])
        top, x_of = max(wave) or 1, lambda f: f / total * W
        for a, b in self.m["rests"]:
            c.create_rectangle(x_of(a * FPS), 0, x_of(b * FPS), H, fill="#2f3a2f", outline="")
        for n, r in enumerate(self.rows()[1:], 1):             # where two windows are blended
            c.create_rectangle(x_of(r["a"]), H - 6, x_of(self.rows()[n - 1]["b"]), H, fill="#a85", outline="")
        pts = []
        for k, y in enumerate(wave):
            pts += [min(W, k * self.m["wave_dt"] * FPS / total * W), H - 7 - (H - 12) * (y / top)]
        if len(pts) >= 4:
            c.create_line(*pts, fill="#7fb7ff")
        for n, r in enumerate(self.rows()):
            if n in self.picked():
                c.create_rectangle(x_of(r["a"]), 1, x_of(r["b"]) - 1, H - 2, outline="#ffcc55", width=2)
            c.create_line(x_of(r["a"]), 0, x_of(r["a"]), H, fill="#ff8866")
            c.create_text(x_of(r["a"]) + 4, 8, text=str(n + 1), anchor="w", fill="#ddd", font=("Arial", 8))

    def _click_wave(self, e) -> None:
        if self.rows():
            f = e.x / max(1, self.cv.winfo_width()) * max(self.m["total"], self.rows()[-1]["b"])
            n = max(k for k, r in enumerate(self.rows()) if r["a"] <= max(0, f))
            self.tv.selection_set(str(n))
            self.tv.see(str(n))

    # ---- editor of one window
    def _show(self) -> None:
        sel = self.picked()
        self._i = sel[0] if sel else -1
        r = self.rows()[self._i] if sel else None
        self._filling = True
        self.shot.set(self.t("mv_shot_" + r["shot"]) if r else "")
        who = r.get("who", "") if r else ""
        self.who.set(self.who["values"][self._who.index(who) if who in self._who else 0] if r else "")
        self.act.set(r["act"] if r else "")
        self._filling = False
        self._show_prompt()
        self._draw()

    def _label(self) -> None:
        r = self.rows()[self._i] if self._i >= 0 else None
        self.p_lab.configure(text=self.t("mv_prompt") + (f"  #{self._i + 1}" if r else "") + (" " + self.t("mv_edited") if r and r["prompt"] else ""))

    def _show_prompt(self) -> None:
        self._filling = True
        self.tx.delete("1.0", "end")
        self.tx.insert("1.0", mv.beat(self.m, self._i, self.form.values()) if self._i >= 0 else "")
        self.tx.edit_reset()
        self.tx.edit_modified(False)
        self._filling = False
        self._label()

    def _typed(self, _e=None) -> None:
        if not self.tx.edit_modified():
            return
        self.tx.edit_modified(False)
        if self._filling or self._i < 0:
            return
        r, text = self.rows()[self._i], self.tx.get("1.0", "end").strip()
        r["prompt"] = ""
        if text != mv.beat(self.m, self._i, self.form.values()):
            r["prompt"] = text.replace("||", " ")               # || would start another window
        self.refresh_rows()
        self._label()

    def _pasted(self, _e=None):
        """A prompt with || pasted into the box of one window: one part per window from here on, the last one repeats."""
        try:
            text = self.clipboard_get()
        except tk.TclError:
            return None
        parts = mv.split(text)
        if len(parts) < 2 or self._i < 0:
            return None                                        # ordinary text
        rows = self.rows()[self._i:]
        for n, r in enumerate(rows):
            r["prompt"] = parts[min(n, len(parts) - 1)]
        self.refresh_rows()
        self._show_prompt()
        self._say_parts(len(parts), len(rows))
        return "break"

    def _say_parts(self, n: int, w: int) -> None:
        self.say("mv_pasted" + ("" if n == w else "_few" if n < w else "_many"), RED if n > w else GREEN, n=n, w=w)

    def _parts(self) -> list[str]:
        custom = self.form.widgets["prompt_mode"].get() == "custom"
        return mv.split(self.form.prompt.get("1.0", "end")) if custom else []

    def _follow(self) -> None:
        """The settings or the prompt above changed."""
        self._later = None
        text = self.form.prompt.get("1.0", "end")
        if text != self._text[0] and mv.is_own(text) and not mv.is_own(self._text[0]):
            self.form.widgets["prompt_mode"].set("custom")     # a finished prompt was pasted: use it as it is
        parts = self._parts()
        state = (text, len(self.rows()), len(parts), self.cast.get(), self.sets.get())
        if self.rows() and state != self._text:
            self.refresh_rows()
            if parts and state[:3] != self._text[:3]:
                self._say_parts(len(parts), len(self.rows()))
        self._text = state
        self._show_prompt()

    def _auto(self) -> None:
        for n in self.picked():
            self.rows()[n]["prompt"] = ""
        self.refresh_rows()
        self._show_prompt()

    def _set_shot(self) -> None:
        for n in self.picked():
            self.rows()[n]["shot"] = mv.SHOTS[self.shot.current()]
        self.refresh_rows()
        self._show_prompt()

    def _set_who(self) -> None:
        for n in self.picked():
            self.rows()[n]["who"] = self._who[self.who.current()]
        self.refresh_rows()
        self._show_prompt()

    def _set_act(self) -> None:
        if self._filling or self._i < 0:
            return
        for n in self.picked():
            self.rows()[n]["act"] = self.act.get().replace("||", " ").strip()
        self.refresh_rows()
        self._show_prompt()

    # ---- song
    def _need(self) -> dict:
        v = self.form.values()
        if not v["song"] or not Path(v["song"]).is_file():
            raise core.JobError("err_mv_song")
        if not self.rows():
            raise core.JobError("err_mv_rows")
        return v

    def analyse(self) -> None:
        v = self.form.values()
        if not v["song"] or not Path(v["song"]).is_file():
            return self.form._err(core.JobError("err_mv_song"))
        if self.busy or (any(r["act"] or r["prompt"] for r in self.rows())
                         and not messagebox.askyesno(self.t("mv_cut"), self.t("mv_recut_ask"), parent=self)):
            return None
        self.busy = True
        self.say("mv_busy")

        def work() -> None:
            try:
                m = mv.analyse(v["song"], v["voice"], v["lyric"], v["window"], self.app.settings)
                self.app.call_soon(lambda: self._analysed(m, None))
            except Exception as e:  # noqa: BLE001
                self.app.call_soon(lambda e=e: self._analysed(None, e))
        threading.Thread(target=work, daemon=True).start()
        return None

    def _analysed(self, m, err) -> None:
        self.busy = False
        if err is not None:
            self.say("mv_hint", GREY)
            return self.form._err(err)
        self.m = m
        self.fill(0)
        self._relay()                                          # the window length may have been changed meanwhile
        self.say("mv_cut_ok" if m["rests"] else "mv_no_rest", GREEN if m["rests"] else RED, n=len(m["rows"]), w=m["win"],
                 sec=f"{m['total'] / FPS:.1f}", q=len(m["rests"]))
        self._check_kinds()
        self.form.save_state()
        self._soon()
        return None

    def play(self) -> None:
        try:
            v, sel = self._need(), self.picked() or [0]
            a, b = self.rows()[sel[0]]["a"], self.rows()[sel[-1]]["b"]
            open_path(mv.cut_audio(v["voice"] or v["song"], a, b - a, self.folder() / f"listen_{a}_{b}.wav", self.app.settings))
        except core.JobError as e:
            self.form._err(e)

    # ---- rendering
    def job(self, some: list[int] | None) -> dict:
        v = self._need()
        first, last = (some[0], some[-1]) if some else (0, len(self.rows()) - 1)
        out = mv.job_values(self.m, first, last, v, self.folder(), self.app.settings)
        out["mv_run"] = "test" if some else "film"
        out["form"] = copy.deepcopy(v)                         # for 載回表單
        out["mv_from"] = self.rows()[first]["a"]
        # several songs can wait in the queue: each run carries what its MV file needs
        out["mv_job"] = {**{k: v.get(k) or "" for k in ("song", "voice", "lyric", "subs", "cast", "final_up", "light", "prompt_mode", "scene_note")}, "rests": self.m["rests"], "total": self.m["total"]}
        return out

    def _submit(self, some: list[int] | None) -> None:
        name = "test" if some else "film"
        if time.time() - self._last < 1:                       # a double click is one run
            return None
        try:
            v = self.job(some)
            up = v["mv_job"]["final_up"]
            if not some and up not in ("", "off"):
                core.resolve_upscaler(up, self.app.settings)       # a missing model is reported now, not after the song
            self.app.queue.submit("ref", v)
        except core.JobError as e:
            return self.form._err(e)
        self._last = time.time()
        self.form.save_state()
        n = some[-1] - some[0] + 1 if some else len(self.rows())
        return self.say("mv_queued_" + name, BLUE, n=n, sec=f"{v['seconds']:.1f}")

    def render_song(self) -> None:
        self._submit(None)

    def render_some(self) -> None:
        self._submit(self.picked() or [0])

    def _event(self, kind: str, job: dict) -> None:
        name = (job.get("values") or {}).get("mv_run") if isinstance(job, dict) else None
        if not name or kind not in ("started", "finished", "removed"):
            return
        if kind == "started":
            return self.say("mv_run_" + name)
        if kind == "removed" or job.get("cancel") or job.get("status") == "cancelled":
            return self.say("mv_stopped", GREY)
        if name == "up":
            if job.get("status") != "done":
                return self.say("mv_up_failed", RED)
            v, m = job["values"]["mv_job"], job["values"]["mv_m"]
            m["film"]["up"] = {"out": job["out"], "spec": job["values"]["upscaler"]}
            if (self.m.get("film") or {}).get("out") == m["film"]["out"]:
                self.m["film"] = m["film"]
                self.form.save_state()
            return self._export(m, v)
        if job.get("status") != "done":
            return self.say("mv_failed", RED)
        if name == "test":
            self.test = job["out"]
            self.say("mv_test_ok", GREEN, name=Path(job["out"]).name)
            v = job["values"].get("mv_job") or {}
            if v and mv.needs_finish(v) and not self.busy:     # the same subtitles and song as the whole film
                self._export({"rests": v["rests"], "total": v["total"], "film": {"out": job["out"], "from": job["values"].get("mv_from", 0)}}, {**v, "final_up": "off"})
            return None
        v = job["values"].get("mv_job") or self.form.values()
        m = {"rests": v.get("rests", self.m.get("rests")), "total": v.get("total", self.m.get("total")),
             "film": {"out": job["out"], "seed": job.get("seed", 0)}}
        if self.rows() and v["song"] == self.form.widgets["song"].get():     # still the song on this page
            self.m["film"], self.test = m["film"], ""
            self.form.save_state()
        return self._export(m, v)

    def open_clip(self) -> None:
        for p in (self.test, (self.m.get("film") or {}).get("mv"), ((self.m.get("film") or {}).get("up") or {}).get("out"), (self.m.get("film") or {}).get("out")):
            if p and Path(p).is_file():
                return open_path(p)
        return None

    def put_song(self) -> None:
        """MV file once more, e.g. after a change of the lyrics or their style."""
        try:
            v = self._need()
            if not mv.ready(self.m):
                raise core.JobError("err_mv_missing")
        except core.JobError as e:
            return self.form._err(e)
        return None if self.busy else self._export(self.m, v)

    def _export(self, m: dict, v: dict) -> None:
        """MV file: lyrics on the picture and / or the full song. Runs by itself after a whole song, when there is something to do."""
        film, spec = m["film"], v.get("final_up") or "off"
        up = film.get("up") or {}
        if spec == "off":
            film.pop("up", None)
        elif up.get("spec") != spec or not Path(up.get("out") or "?").is_file():
            film.pop("up", None)
            try:                                               # generate → upscale → subtitles
                self.app.queue.submit_upscale(film["out"], spec, note={"mv_run": "up", "mv_job": {k: v.get(k) or "" for k in ("song", "voice", "lyric", "subs", "cast", "final_up")},
                                                                       "mv_m": {"rests": m["rests"], "total": m["total"], "film": dict(film)}})
            except core.JobError as e:
                return self.form._err(e)
            return self.say("mv_upscaling")
        if not mv.needs_finish(v):
            film.pop("mv", None)
            self.say("mv_plain_ok", GREEN, name=Path(mv.picture_of(film)).name)
            return None
        self.busy = True
        self.say("mv_joining")
        src = Path(film["out"])                                # named after its clip, next to it: both belong to the same .meta.json
        subs = v.get("subs") != "off" and v.get("lyric") and Path(v["lyric"]).is_file()
        dst = self.app.queue._free_name(src.with_name(f"{src.stem}_{'sub' if subs else 'film'}.mp4"))

        def work() -> None:
            err = None
            try:
                mv.finish(m, v, dst, self.app.settings)
            except Exception as e:  # noqa: BLE001
                err = e
            self.app.call_soon(lambda: self._done(m, dst, err))
        threading.Thread(target=work, daemon=True).start()
        return None

    def _done(self, m: dict, dst: Path, err) -> None:
        self.busy = False
        if err is not None:
            self.say("mv_hint", GREY)
            return self.form._err(err)
        try:
            core.film_meta([m["film"]["out"]], dst, **({"final_up": up["spec"]} if (up := m["film"].get("up")) else {}))
        except OSError:                                        # only information, the film is there
            pass
        if "from" in m["film"]:
            self.test = str(dst)
            return self.say("mv_test_ok", GREEN, name=dst.name)
        m["film"]["mv"] = str(dst)
        self.form.save_state()
        self.say("mv_join_ok", GREEN, name=dst.name)
        return None

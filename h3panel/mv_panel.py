# -*- coding: utf-8 -*-
"""Music video tab: the shared settings (a ModeForm) with the segment list below. The work itself is in mv.py."""
from __future__ import annotations

import hashlib
import threading
import time
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from . import core, mv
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
        """The setup that was tested for lip-sync: Pika 6 steps, dance LoRAs that are installed, latent upscale if present."""
        s = self.app.settings
        v = core.default_values("mv")
        have = core.scan_models(s).get("loras", [])
        v.update(preset="pika6", loras=[[hit, st, "auto"] for name, st in core.MV_LORAS for hit in [core.find_lora(have, name)] if hit])
        if core.find_latent_upscaler("lms", s):
            v["latent_up"] = "lms"
        return v

    def load_state(self) -> None:
        self.set_values(core.load_json(core.DATA / "form_mv.json", None) or self.defaults())
        self.refresh_saved()

    def reset(self) -> None:
        self.set_values(self.defaults())

    def values(self) -> dict:
        return {**super().values(), "mv": self.mv.state()}

    def set_values(self, v: dict) -> None:
        super().set_values(v)
        self.mv.restore(v.get("mv"))

    def submit(self) -> None:
        self.mv.render_all()

    def show_cmd(self) -> None:
        """The command of the selected segment."""
        s = self.app.settings
        try:
            i = self.mv.need()
            v = mv.job_values(self.mv.m, i, self.values(), self.mv.folder(), s)
            plan = core.build_plan("ref", v, s, core.output_dir(s) / "mv_preview.mp4", max(0, int(v.get("seed") or 0)))
            self.app.show_text(self.t("show_cmd"), core.command_preview(core.render_command(plan, s)))
        except core.JobError as e:
            self._err(e)


class MvPanel(ttk.Frame):
    def __init__(self, form) -> None:
        super().__init__(form)
        self.form, self.app, self.t = form, form.app, form.t
        self.m: dict = {"total": 0, "rests": [], "lines": [], "segs": [], "wave": [], "wave_dt": 0.1}
        self.busy, self._filling, self._i = False, False, -1
        self.wait: dict[str, str] = {}                        # segment id → queued / running / error

        a = ttk.Frame(self)
        a.pack(fill="x")
        for key, fn in (("mv_cut", self.analyse), ("mv_split", self.split), ("mv_merge", self.merge), ("mv_play", self.play)):
            ttk.Button(a, text=self.t(key), command=fn).pack(side="left", padx=(0, 6))
        b = ttk.Frame(self)
        b.pack(fill="x", pady=(4, 0))
        for key, fn in (("mv_gen_all", self.render_all), ("mv_gen_sel", self.render_selected), ("mv_open", self.open_clip),
                        ("mv_join", self.join)):
            ttk.Button(b, text=self.t(key), command=fn).pack(side="left", padx=(0, 6))
        self.msg = ttk.Label(self, text=self.t("mv_hint"), foreground=GREY, justify="left")
        self.msg.pack(fill="x", pady=4)
        self.bind("<Configure>", lambda e: self.msg.configure(wraplength=max(200, e.width - 10)))
        self.cv = tk.Canvas(self, height=54, highlightthickness=0, background="#1b1f24")
        self.cv.pack(fill="x")
        self.cv.bind("<Button-1>", self._click_wave)
        self.cv.bind("<Configure>", lambda _e: self._draw())

        box = ttk.Frame(self)
        box.pack(fill="both", expand=True, pady=(4, 0))
        cols = (("on", 34), ("n", 34), ("t", 130), ("len", 60), ("win", 36), ("shot", 110), ("txt", 320), ("st", 130))
        self.tv = ttk.Treeview(box, columns=[c for c, _ in cols], show="headings", height=8, selectmode="extended")
        for c, w in cols:
            self.tv.heading(c, text="#" if c == "n" else self.t("mv_c_" + c))
            self.tv.column(c, width=w, minwidth=w if c != "txt" else 80, stretch=c == "txt", anchor="w" if c in ("txt", "shot", "st") else "center")
        sb = ttk.Scrollbar(box, command=self.tv.yview)
        self.tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tv.pack(side="left", fill="both", expand=True)
        self.tv.bind("<<TreeviewSelect>>", lambda _e: self._show())
        self.tv.bind("<Button-1>", self._click_on, add="+")
        self.tv.bind("<Double-Button-1>", lambda _e: self.open_clip())
        self.tv.tag_configure("off", foreground="#999")

        e = ttk.Frame(self)
        e.pack(fill="x", pady=(6, 0))
        ttk.Label(e, text=self.t("mv_start")).pack(side="left")
        self.start = tk.StringVar()
        w = ttk.Entry(e, textvariable=self.start, width=9)
        w.pack(side="left", padx=(4, 10))
        w.bind("<Return>", lambda _e: self._move_start())
        w.bind("<FocusOut>", lambda _e: self._move_start())
        ttk.Label(e, text=self.t("mv_c_shot")).pack(side="left")
        self.shot = ttk.Combobox(e, state="readonly", width=14, values=[self.t("mv_shot_" + k) for k in mv.SHOTS])
        self.shot.pack(side="left", padx=(4, 10))
        self.shot.bind("<<ComboboxSelected>>", lambda _e: self._set_shot())
        ttk.Label(e, text=self.t("mv_act")).pack(side="left")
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
        self._later = None
        for key in ("singer_note", "scene_note", "singer_type", "window"):     # the automatic prompt follows the settings
            form.widgets[key].trace_add("write", lambda *_: self._soon())
        form.widgets["pics"].on_change = self._soon
        form.prompt.bind("<KeyRelease>", lambda _e: self._soon(), add="+")
        self.app.on_event(self._event)

    # ---- state
    def state(self) -> dict:
        return self.m

    def restore(self, m) -> None:
        self.m = m if isinstance(m, dict) and m.get("segs") else {"total": 0, "rests": [], "lines": [], "segs": [], "wave": [], "wave_dt": 0.1}
        self._i = -1
        self.fill(0)

    def _soon(self) -> None:
        if self._later:
            self.after_cancel(self._later)
        self._later = self.after(300, lambda: (setattr(self, "_later", None), self.refresh_rows(), self._show_prompt()))

    def say(self, key: str, color: str = BLUE, **kw) -> None:
        self.msg.configure(text=self.t(key, **kw), foreground=color)

    def need(self) -> int:
        """Index of the selected segment."""
        if not self.m["segs"]:
            raise core.JobError("err_mv_segs")
        sel = self.picked()
        return sel[0] if sel else 0

    def picked(self) -> list[int]:
        return [int(x) for x in self.tv.selection()]

    def folder(self) -> Path:
        v = self.form.widgets
        key = hashlib.sha1((v["song"].get() + "|" + v["voice"].get()).encode("utf-8")).hexdigest()[:10]
        return core.DATA / "mv" / key

    # ---- list
    def _status(self, i: int) -> str:
        g = self.m["segs"][i]
        w = self.wait.get(g.get("id", ""))
        if w:
            return self.t("mv_st_" + w)
        if mv.ready(self.m, i):
            return self.t("mv_st_ok")
        return self.t("mv_st_old" if g["out"] and Path(g["out"]).is_file() else "mv_st_none")

    def _row(self, i: int) -> tuple:
        g, (a, b) = self.m["segs"][i], mv.span(self.m, i)
        words = " / ".join(x for t, x in self.m["lines"] if a <= t * FPS < b)
        win = len(mv.windows(mv.grid(b - a), self.form.widgets["window"].get()))
        return ("✓" if g["on"] else "–", i + 1, f"{clock(a)} – {clock(b)}", f"{(b - a) / FPS:.1f}s", win,
                self.t("mv_shot_" + g["shot"]), g["act"] or words, self._status(i))

    def fill(self, select: int | None = None) -> None:
        keep = [select] if select is not None else self.picked()
        self.tv.delete(*self.tv.get_children())
        for i, g in enumerate(self.m["segs"]):
            g.setdefault("id", uuid.uuid4().hex[:8])
            self.tv.insert("", "end", iid=str(i), values=self._row(i), tags=() if g["on"] else ("off",))
        keep = [str(i) for i in keep if i is not None and 0 <= i < len(self.m["segs"])]
        if keep:
            self.tv.selection_set(keep)
            self.tv.see(keep[0])
        self._show()

    def refresh_rows(self) -> None:
        for i, g in enumerate(self.m["segs"]):
            if self.tv.exists(str(i)):
                self.tv.item(str(i), values=self._row(i), tags=() if g["on"] else ("off",))

    def _click_on(self, e) -> str | None:
        if self.tv.identify_region(e.x, e.y) == "cell" and self.tv.identify_column(e.x) == "#1" and self.tv.identify_row(e.y):
            g = self.m["segs"][int(self.tv.identify_row(e.y))]
            g["on"] = not g["on"]
            self.refresh_rows()
            return "break"
        return None

    # ---- picture of the song
    def _draw(self) -> None:
        c, W, H = self.cv, self.cv.winfo_width(), 54
        c.delete("all")
        wave, total = self.m.get("wave") or [], self.m["total"]
        if not wave or not total or W < 50:
            return
        top, x_of = max(wave) or 1, lambda f: f / total * W
        for a, b in self.m["rests"]:
            c.create_rectangle(x_of(a * FPS), 0, x_of(b * FPS), H, fill="#2f3a2f", outline="")
        pts = []
        for k, y in enumerate(wave):
            pts += [min(W, k * self.m["wave_dt"] * FPS / total * W), H - 3 - (H - 8) * (y / top)]
        if len(pts) >= 4:
            c.create_line(*pts, fill="#7fb7ff")
        sel = self.picked()
        for i in range(len(self.m["segs"])):
            a, b = mv.span(self.m, i)
            if i in sel:
                c.create_rectangle(x_of(a), 1, x_of(b) - 1, H - 2, outline="#ffcc55", width=2)
            c.create_line(x_of(a), 0, x_of(a), H, fill="#ff8866")
            c.create_text(x_of(a) + 4, 8, text=str(i + 1), anchor="w", fill="#ddd", font=("Arial", 8))

    def _click_wave(self, e) -> None:
        f = e.x / max(1, self.cv.winfo_width()) * self.m["total"]
        for i in range(len(self.m["segs"])):
            a, b = mv.span(self.m, i)
            if a <= f < b:
                self.tv.selection_set(str(i))
                self.tv.see(str(i))

    # ---- editor of one segment
    def _show(self) -> None:
        sel = self.picked()
        self._i = i = sel[0] if sel else -1
        self._filling = True
        g = self.m["segs"][i] if i >= 0 else None
        self.start.set(f"{g['start'] / FPS:.2f}" if g else "")
        self.shot.set(self.t("mv_shot_" + g["shot"]) if g else "")
        self.act.set(g["act"] if g else "")
        self._filling = False
        self._show_prompt()
        self._draw()

    def _show_prompt(self) -> None:
        g = self.m["segs"][self._i] if self._i >= 0 else None
        text = mv.prompt(self.m, self._i, self.form.values()) if g else ""
        self._filling = True
        self.tx.delete("1.0", "end")
        self.tx.insert("1.0", text)
        self.tx.edit_reset()
        self.tx.edit_modified(False)
        self._filling = False
        self.p_lab.configure(text=self.t("mv_prompt") + (f"  #{self._i + 1}" if g else "") + (" " + self.t("mv_edited") if g and g["prompt"] else ""))

    def _typed(self, _e=None) -> None:
        if not self.tx.edit_modified():
            return
        self.tx.edit_modified(False)
        if self._filling or self._i < 0:
            return
        text, g = self.tx.get("1.0", "end").strip(), self.m["segs"][self._i]
        auto = mv.prompt({**self.m, "segs": [dict(x, prompt="") for x in self.m["segs"]]}, self._i, self.form.values())
        g["prompt"] = "" if text == auto else text
        self.p_lab.configure(text=self.t("mv_prompt") + f"  #{self._i + 1}" + (" " + self.t("mv_edited") if g["prompt"] else ""))

    def _auto(self) -> None:
        for i in self.picked():
            self.m["segs"][i]["prompt"] = ""
        self._show_prompt()

    def _set_shot(self) -> None:
        for i in self.picked():
            self.m["segs"][i]["shot"] = mv.SHOTS[self.shot.current()]
        self.refresh_rows()
        self._show_prompt()

    def _set_act(self) -> None:
        if self._filling or self._i < 0:
            return
        self.m["segs"][self._i]["act"] = self.act.get().strip()
        self.refresh_rows()
        self._show_prompt()

    def _move_start(self) -> None:
        i = self._i
        if i <= 0:                                             # the first segment starts with the song
            return self._show() if i == 0 else None
        try:
            f = round(float(self.start.get()) * FPS)
        except ValueError:
            return self._show()
        segs = self.m["segs"]
        f = max(segs[i - 1]["start"] + FPS, min(mv.span(self.m, i)[1] - FPS, f))
        if f != segs[i]["start"]:
            segs[i]["start"] = f
            self.fill()
        return None

    def split(self) -> None:
        try:
            i = self.need()
        except core.JobError as e:
            return self.form._err(e)
        a, b = mv.span(self.m, i)
        if b - a < 2 * FPS:
            return None
        mids = [mv_at for x, y in self.m["rests"] for mv_at in [max((x + y) / 2, y - 0.35)] if a + FPS < mv_at * FPS < b - FPS]
        mids += [t - 0.1 for t, _ in self.m["lines"] if a + FPS < (t - 0.1) * FPS < b - FPS]
        mid = (a + b) / 2 / FPS
        near = min(mids, key=lambda t: abs(t - mid)) if mids else mid
        at = simpledialog.askfloat(self.t("mv_split"), self.t("mv_split_at", a=f"{a / FPS + 1:.1f}", b=f"{b / FPS - 1:.1f}"),
                                   initialvalue=round(near, 2), parent=self)
        if at is None:
            return None
        f = max(a + FPS, min(b - FPS, round(at * FPS)))
        self.m["segs"].insert(i + 1, mv.new_segment(f, self.m["segs"][i]["shot"]))
        self.fill(i + 1)
        return None

    def merge(self) -> None:
        sel = self.picked()
        if sel and sel[0] + 1 < len(self.m["segs"]):
            del self.m["segs"][sel[0] + 1]
            self.fill(sel[0])

    # ---- song
    def analyse(self) -> None:
        v = self.form.values()
        if not v["song"] or not Path(v["song"]).is_file():
            return self.form._err(core.JobError("err_mv_song"))
        if self.busy or (self.m["segs"] and not messagebox.askyesno(self.t("mv_cut"), self.t("mv_recut_ask"), parent=self)):
            return None
        self.busy = True
        self.say("mv_busy")
        longest = mv.SEG_MAX.get(str(v["seg_max"]), 379)

        def work() -> None:
            try:
                m = mv.analyse(v["song"], v["voice"], v["lyric"], longest, self.app.settings)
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
        self.say("mv_cut_ok" if m["rests"] else "mv_no_rest", GREEN if m["rests"] else RED, n=len(m["segs"]),
                 sec=f"{m['total'] / FPS:.1f}", q=len(m["rests"]))
        self.form.save_state()
        return None

    def play(self) -> None:
        try:
            i, v = self.need(), self.form.values()
            a, b = mv.span(self.m, i)
            open_path(mv.cut_audio(v["voice"] or v["song"], a, b - a, self.folder() / f"listen_{a}_{b}.wav", self.app.settings))
        except core.JobError as e:
            self.form._err(e)

    # ---- rendering
    def render_all(self) -> None:
        self._render([i for i, g in enumerate(self.m["segs"]) if g["on"] and not mv.ready(self.m, i)
                      and self.wait.get(g.get("id")) not in ("wait", "run")])

    def render_selected(self) -> None:
        self._render([i for i in self.picked() if self.wait.get(self.m["segs"][i].get("id")) not in ("wait", "run")], again=True)

    def _render(self, todo: list[int], again: bool = False) -> None:
        v, s = self.form.values(), self.app.settings
        try:
            if not v["song"] or not Path(v["song"]).is_file():
                raise core.JobError("err_mv_song")
            if not self.m["segs"]:
                raise core.JobError("err_mv_segs")
            if not todo:
                return self.say("mv_nothing", GREEN)
            n = 0
            for i in todo:
                g, (a, b) = self.m["segs"][i], mv.span(self.m, i)
                if b - a > 651 and str(v["window"]) == "off":
                    raise core.JobError("err_need_window")
                job = mv.job_values(self.m, i, v, self.folder(), s)
                base = int(v.get("seed") or -1)
                job["seed"] = -1 if base <= 0 or (again and g["out"]) else base + i      # a second try gets a new seed
                job["mv_seg"] = {"id": g["id"], "start": a, "frames": mv.grid(b - a)}
                self.app.queue.submit("ref", job)
                self.wait[g["id"]] = "wait"                    # at once: a second click must not queue it again
                n += 1
        except core.JobError as e:
            self.refresh_rows()
            return self.form._err(e)
        self.form.save_state()
        self.refresh_rows()
        return self.say("mv_queued", BLUE, n=n)

    def _event(self, kind: str, job: dict) -> None:
        tag = (job.get("values") or {}).get("mv_seg") if isinstance(job, dict) else None
        if not tag or kind not in ("queued", "started", "finished", "removed"):
            return
        i = next((k for k, g in enumerate(self.m["segs"]) if g.get("id") == tag["id"]), -1)
        if i < 0:
            return
        g, sid = self.m["segs"][i], tag["id"]
        if kind == "queued":
            self.wait[sid] = "wait"
        elif kind == "started":
            self.wait[sid] = "run"
        else:
            self.wait.pop(sid, None)
            if kind == "finished" and job.get("status") == "done":
                g.update(out=job["out"], seed=job.get("seed", 0), r_start=tag["start"], r_frames=tag["frames"])
                self.form.save_state()
            elif kind == "finished" and not job.get("cancel") and job.get("status") != "cancelled":
                self.wait[sid] = "bad"
        self.refresh_rows()

    def open_clip(self) -> None:
        for i in self.picked()[:1]:
            if self.m["segs"][i]["out"] and Path(self.m["segs"][i]["out"]).is_file():
                open_path(self.m["segs"][i]["out"])

    # ---- the film
    def join(self) -> None:
        song = self.form.widgets["song"].get()
        try:
            if not song or not Path(song).is_file():
                raise core.JobError("err_mv_song")
            if not self.m["segs"]:
                raise core.JobError("err_mv_segs")
        except core.JobError as e:
            return self.form._err(e)
        miss = sum(not mv.ready(self.m, i) for i in range(len(self.m["segs"])))
        if miss == len(self.m["segs"]):
            return self.form._err(core.JobError("err_mv_missing"))
        if self.busy or (miss and not messagebox.askyesno(self.t("mv_join"), self.t("mv_black_ask", n=miss), parent=self)):
            return None
        self.busy = True
        self.say("mv_joining")
        dst = core.output_dir(self.app.settings) / time.strftime("%Y%m%d") / f"MV_{Path(song).stem}_{time.strftime('%H%M%S')}.mp4"
        m = {**self.m, "segs": [dict(g) for g in self.m["segs"]]}

        def work() -> None:
            err = None
            try:
                mv.join(m, song, dst, self.app.settings, black=bool(miss))
            except Exception as e:  # noqa: BLE001
                err = e
            self.app.call_soon(lambda: self._joined(dst, err))
        threading.Thread(target=work, daemon=True).start()
        return None

    def _joined(self, dst: Path, err) -> None:
        self.busy = False
        if err is not None:
            self.say("mv_hint", GREY)
            return self.form._err(err)
        self.say("mv_join_ok", GREEN, name=dst.name)
        open_path(str(dst))
        return None

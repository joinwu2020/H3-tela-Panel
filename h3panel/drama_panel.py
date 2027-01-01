# -*- coding: utf-8 -*-
"""Short drama tab: the shared settings (a ModeForm) with the list of lines below. The work itself is in drama.py."""
from __future__ import annotations

import copy
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import core, drama, drama_chain
from .widgets import ModeForm, open_path

RED, GREEN, BLUE, GREY = "#c00", "#080", "#06c", "#888"


class DramaForm(ModeForm):
    def __init__(self, master, app) -> None:
        super().__init__(master, app, "drama")

    def values(self) -> dict:
        return {**super().values(), "own": self.drama.own, "own_shot": self.drama.own_shot}

    def set_values(self, v: dict) -> None:
        super().set_values(v)
        self.drama.own, self.drama.own_shot = dict(v.get("own") or {}), dict(v.get("own_shot") or {})
        self.drama.read(quiet=True)

    def load_job(self, r: dict) -> None:
        """Back from the history: the project and settings of that clip, its lines selected. Texts written by hand since then stay."""
        v, now = r["values"], self.values()
        if v.get("form"):
            new = {**now, **v["form"]}
        else:                                                  # runs of older versions: only what tela got
            new = {**now, **{k: v[k] for k in core.default_values("ref") if k in v and k in now and k not in ("prompt", "pics", "seconds", "window")},
                   **{k: v[k] for k in ("checkpoint", "preset", "loras", "prompt_neg") if k in v}}
            self.app.status(self.t("old_job_part"))
        for k in ("own", "own_shot"):
            new[k] = {**now[k], **((v.get("form") or {}).get(k) or {})}
        self.drama.want = list(v.get("drama") or [])
        self.set_values({**new, "seed": r.get("seed", -1)})
        self.save_state()

    def load_state(self) -> None:
        self.set_values(core.load_json(core.DATA / "form_drama.json", None) or {**core.default_values("drama"), "preset": "pika6"})
        self.refresh_saved()

    def submit(self) -> None:
        self.drama.render_rest()

    def show_cmd(self) -> None:
        s = self.app.settings
        try:
            v = self.drama.job(self.drama.units(self.drama.picked() or [self.drama.chosen()])[0])
            plan = core.build_plan("ref", v, s, Path(v["save_as"]), max(0, int(v.get("seed") or 0)))
            self.app.show_text(self.t("show_cmd"), core.command_preview(core.render_command(plan, s)) + ("" if int(v.get("seed") or 0) > 0 else "\n\n" + self.t("cmd_note_seed")))
        except core.JobError as e:
            self._err(e)


class DramaPanel(ttk.Frame):
    def __init__(self, form) -> None:
        super().__init__(form)
        self.form, self.app, self.t = form, form.app, form.t
        self.d: dict = {"lines": [], "cast": {}}               # see drama.scan
        self.own: dict[str, str] = {}                          # label → prompt written by hand (one clip per line)
        self.own_shot: dict[str, str] = {}                     # label → shot written by hand (windowed scenes)
        self.clips: dict[str, str] = {}                        # label → finished clip
        self.state: dict[str, str] = {}                        # label → wait / run / bad
        self.busy, self._filling, self._i, self._later, self._scan, self._last = False, False, -1, None, 0, 0.0
        self.want: list[str] = []                              # lines to select when the project has been read
        self._joining = False                                  # a film is being checked or joined; sending lines goes on meanwhile
        self._films: list[dict] = []                           # films to make, one after the other
        self._batches: list[dict] = []                         # lines sent together: their film follows by itself
        self._ups: dict | None = None                          # clips being upscaled before the film is joined
        self.film, self._v = "", {}

        a = ttk.Frame(self)
        a.pack(fill="x")
        for key, fn in (("dr_read", self.read), ("dr_listen", self.listen), ("dr_picture", self.picture), ("dr_try", self.render_picked),
                        ("dr_clip", self.open_clip), ("dr_join_some", self.join_picked), ("dr_join", self.join), ("dr_film", lambda: open_path(self.film) if self.film else None)):
            ttk.Button(a, text=self.t(key), command=fn).pack(side="left", padx=(0, 6))
        self.msg = ttk.Label(self, text=self.t("dr_hint"), foreground=GREY, justify="left")
        self.msg.pack(fill="x", pady=4)
        self.bind("<Configure>", lambda e: self.msg.configure(wraplength=max(200, e.width - 10)))

        box = ttk.Frame(self)
        box.pack(fill="both", expand=True)
        cols = (("label", 120), ("kind", 70), ("tone", 100), ("text", 380), ("sec", 60), ("who", 170), ("state", 110))
        self.tv = ttk.Treeview(box, columns=[c for c, _ in cols], show="headings", height=12, selectmode="extended")
        for c, w in cols:
            self.tv.heading(c, text=self.t("dr_c_" + c))
            self.tv.column(c, width=w, minwidth=60, stretch=c == "text", anchor="center" if c in ("kind", "sec") else "w")
        self.tv.tag_configure("bad", foreground=RED)
        self.tv.tag_configure("done", foreground=GREEN)
        self.tv.tag_configure("run", foreground=BLUE)
        sb = ttk.Scrollbar(box, command=self.tv.yview)
        self.tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tv.pack(side="left", fill="both", expand=True)
        self.tv.bind("<<TreeviewSelect>>", lambda _e: self._show())
        self.tv.bind("<Double-Button-1>", lambda _e: self.open_clip())

        p = ttk.Frame(self)
        p.pack(fill="x", pady=(6, 2))
        self.p_lab = ttk.Label(p, text=self.t("dr_prompt"))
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

        for key in ("shot_dir", "wave_dir"):                   # …\image and …\wave lie side by side: one fills in the other
            form.widgets[key].var.trace_add("write", lambda *_, k=key: self._sibling(k))
        for key in ("lines", "shots", "shot_dir", "wave_dir", "cast_dir"):
            form.widgets[key].var.trace_add("write", lambda *_: self._soon(self.read))
        for key in ("tail", "min_sec"):
            form.widgets[key].trace_add("write", lambda *_: self._soon(self.refresh))
        form.widgets["chain"].trace_add("write", lambda *_: self._soon(lambda: (self.refresh(), self._show(), self.report())))
        form.prompt.bind("<KeyRelease>", lambda _e: self._soon(self._show), add="+")
        self.app.on_event(self._event)

    # ---- helpers
    def say(self, key: str, color: str = BLUE, **kw) -> None:
        self.msg.configure(text=self.t(key, **kw), foreground=color)

    def lines(self) -> list[dict]:
        return self.d["lines"]

    def picked(self) -> list[int]:
        return [int(x) for x in self.tv.selection()]

    def chosen(self) -> int:
        if not self.lines():
            raise core.JobError("err_drama_empty")
        return (self.picked() or [0])[0]

    def chained(self) -> bool:
        return drama_chain.is_on(self._v)

    def book(self) -> dict[str, str]:
        """What was written by hand for the way of rendering that is set."""
        return self.own_shot if self.chained() else self.own

    def _soon(self, fn) -> None:
        if self._later:
            self.after_cancel(self._later)
        self._later = self.after(400, lambda: (setattr(self, "_later", None), fn()))

    def _sibling(self, key: str) -> None:
        w = self.form.widgets
        here = Path(w[key].get()) if w[key].get() else None
        other, names = ("wave_dir", ("wave", "wav", "audio", "voice")) if key == "shot_dir" else ("shot_dir", ("image", "images", "img", "png"))
        if here and here.is_dir() and not w[other].get():
            hit = next((here.parent / n for n in names if (here.parent / n).is_dir()), None)
            if hit:
                w[other].set(str(hit))

    # ---- reading the project
    def read(self, quiet: bool = False) -> None:
        v = self.form.values()
        if not v["lines"] and not v["wave_dir"]:
            self.d, self.clips = {"lines": [], "cast": {}}, {}
            return self.fill()
        self._scan += 1
        turn = self._scan
        self.say("dr_reading")

        def work() -> None:
            try:
                d, clips, err = drama.scan(v, self.app.settings), drama.takes(drama.out_dir(v)) if v["wave_dir"] else {}, None
            except Exception as e:  # noqa: BLE001
                d, clips, err = None, {}, e
            self.app.call_soon(lambda: self._read(turn, d, clips, err))
        threading.Thread(target=work, daemon=True).start()
        return None

    def _read(self, turn: int, d, clips: dict, err) -> None:
        if turn != self._scan:
            return None                                        # a newer reading is under way
        if err is not None:
            self.say("dr_hint", GREY)
            return self.form._err(err)
        self.d, self.clips = d, clips
        self.fill()
        some = [str(n) for n, x in enumerate(self.lines()) if x["label"] in self.want]
        self.want = []
        if some:
            self.tv.selection_set(some)
            self.tv.see(some[0])
        return self.report()

    def report(self) -> None:
        lines, cast = self.lines(), self.d["cast"]
        if not lines:
            return self.say("dr_nothing", RED)
        bad = [drama.lacks(x, cast) for x in lines]
        nobody = drama.absent(lines, cast)
        parts = [self.t("dr_ok", n=len(lines), ready=bad.count(""), done=sum(x["label"] in self.clips for x in lines),
                        min=f"{sum(drama.frames(x, self.form.values()) for x, b in zip(lines, bad) if b != 'voice') / core.FPS / 60:.1f}")]
        if bad.count("voice"):
            parts.append(self.t("dr_no_voice", n=bad.count("voice")))
        if nobody:
            parts.append(self.t("dr_no_cast", n=len(nobody), names="、".join(q + ".png" for q in nobody)))
        self.msg.configure(text="　".join(parts), foreground=RED if any(bad) else GREEN)
        return None

    # ---- list
    def _row(self, n: int) -> tuple[tuple, str]:
        x, cast = self.lines()[n], self.d["cast"]
        k, miss = x["label"], drama.lacks(x, cast)
        st = self.state.get(k) or ("miss_" + miss if miss else "done" if k in self.clips else "ready")
        who = "" if x["kind"] in ("speak", "inner") else "、".join(x["roles"])
        return ((k, self.t("dr_k_" + x["kind"]), x["tone"], x["text"], f"{drama.frames(x, self._v) / core.FPS:.1f}" if x["sec"] else "", who,
                 self.t("dr_s_" + st) + (" ✎" if k in self.book() else "")),
                "bad" if st == "bad" or st.startswith("miss") else st if st in ("done", "run") else "")

    def fill(self) -> None:
        keep = {self.tv.set(i, "label") for i in self.tv.selection()}
        self._v = self.form.values()                           # which book of own texts counts
        self.tv.delete(*self.tv.get_children())
        for n in range(len(self.lines())):
            vals, tag = self._row(n)
            self.tv.insert("", "end", iid=str(n), values=vals, tags=(tag,))
        again = [str(n) for n, x in enumerate(self.lines()) if x["label"] in keep]
        if self.lines():
            self.tv.selection_set(again or ["0"])
            self.tv.see((again or ["0"])[0])
        self._show()

    def refresh(self, only: list[str] | None = None) -> None:
        self._v = self.form.values()
        for n, x in enumerate(self.lines()):
            if only is None or x["label"] in only:
                vals, tag = self._row(n)
                self.tv.item(str(n), values=vals, tags=(tag,))

    # ---- prompt of one line
    def _text(self, n: int) -> str:
        x = self.lines()[n]
        if x["label"] in self.book():
            return self.book()[x["label"]]
        if self.chained():
            return drama_chain.shot(self.d, n)
        if drama.lacks(x, self.d["cast"]) == "cast":
            return ""
        if drama.in_words(x):
            return "\n||\n".join(drama_chain.compose(self.d, [n], self.form.values(), {})["texts"])
        return drama.build(x, n, self.d["cast"], self.form.prompt.get("1.0", "end").strip())[0]

    def _show(self) -> None:
        sel = self.picked()
        self._i = sel[0] if sel else -1
        self._filling = True
        self.tx.delete("1.0", "end")
        self.tx.insert("1.0", self._text(self._i) if sel else "")
        self.tx.edit_reset()
        self.tx.edit_modified(False)
        self._filling = False
        self._label()

    def _label(self) -> None:
        k = self.lines()[self._i]["label"] if self._i >= 0 else ""
        self.p_lab.configure(text=self.t("dr_shot" if self.chained() else "dr_prompt") + (f"  {k}" if k else "") + (" " + self.t("mv_edited") if k in self.book() else ""))

    def _typed(self, _e=None) -> None:
        if not self.tx.edit_modified():
            return
        self.tx.edit_modified(False)
        if self._filling or self._i < 0:
            return
        k, text = self.lines()[self._i]["label"], self.tx.get("1.0", "end").strip()
        self.book().pop(k, None)
        if text and text != self._text(self._i).strip():
            self.book()[k] = text
        self.refresh([k])
        self._label()

    def _auto(self) -> None:
        for n in self.picked():
            self.book().pop(self.lines()[n]["label"], None)
        self.refresh()
        self._show()

    # ---- looking and listening
    def _open(self, key: str) -> None:
        try:
            p = self.lines()[self.chosen()][key]
            if p:
                open_path(p)
        except core.JobError as e:
            self.form._err(e)

    def listen(self) -> None:
        self._open("voice")

    def picture(self) -> None:
        self._open("pic")

    def open_clip(self) -> None:
        if self._i >= 0 and self.lines()[self._i]["label"] in self.clips:
            open_path(self.clips[self.lines()[self._i]["label"]])

    # ---- rendering
    def units(self, some: list[int], picked: bool = True, v: dict | None = None) -> list[list[int]]:
        """What becomes one clip each: neighbouring lines of a place, or every line."""
        v = v or self.form.values()
        some = [n for n in some if len(some) == 1 or not drama.lacks(self.lines()[n], self.d["cast"])]
        return drama_chain.groups(self.d, some, v, picked) if drama_chain.is_on(v) else [[n] for n in some]

    def job(self, unit: list[int]) -> dict:
        return self._job(self.d, unit, self.form.values(), self.own, self.own_shot)

    def _job(self, d: dict, unit: list[int], v: dict, own: dict, own_shot: dict) -> dict:
        if drama_chain.is_on(v):
            return drama_chain.job_values(d, unit, v, own_shot, self.app.settings)
        return drama.job_values(d, unit[0], v, own.get(d["lines"][unit[0]]["label"], ""), self.app.settings)

    def render_picked(self) -> None:
        self._send(self.picked())

    def render_rest(self) -> None:
        """Every line that is complete, not finished and not waiting: goes on where the last session stopped."""
        self._send([n for n, x in enumerate(self.lines()) if x["label"] not in self.clips and drama.lacks(x, self.d["cast"]) != "voice"], False)

    def _send(self, some: list[int], picked: bool = True, v: dict | None = None, film: dict | None = None, drop: list[str] | None = None) -> None:
        if self.busy or time.time() - self._last < 1:
            return None
        if not self.lines():
            return self.form._err(core.JobError("err_drama_empty"))
        some = [n for n in some if self.state.get(self.lines()[n]["label"]) not in ("wait", "run")]
        if not some:
            return self.say("dr_all_done", GREEN)
        d, v, own, own_shot, s = self.d, v or self.form.values(), dict(self.own), dict(self.own_shot), self.app.settings
        nobody = drama.absent([d["lines"][n] for n in some], d["cast"])
        if nobody:                                             # said before anything is rendered
            full = [n for n in some if not drama.lacks(d["lines"][n], d["cast"])]
            text = self.t("dr_cast_first", n=len(nobody), names="\n".join(q + ".png" for q in nobody[:20]) + ("\n…" if len(nobody) > 20 else ""), dir=v["cast_dir"] or "—")
            if not full:
                messagebox.showwarning(self.t("tab_drama"), text, parent=self)
                return None
            if not messagebox.askyesno(self.t("tab_drama"), text + "\n\n" + self.t("dr_cast_go", n=len(full), m=len(some) - len(full)), parent=self):
                return None
            some = full
        units = self.units(some, picked, v)
        if not units:
            return self.say("dr_all_done", GREEN)
        batch = {"wait": set(), "done": set(), "open": True, "v": v, "whole": not picked, "dir": str(drama.out_dir(v)),
                 "lines": d["lines"] if not picked else [d["lines"][n] for n in some]}
        if film:                                               # clips made anew for a film that waits for them
            batch.update(lines=film["lines"], whole=film["whole"], film=True, drop=drop or [], v={**film["v"]})
        self._batches.append(batch)
        self.busy, self._last = True, time.time()
        page = copy.deepcopy({k: x for k, x in v.items() if k not in ("own", "own_shot")})      # for 載回表單
        v["ratio"] = drama.ratio_of(v, d["lines"], s)          # once for all of them
        self.form.save_state()

        def work() -> None:                                    # the voices are cut in the background, the window stays alive
            err, sent = None, 0
            for i, unit in enumerate(units):
                gate = threading.Event()
                box: list = []
                try:
                    job = self._job(d, unit, v, own, own_shot)
                    mine = [d["lines"][n]["label"] for n in unit]
                    job["form"] = {**page, **{k: {x: book[x] for x in mine if x in book} for k, book in (("own", own), ("own_shot", own_shot))}}
                except Exception as e:  # noqa: BLE001
                    err = err or e
                    if len(units) == 1 or not isinstance(e, core.JobError):
                        break
                    continue
                self.app.call_soon(lambda job=job, i=i, gate=gate, box=box: self._put(job, i + 1, len(units), gate, box, batch))
                gate.wait()
                if box:
                    err = box[0]
                    break
                sent += 1
            self.app.call_soon(lambda: self._sent(sent, err, batch))
        threading.Thread(target=work, daemon=True).start()
        return None

    def _put(self, job: dict, i: int, n: int, gate, box: list, batch: dict) -> None:
        try:
            self.state.update(dict.fromkeys(job["drama"], "wait"))
            batch["wait"] |= set(job["drama"])
            self.app.queue.submit("ref", job)
            self.say("dr_sending", i=i, n=n)
        except Exception as e:  # noqa: BLE001
            for k in job["drama"]:
                self.state.pop(k, None)
                batch["wait"].discard(k)
            box.append(e)
        finally:
            self.refresh(job["drama"])
            gate.set()

    def _sent(self, n: int, err, batch: dict) -> None:
        self.busy, batch["open"] = False, False
        if err is not None:
            self.form._err(err)
        if n:
            self.say("dr_sent", n=n)
        if n and err is None and batch.get("drop"):            # only now: everything that replaces them is in the queue
            for p in batch["drop"]:
                for q in (Path(p), Path(p).with_suffix(".json"), Path(p).with_suffix(".meta.json"), Path(p).with_suffix(".txt")):
                    try:
                        q.unlink(missing_ok=True)
                    except OSError as e:                       # open in a player: the newer clip counts anyway
                        self.form._err(e)
            self.clips = drama.takes(Path(batch["dir"]))
            self.refresh()
        self._batch_done(batch)
        self._next()

    def _event(self, kind: str, job: dict) -> None:
        val = (job.get("values") or {}) if isinstance(job, dict) else {}
        if val.get("drama_up") and kind in ("finished", "removed"):
            return self._upscaled(job)
        some = val.get("drama")
        if some and kind == "finished" and job.get("status") == "done" and val.get("spans"):
            core.save_json(Path(job["out"]).with_suffix(".json"), val["spans"])      # where every line lies in the clip
        if not some or kind not in ("started", "finished", "removed"):
            return
        if kind != "started":
            self.after_idle(lambda: self._batch_event(kind, job))
        mine = self.form.widgets["wave_dir"].get() and Path(val.get("save_as") or ".").parent == drama.out_dir({"wave_dir": self.form.widgets["wave_dir"].get()})
        if not mine:
            return                                             # another project was opened meanwhile
        if kind == "started":
            self.state.update(dict.fromkeys(some, "run"))
        else:
            for k in some:
                self.state.pop(k, None)
                if kind == "finished" and job.get("status") == "done":
                    self.clips[k] = job["out"]
                elif kind == "finished" and not job.get("cancel") and job.get("status") != "cancelled":
                    self.state[k] = "bad"
        self.refresh(some)
        if kind == "finished":
            left = sum(x in ("wait", "run") for x in self.state.values())
            self.say("dr_progress" if left else "dr_ready", BLUE if left else GREEN, done=sum(x["label"] in self.clips for x in self.lines()), n=len(self.lines()), left=left)

    # ---- the film: upscale → join → subtitles, the same for the whole script and for selected lines
    def join(self) -> None:
        """Every finished line of the script."""
        lines = self.lines()
        gone = [x["label"] for x in lines if x["label"] not in self.clips]
        if not lines or len(gone) == len(lines):
            return self.form._err(core.JobError("err_drama_none"))
        if gone and not messagebox.askyesno(self.t("dr_join"), self.t("dr_join_ask", n=len(gone), names="、".join(gone[:8]) + ("…" if len(gone) > 8 else "")), parent=self):
            return None
        return self._film(lines, self.form.values(), True)

    def join_picked(self) -> None:
        """The selected lines once more, e.g. after a change of the text or the subtitle setting: nothing is rendered again."""
        some = [self.lines()[n] for n in self.picked()]
        if not any(x["label"] in self.clips for x in some):
            return self.form._err(core.JobError("err_drama_none"))
        return self._film(some, self.form.values(), False)

    def _film(self, lines: list[dict], v: dict, whole: bool) -> None:
        self._films.append({"lines": lines, "v": v, "whole": whole})
        self._next()

    def _next(self) -> None:
        """One film after the other."""
        if self.busy or self._joining or self._ups or not self._films:
            return None
        f = self._films.pop(0)
        clips = drama.takes(drama.out_dir(f["v"]))
        f["lines"] = [x for x in f["lines"] if x["label"] in clips]
        if not f["lines"]:
            return self._next()
        self._joining = True                                   # clips of different sizes cannot be joined: ask before any work

        def work() -> None:
            res = err = None
            try:
                res = drama.odd_clips(f["lines"], clips, self.app.settings)
            except Exception as e:  # noqa: BLE001
                err = e
            self.app.call_soon(lambda: self._checked(f, clips, res, err))
        threading.Thread(target=work, daemon=True).start()
        return None

    def _checked(self, f: dict, clips: dict, res, err) -> None:
        self._joining = False
        if err is not None:
            self.form._err(err)
            return self._next()
        best, odd, same = res
        if odd:
            self._again(f, clips, best, odd, same)
            return self._next()
        v = f["v"]
        try:
            need = drama.not_upscaled(f, clips, v["final_up"])
            if need:
                return self._upscale(need, f)
        except core.JobError as e:
            self.form._err(e)
            return self._next()
        return self._join(f, clips)

    def _again(self, f: dict, clips: dict, best: str, odd: dict, same: dict) -> None:
        """Say which clips have another size; after a yes they are deleted and rendered like the others, then the film follows."""
        names = "\n".join(f"{Path(p).name}　{z}" for p, z in list(odd.items())[:15]) + ("\n…" if len(odd) > 15 else "")
        text = self.t("dr_odd", n=len(odd), size=best, names=names)
        self.say("dr_odd_stop", RED, n=len(odd))
        here = drama.out_dir(self.form.values()) == drama.out_dir(f["v"])
        some = [n for n, x in enumerate(self.lines()) if clips.get(x["label"]) in odd] if here else []
        nobody = drama.absent([self.lines()[n] for n in some], self.d["cast"])
        if not some or not same or nobody or any(drama.lacks(self.lines()[n], self.d["cast"]) for n in some):
            more = self.t("dr_no_cast", n=len(nobody), names="、".join(q + ".png" for q in nobody)) if nobody else ""
            messagebox.showwarning(self.t("tab_drama"), (text + "\n\n" + more).strip(), parent=self)
            return
        if messagebox.askyesno(self.t("tab_drama"), text + "\n\n" + self.t("dr_odd_ask", k=len(some)), icon="warning", parent=self):
            self._last = 0
            self._send(some, False, {**self.form.values(), **same}, f, list(odd))

    def _upscale(self, need: list[str], f: dict) -> None:
        spec = f["v"]["final_up"]
        core.resolve_upscaler(spec, self.app.settings)         # a missing model is reported before anything is queued
        self._ups = {"wait": set(need), "n": len(need), "film": f, "bad": 0}
        for p in need:
            old = drama.upscaled(p, spec)
            old.unlink(missing_ok=True)
            self.app.queue.submit_upscale(p, spec, save_as=str(old), note={"drama_up": p})
        self.say("dr_upscaling", i=0, n=len(need))

    def _upscaled(self, job: dict) -> None:
        ups, src = self._ups, job["values"]["drama_up"]
        if not ups or src not in ups["wait"]:
            return None
        ups["wait"].discard(src)
        ups["bad"] += job.get("status") != "done"
        if ups["wait"]:
            return self.say("dr_upscaling", i=ups["n"] - len(ups["wait"]), n=ups["n"])
        self._ups = None
        if ups["bad"]:
            self.say("dr_up_bad", RED, n=ups["bad"])
        else:
            self._films.insert(0, ups["film"])
        return self._next()

    def _join(self, f: dict, clips: dict) -> None:
        lines, v, s = f["lines"], f["v"], self.app.settings
        folder = drama.out_dir(v).parent
        first, last = (x["label"].split("_")[0] for x in (lines[0], lines[-1]))
        part = "" if f["whole"] else f"_{first}" + (f"-{last}" if last != first else "")
        dst = folder / f"{folder.name}{part}_{time.strftime('%m%d_%H%M%S')}.mp4"
        files = {clips[x["label"]] for x in lines}
        if len(files) == 1:                                    # one clip: its own name, so that it is found with its .meta.json
            dst = self.app.queue._free_name(folder / f"{Path(files.pop()).stem}_{'film' if v['drama_subs'] == 'off' else 'sub'}.mp4")
        self._joining = True
        self.say("dr_joining", i=0, n=len(lines))

        def work() -> None:
            res = err = None
            try:
                res = drama.join(f, v, clips, dst, s, lambda k: self.app.call_soon(lambda: self._joining and not self.busy and self.say("dr_joining", i=k + 1, n=len(lines))))
            except Exception as e:  # noqa: BLE001
                err = e
            self.app.call_soon(lambda: self._joined(res, dst, err))
        threading.Thread(target=work, daemon=True).start()

    def _joined(self, res, dst: Path, err) -> None:
        self._joining = False
        if err is not None:
            self.say("dr_hint", GREY)
            self.form._err(err)
        else:
            self.film = str(dst)
            try:
                core.film_meta(res["clips"], dst, frames=res["frames"], seconds=round(res["frames"] / core.FPS, 3),
                               drama_form={k: res["form"].get(k) for k in ("chain", "chain_sec", "drama_subs", "final_up", "bgm_vol")})
            except OSError:                                    # only information, the film is there
                pass
            self.say("dr_joined", GREEN, n=res["n"], name=dst.name, min=f"{res['frames'] / core.FPS / 60:.1f}")
        self._next()

    def _batch_event(self, kind: str, job: dict) -> None:
        """When the last clip of one press of a button is there, its film is made without another click."""
        for b in list(self._batches):
            here = b["wait"] & set(job["values"]["drama"])
            if not here or b["dir"] != str(Path(job["values"]["save_as"]).parent):
                continue
            b["wait"] -= here
            if kind == "finished" and job.get("status") == "done":
                b["done"] |= here
            self._batch_done(b)

    def _batch_done(self, b: dict) -> None:
        if b["open"] or b["wait"] or b not in self._batches:
            return
        self._batches.remove(b)
        v = b["v"]
        if not b["done"]:
            return
        lines = b["lines"] if b["whole"] or b.get("film") else [x for x in b["lines"] if x["label"] in b["done"]]
        clips = drama.takes(drama.out_dir(v))
        plain = v["drama_subs"] == "off" and v["final_up"] == "off" and not v.get("bgm")
        if plain and len({clips.get(x["label"]) for x in lines}) == 1:
            return                                             # the clip is the film already
        self._film(lines, v, b["whole"])

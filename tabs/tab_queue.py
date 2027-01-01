# -*- coding: utf-8 -*-
"""Queue + history + live tela log."""
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from h3panel import core, widgets

ORDER = 50
TITLE_KEY = "tab_queue"


class QueueTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app, self.t = app, app.t
        pw = ttk.PanedWindow(self, orient="vertical")
        pw.pack(fill="both", expand=True)

        # ---- queue
        top = ttk.LabelFrame(pw, text=self.t("queue_now"), padding=6)
        self.q = ttk.Treeview(top, columns=("x", "status", "mode", "prompt", "time"), show="headings", height=5)
        for c, w in (("x", 34), ("status", 90), ("mode", 130), ("prompt", 520), ("time", 90)):
            self.q.heading(c, text="" if c == "x" else self.t("col_" + c))
            self.q.column(c, width=w, stretch=(c == "prompt"), anchor="center" if c == "x" else "w")
        self.q.bind("<Button-1>", self._click_x, add="+")
        self.q.bind("<Delete>", lambda e: self.cancel_sel())
        self.q.pack(fill="both", expand=True)
        bar = ttk.Frame(top)
        bar.pack(fill="x", pady=(6, 0))
        ttk.Button(bar, text="▲ " + self.t("up"), command=lambda: self.move_sel(-1)).pack(side="left")
        ttk.Button(bar, text="▼ " + self.t("down"), command=lambda: self.move_sel(1)).pack(side="left", padx=6)
        ttk.Button(bar, text=self.t("cancel_sel"), command=self.cancel_sel).pack(side="left")
        ttk.Button(bar, text=self.t("cancel_all"), command=app.queue.cancel_all).pack(side="left", padx=6)
        ttk.Button(bar, text=self.t("release_vram"), command=self.release).pack(side="left", padx=6)
        self.engine_lbl = ttk.Label(bar, text="", foreground="#06c")
        self.engine_lbl.pack(side="left", padx=10)
        self.progress = ttk.Label(bar, text="")
        self.progress.pack(side="right")
        pw.add(top, weight=1)

        # ---- log
        lf = ttk.LabelFrame(pw, text=self.t("tela_log"), padding=6)
        self.log = tk.Text(lf, height=8, wrap="none", font=("Consolas", 9), bg="#111", fg="#ddd")
        self.log.pack(fill="both", expand=True)
        pw.add(lf, weight=1)

        # ---- history
        hf = ttk.LabelFrame(pw, text=self.t("history"), padding=6)
        self.h = ttk.Treeview(hf, columns=("created", "status", "mode", "prompt", "elapsed"), show="headings", height=8)
        for c, w in (("created", 150), ("status", 70), ("mode", 130), ("prompt", 480), ("elapsed", 70)):
            self.h.heading(c, text=self.t("col_" + c))
            self.h.column(c, width=w, stretch=(c == "prompt"))
        self.h.pack(fill="both", expand=True)
        self.h.bind("<Double-Button-1>", lambda e: self.open_sel())
        self.h.bind("<Delete>", lambda e: self.delete_sel())
        hb = ttk.Frame(hf)
        hb.pack(fill="x", pady=(6, 0))
        for key, fn in (("open_file", self.open_sel), ("reveal", self.reveal_sel), ("rerun", self.rerun_sel),
                        ("load_to_form", self.load_sel), ("show_error", self.error_sel), ("delete", self.delete_sel),
                        ("clear_history", self.clear_history)):
            ttk.Button(hb, text=self.t(key), command=fn).pack(side="left", padx=(0, 6))
        ttk.Button(hb, text=self.t("open_output_dir"),
                   command=lambda: widgets.open_path(str(core.output_dir(app.settings)))).pack(side="right")
        pw.add(hf, weight=2)

        app.on_event(self.on_event)
        self.render_history()
        self.after(1000, self.tick)

    # ---- queue view
    def on_event(self, kind, job):
        if kind == "log":
            self.log.insert("end", job["line"] + "\n")
            if int(self.log.index("end-1c").split(".")[0]) > 3000:
                self.log.delete("1.0", "1000.0")
            self.log.see("end")
            self.progress.configure(text=job["line"][-90:])
            return
        if kind in ("stage", "serve"):
            self.render_queue()
            self.render_engine()
            return
        if kind == "started":
            if int(self.log.index("end-1c").split(".")[0]) > 1:
                self.log.insert("end", "\n" + "─" * 60 + "\n")
            if job.get("engine") == "serve":
                r = job["plan"]["req"]
                head = f"POST /render  seed={r['seed']}  size={r.get('size', 'auto')}  frames={r.get('frames')}  → {Path(job['out']).name}"
            else:
                head = core.command_preview(job["cmd"])
            self.log.insert("end", head + "\n\n")
        self.render_queue()
        if kind == "finished":
            self.progress.configure(text="")
            self.render_history()

    def _click_x(self, e):
        """✕ column: cancel / remove that one job."""
        if self.q.identify_region(e.x, e.y) == "cell" and self.q.identify_column(e.x) == "#1":
            iid = self.q.identify_row(e.y)
            if iid:
                self.app.queue.cancel(iid)
                self.render_queue()
                return "break"

    def render_queue(self):
        # update rows in place: rebuilding every second wiped the user's selection
        cur = self.app.queue.current
        rows = ([cur] if cur else []) + list(self.app.queue.jobs)
        for j in rows:
            el = f"{time.time() - j['started']:.0f}s" if j.get("started") and j is cur else ""
            st = self.t("stage_" + j["stage"]) if j is cur and j.get("stage") else self.t("st_" + j["status"])
            if j is cur and j.get("stage") == "rendering" and isinstance(j.get("progress"), int):
                st += f" {j['progress']}%"
            vals = ("✕", st, core.job_label(j, self.t), core.job_text(j), el)
            if self.q.exists(j["id"]):
                self.q.item(j["id"], values=vals)
            else:
                self.q.insert("", "end", iid=j["id"], values=vals)
        keep = {j["id"] for j in rows}
        gone = [i for i in self.q.get_children() if i not in keep]
        if gone:
            self.q.delete(*gone)
        for n, j in enumerate(rows):                       # keep queue order
            if self.q.index(j["id"]) != n:
                self.q.move(j["id"], "", n)

    def tick(self):
        if self.app.queue.current:
            self.render_queue()
        self.render_engine()
        self.after(1000, self.tick)

    def render_engine(self):
        q = self.app.queue
        if q.engine() == "render":
            txt = self.t("engine_render")
        elif q.serve.alive() and q.serve.profile:
            txt = self.t("engine_serve_on", model=Path(q.serve.profile["checkpoint"]).name)
        else:
            txt = self.t("engine_serve_off")
        self.engine_lbl.configure(text=txt)

    def release(self):
        if self.app.queue.current:
            self.app.status(self.t("release_busy"))
            return
        self.app.queue.release()
        self.app.status(self.t("released"))
        self.render_engine()

    def move_sel(self, step):
        """Reorder the selected waiting jobs; the selection stays, so the button can be pressed repeatedly."""
        sel = self.q.selection()
        if sel and self.app.queue.move(sel, step):
            self.render_queue()
            self.q.see(sel[0] if step < 0 else sel[-1])

    def cancel_sel(self):
        for iid in self.q.selection():
            self.app.queue.cancel(iid)
        self.render_queue()

    # ---- history
    def render_history(self):
        self.h.delete(*self.h.get_children())
        for i, r in enumerate(self.app.queue.history):
            self.h.insert("", "end", iid=str(i), values=(r.get("created", ""), self.t("st_" + r.get("status", "")),
                                                         core.job_label(r, self.t),
                                                         core.job_text(r),
                                                         f"{r.get('elapsed', 0)}s"))

    def _sel(self):
        s = self.h.selection()
        return [self.app.queue.history[int(i)] for i in s] if s else []

    def open_sel(self):
        for r in self._sel()[:1]:
            if Path(r["out"]).is_file():
                widgets.open_path(r["out"])

    def reveal_sel(self):
        for r in self._sel()[:1]:
            widgets.reveal(r["out"])

    def rerun_sel(self):
        for r in self._sel():
            v = dict(r["values"], seed=-1)
            try:
                if r["mode"] == "upscale":
                    self.app.queue.submit_upscale(v.get("input", ""), v.get("upscaler", "relayvsr:x2"))
                    continue
                if r["mode"] == "decode":
                    self.app.queue.submit_decode(v.get("files") or [], v.get("overlap", "auto"), bool(v.get("latent")))
                    continue
                self.app.queue.submit(r["mode"], v)
            except core.JobError as e:
                self.app.status(core.error_text(self.t, e))

    def load_sel(self):
        r = (self._sel() or [None])[0]
        if not r:
            return
        mode = r["mode"] if r["mode"] == "upscale" else core.job_tab(r)
        for tab in self.app.tabs:
            if getattr(tab, "mode", None) == mode:
                if hasattr(tab, "load_job"):               # MV, Drama: the job holds the form it was made with
                    tab.load_job(r)
                else:
                    tab.set_values(dict(r["values"], seed=r.get("seed", -1)))
                self.app.nb.select(self.app.tabs.index(tab))

    def error_sel(self):
        r = (self._sel() or [None])[0]
        if r:
            err = r.get("error") or ""
            head, _, rest = err.partition("\n")
            if head in self.t.base:                       # translate keys like err_serve_exit / cancelled
                head = self.t(head)
            self.app.show_text(self.t("show_error"), (head + ("\n" + rest if rest else "")) or "—")

    def delete_sel(self):
        idx = sorted((int(i) for i in self.h.selection()), reverse=True)
        for i in idx:
            del self.app.queue.history[i]
        core.save_json(core.HISTORY_FILE, self.app.queue.history)
        self.render_history()

    def clear_history(self):
        """Clear every history row (output files stay on disk)."""
        from tkinter import messagebox
        if self.app.queue.history and messagebox.askyesno(self.t("clear_history"), self.t("clear_history_ask"), parent=self):
            self.app.queue.history.clear()
            core.save_json(core.HISTORY_FILE, self.app.queue.history)
            self.render_history()


def build(parent, app):
    tab = QueueTab(parent, app)
    tab.pack(fill="both", expand=True)
    return tab

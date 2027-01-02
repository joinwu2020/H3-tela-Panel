# -*- coding: utf-8 -*-
"""MAGI-2 482B (tela 0.6.4): text or reference pictures to video with sound. Fields: h3panel.core.MODES["magi2"], work: h3panel/magi2.py."""
from h3panel.widgets import ModeForm

ORDER = 44
TITLE_KEY = "tab_magi2"


def build(parent, app):
    form = ModeForm(parent, app, "magi2")
    form.pack(fill="both", expand=True)
    return form

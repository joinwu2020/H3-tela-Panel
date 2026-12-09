# -*- coding: utf-8 -*-
"""Generation tab: t2v. Fields come from h3panel.core.MODES["t2v"]."""
from h3panel.widgets import ModeForm

ORDER = 20
TITLE_KEY = "tab_t2v"


def build(parent, app):
    form = ModeForm(parent, app, "t2v")
    form.pack(fill="both", expand=True)
    return form

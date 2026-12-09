# -*- coding: utf-8 -*-
"""Generation tab: img. Fields come from h3panel.core.MODES["img"]."""
from h3panel.widgets import ModeForm

ORDER = 10
TITLE_KEY = "tab_img"


def build(parent, app):
    form = ModeForm(parent, app, "img")
    form.pack(fill="both", expand=True)
    return form

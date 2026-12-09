# -*- coding: utf-8 -*-
"""Viggle Remake: replace the person in a video (swap) or edit a video (edit). Fields: h3panel.core.MODES["remake"]."""
from h3panel.widgets import ModeForm

ORDER = 45
TITLE_KEY = "tab_remake"


def build(parent, app):
    form = ModeForm(parent, app, "remake")
    form.pack(fill="both", expand=True)
    return form

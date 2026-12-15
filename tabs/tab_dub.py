# -*- coding: utf-8 -*-
"""Dub (tela 0.5.21 --dub): new synchronized soundtrack for an existing video; the video stream is copied untouched.
Fields: h3panel.core.MODES["dub"]."""
from h3panel.widgets import ModeForm

ORDER = 46
TITLE_KEY = "tab_dub"


def build(parent, app):
    form = ModeForm(parent, app, "dub")
    form.pack(fill="both", expand=True)
    return form

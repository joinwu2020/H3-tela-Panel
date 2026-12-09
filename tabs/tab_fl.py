# -*- coding: utf-8 -*-
"""Generation tab: fl. Fields come from h3panel.core.MODES["fl"]."""
from h3panel.widgets import ModeForm

ORDER = 30
TITLE_KEY = "tab_fl"


def build(parent, app):
    form = ModeForm(parent, app, "fl")
    form.pack(fill="both", expand=True)
    return form

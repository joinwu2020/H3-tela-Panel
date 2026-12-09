# -*- coding: utf-8 -*-
"""Generation tab: ref. Fields come from h3panel.core.MODES["ref"]."""
from h3panel.widgets import ModeForm

ORDER = 40
TITLE_KEY = "tab_ref"


def build(parent, app):
    form = ModeForm(parent, app, "ref")
    form.pack(fill="both", expand=True)
    return form

# -*- coding: utf-8 -*-
"""Ideogram 4.6 dev (tela 0.5.21): text-to-image and multi-reference image editing with --snapback.
Fields: h3panel.core.MODES["ideo"]. Prompt style: plain natural English (see t8_bridge.ideogram_system_prompt)."""
from h3panel.widgets import ModeForm

ORDER = 15
TITLE_KEY = "tab_ideo"


def build(parent, app):
    form = ModeForm(parent, app, "ideo")
    form.pack(fill="both", expand=True)
    return form

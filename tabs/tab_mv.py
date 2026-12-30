# -*- coding: utf-8 -*-
"""Music video: song → segments → lip-synced clips (multi-ref mode, audio forced) → one film under the full song."""
from h3panel.mv_panel import MvForm

ORDER = 41
TITLE_KEY = "tab_mv"


def build(parent, app):
    form = MvForm(parent, app)
    form.pack(fill="both", expand=True)
    return form

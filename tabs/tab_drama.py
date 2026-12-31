# -*- coding: utf-8 -*-
"""Short drama: script + pictures + recorded voices → one clip per line → one film."""
from h3panel.drama_panel import DramaForm

ORDER = 42
TITLE_KEY = "tab_drama"


def build(parent, app):
    form = DramaForm(parent, app)
    form.pack(fill="both", expand=True)
    return form

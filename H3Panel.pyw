# -*- coding: utf-8 -*-
"""H3 Panel — tela CLI 控制台（Tkinter）。雙擊執行。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from h3panel.app import App  # noqa: E402

if __name__ == "__main__":
    App().run()

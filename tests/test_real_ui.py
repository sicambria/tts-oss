"""Drive the real windows on a virtual display: layout, theming, and keyboard behaviour."""

from __future__ import annotations


def test_main_window_builds(real_app):
    assert real_app.root.winfo_width() > 600

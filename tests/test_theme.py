"""Every theme stays readable, on real widgets as well as on paper."""

from __future__ import annotations

import pytest

import app
import ui_icons


def _luminance(color: str) -> float:
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


TEXT_PAIRS = [
    ("label_fg", "surface_bg"), ("label_fg", "card_bg"), ("label_fg", "text_bg"), ("label_fg", "select_bg"),
    ("label_fg", "read_aloud_highlight"), ("header_fg", "surface_bg"), ("muted_text", "surface_bg"),
    ("muted_text", "text_bg"), ("button_fg", "button_bg"), ("button_fg", "button_active_bg"),
    ("on_accent", "accent_fill"), ("on_accent", "accent_active"), ("log_fg", "log_bg"),
    ("error_fg", "surface_bg"), ("label_fg", "error_bg"), ("notebook_tab_fg", "notebook_tab_bg"),
    ("notebook_tab_selected_fg", "notebook_tab_selected_bg"),
]
SHAPE_PAIRS = [
    ("accent", "surface_bg"), ("accent", "button_bg"), ("accent", "card_bg"), ("field_border", "surface_bg"),
    ("field_border", "card_bg"), ("disabled_fg", "surface_bg"), ("accent_fill", "surface_bg"),
    ("accent", "groove"),
]


@pytest.mark.parametrize("theme", app.THEMES)
def test_text_meets_wcag_aa_contrast(theme):
    colors = app.THEMES[theme]
    weak = {pair: round(contrast(colors[pair[0]], colors[pair[1]]), 2) for pair in TEXT_PAIRS
            if contrast(colors[pair[0]], colors[pair[1]]) < 4.5}
    assert not weak


@pytest.mark.parametrize("theme", app.THEMES)
def test_icons_borders_and_focus_rings_are_visible(theme):
    colors = app.THEMES[theme]
    weak = {pair: round(contrast(colors[pair[0]], colors[pair[1]]), 2) for pair in SHAPE_PAIRS
            if contrast(colors[pair[0]], colors[pair[1]]) < 3}
    assert not weak


def test_themes_define_the_same_colours():
    assert len({frozenset(colors) for colors in app.THEMES.values()}) == 1


@pytest.mark.parametrize("theme", app.THEMES)
@pytest.mark.parametrize("style", ["TEntry", "TCombobox", "TCheckbutton", "TButton", "Treeview", "Accent.TButton"])
@pytest.mark.parametrize("state", [(), ("readonly",), ("active",), ("selected",)])
def test_real_ttk_widgets_use_readable_text(real_app, theme, style, state):
    """The dark theme once kept ttk's default black text inside dark fields."""
    app.apply_theme(theme, real_app.root)
    lookup = app.ttk.Style(real_app.root).lookup
    background_option = "fieldbackground" if style in {"TEntry", "TCombobox"} else "background"
    foreground, background = lookup(style, "foreground", state), lookup(style, background_option, state)
    assert contrast(foreground, background) >= 4.5, (foreground, background)


def _all_widgets(widget):
    for child in widget.winfo_children():
        yield child
        yield from _all_widgets(child)


def test_switching_theme_recolours_windows_that_are_already_open(real_app):
    real_app.app.open_dubbing_wizard()
    real_app.settle()
    app.apply_theme("dark", real_app.root)
    real_app.settle()

    checked = {"Text": 0, "Menu": 0, "Toplevel": 0}
    for widget in _all_widgets(real_app.root):
        kind = widget.winfo_class()
        if kind in checked and not widget.winfo_name().startswith("#"):
            checked[kind] += 1
            assert _luminance(str(widget.cget("background"))) < 0.1, widget
    assert all(checked.values()), checked


def test_dropdown_lists_follow_the_theme(real_app):
    app.apply_theme("dark", real_app.root)
    box = real_app.app.lang_box
    popdown = box.tk.call("ttk::combobox::PopdownWindow", box)
    listbox = f"{popdown}.f.l"
    assert contrast(
        str(box.tk.call(listbox, "cget", "-foreground")), str(box.tk.call(listbox, "cget", "-background"))
    ) >= 4.5


@pytest.mark.parametrize("kind", sorted(ui_icons.ICON_KINDS))
def test_every_icon_draws_something_inside_its_box(real_app, kind):
    image = app.make_playback_icon(real_app.root, kind)
    assert image.width() == image.height() >= 16
    visible = sum(not image.transparency_get(x, y) for x in range(image.width()) for y in range(image.height()))
    assert 0 < visible < image.width() * image.height()


def test_disabled_icon_differs_from_the_active_one(real_app):
    normal, disabled = real_app.app.stop_playback_button._themed_icon_images
    centre = normal.width() // 2
    assert normal.get(centre, centre) != disabled.get(centre, centre)

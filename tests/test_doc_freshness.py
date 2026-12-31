"""Tests for the doc-freshness gate (scripts/check_doc_freshness.py)."""
from __future__ import annotations

from pathlib import Path

import pytest

from scripts.check_doc_freshness import check


def write_tree(root: Path, *, missing_class: bool = False) -> None:
    (root / "app.py").write_text(
        "class PocketTTSService:\n    pass\n"
        "class App:\n    pass\n"
        "class InternalHelper:\n    pass\n",
        encoding="utf-8",
    )
    (root / "dubbing").mkdir(exist_ok=True)
    (root / "dubbing" / "__init__.py").write_text("", encoding="utf-8")
    (root / "dubbing" / "ui_wizard.py").write_text(
        "class DubbingWizard:\n    pass\n", encoding="utf-8"
    )
    agents = "PocketTTSService App dubbing DubbingWizard TextChunk AudioPlayer `app.py` `ui_wizard`"
    if missing_class:
        agents = agents.replace("PocketTTSService ", "")
    (root / "AGENTS.md").write_text(agents, encoding="utf-8")
    (root / "CLAUDE.md").write_text("pointer overlay", encoding="utf-8")


def test_clean_tree_passes(tmp_path: Path) -> None:
    write_tree(tmp_path)
    assert check(tmp_path) == []


def test_missing_class_fails(tmp_path: Path) -> None:
    write_tree(tmp_path, missing_class=True)
    errors = check(tmp_path)
    assert any("PocketTTSService" in e for e in errors)


def test_missing_package_fails(tmp_path: Path) -> None:
    write_tree(tmp_path)
    extra = tmp_path / "extra"
    extra.mkdir()
    (extra / "__init__.py").write_text("", encoding="utf-8")
    errors = check(tmp_path)
    assert any("extra/" in e for e in errors)


def test_unnamed_module_fails(tmp_path: Path) -> None:
    write_tree(tmp_path)
    (tmp_path / "dubbing" / "proc.py").write_text("", encoding="utf-8")
    assert any("module proc" in e for e in check(tmp_path))


def test_shortcut_missing_from_the_readme_fails(tmp_path: Path) -> None:
    write_tree(tmp_path)
    with (tmp_path / "app.py").open("a", encoding="utf-8") as app:
        app.write('            ("<F5>", "F5", "Generate audio", self.start_generation),\n')
    assert any("shortcut F5" in e for e in check(tmp_path))
    (tmp_path / "README.md").write_text("Press F5 to generate.", encoding="utf-8")
    assert check(tmp_path) == []


def test_the_real_shortcut_list_is_found() -> None:
    from scripts.check_doc_freshness import shortcuts

    assert {"Ctrl+N", "F5", "Esc"} <= set(shortcuts(Path(__file__).resolve().parent.parent))


def test_real_tree_passes() -> None:
    root = Path(__file__).resolve().parent.parent
    assert check(root) == []


def test_missing_doc_file_fails(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("class App:\n    pass\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("App", encoding="utf-8")
    errors = check(tmp_path)
    assert any("CLAUDE.md" in e for e in errors)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))

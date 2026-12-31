"""Setup and helper scripts, run on private copies with stand-in tools: nothing is installed."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
posix = pytest.mark.skipif(os.name == "nt", reason="shell scripts for Linux and macOS")

FAKE_PYTHON = """#!/bin/sh
echo "python $*" >> "$SETUP_LOG"
case "$*" in
  *base_prefix*) echo /fake;;
  "-m venv "*) mkdir -p "$3/bin"; cp "$0" "$3/bin/python";;
esac
"""
FAKE_UV = """#!/bin/sh
echo "uv $*" >> "$SETUP_LOG"
if [ "$1" = venv ]; then for last; do :; done; mkdir -p "$last/bin"; cp "$FAKE_PYTHON" "$last/bin/python"; fi
"""


@pytest.fixture
def setup(tmp_path):
    """Run a copy of setup.sh inside a folder whose name contains a space."""
    root = tmp_path / "my app"
    tools = tmp_path / "tools"
    home = tmp_path / "home"
    for folder in (root, tools, home):
        folder.mkdir()
    shutil.copy(ROOT / "setup.sh", root)
    for name, text in (("uv", FAKE_UV), ("fakepython", FAKE_PYTHON)):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    log = tmp_path / "log"
    log.touch()

    def run(*args, python=True):
        env = {"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(home), "PYENV_ROOT": str(tmp_path / "none"),
               "SETUP_LOG": str(log), "FAKE_PYTHON": str(tools / "fakepython")}
        if python:
            env["TTS_PYTHON"] = env["FAKE_PYTHON"]
        result = subprocess.run(["bash", str(root / "setup.sh"), *args], env=env, cwd=tmp_path,
                                capture_output=True, text=True)
        return result, log.read_text()

    run.root, run.home = root, home
    return run


@posix
@pytest.mark.parametrize("args, channel, dubbing", [
    ([], "cpu", False), (["cu121"], "cu121", False),
    (["--with-dubbing"], "cpu", True), (["cu121", "--with-dubbing"], "cu121", True),
])
def test_setup_options_can_be_combined(setup, args, channel, dubbing):
    result, log = setup(*args)
    assert result.returncode == 0, result.stderr
    assert f"--index-url https://download.pytorch.org/whl/{channel}\n" in log
    assert ("-r requirements-dubbing.txt" in log) is dubbing
    assert "piper.download_voices" in log


@posix
def test_setup_rejects_unknown_options_before_changing_anything(setup):
    result, log = setup("--with-dubbign")
    assert result.returncode == 1 and "Usage: ./setup.sh [cpu|cu121] [--with-dubbing]" in result.stderr
    assert log == "" and not (setup.root / ".venv").exists()


@posix
def test_uv_only_environment_gets_pip_for_the_in_app_installer(setup):
    if shutil.which("python3.11", path="/usr/bin:/bin"):
        pytest.skip("this machine has a system python3.11, which setup prefers")
    result, log = setup(python=False)
    assert result.returncode == 0, result.stderr
    assert any(line.startswith("uv venv") and "--seed" in line for line in log.splitlines())


@posix
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="desktop entries are a Linux feature")
def test_desktop_entry_works_from_a_folder_with_a_space(setup):
    setup()
    entry = setup.home / ".local/share/applications/local-tts-generator.desktop"
    assert f'Exec="{setup.root}/run.sh"\n' in entry.read_text()


@posix
def test_install_hooks_uses_the_full_chain_from_any_folder(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    shutil.copy(ROOT / "install-hooks.sh", repo)
    subprocess.run(["sh", str(repo / "install-hooks.sh")], check=True, cwd=tmp_path, capture_output=True)
    configured = subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath"], capture_output=True, text=True)
    assert configured.stdout.strip() == ".harness/hooks"
    assert (ROOT / configured.stdout.strip() / "pre-commit").is_file()


def test_the_suite_never_inherits_a_git_repository_from_a_hook(tmp_path):
    """A hook's GIT_DIR made `git init` in a test mark the real repository as bare."""
    code = "import os, runpy; runpy.run_path('tests/conftest.py'); print([n for n in os.environ if n.startswith('GIT_')])"
    env = {**os.environ, "GIT_DIR": str(tmp_path), "GIT_INDEX_FILE": str(tmp_path / "index")}
    result = subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"


@posix
def test_separator_script_uses_the_shared_installer(tmp_path):
    """The script must run the same pinned install as the app, from any folder."""
    log = tmp_path / "log"
    env_dir = tmp_path / "cache" / "tts-oss-sep" / ".venv" / "bin"
    env_dir.mkdir(parents=True)
    for name in ("python", "audio-separator"):
        (env_dir / name).write_text(FAKE_PYTHON)
        (env_dir / name).chmod(0o755)
    if not (ROOT / ".venv/bin/python").exists():
        pytest.skip("the script runs with the app's own .venv")
    env = {**os.environ, "XDG_CACHE_HOME": str(tmp_path / "cache"), "SETUP_LOG": str(log)}
    result = subprocess.run(["bash", str(ROOT / "scripts/setup_separator_env.sh")], env=env, cwd=tmp_path,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "audio-separator==0.48.0" in log.read_text() and str(env_dir / "audio-separator") in result.stdout


def test_windows_setup_checks_every_program_and_its_python():
    """PowerShell is not available here, so this guards the text of the script."""
    script = (ROOT / "setup.ps1").read_text(encoding="utf-8")
    direct = [line.strip() for line in script.splitlines() if line.strip().startswith("& $VenvPython")]
    assert direct == [] and "[switch]$WithDubbing" in script
    assert "Invoke-Checked (Find-CompatiblePython) -m venv" in script
    assert "Test-CompatiblePython $VenvPython" in script


def test_cli_dub_uses_a_voice_of_the_target_language(tmp_path, monkeypatch, capsys):
    import wave

    import app
    from dubbing import stages
    from dubbing.config import Segment
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import dub_video
    talk = tmp_path / "talk.wav"

    def write(path):
        with wave.open(str(path), "wb") as wf:
            wf.setparams((1, 2, 22050, 0, "NONE", ""))
            wf.writeframes(b"".join(int(8000 * (i % 50 - 25) / 25).to_bytes(2, "little", signed=True)
                                    for i in range(22050 * 2)))
        return path

    write(talk)
    used: list[str] = []
    monkeypatch.setattr(app, "discover_local_piper_voices", lambda: {
        "HU": {"code": "hu_HU-anna-medium"}, "ES": {"code": "es_ES-davefx-medium"}})
    monkeypatch.setattr(app.PiperService, "synthesize",
                        lambda self, request: (used.append(request.piper_voice_code), write(request.output_file))[1])
    monkeypatch.setattr(stages, "transcribe", lambda wav: [Segment(0.0, 2.0, "hello")])
    monkeypatch.setattr(stages, "translate_segments", lambda segments, source, target: segments)
    monkeypatch.setenv("HOME", str(tmp_path))
    options = ["~/talk.wav", "--engine", "Piper", "--out", str(tmp_path / "out"), "--target"]
    assert dub_video.main([*options, "es"]) == 0
    assert used == ["es_ES-davefx-medium"] and "MUX_AUDIT: {'ok': True" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        dub_video.main([*options, "de"])
    assert "No Piper voice for German" in capsys.readouterr().err

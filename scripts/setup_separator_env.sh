#!/usr/bin/env bash
# Isolated audio-separator env (numpy>=2) — the repo venv stays pinned at
# numpy==1.26.4 for Piper/gruut, which audio-separator 0.48 rejects.
# Dubbing Studio runs the same installer on first use.
# Usage: scripts/setup_separator_env.sh
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
.venv/bin/python -c 'from dubbing.stages import _separator_cli, install_separator; install_separator(print); print("AUDIO-SEPARATOR READY:", _separator_cli())'

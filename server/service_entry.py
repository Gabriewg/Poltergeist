#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Ponto de entrada do PoltergeistService.exe (PyInstaller)."""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from service.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

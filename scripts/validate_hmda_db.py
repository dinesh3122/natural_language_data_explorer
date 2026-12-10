"""Compatibility wrapper for the src package implementation."""

from __future__ import annotations

import sys
from pathlib import Path


_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from hmda_explorer.data.validation import *  # noqa: F401,F403

from hmda_explorer.data.validation import main


if __name__ == "__main__":
    main()

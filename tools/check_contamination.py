"""Check that the C2 workflow cases do not overlap the os-optics-kit worked cases (benchmarks/oseval/contamination.py).

    python tools/check_contamination.py [CASE_DIR ...] [--kit-cases DIR] [--project CASE_ID=FILE ...]

Prints one JSON line; exit 0 when no brief restates a kit case and no number or reference prescription matches one.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

from oseval.contamination import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

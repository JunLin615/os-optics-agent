"""Zero-interaction audit of one unattended session trace (see benchmarks/oseval/trace_audit.py).

    python tools/audit_trace.py TRACE [--format auto|claude|normalized|dsh-session|dsh-events|bench-log]
                                [--brief BRIEF.md] [--events EVENTS.jsonl] [--run-meta META.json]

Prints one JSON line {"format", "ok", "violations", "stats"}; exit 0 clean, 1 violations, 4 usage error.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

from oseval.trace_audit import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

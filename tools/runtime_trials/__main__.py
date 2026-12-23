"""``python tools/runtime_trials COMMAND``: the folder is run as a script, so its parent goes on the import path."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runtime_trials.cli import main  # noqa: E402

sys.exit(main())

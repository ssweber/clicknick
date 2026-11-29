"""The user checks. tests/AGENTS.md says how to add and run one."""

import sys
from pathlib import Path

# The checks import devtools/mock_project.py, as devtools/record_simulator_gif.py does.
_DEVTOOLS = str(Path(__file__).resolve().parents[2] / "devtools")
if _DEVTOOLS not in sys.path:
    sys.path.insert(0, _DEVTOOLS)

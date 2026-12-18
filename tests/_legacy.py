"""Re-export the 0.12-shaped oracle harness shared with the benchmarks."""

import sys
from pathlib import Path

# Test files also run as scripts in subprocesses, where the root is not on the path.
_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from benchmarks._legacy_routes import *  # noqa: E402,F403
from benchmarks._legacy_routes import Issue, Legacy, Report, SchemaIssue, SchemaReport, legacy  # noqa: E402,F401

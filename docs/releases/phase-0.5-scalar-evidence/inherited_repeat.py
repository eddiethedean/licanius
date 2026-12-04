"""Repeat selected inherited workloads with the phase runner."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path.cwd() / "benchmarks"))
import run_phase_05


original_cases = run_phase_05.cases
scenarios = {"arrow:5000000:valid:100", "ree:ree-mixed:20000000:100", "rows:100000:valid:100"}
run_phase_05.cases = lambda groups: (case for case in original_cases(groups) if case[0] in scenarios)
run_phase_05.SEED = 92377
run_phase_05.main()

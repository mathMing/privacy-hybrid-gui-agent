"""30-task synthetic privacy & perturbation benchmark catalog."""

from gui_agent.eval.scenarios.catalog import build_benchmark_scenarios
from gui_agent.eval.scenarios.schema import ExpectedCopy, ScenarioSpec

__all__ = ["ExpectedCopy", "ScenarioSpec", "build_benchmark_scenarios"]

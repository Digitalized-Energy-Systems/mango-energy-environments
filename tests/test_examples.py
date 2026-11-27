"""The examples (shown in the docs) run and their assertions hold."""

import asyncio
import importlib.util
import runpy
from pathlib import Path

import pytest

EXAMPLES = sorted((Path(__file__).parents[1] / "examples").glob("*.py"))


def _gurobi_licensed() -> bool:
    if importlib.util.find_spec("gurobipy") is None:
        return False
    import gurobipy

    try:
        gurobipy.Model().dispose()
    except gurobipy.GurobiError:
        return False
    return True


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example(path):
    if path.stem == "restoration" and not _gurobi_licensed():
        pytest.skip("needs a Gurobi licence")
    result = runpy.run_path(str(path))["main"]()
    if asyncio.iscoroutine(result):
        asyncio.run(result)

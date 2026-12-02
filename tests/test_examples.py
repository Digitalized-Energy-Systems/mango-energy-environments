"""The examples (shown in the docs) run and their assertions hold."""

import asyncio
import runpy
from pathlib import Path

# shortcut: casadi (monee's Ipopt) must load before cvxpy (imported by the DRO examples); the
# reverse order crashes Python at exit on Windows (shared SWIG runtime); drop once fixed upstream
import casadi  # noqa: F401
import pytest

EXAMPLES = sorted((Path(__file__).parents[1] / "examples").glob("*.py"))
DRO_EXAMPLES = sorted((Path(__file__).parents[1] / "examples" / "dro").glob("*.py"))


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example(path):
    result = runpy.run_path(str(path))["main"]()
    if asyncio.iscoroutine(result):
        asyncio.run(result)


@pytest.mark.parametrize("path", DRO_EXAMPLES, ids=lambda p: f"dro-{p.stem}")
def test_dro_example(path):
    pytest.importorskip("distributed_resource_optimization")
    test_example(path)

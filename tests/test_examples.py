"""The examples (shown in the docs) run and their assertions hold."""

import asyncio
import runpy
from pathlib import Path

import pytest

EXAMPLES = sorted((Path(__file__).parents[1] / "examples").glob("*.py"))


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example(path):
    result = runpy.run_path(str(path))["main"]()
    if asyncio.iscoroutine(result):
        asyncio.run(result)

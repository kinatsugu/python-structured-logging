"""docs/cheatsheet.md に載せている最小コードが、そのまま動いて JSON を出すことを確かめる。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).parent.parent / "examples" / "minimal"


@pytest.mark.parametrize("script", sorted(EXAMPLES.glob("*_minimal.py")), ids=lambda p: p.stem)
def test_minimal_example_prints_structured_json(script: Path):
    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, check=True
    )
    created, loaded, retrying, failed = (json.loads(line) for line in result.stdout.splitlines())

    assert created["event"] == "order_created"
    assert created["amount"] == 1980
    assert loaded["request_id"] == "req-123"
    assert retrying["event"] == "retrying"
    assert retrying["request_id"] == "req-123"
    assert failed["order_id"] == 42
    assert "ValueError" in failed["exception"]

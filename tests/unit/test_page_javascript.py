"""Execute deterministic page behavior with Node.js."""

import subprocess
from pathlib import Path


def test_page_javascript_behavior() -> None:
    """The pages' pure rules behave as specified when Node runs them."""
    test_files = sorted(Path("tests/javascript").glob("*.test.mjs"))
    assert test_files

    result = subprocess.run(
        ["node", "--test", *map(str, test_files)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr

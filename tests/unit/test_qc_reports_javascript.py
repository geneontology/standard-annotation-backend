"""Execute deterministic QC report page behavior with Node.js."""

import subprocess


def test_qc_reports_javascript_behavior() -> None:
    """The pages' session, URL, and display rules behave as specified when executed."""
    result = subprocess.run(
        [
            "node",
            "--test",
            "tests/javascript/qc_reports_session.test.mjs",
            "tests/javascript/qc_reports_format.test.mjs",
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr

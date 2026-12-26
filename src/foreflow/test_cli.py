from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


def _foreflow(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "foreflow.cli", *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def test_legacy_greeting() -> None:
    result = _foreflow()

    assert result.returncode == 0
    assert result.stdout == "hello\n"


def test_validate_yaml_file_without_running_tasks(tmp_path: Path) -> None:
    workflow = tmp_path / "local workflow.yaml"
    workflow.write_text(
        """\
StartAt: Run
States:
  Run:
    Type: Task
    Resource: not-registered
    End: true
""",
        encoding="utf-8",
    )

    result = _foreflow("validate", str(workflow))

    assert result.returncode == 0
    assert "1 state, starting at Run" in result.stdout
    assert result.stderr == ""


def test_validate_json_stdin() -> None:
    result = _foreflow(
        "validate",
        "-",
        stdin='{"StartAt": "Run", "States": {"Run": {"Type": "Succeed"}}}',
    )

    assert result.returncode == 0


@pytest.mark.parametrize(
    "workflow",
    [
        '{\n\t"StartAt": "Run",\n\t"States": {"Run": {"Type": "Succeed"}}\n}\n',
        r'{"StartAt": "\ud83d\ude00", "States": {"\ud83d\ude00": {"Type": "Succeed"}}}',
    ],
    ids=["tab-indented", "surrogate-pair"],
)
def test_validate_accepts_json_syntax(
    workflow: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHONUTF8", "1")

    result = _foreflow("validate", "-", stdin=workflow)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("workflow", "expected"),
    [
        ("[", "expected the node content"),
        ("StartAt: Absent\nStates: {}", "StartAt state 'Absent' not found"),
        (
            "StartAt: A\nStates:\n  A: {Type: Pass, Next: A}",
            "Cycle detected at state 'A'",
        ),
        (
            "StartAt: A\nStates:\n"
            "  A: {Type: Pass, Parameters: {items: [{1: x}]}, End: true}",
            "Parameter key must be a string: 1",
        ),
        (
            "StartAt: A\nStates:\n"
            "  A: {Type: Choice, Choices: [{And: [{Variable: $.x, 1: true}], Next: B}]}\n"
            "  B: {Type: Succeed}",
            "Choice operator must be a string: 1",
        ),
    ],
)
def test_validate_reports_clear_error(workflow: str, expected: str) -> None:
    result = _foreflow("validate", "-", stdin=workflow)

    assert result.returncode == 1
    assert ": stdin: " in result.stderr
    assert "Traceback" not in result.stderr
    assert expected in result.stderr
    assert result.stdout == ""


def test_validate_reports_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "missing.yaml"

    result = _foreflow("validate", str(path))

    assert result.returncode == 1
    assert str(path) in result.stderr
    assert result.stdout == ""

from __future__ import annotations

from datetime import datetime
from datetime import timedelta
from datetime import UTC
from threading import Barrier
from threading import Lock

import pytest
from pydantic import BaseModel

from . import Clock
from . import ExecutionError
from . import Foreflow
from .types import StateMachine


def workflow(first, **others):
    return {"StartAt": "First", "States": {"First": first, **others}}


def run(first, data=None, app=None, **others):
    machine = StateMachine.model_validate(workflow(first, **others))
    return (app or Foreflow()).execute(machine, data).model_dump()


DONE = {"Type": "Succeed"}
FAIL = {"Type": "Fail", "Error": "Rejected", "Cause": "bad input"}
TASK = {"Type": "Task", "Resource": "local", "End": True}


@pytest.mark.parametrize(
    ("operator", "operand", "value", "expected"),
    [
        ("NumericEquals", 1, True, False),
        ("NumericLessThanEquals", 4, 4, True),
        ("NumericGreaterThanPath", "$.limit", 6, True),
        ("StringEqualsPath", "$.other", "abc", True),
        ("StringLessThan", "b", "abc", True),
        ("StringMatches", "a*c", "abc", True),
        ("StringMatches", r"a\*c", "abc", False),
        ("BooleanEquals", True, 1, False),
        ("BooleanEquals", False, False, True),
        ("TimestampEquals", "2025-01-01T00:00:00Z", "2025-01-01T01:00:00+01:00", True),
        ("IsNull", True, None, True),
        ("IsPresent", True, None, True),
        ("IsNumeric", True, False, False),
        ("IsTimestamp", False, "no", True),
    ],
)
def test_comparisons(operator, operand, value, expected):
    first = {
        "Type": "Choice",
        "Choices": [{"Variable": "$.x", operator: operand, "Next": "Yes"}],
        "Default": "No",
    }
    assert (
        run(
            first,
            {"x": value, "limit": 5, "other": "abc"},
            Yes={"Type": "Pass", "Result": True, "End": True},
            No={"Type": "Pass", "Result": False, "End": True},
        )
        is expected
    )


def test_logical_choice_order_and_paths():
    rule = {
        "And": [
            {"Variable": "$.missing", "IsPresent": False},
            {
                "Or": [
                    {"Variable": "$.flag", "BooleanEquals": True},
                    {"Not": {"Variable": "$.score", "NumericLessThan": 5}},
                ],
            },
        ],
        "Next": "Yes",
    }
    first = {
        "Type": "Choice",
        "InputPath": "$.payload",
        "Choices": [rule, {"Variable": "$.flag", "IsPresent": True, "Next": "No"}],
        "OutputPath": "$.score",
    }
    assert run(first, {"payload": {"flag": False, "score": 5}}, Yes=DONE, No=FAIL) == 5
    with pytest.raises(ExecutionError, match="States.NoChoiceMatched"):
        run(first, {"payload": {"score": 2}}, Yes=DONE, No=FAIL)


class VirtualClock(Clock):
    def __init__(self):
        self.current = datetime(2025, 1, 1, tzinfo=UTC)
        self.delays = []

    def now(self):
        return self.current

    def sleep(self, seconds):
        self.delays.append(seconds)
        self.current += timedelta(seconds=seconds)


def test_wait_relative_absolute_and_past():
    clock = VirtualClock()
    result = run(
        {"Type": "Wait", "Seconds": 3, "Next": "At"},
        {"delay": 4, "past": "2024-01-01T00:00:00Z"},
        Foreflow(clock=clock),
        At={"Type": "Wait", "Timestamp": "2025-01-01T00:00:10Z", "Next": "More"},
        More={"Type": "Wait", "SecondsPath": "$.delay", "Next": "Past"},
        Past={
            "Type": "Wait",
            "TimestampPath": "$.past",
            "OutputPath": "$.delay",
            "End": True,
        },
    )
    assert result == 4
    assert clock.delays == [3, 7, 4]


def test_parallel_map_nested_selectors_and_isolation():
    branch = workflow(
        {
            "Type": "Map",
            "ItemsPath": "$.values",
            "MaxConcurrency": 2,
            "ItemSelector": {
                "id.$": "$$.Map.Item.Index",
                "details": [{"v.$": "$$.Map.Item.Value", "tag.$": "$.tag"}],
            },
            "ItemProcessor": workflow(
                {
                    "Type": "Parallel",
                    "Branches": [
                        workflow({"Type": "Succeed", "OutputPath": "$.id"}),
                        workflow(
                            {"Type": "Pass", "InputPath": "$.details[0]", "End": True},
                        ),
                    ],
                    "End": True,
                },
            ),
            "End": True,
        },
    )
    first = {
        "Type": "Parallel",
        "Branches": [branch, workflow(DONE)],
        "InputPath": "$.payload",
        "Parameters": {"values.$": "$.items", "tag": "x"},
        "ResultPath": "$.results",
        "OutputPath": "$.results",
        "End": True,
    }
    data = {"payload": {"items": [3, 2]}}
    assert run(first, data) == [
        [[0, {"v": 3, "tag": "x"}], [1, {"v": 2, "tag": "x"}]],
        {"values": [3, 2], "tag": "x"},
    ]
    assert data == {"payload": {"items": [3, 2]}}


class Item(BaseModel):
    value: int


def test_map_concurrency_and_order():
    app = Foreflow()
    barrier = Barrier(2, timeout=5)
    lock = Lock()
    active = 0
    peak = 0

    @app.resource("local")
    def local(inpt: Item) -> Item:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        barrier.wait()
        with lock:
            active -= 1
        return inpt

    state = {
        "Type": "Map",
        "MaxConcurrency": 2,
        "ItemProcessor": workflow(TASK),
        "End": True,
    }
    data = [{"value": i} for i in range(6)]
    assert run(state, data, app) == data
    assert peak == 2
    assert run(state, [], app) == []
    with pytest.raises(ValueError, match="array"):
        run(state, {}, app)


@pytest.mark.parametrize("success", [True, False])
def test_task_retry_then_catch(success):
    clock = VirtualClock()
    app = Foreflow(clock=clock)
    calls = []

    @app.resource("local")
    def local(inpt: Item) -> Item:
        calls.append(inpt.value)
        if not success or len(calls) < 3:
            raise RuntimeError("temporary")
        return inpt

    state = {
        **TASK,
        "InputPath": "$.payload",
        "Parameters": {"value.$": "$.v"},
        "Retry": [
            {
                "ErrorEquals": ["RuntimeError"],
                "MaxAttempts": 2,
                "IntervalSeconds": 2,
                "BackoffRate": 3,
            },
        ],
        "Catch": [
            {"ErrorEquals": ["Other"], "Next": "Bad"},
            {
                "ErrorEquals": ["States.ALL"],
                "ResultPath": "$.failure",
                "Next": "Recovered",
            },
        ],
    }
    data = {"payload": {"v": 7}}
    result = run(state, data, app, Bad=FAIL, Recovered=DONE)
    assert calls == [7, 7, 7]
    assert clock.delays == [2, 6]
    assert result == (
        {"value": 7}
        if success
        else {**data, "failure": {"Error": "RuntimeError", "Cause": "temporary"}}
    )


def test_nested_failure_caught_by_parallel():
    state = {
        "Type": "Parallel",
        "Branches": [
            workflow({"Type": "Map", "Iterator": workflow(FAIL), "End": True}),
        ],
        "Catch": [{"ErrorEquals": ["Rejected"], "Next": "Recovered"}],
        "End": True,
    }
    assert run(state, [1], Recovered=DONE) == {
        "Error": "Rejected",
        "Cause": "bad input",
    }
    with pytest.raises(ExecutionError, match="Rejected: bad input"):
        run(FAIL)


def test_null_paths_and_array_result_path():
    state = {"Type": "Pass", "InputPath": None, "ResultPath": "$.a[0].b", "End": True}
    assert run(state, {"a": [{}]}) == {"a": [{"b": {}}]}
    assert run({**DONE, "OutputPath": None}, {"ignored": 1}) == {}


@pytest.mark.parametrize(
    "state",
    [
        {"Type": "Wait", "End": True},
        {"Type": "Wait", "Seconds": -1, "End": True},
        {"Type": "Wait", "Seconds": 1, "SecondsPath": "$.s", "End": True},
        {
            "Type": "Choice",
            "Choices": [{"Variable": "$.a", "IsNull": True, "Next": "Absent"}],
        },
        {
            "Type": "Map",
            "MaxConcurrency": -1,
            "ItemProcessor": workflow(DONE),
            "End": True,
        },
        {
            "Type": "Parallel",
            "Branches": [workflow({"Type": "Pass", "Next": "Missing"})],
            "End": True,
        },
        {**TASK, "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "Missing"}]},
    ],
)
def test_invalid_definitions(state):
    with pytest.raises(ValueError):
        StateMachine.model_validate(workflow(state)).validate_transitions()


@pytest.mark.parametrize(
    ("rule", "error"),
    [
        ({"And": [], "Next": "First"}, "Invalid And rule"),
        (
            {"Variable": "$.a", "Bad": True, "Next": "First"},
            "Invalid Choice operator or operand: Bad",
        ),
    ],
)
def test_invalid_choice_rules(rule, error):
    with pytest.raises(ValueError, match=error):
        StateMachine.model_validate(workflow({"Type": "Choice", "Choices": [rule]}))


@pytest.mark.parametrize(
    "state",
    [
        {"Type": "Succeed", "InputPath": "$.bad["},
        {"Type": "Wait", "Seconds": True, "End": True},
        {
            "Type": "Map",
            "ItemProcessor": {
                **workflow(DONE),
                "ProcessorConfig": {"Mode": "DISTRIBUTED"},
            },
            "End": True,
        },
        {"Type": "Pass", "Parameters": {"items": [{"x.$": "$.bad["}]}, "End": True},
    ],
)
def test_invalid_paths_and_modes(state):
    with pytest.raises(ValueError):
        StateMachine.model_validate(workflow(state))


def test_first_matching_retrier_can_disable_retry():
    clock = VirtualClock()
    state = {
        "Type": "Map",
        "ItemProcessor": workflow(FAIL),
        "End": True,
        "Retry": [
            {"ErrorEquals": ["Rejected"], "MaxAttempts": 0},
            {"ErrorEquals": ["States.ALL"]},
        ],
        "Catch": [
            {"ErrorEquals": ["States.TaskFailed"], "ResultPath": None, "Next": "Done"},
        ],
    }
    assert run(state, [1], Foreflow(clock=clock), Done=DONE) == [1]
    assert clock.delays == []

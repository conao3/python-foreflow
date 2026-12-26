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


def test_data_flow_pipeline_order():
    app = Foreflow()

    @app.resource("local")
    def local(inpt: Item) -> Item:
        return Item(value=inpt.value * 2)

    state = {
        **TASK,
        "InputPath": "$.payload",
        "Parameters": {"value.$": "$.v"},
        "ResultSelector": {"doubled.$": "$.value", "tags": [{"raw.$": "$"}]},
        "ResultPath": "$.result",
        "OutputPath": "$.result",
    }
    data = {"payload": {"v": 7}}
    selected = {"doubled": 14, "tags": [{"raw": {"value": 14}}]}
    assert run(state, data, app) == selected
    assert run({**state, "OutputPath": "$"}, data, app) == {**data, "result": selected}


@pytest.mark.parametrize(
    "state",
    [
        {"Type": "Map", "ItemProcessor": workflow(DONE)},
        {
            "Type": "Parallel",
            "Branches": [
                workflow({**DONE, "OutputPath": "$[0]"}),
                workflow({**DONE, "OutputPath": "$[1]"}),
            ],
        },
    ],
)
def test_result_selector_receives_result_array(state):
    selector = {"last.$": "$[1]", "all.$": "$", "kind": "list"}
    assert run({**state, "ResultSelector": selector, "End": True}, [3, 4]) == {
        "last": 4,
        "all": [3, 4],
        "kind": "list",
    }


def test_result_selector_error_is_caught_without_selecting_error_output():
    state = {
        "Type": "Map",
        "ItemProcessor": workflow(DONE),
        "ResultSelector": {"value.$": "$[5]"},
        "Catch": [
            {"ErrorEquals": ["States.ALL"], "ResultPath": "$.error", "Next": "Done"},
        ],
        "ItemsPath": "$.items",
        "End": True,
    }
    assert run(state, {"items": [1]}, Done=DONE) == {
        "items": [1],
        "error": {"Error": "ValueError", "Cause": "Path $[5] not found"},
    }


@pytest.mark.parametrize("selector", [{"x.$": "$.bad["}, {"x.$": 1}, []])
def test_invalid_result_selector(selector):
    with pytest.raises(ValueError):
        StateMachine.model_validate(workflow({**TASK, "ResultSelector": selector}))


def test_parallel_runs_branches_concurrently_and_reports_first_failure_in_order():
    app = Foreflow()
    barrier = Barrier(3, timeout=5)
    calls = []

    @app.resource("local")
    def local(inpt: Item) -> Item:
        barrier.wait()
        calls.append(inpt.value)
        if inpt.value:
            raise ExecutionError(f"Failed{inpt.value}", "branch failed")
        return inpt

    state = {
        "Type": "Parallel",
        "Branches": [
            workflow({**TASK, "Parameters": {"value": value}}) for value in range(3)
        ],
        "End": True,
    }
    with pytest.raises(ExecutionError, match="Failed1: branch failed"):
        run(state, {}, app)
    assert sorted(calls) == [0, 1, 2]
    caught = {**state, "Catch": [{"ErrorEquals": ["Failed1"], "Next": "Done"}]}
    assert run(caught, {}, app, Done=DONE) == {
        "Error": "Failed1",
        "Cause": "branch failed",
    }


def test_parallel_retry_reruns_every_branch_then_reraises():
    clock = VirtualClock()
    app = Foreflow(clock=clock)
    calls = []

    @app.resource("local")
    def local(inpt: Item) -> Item:
        calls.append(inpt.value)
        return inpt

    state = {
        "Type": "Parallel",
        "Branches": [workflow(TASK), workflow(FAIL)],
        "Retry": [{"ErrorEquals": ["Rejected"], "MaxAttempts": 2}],
        "End": True,
    }
    with pytest.raises(ExecutionError, match="Rejected: bad input"):
        run(state, {"value": 1}, app)
    assert calls == [1, 1, 1]
    assert clock.delays == [1, 2]


@pytest.mark.parametrize("kind", ["Numeric", "String", "Timestamp"])
@pytest.mark.parametrize(
    ("comparison", "expected"),
    [
        ("Equals", [False, True, False]),
        ("GreaterThan", [False, False, True]),
        ("GreaterThanEquals", [False, True, True]),
        ("LessThan", [True, False, False]),
        ("LessThanEquals", [True, True, False]),
    ],
)
def test_ordered_comparisons_with_literals_and_paths(kind, comparison, expected):
    values = {
        "Numeric": [1, 2.5, 3],
        "String": ["a", "b", "c"],
        "Timestamp": [f"2025-01-0{day}T00:00:00Z" for day in (1, 2, 3)],
    }[kind]
    for suffix, operand in (("", values[1]), ("Path", "$.limit")):
        rule = {"Variable": "$.x", f"{kind}{comparison}{suffix}": operand}
        first = {
            "Type": "Choice",
            "Choices": [{**rule, "Next": "Yes"}],
            "Default": "No",
        }
        # A missing variable never matches a comparison.
        cases = [{"x": value, "limit": values[1]} for value in values]
        cases.append({"limit": values[1]})
        actual = [
            run(
                first,
                data,
                Yes={"Type": "Pass", "Result": True, "End": True},
                No={"Type": "Pass", "Result": False, "End": True},
            )
            for data in cases
        ]
        assert actual == [*expected, False]


def test_fail_defaults_and_terminal_output():
    with pytest.raises(ExecutionError) as failure:
        run({"Type": "Fail"})
    assert (failure.value.error, failure.value.cause) == ("States.Failed", "")
    done = {**DONE, "InputPath": "$.a", "OutputPath": "$.b"}
    assert run(done, {"a": {"b": 1}}) == 1

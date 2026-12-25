from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from pydantic import BaseModel
from pydantic import Field

from . import Foreflow
from . import types


class TaskInput(BaseModel):
    selected: dict[str, Any]


class TaskOutput(BaseModel):
    value: str = Field(serialization_alias="Value")


def test_parameters_preserve_input_for_nested_result_path() -> None:
    app = Foreflow()

    @app.resource("local")
    def task(inpt: TaskInput) -> TaskOutput:
        value = inpt.selected.pop("value")
        return TaskOutput(value=value)

    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Run",
            "States": {
                "Run": {
                    "Type": "Task",
                    "Resource": "local",
                    "Parameters": {"selected.$": "original"},
                    "ResultPath": "nested.result",
                    "End": True,
                },
            },
        },
    )
    data = {"original": {"value": "ok"}, "nested": {"keep": True}}
    original = deepcopy(data)

    result = app.execute(machine, data).model_dump()

    assert result == {
        **original,
        "nested": {"keep": True, "result": {"Value": "ok"}},
    }
    assert data == original


def test_null_result_path_preserves_state_input() -> None:
    app = Foreflow()

    @app.resource("local")
    def task(inpt: TaskInput) -> TaskOutput:
        assert inpt.selected == {"value": "default"}
        return TaskOutput(value="discard")

    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Run",
            "States": {
                "Run": {
                    "Type": "Task",
                    "Resource": "local",
                    "Parameters": {"selected": {"value": "default"}},
                    "ResultPath": None,
                    "Next": "Done",
                },
                "Done": {"Type": "Succeed"},
            },
        },
    )

    assert app.execute(machine, {"keep": True}).model_dump() == {"keep": True}


def test_pass_can_project_then_add_static_data() -> None:
    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Project",
            "States": {
                "Project": {
                    "Type": "Pass",
                    "Parameters": {"name.$": "user.name"},
                    "Next": "Add",
                },
                "Add": {
                    "Type": "Pass",
                    "Result": {"flags": ["new"]},
                    "ResultPath": "metadata",
                    "Next": "Finish",
                },
                "Finish": {"Type": "Pass", "End": True},
            },
        },
    )
    app = Foreflow()
    original = {"user": {"name": "Ada"}}

    output = app.execute(machine, original).model_dump()
    assert output == {"name": "Ada", "metadata": {"flags": ["new"]}}
    output["metadata"]["flags"].append("changed")
    assert app.execute(machine, original).model_dump() == {
        "name": "Ada",
        "metadata": {"flags": ["new"]},
    }


def test_pass_can_insert_literal_null() -> None:
    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Null",
            "States": {
                "Null": {
                    "Type": "Pass",
                    "Result": None,
                    "ResultPath": "field",
                    "End": True,
                },
            },
        },
    )

    assert Foreflow().execute(machine, {"keep": 1}).model_dump() == {
        "keep": 1,
        "field": None,
    }


def test_pass_cannot_return_a_scalar_at_the_root() -> None:
    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Only",
            "States": {"Only": {"Type": "Pass", "Result": 1, "End": True}},
        },
    )

    with pytest.raises(ValueError, match="State 'Only' must produce an object"):
        Foreflow().execute(machine, {})


@pytest.mark.parametrize(
    ("start", "next_state", "message"),
    [
        ("Absent", "Done", "StartAt state 'Absent' not found"),
        ("Run", "Missing", "State 'Run' points to missing Next state 'Missing'"),
        ("Run", "Again", "Cycle detected at state 'Run'"),
    ],
)
def test_bad_graph_is_rejected_before_any_task_runs(
    start: str,
    next_state: str,
    message: str,
) -> None:
    app = Foreflow()

    @app.resource("local")
    def task(inpt: TaskInput) -> TaskOutput:
        pytest.fail("Resource invoked before graph validation")

    machine = types.StateMachine.model_validate(
        {
            "StartAt": start,
            "States": {
                "Run": {"Type": "Task", "Resource": "local", "Next": next_state},
                "Again": {"Type": "Pass", "Next": "Run"},
                "Done": {"Type": "Succeed"},
            },
        },
    )

    with pytest.raises(ValueError, match=message):
        app.execute(machine, {})


@pytest.mark.parametrize("definition", [{}, {"Next": "Run", "End": True}])
def test_requires_one_transition(definition: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="Specify exactly one of Next and End: true"):
        types.StatePass.model_validate({"Type": "Pass", **definition})


@pytest.mark.parametrize(
    ("value", "message"),
    [(1, "must be a JMESPath string"), ("user[", "has invalid JMESPath")],
)
def test_reports_invalid_jmespath_at_validation(value: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        types.StatePass.model_validate(
            {
                "Type": "Pass",
                "Parameters": {"target.$": value},
                "End": True,
            },
        )


def test_missing_resource_type_annotation_has_context() -> None:
    app = Foreflow()

    @app.resource("untyped")
    def task(inpt: TaskInput):
        pytest.fail("Resource invoked before type hint validation")

    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Run",
            "States": {"Run": {"Type": "Task", "Resource": "untyped", "End": True}},
        },
    )

    with pytest.raises(
        ValueError, match="Resource 'untyped' missing 'return' type hint"
    ):
        app.execute(machine, {})


def test_task_can_receive_opaque_python_values_without_copying_them() -> None:
    class Opaque:
        def __deepcopy__(self, memo: dict[int, Any]) -> Any:
            pytest.fail("Opaque object was copied")

    app = Foreflow()
    value = Opaque()

    @app.resource("local")
    def task(inpt: TaskInput) -> TaskOutput:
        assert inpt.selected["value"] is value
        return TaskOutput(value="ok")

    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Run",
            "States": {"Run": {"Type": "Task", "Resource": "local", "End": True}},
        },
    )

    assert app.execute(machine, {"selected": {"value": value}}).model_dump() == {
        "Value": "ok",
    }


def test_nested_result_path_updates_only_the_named_field() -> None:
    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Project",
            "States": {
                "Project": {
                    "Type": "Pass",
                    "Parameters": {"a.$": "source", "b.$": "source"},
                    "Next": "Add",
                },
                "Add": {
                    "Type": "Pass",
                    "Result": 1,
                    "ResultPath": "a.nested.added",
                    "End": True,
                },
            },
        },
    )

    output = Foreflow().execute(machine, {"source": {"nested": {"keep": 0}}})

    assert output.model_dump() == {
        "a": {"nested": {"keep": 0, "added": 1}},
        "b": {"nested": {"keep": 0}},
    }


def test_nested_result_path_accepts_cyclic_input() -> None:
    machine = types.StateMachine.model_validate(
        {
            "StartAt": "Add",
            "States": {
                "Add": {
                    "Type": "Pass",
                    "Result": 1,
                    "ResultPath": "node.added",
                    "End": True,
                },
            },
        },
    )
    node: dict[str, Any] = {}
    node["self"] = node

    output: Any = Foreflow().execute(machine, {"node": node})

    assert output.root["node"]["added"] == 1
    assert list(node) == ["self"]

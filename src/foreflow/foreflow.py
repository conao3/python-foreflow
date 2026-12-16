from __future__ import annotations

import typing
from collections.abc import Callable
from typing import Any
from typing import TypeVar

import jmespath
import pydantic

from . import types
from . import util

S = TypeVar("S", bound=pydantic.BaseModel)
R = TypeVar("R", bound=pydantic.BaseModel)
ResourceFn = Callable[[S], R]

T_ResourceFn = TypeVar("T_ResourceFn", bound=ResourceFn[Any, Any])


class Foreflow:
    def __init__(self) -> None:
        self._resources: dict[str, ResourceFn[Any, Any]] = {}

    def resource(self, name: str) -> Callable[[T_ResourceFn], T_ResourceFn]:
        def decorator(fn: T_ResourceFn) -> T_ResourceFn:
            self._resources[name] = fn
            return fn

        return decorator

    def execute(
        self,
        state_machine: types.StateMachine,
        inpt: dict[str, Any],
    ) -> pydantic.BaseModel:
        state_machine.validate_transitions()
        data = _copy_data(inpt)
        name: str | None = state_machine.start_at

        while name is not None:
            state = state_machine.states[name]
            if isinstance(state, types.StateSucceed):
                break

            if (
                isinstance(state, types.StatePass)
                and "result" in state.model_fields_set
            ):
                result = _copy_data(state.result)
            else:
                parameters = _resolve_parameters(state.parameters, data, name)
                if isinstance(state, types.StateTask):
                    result = self._invoke_resource(
                        state.resource, _copy_data(parameters)
                    )
                else:
                    result = _copy_data(parameters)

            if state.result_path == "":
                if not isinstance(result, dict):
                    raise ValueError(
                        f"State '{name}' must produce an object at the root"
                    )
                data = result
            elif state.result_path is not None:
                util.jmespath.set_value(data, state.result_path, _copy_data(result))

            name = state.next

        return pydantic.RootModel(dict[str, Any]).model_validate(data)

    def _invoke_resource(self, name: str, data: dict[str, Any]) -> Any:
        if name not in self._resources:
            raise ValueError(f"Resource '{name}' not found")

        resource = self._resources[name]
        try:
            hints = typing.get_type_hints(resource)
        except (NameError, TypeError) as exc:
            raise ValueError(
                f"Cannot resolve type hints for resource '{name}': {exc}"
            ) from exc

        inpt_model = _resource_model(name, hints, "inpt")
        outpt_model = _resource_model(name, hints, "return")
        result = resource(inpt_model.model_validate(data))

        if not isinstance(result, outpt_model):
            raise ValueError(
                f"Resource '{name}' returned value is not an instance of "
                f"'{outpt_model.__name__}'",
            )
        return result.model_dump(by_alias=True)


def _resource_model(
    name: str,
    hints: dict[str, Any],
    parameter: str,
) -> type[pydantic.BaseModel]:
    model = hints.get(parameter)
    if parameter not in hints:
        raise ValueError(f"Resource '{name}' missing '{parameter}' type hint")
    if not isinstance(model, type) or not issubclass(model, pydantic.BaseModel):
        raise ValueError(
            f"Resource '{name}' '{parameter}' type hint is not a subclass of pydantic.BaseModel",
        )
    return model


def _resolve_parameters(
    parameters: dict[str, Any] | None,
    data: dict[str, Any],
    name: str,
) -> dict[str, Any]:
    if parameters is None:
        return data

    resolved = {}
    for key, value in parameters.items():
        if key.endswith(".$"):
            try:
                resolved[key[:-2]] = jmespath.search(value, data)
            except jmespath.exceptions.JMESPathError as exc:
                raise ValueError(f"State '{name}', parameter '{key}': {exc}") from exc
        else:
            resolved[key] = value
    return resolved


def _copy_data(value: Any, memo: dict[int, Any] | None = None) -> Any:
    """Detach workflow containers without cloning opaque Python resource values."""
    if not isinstance(value, (dict, list)):
        return value
    if memo is None:
        memo = {}
    key = id(value)
    if key not in memo:
        if isinstance(value, dict):
            mapping: dict[Any, Any] = {}
            memo[key] = mapping
            mapping.update((k, _copy_data(v, memo)) for k, v in value.items())
        else:
            items: list[Any] = []
            memo[key] = items
            items.extend(_copy_data(item, memo) for item in value)
    return memo[key]

from __future__ import annotations

import time
import typing
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from datetime import UTC
from typing import Any
from typing import TypeVar

import pydantic

from . import choice
from . import paths
from . import types

S = TypeVar("S", bound=pydantic.BaseModel)
R = TypeVar("R", bound=pydantic.BaseModel)
ResourceFn = Callable[[S], R]

T_ResourceFn = TypeVar("T_ResourceFn", bound=ResourceFn[Any, Any])


class ExecutionError(ValueError):
    def __init__(self, error: str, cause: str) -> None:
        self.error = error
        self.cause = cause
        super().__init__(f"{error}: {cause}")


class Clock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def _handles(handler: types.ErrorHandler, error: str) -> bool:
    names = handler.error_equals
    return (
        error in names
        or "States.ALL" in names
        or ("States.TaskFailed" in names and error != "States.Timeout")
    )


def _retry_delay(
    retriers: list[types.Retrier],
    attempts: list[int],
    error: str,
) -> float | None:
    for index, retrier in enumerate(retriers):
        if _handles(retrier, error):
            if attempts[index] >= retrier.max_attempts:
                return None
            delay = retrier.interval_seconds * retrier.backoff_rate ** attempts[index]
            attempts[index] += 1
            return delay
    return None


class Foreflow:
    def __init__(self, *, clock: Clock | None = None) -> None:
        self.clock = clock if clock is not None else Clock()
        self._resources: dict[str, ResourceFn[Any, Any]] = {}

    def resource(self, name: str) -> Callable[[T_ResourceFn], T_ResourceFn]:
        def decorator(fn: T_ResourceFn) -> T_ResourceFn:
            self._resources[name] = fn
            return fn

        return decorator

    def execute(
        self,
        state_machine: types.StateMachine,
        inpt: Any,
    ) -> pydantic.RootModel[Any]:
        state_machine.validate_transitions()
        return pydantic.RootModel[Any](self._run(state_machine, inpt))

    def _run(self, machine: types.StateMachine, data: Any) -> Any:
        data = _copy_data(data)
        name: str | None = machine.start_at
        while name is not None:
            state = machine.states[name]
            if isinstance(state, types.StateFail):
                raise ExecutionError(state.error, state.cause)
            selected = paths.select(data, state.input_path)
            if isinstance(state, types.StateSucceed):
                return paths.select(selected, state.output_path)
            if isinstance(state, types.StateChoice):
                name = next(
                    (
                        rule["Next"]
                        for rule in state.choices
                        if choice.matches(rule, selected)
                    ),
                    state.default,
                )
                if name is None:
                    raise ExecutionError(
                        "States.NoChoiceMatched",
                        "No matching Choice or Default",
                    )
                output = selected
            else:
                name = state.next
                if isinstance(state, types.StateWait):
                    self._wait(state, selected)
                    output = selected
                else:
                    result, catcher = self._evaluate(state, selected)
                    if catcher is not None:
                        data = paths.merge(data, catcher.result_path, result)
                        name = catcher.next
                        continue
                    output = paths.merge(data, state.result_path, _copy_data(result))
            data = paths.select(output, state.output_path)
        return data

    def _wait(self, state: types.StateWait, data: Any) -> None:
        target = state.timestamp
        if state.timestamp_path is not None:
            target = choice.timestamp(paths.select(data, state.timestamp_path))
        if target is not None:
            delay = (target - self.clock.now()).total_seconds()
        else:
            delay = (
                paths.select(data, state.seconds_path)
                if state.seconds_path is not None
                else state.seconds
            )
            if type(delay) is not int or delay < 0:
                raise ValueError("Wait requires nonnegative integer seconds")
        if delay > 0:
            self.clock.sleep(delay)

    def _evaluate(
        self,
        state: types.ResultState,
        data: Any,
    ) -> tuple[Any, types.Catcher | None]:
        if isinstance(state, types.StatePass):
            if "result" in state.model_fields_set:
                return state.result, None
            return (
                paths.resolve(state.parameters, data)
                if state.parameters is not None
                else data
            ), None

        assert isinstance(state, types.RecoverableState)
        attempts = [0] * len(state.retry)
        while True:
            try:
                result = self._work(state, data)
                if state.result_selector is not None:
                    result = paths.resolve(state.result_selector, result)
                return result, None
            except Exception as exc:
                error = (
                    exc.error if isinstance(exc, ExecutionError) else type(exc).__name__
                )
                delay = _retry_delay(state.retry, attempts, error)
                if delay is not None:
                    if delay > 0:
                        self.clock.sleep(delay)
                    continue
                for catcher in state.catch:
                    if _handles(catcher, error):
                        cause = (
                            exc.cause if isinstance(exc, ExecutionError) else str(exc)
                        )
                        return {"Error": error, "Cause": cause}, catcher
                raise

    def _work(self, state: types.RecoverableState, data: Any) -> Any:
        if isinstance(state, types.StateMap):
            items = paths.select(data, state.items_path)
            if not isinstance(items, list):
                raise ValueError("ItemsPath must select an array")
            selector = (
                state.item_selector
                if state.item_selector is not None
                else state.parameters
            )

            def process(pair: tuple[int, Any]) -> Any:
                index, item = pair
                if selector is not None:
                    context = {"Map": {"Item": {"Index": index, "Value": item}}}
                    item = paths.resolve(selector, data, context)
                return self._run(state.item_processor, item)

            with ThreadPoolExecutor(
                max_workers=min(state.max_concurrency or 40, 40),
            ) as pool:
                return list(pool.map(process, enumerate(items)))

        parameters = (
            paths.resolve(state.parameters, data)
            if state.parameters is not None
            else data
        )
        if isinstance(state, types.StateTask):
            return self._invoke_resource(state.resource, _copy_data(parameters))
        assert isinstance(state, types.StateParallel)
        with ThreadPoolExecutor() as pool:
            return list(
                pool.map(lambda branch: self._run(branch, parameters), state.branches),
            )

    def _invoke_resource(self, name: str, data: Any) -> Any:
        if name not in self._resources:
            raise ValueError(f"Resource '{name}' not found")

        resource = self._resources[name]
        try:
            hints = typing.get_type_hints(resource)
        except (NameError, TypeError) as exc:
            raise ValueError(
                f"Cannot resolve type hints for resource '{name}': {exc}",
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

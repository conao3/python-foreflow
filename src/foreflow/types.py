from __future__ import annotations

from graphlib import CycleError
from graphlib import TopologicalSorter
from typing import Annotated
from typing import Any
from typing import Literal
from typing import Self

import pydantic

from . import choice
from . import paths
from .util.pydantic import PascalModel


Path = Annotated[str, pydantic.AfterValidator(paths.validate_path)]
ResultPath = Annotated[str, pydantic.AfterValidator(paths.validate_result_path)]
Count = Annotated[int, pydantic.Field(strict=True, ge=0)]


class StateIO(PascalModel):
    input_path: Path | None = "$"
    output_path: Path | None = "$"


class StateTransition(StateIO):
    next: str | None = None
    end: bool = False

    @pydantic.model_validator(mode="after")
    def validate_transition(self) -> Self:
        if (self.next is not None) == self.end:
            raise ValueError("Specify exactly one of Next and End: true")
        return self


class ResultState(StateTransition):
    parameters: dict[str, Any] | None = None
    result_path: ResultPath | None = "$"

    @pydantic.field_validator(
        "parameters",
        "item_selector",
        "result_selector",
        check_fields=False,
    )
    @classmethod
    def validate_parameters(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        paths.validate_template(value)
        return value


class ErrorHandler(PascalModel):
    error_equals: list[str] = pydantic.Field(min_length=1)


class Retrier(ErrorHandler):
    interval_seconds: Count = 1
    max_attempts: Count = 3
    backoff_rate: float = pydantic.Field(default=2, ge=1)


class Catcher(ErrorHandler):
    next: str
    result_path: ResultPath | None = "$"


class RecoverableState(ResultState):
    result_selector: dict[str, Any] | None = None
    retry: list[Retrier] = pydantic.Field(default_factory=list)
    catch: list[Catcher] = pydantic.Field(default_factory=list)


class StateTask(RecoverableState):
    type: Literal["Task"]
    resource: str


class StatePass(ResultState):
    type: Literal["Pass"]
    result: Any = None


class StateSucceed(StateIO):
    type: Literal["Succeed"]


class StateFail(PascalModel):
    type: Literal["Fail"]
    error: str = "States.Failed"
    cause: str = ""


class StateChoice(StateIO):
    type: Literal["Choice"]
    choices: list[dict[str, Any]] = pydantic.Field(min_length=1)
    default: str | None = None

    @pydantic.model_validator(mode="after")
    def validate_choices(self) -> Self:
        for rule in self.choices:
            choice.validate(rule)
        return self


class StateWait(StateTransition):
    type: Literal["Wait"]
    seconds: Count | None = None
    timestamp: pydantic.AwareDatetime | None = None
    seconds_path: Path | None = None
    timestamp_path: Path | None = None

    @pydantic.model_validator(mode="after")
    def validate_wait(self) -> Self:
        options = (self.seconds, self.timestamp, self.seconds_path, self.timestamp_path)
        if sum(value is not None for value in options) != 1:
            raise ValueError("Wait requires exactly one time specification")
        return self


class StateParallel(RecoverableState):
    type: Literal["Parallel"]
    branches: list[StateMachine] = pydantic.Field(min_length=1)


class StateMap(RecoverableState):
    type: Literal["Map"]
    items_path: Path = "$"
    item_selector: dict[str, Any] | None = None
    max_concurrency: Count = 0
    item_processor: StateMachine = pydantic.Field(
        validation_alias=pydantic.AliasChoices("ItemProcessor", "Iterator"),
    )

    @pydantic.model_validator(mode="after")
    def validate_selector(self) -> Self:
        if self.parameters is not None and self.item_selector is not None:
            raise ValueError("Specify only one of ItemSelector and Parameters")
        return self


State = Annotated[
    StateTask
    | StatePass
    | StateSucceed
    | StateFail
    | StateChoice
    | StateWait
    | StateParallel
    | StateMap,
    pydantic.Field(discriminator="type"),
]


class ProcessorConfig(PascalModel):
    mode: Literal["INLINE"] = "INLINE"


class StateMachine(PascalModel):
    processor_config: ProcessorConfig | None = None
    start_at: str
    states: dict[str, State]

    def validate_transitions(self) -> None:
        if self.start_at not in self.states:
            raise ValueError(f"StartAt state '{self.start_at}' not found")
        graph: TopologicalSorter[str] = TopologicalSorter()
        for name, state in self.states.items():
            targets = []
            if isinstance(state, StateTransition) and state.next is not None:
                targets.append(state.next)
            if isinstance(state, StateChoice):
                targets.extend(rule["Next"] for rule in state.choices)
                if state.default is not None:
                    targets.append(state.default)
            if isinstance(state, RecoverableState):
                targets.extend(handler.next for handler in state.catch)
            if isinstance(state, StateParallel):
                for branch in state.branches:
                    branch.validate_transitions()
            if isinstance(state, StateMap):
                state.item_processor.validate_transitions()
            for target in targets:
                if target not in self.states:
                    raise ValueError(
                        f"State '{name}' points to missing Next state '{target}'",
                    )
            graph.add(name, *targets)
        try:
            graph.prepare()
        except CycleError as exc:
            raise ValueError(f"Cycle detected at state '{exc.args[1][0]}'") from exc

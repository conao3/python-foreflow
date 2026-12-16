from __future__ import annotations

from typing import Annotated
from typing import Any
from typing import Literal
from typing import Self

import jmespath
import pydantic

from . import util


class StateTransition(util.pydantic.PascalModel):
    parameters: dict[str, Any] | None = None
    result_path: str | None = ""
    next: str | None = None
    end: bool = False

    @pydantic.field_validator("parameters")
    @classmethod
    def validate_parameters(
        cls, parameters: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        if parameters is None:
            return None
        for key, expression in parameters.items():
            if not key.endswith(".$"):
                continue
            if not isinstance(expression, str):
                raise ValueError(f"Parameter '{key}' must be a JMESPath string")
            try:
                jmespath.compile(expression)
            except jmespath.exceptions.JMESPathError as exc:
                raise ValueError(
                    f"Parameter '{key}' has invalid JMESPath: {exc}"
                ) from exc
        return parameters

    @pydantic.model_validator(mode="after")
    def validate_transition(self) -> Self:
        if (self.next is not None) == self.end:
            raise ValueError("Specify exactly one of Next and End: true")
        return self


class StateTask(StateTransition):
    type: Literal["Task"]
    resource: str


class StatePass(StateTransition):
    type: Literal["Pass"]
    result: Any = None


class StateSucceed(util.pydantic.PascalModel):
    type: Literal["Succeed"]


State = Annotated[
    StateTask | StatePass | StateSucceed,
    pydantic.Field(discriminator="type"),
]


class StateMachine(util.pydantic.PascalModel):
    start_at: str
    states: dict[str, State]

    def validate_transitions(self) -> None:
        """Check that the start exists and each chain leads to a terminal state."""
        if self.start_at not in self.states:
            raise ValueError(f"StartAt state '{self.start_at}' not found")

        targets = {
            name: state.next if isinstance(state, StateTransition) else None
            for name, state in self.states.items()
        }
        for name, target in targets.items():
            if target is not None and target not in self.states:
                raise ValueError(
                    f"State '{name}' points to missing Next state '{target}'"
                )

        # Each state has at most one successor. Visit each chain only once.
        pending = set(targets)
        for start in targets:
            path: set[str] = set()
            name: str | None = start
            while name is not None:
                if name in path:
                    raise ValueError(f"Cycle detected at state '{name}'")
                if name not in pending:
                    break
                pending.remove(name)
                path.add(name)
                name = targets[name]

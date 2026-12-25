from __future__ import annotations

from typing import Any


def set_value_1(source: Any, expr: list[str], value: Any) -> None:
    for key in expr[:-1]:
        child = source.get(key)
        # Other fields can reference the same child, so update a copy of it.
        source[key] = dict(child) if isinstance(child, dict) else {}
        source = source[key]
    source[expr[-1]] = value


def set_value(source: dict[str, Any], expr: str, value: Any) -> None:
    if expr == "":
        if not isinstance(value, dict):
            raise ValueError("Cannot set value to empty string")
        if value is not source:
            source.clear()
            source.update(value)
        return

    set_value_1(source, expr.split("."), value)

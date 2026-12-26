from __future__ import annotations

import operator
import re
from datetime import datetime
from typing import Any

from .paths import select
from .paths import validate_path

_COMPARE = {
    "Equals": operator.eq,
    "GreaterThan": operator.gt,
    "GreaterThanEquals": operator.ge,
    "LessThan": operator.lt,
    "LessThanEquals": operator.le,
}
_ABSENT = object()


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Timestamp requires a timezone")
    return parsed


def is_timestamp(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        timestamp(value)
        return True
    except ValueError:
        return False


_TYPES = {
    "Numeric": lambda v: type(v) in (int, float),
    "Boolean": lambda v: isinstance(v, bool),
    "String": lambda v: isinstance(v, str),
    "Timestamp": is_timestamp,
    "Null": lambda v: v is None,
    "Present": lambda v: v is not _ABSENT,
}


def validate(rule: dict[str, Any], *, top: bool = True) -> None:
    if (
        not isinstance(rule, dict)
        or (top and not isinstance(rule.get("Next"), str))
        or (not top and "Next" in rule)
    ):
        raise ValueError("Only a top-level Choice rule requires Next")
    keys = rule.keys() - {"Next", "Variable", "Comment"}
    if len(keys) != 1:
        raise ValueError("Choice requires one operator")
    op = keys.pop()
    value = rule[op]
    if not isinstance(op, str):
        raise ValueError(f"Choice operator must be a string: {op!r}")
    if op in ("And", "Or", "Not"):
        children = [value] if op == "Not" else value
        if "Variable" in rule or not isinstance(children, list) or not children:
            raise ValueError(f"Invalid {op} rule")
        for child in children:
            validate(child, top=False)
        return
    if not isinstance(rule.get("Variable"), str):
        raise ValueError("Choice requires Variable")
    validate_path(rule["Variable"])
    if op.startswith("Is") and op[2:] in _TYPES and isinstance(value, bool):
        return
    if op == "StringMatches" and isinstance(value, str):
        return
    for kind in ("Numeric", "String", "Boolean", "Timestamp"):
        if op.startswith(kind) and op[len(kind) :].removesuffix("Path") in _COMPARE:
            if kind == "Boolean" and not op.startswith("BooleanEquals"):
                break
            if op.endswith("Path"):
                if not isinstance(value, str):
                    break
                validate_path(value)
                return
            if _TYPES[kind](value):
                return
    raise ValueError(f"Invalid Choice operator or operand: {op}")


def matches(rule: dict[str, Any], data: Any) -> bool:
    if "And" in rule:
        return all(matches(child, data) for child in rule["And"])
    if "Or" in rule:
        return any(matches(child, data) for child in rule["Or"])
    if "Not" in rule:
        return not matches(rule["Not"], data)
    left = select(data, rule["Variable"], default=_ABSENT)
    op = (rule.keys() - {"Variable", "Next", "Comment"}).pop()
    right = rule[op]
    if op.startswith("Is"):
        return _TYPES[op[2:]](left) == right
    if op == "StringMatches":
        pattern = "".join(
            ".*" if token == "*" else re.escape(token[-1])
            for token in re.findall(r"\\.|.", right, re.DOTALL)
        )
        return (
            isinstance(left, str) and re.fullmatch(pattern, left, re.DOTALL) is not None
        )
    if op.endswith("Path"):
        right = select(data, right, default=_ABSENT)
        op = op[:-4]
    kind = next(k for k in _TYPES if op.startswith(k))
    if not (_TYPES[kind](left) and _TYPES[kind](right)):
        return False
    if kind == "Timestamp":
        left, right = timestamp(left), timestamp(right)
    return _COMPARE[op[len(kind) :]](left, right)

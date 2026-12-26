from __future__ import annotations

import re
from typing import Any

import jmespath

from . import util

MISSING = object()
_PART = re.compile(r"""\.([^.[\]]+)|\[(\d+)\]|\['([^']*)'\]|\["([^"]*)"\]""")


def parts(path: str) -> list[str | int]:
    tokens = []
    pos = 1
    while pos < len(path):
        match = _PART.match(path, pos)
        if not match:
            raise ValueError(f"Invalid reference path: {path}")
        field, index, single, double = match.groups()
        tokens.append(
            int(index)
            if index
            else next(x for x in (field, single, double) if x is not None),
        )
        pos = match.end()
    return tokens


def validate_path(path: str) -> str:
    if path.startswith("$"):
        parts(path)
    else:
        try:
            jmespath.compile(path)
        except jmespath.exceptions.JMESPathError as exc:
            raise ValueError(f"Invalid JMESPath: {exc}") from exc
    return path


def validate_result_path(path: str) -> str:
    if path.startswith("$"):
        parts(path)
    return path


def select(data: Any, path: str | None, *, default: Any = MISSING) -> Any:
    if path is None:
        return {}
    if not path.startswith("$"):
        return jmespath.search(path, data)
    try:
        for key in parts(path):
            if not isinstance(data, list if isinstance(key, int) else dict):
                raise TypeError
            data = data[key]
    except (KeyError, IndexError, TypeError):
        if default is not MISSING:
            return default
        raise ValueError(f"Path {path} not found") from None
    return data


def merge(data: Any, path: str | None, result: Any) -> Any:
    if path is None:
        return data
    if path in ("", "$"):
        return result
    if not path.startswith("$"):
        util.jmespath.set_value(data, path, result)
        return data
    keys = parts(path)
    parent = data
    for i, key in enumerate(keys):
        if isinstance(key, int):
            if not isinstance(parent, list) or key >= len(parent):
                raise ValueError(f"Invalid ResultPath: {path}")
        elif not isinstance(parent, dict):
            raise ValueError(f"Invalid ResultPath: {path}")
        if i == len(keys) - 1:
            parent[key] = result
        else:
            child = parent[key] if isinstance(parent, list) else parent.get(key, {})
            if not isinstance(child, (dict, list)):
                raise ValueError(f"Invalid ResultPath: {path}")
            parent[key] = child.copy()
            parent = parent[key]
    return data


def validate_template(value: Any) -> None:
    if isinstance(value, list):
        for item in value:
            validate_template(item)
    if isinstance(value, dict):
        for key, expr in value.items():
            if not isinstance(key, str):
                raise ValueError(f"Parameter key must be a string: {key!r}")
            if not key.endswith(".$"):
                validate_template(expr)
            elif not isinstance(expr, str):
                raise ValueError(
                    f"Parameter '{key}' must be a JMESPath string or ASL path",
                )
            else:
                try:
                    validate_path(expr[1:] if expr.startswith("$$") else expr)
                except ValueError as exc:
                    raise ValueError(
                        f"Parameter '{key}' has invalid JMESPath: {exc}",
                    ) from exc


def resolve(value: Any, data: Any, context: Any = None) -> Any:
    if isinstance(value, list):
        return [resolve(item, data, context) for item in value]
    if not isinstance(value, dict):
        return value
    output = {}
    for key, expr in value.items():
        if key.endswith(".$"):
            output[key[:-2]] = (
                select(context, expr[1:])
                if expr.startswith("$$")
                else select(data, expr)
            )
        else:
            output[key] = resolve(expr, data, context)
    return output

"""Args-template expansion for batch_tool_call's templated mode.

Tiny, intentionally-limited DSL — no ``eval``, no JSONPath. Just enough to
derive call args from a row dict produced by a prior ``batch_tool_call`` with
``result_path``.

Syntax::

    ${field}                       # row["field"], type preserved
    ${a.b.c}                       # row["a"]["b"]["c"] — dot walks nested dicts
    ${field|filter[:arg]|filter}   # apply filter chain to the resolved value

Field lookup prefers a literal key match first, then falls back to dot-walking,
so rows whose keys legitimately contain a dot still resolve correctly.

Supported filters:

- ``split:DELIM:IDX``  — ``str(value).split(DELIM)[int(IDX)]``
- ``before:DELIM``     — substring before first ``DELIM`` (whole string if not found)
- ``after:DELIM``      — substring after first ``DELIM`` (whole string if not found)
- ``default:VALUE``    — substitute VALUE when value is ``None`` or empty string
"""

from __future__ import annotations

import json
import re
from typing import Any

_EXPR_RE = re.compile(r"\$\{([^}]+)\}")


class TemplateError(ValueError):
    """Raised when a template cannot be rendered against a row."""


def _apply_filter(value: Any, name: str, args: list[str]) -> Any:
    if name == "split":
        if len(args) != 2:
            raise TemplateError(f"filter 'split' requires DELIM:IDX, got args={args!r}")
        delim, idx_s = args
        try:
            idx = int(idx_s)
        except ValueError as e:
            raise TemplateError(f"filter 'split' index must be int, got {idx_s!r}") from e
        parts = str(value).split(delim)
        if idx >= len(parts) or idx < -len(parts):
            raise TemplateError(
                f"filter 'split:{delim}:{idx}' out of range (got {len(parts)} parts from {value!r})"
            )
        return parts[idx]
    if name == "before":
        if len(args) != 1:
            raise TemplateError(f"filter 'before' requires DELIM, got args={args!r}")
        s = str(value)
        delim = args[0]
        i = s.find(delim)
        return s if i < 0 else s[:i]
    if name == "after":
        if len(args) != 1:
            raise TemplateError(f"filter 'after' requires DELIM, got args={args!r}")
        s = str(value)
        delim = args[0]
        i = s.find(delim)
        return s if i < 0 else s[i + len(delim) :]
    if name == "default":
        if len(args) != 1:
            raise TemplateError(f"filter 'default' requires VALUE, got args={args!r}")
        if value is None or value == "":
            return args[0]
        return value
    raise TemplateError(f"unknown filter: {name!r}")


def _parse_expr(expr: str) -> tuple[str, list[tuple[str, list[str]]]]:
    """Parse ``field|filter:arg:arg|filter`` into ``(field, [(filter, [args])])``."""
    pieces = expr.split("|")
    field = pieces[0].strip()
    if not field:
        raise TemplateError(f"empty field in expression: ${{{expr}}}")
    filters: list[tuple[str, list[str]]] = []
    for raw in pieces[1:]:
        seg = raw.strip()
        if not seg:
            continue
        parts = seg.split(":")
        fname = parts[0].strip()
        fargs = [p for p in parts[1:]]
        filters.append((fname, fargs))
    return field, filters


_MISSING = object()


def _lookup_field(row: dict, field: str) -> Any:
    """Resolve ``field`` against ``row``.

    Order:
    1. Literal match — ``row[field]`` if the exact key exists (handles keys
       that legitimately contain ``.``).
    2. Dot-walk — split on ``.`` and traverse nested dicts. Useful when an
       earlier ``batch_tool_call`` with ``result_path`` wraps the business
       object under ``item.*``.

    Returns ``_MISSING`` sentinel when the field cannot be resolved.
    """
    if field in row:
        return row[field]
    if "." not in field:
        return _MISSING
    cur: Any = row
    for part in field.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


def _resolve_expr(expr: str, row: dict) -> Any:
    field, filters = _parse_expr(expr)
    value = _lookup_field(row, field)
    if value is _MISSING:
        raise TemplateError(
            f"field {field!r} not in row "
            f"(top-level keys: {sorted(row.keys())}; "
            f"use dot-access like '${{item.foo}}' to reach nested fields)"
        )
    for fname, fargs in filters:
        value = _apply_filter(value, fname, fargs)
    return value


def render_value(value: Any, row: dict) -> Any:
    """Render a single template value (recursively for dict/list).

    String rules:
    - Whole value is a single ``${expr}`` → preserve resolved type.
    - String contains text around / multiple ``${expr}`` → coerce to str and concat.
    - No ``${...}`` → returned unchanged.
    """
    if isinstance(value, dict):
        return {k: render_value(v, row) for k, v in value.items()}
    if isinstance(value, list):
        return [render_value(v, row) for v in value]
    if not isinstance(value, str):
        return value

    matches = list(_EXPR_RE.finditer(value))
    if not matches:
        return value

    if len(matches) == 1 and matches[0].group(0) == value:
        return _resolve_expr(matches[0].group(1), row)

    out: list[str] = []
    cursor = 0
    for m in matches:
        out.append(value[cursor : m.start()])
        resolved = _resolve_expr(m.group(1), row)
        out.append(resolved if isinstance(resolved, str) else json.dumps(resolved, ensure_ascii=False))
        cursor = m.end()
    out.append(value[cursor:])
    return "".join(out)


def render_template(template: dict, row: dict) -> dict:
    """Render every leaf of *template* using *row* as the context."""
    result = render_value(template, row)
    if not isinstance(result, dict):
        raise TemplateError(f"args_template must render to a dict, got {type(result).__name__}")
    return result


def render_from_rows(template: dict, rows: list[dict]) -> tuple[list[dict], list[tuple[int, str]]]:
    """Render *template* against each row; return (rendered, errors)."""
    rendered: list[dict] = []
    errors: list[tuple[int, str]] = []
    for i, row in enumerate(rows):
        try:
            rendered.append(render_template(template, row))
        except TemplateError as e:
            errors.append((i, str(e)))
    return rendered, errors


def read_ndjson_rows(path: str) -> list[dict]:
    """Read an NDJSON file from disk, ignoring blank lines."""
    rows: list[dict] = []
    with open(path, "r", encoding="utf-8") as f:
        for ln, line in enumerate(f, start=1):
            s = line.strip()
            if not s:
                continue
            try:
                row = json.loads(s)
            except json.JSONDecodeError as e:
                raise TemplateError(f"from_file: invalid JSON on line {ln}: {e}") from e
            if not isinstance(row, dict):
                raise TemplateError(
                    f"from_file: line {ln} is not a JSON object (got {type(row).__name__})"
                )
            rows.append(row)
    return rows

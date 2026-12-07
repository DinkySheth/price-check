"""Read and validate the JSON data files.

JSON numbers with a fraction are parsed straight to ``Decimal`` (``parse_float=Decimal``);
``NaN``/``Infinity`` are rejected. Every error names the file and the field.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from quote_engine.models import (
    HISTORY_ADAPTER,
    INDEX_ADAPTER,
    Contract,
    DataError,
    HistoryEntry,
    IndexData,
    Order,
)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a valid number")


def read_json(path: Path) -> Any:
    """Load a JSON file with Decimal numbers. Raises DataError with the file name."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise DataError(f"{path}: file not found") from None
    except OSError as exc:
        raise DataError(f"{path}: cannot read file ({exc})") from None
    try:
        return json.loads(text, parse_float=Decimal, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise DataError(
            f"{path}: invalid JSON at line {exc.lineno} column {exc.colno}: {exc.msg}"
        ) from None
    except ValueError as exc:
        raise DataError(f"{path}: invalid JSON: {exc}") from None


def format_validation_error(source: str, err: ValidationError) -> str:
    """Turn a pydantic ValidationError into a readable multi-line message."""
    lines = [f"{source}: {err.error_count()} problem(s)"]
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"]) or "(top level)"
        msg = e["msg"].removeprefix("Value error, ")
        lines.append(f"  - {loc}: {msg}")
    return "\n".join(lines)


def _validate(path: Path, adapter_or_model: Any, data: Any) -> Any:
    try:
        if isinstance(adapter_or_model, TypeAdapter):
            return adapter_or_model.validate_python(data)
        return adapter_or_model.model_validate(data)
    except ValidationError as err:
        raise DataError(format_validation_error(str(path), err)) from None


def load_contract(path: Path) -> Contract:
    return _validate(path, Contract, read_json(path))


def load_index(path: Path) -> IndexData:
    return _validate(path, INDEX_ADAPTER, read_json(path))


def load_history(path: Path) -> list[HistoryEntry]:
    history: list[HistoryEntry] = _validate(path, HISTORY_ADAPTER, read_json(path))
    seen: set[str] = set()
    for entry in history:
        if entry.order_id in seen:
            raise DataError(f"{path}: order_id '{entry.order_id}' appears more than once")
        seen.add(entry.order_id)
    return history


def load_order(path: Path) -> Order:
    return _validate(path, Order, read_json(path))


def cross_check(
    contract: Contract,
    history: list[HistoryEntry] | None = None,
    order: Order | None = None,
) -> list[str]:
    """Check that history and order items exist in the contract. Returns problems."""
    problems: list[str] = []
    for entry in history or []:
        if entry.item not in contract.items:
            problems.append(
                f"order history {entry.order_id}: item '{entry.item}' is not in contract items"
            )
    for n, line in enumerate(order.lines if order else [], start=1):
        if line.item not in contract.items:
            problems.append(f"order line {n}: item '{line.item}' is not in contract items")
    return problems


def require_consistent(
    contract: Contract,
    history: list[HistoryEntry] | None = None,
    order: Order | None = None,
) -> None:
    """Raise DataError if :func:`cross_check` finds any problem."""
    problems = cross_check(contract, history, order)
    if problems:
        raise DataError("\n".join(problems))

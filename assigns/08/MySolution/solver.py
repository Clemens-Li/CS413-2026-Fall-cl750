"""Typed Python adapter for the fixed LAMBDA3 N-Queens event stream."""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

LAMBDA3_DIR = Path(__file__).resolve().parents[1] / "LAMBDA3"
if str(LAMBDA3_DIR) not in sys.path:
    sys.path.insert(0, str(LAMBDA3_DIR))

import lambda3 as L  # type: ignore[reportMissingImports]
from basics0 import fnlist_cons, fnlist_nil

SOLVER_SOURCE = Path(__file__).with_name("solver.lam")
EVENT_NAMES = ("try", "place", "reject", "backtrack", "solution", "done")


@lru_cache(maxsize=1)
def _solver_values() -> tuple[L.d0val, L.d0val]:
    libraries = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((LAMBDA3_DIR / "mylib").glob("*.lam"))
    )
    source = SOLVER_SOURCE.read_text(encoding="utf-8")
    declarations = L.d0cls_parse(libraries)
    expression = L.D0Elets(declarations, L.d0exp_parse(source))
    L.d0exp_typecheck(expression)
    result = L.d0exp_evaluate(expression)
    if not isinstance(result, L.D0Vtupl) or len(result.arg1) != 2:
        raise TypeError("LAMBDA3 solver must export a solver and safety function")
    return result.arg1[0], result.arg1[1]


def _apply(function: L.d0val, argument: L.d0val) -> L.d0val:
    expression = L.D0Eapp(L.D0Evar("function"), L.D0Evar("argument"))
    environment = L.ENVcns(
        "function",
        function,
        L.ENVcns("argument", argument, L.ENVnil()),
    )
    return L.d0exp_evaluate(expression, environment)


def _force(stream: L.D0Vlazy) -> L.D0Vstcn:
    expression = L.D0Eop1("lazy_eval", L.D0Evar("pending"))
    environment = L.ENVcns("pending", stream, L.ENVnil())
    value = L.d0exp_evaluate(expression, environment)
    if not isinstance(value, L.D0Vstcn):
        raise TypeError("LAMBDA3 stream cell must contain a stream constructor")
    return value


def _int_list(values: tuple[int, ...]) -> L.D0Vlist:
    result: Any = fnlist_nil()
    for value in reversed(values):
        result = fnlist_cons(L.D0Vint(value), result)
    return L.D0Vlist(result)


def _read_int_list(value: L.D0Vlist) -> tuple[int, ...]:
    items = value.arg1
    result: list[int] = []
    while isinstance(items, fnlist_cons):
        head = items.arg1
        if not isinstance(head, L.D0Vint):
            raise TypeError("LAMBDA3 board entries must be integers")
        result.append(head.arg1)
        items = items.arg2
    if not isinstance(items, fnlist_nil):
        raise TypeError("LAMBDA3 board must be a proper list")
    return tuple(result)


class QueenStream:
    """A single memoized LAMBDA3 stream; one call forces at most one cell."""

    def __init__(self, value: L.D0Vlazy) -> None:
        self._pending = value
        self.forced_cells = 0
        self.exhausted = False

    @property
    def pending_cell_forced(self) -> bool:
        return self._pending.evaluated

    def next_event(self) -> dict[str, Any] | None:
        if self.exhausted:
            return None

        node = _force(self._pending)
        self.forced_cells += 1
        if not node.is_cons:
            self.exhausted = True
            return None
        if node.tail is None or node.head is None:
            raise TypeError("Malformed LAMBDA3 stream cell")
        self._pending = node.tail
        return _decode_event(node.head)


def _decode_event(value: L.d0val) -> dict[str, Any]:
    if not isinstance(value, L.D0Vtupl) or len(value.arg1) != 4:
        raise TypeError("LAMBDA3 event must be a four-field tuple")
    kind, column, row, board = value.arg1
    if (
        not isinstance(kind, L.D0Vint)
        or not isinstance(column, L.D0Vint)
        or not isinstance(row, L.D0Vint)
        or not isinstance(board, L.D0Vlist)
        or not 0 <= kind.arg1 < len(EVENT_NAMES)
    ):
        raise TypeError("Malformed LAMBDA3 event data")

    name = EVENT_NAMES[kind.arg1]
    if name == "done":
        return {"event": name}
    if name == "solution":
        return {"event": name, "board": list(_read_int_list(board))}
    return {
        "event": name,
        "column": column.arg1,
        "row": row.arg1,
        "board": list(_read_int_list(board)),
    }


class QueenSolver:
    """Create lazy streams and run safety checks using the LAMBDA3 program."""

    def open(self, size: int) -> QueenStream:
        solver, _ = _solver_values()
        stream = _apply(solver, L.D0Vint(size))
        if not isinstance(stream, L.D0Vlazy):
            raise TypeError("LAMBDA3 solver must return a lazy stream")
        return QueenStream(stream)

    def is_safe(self, column: int, board: tuple[int, ...]) -> bool:
        _, safety = _solver_values()
        argument = L.D0Vtupl(
            (
                L.D0Vint(column),
                L.D0Vint(1),
                _int_list(tuple(reversed(board))),
            )
        )
        result = _apply(safety, argument)
        if not isinstance(result, L.D0Vbtf):
            raise TypeError("LAMBDA3 safety check must return a boolean")
        return result.arg1

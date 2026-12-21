# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""A spec and its program as one JSON document, so a load can skip the compile.

The document has three keys. ``mathspec`` is the release that wrote it,
``spec`` is [`to_dict`][mathspec.spec.Spec.to_dict], and ``program`` is the
compiled [`Program`][mathspec.program.Program] as a table of rows:

```json
{"mathspec": "0.5.0", "spec": {"version": 0, "...": "..."},
 "program": {"fields": {"Sum": ["operand", "over", "dims"], "...": []},
             "rows": [["str", "generator"], ["tuple", [0]], ["Sum", 5, 1, 1], "..."]}}
```

A row is a list whose first item is its tag. Every other item of a row is
the index of an earlier row, so a reader builds the rows in order and the
program is the last one. A node is one row, written once however often the
program uses it, and ``fields`` names the items of each node's row in order.
``1``, ``1.0`` and ``true`` are three rows, and so are ``0.0`` and ``-0.0``.

A document stands for a compiled program only under the release that wrote
it. Under any other release, [`to_spec`][mathspec.to_spec] compiles the
``spec`` again, as it would compile the file it came from.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

from mathspec import program as _program
from mathspec._frozen import Frozen
from mathspec.errors import SchemaError

if TYPE_CHECKING:
    from collections.abc import Callable

    from mathspec.program import Program

COMPILED = object()
"""The context key of a program that ``Spec.model_validate`` takes in place of compiling."""

KEYS = frozenset({'mathspec', 'spec', 'program'})
"""The top-level keys of a saved document, none of which is a section of a spec."""

NODES: dict[str, type] = {
    name: cls
    for name in _program.__all__
    if isinstance(cls := getattr(_program, name), type) and dataclasses.is_dataclass(cls)
}
FIELDS = {cls: tuple(f.name for f in dataclasses.fields(cls)) for cls in NODES.values()}

_VALUES: dict[str, Callable[[object], object]] = {
    'str': lambda v: v,
    'int': lambda v: v,
    'float': lambda v: v,
    'bool': lambda v: v,
    'date': lambda v: datetime.date.fromisoformat(cast('str', v)),
    'datetime': lambda v: datetime.datetime.fromisoformat(cast('str', v)),
}
"""How each scalar row turns back into its value. A row of ``None`` is ``["null"]``."""


def dumps(spec_data: Mapping[str, object], program: Program) -> str:
    """The saved document of a spec, given as its ``to_dict()``, and its program."""
    from mathspec import __version__

    rows = _Rows()
    rows.add(program)
    document = {
        'mathspec': __version__,
        'spec': spec_data,
        'program': {'fields': rows.fields, 'rows': rows.rows},
    }
    return json.dumps(document, separators=(',', ':'), allow_nan=False)


def is_saved(data: Mapping[str, object]) -> bool:
    """Whether *data* is a saved document rather than the sections of a spec."""
    return data.keys() == KEYS


def compiled(data: Mapping[str, object]) -> Program | None:
    """The program a saved document states, or ``None`` where another release, or no installed one, wrote it.

    A release reads as ``unknown`` where mathspec is not installed as a
    package, and two such trees may differ, so their documents are compiled.

    Raises:
        SchemaError: The installed release wrote the document, and its
            program is not a table of rows that this release writes.
    """
    from mathspec import __version__

    if __version__ == 'unknown' or data['mathspec'] != __version__:
        return None
    try:
        table = cast('Mapping[str, object]', data['program'])
        return cast('Program', _build(cast('list[list[object]]', table['rows'])))
    except (KeyError, IndexError, TypeError, ValueError):
        msg = (
            'the program of the saved document is not one that mathspec writes. Load the spec it was saved from, '
            'and write the document again with to_json().'
        )
        raise SchemaError(msg) from None


class _Rows:
    """The row table being written: each distinct row once, children before parents."""

    def __init__(self) -> None:
        self.rows: list[list[object]] = []
        self.fields: dict[str, list[str]] = {}
        self._index: dict[tuple[object, ...], int] = {}

    def add(self, value: object) -> int:
        """The index of the row that states *value*, written with every row it needs first."""
        if value is None:
            return self._row(('null',), ['null'])
        if isinstance(value, float):
            return self._row(('float', repr(value)), ['float', value])
        if isinstance(value, bool | int | str):
            tag = type(value).__name__
            return self._row((tag, value), [tag, value])
        if isinstance(value, datetime.date):
            tag, text = type(value).__name__, value.isoformat()
            return self._row((tag, text), [tag, text])
        if isinstance(value, tuple):
            items = tuple(self.add(item) for item in value)
            return self._row(('tuple', items), ['tuple', list(items)])
        if isinstance(value, Mapping):
            pairs = cast('Mapping[object, object]', value)
            keys = tuple(self.add(key) for key in pairs)
            values = tuple(self.add(v) for v in pairs.values())
            return self._row(('Mapping', keys, values), ['Mapping', list(keys), list(values)])
        names = FIELDS.get(type(value))
        if names is None:
            msg = f'a program holds a {type(value).__name__}, which a saved document has no row for.'
            raise TypeError(msg)
        tag = type(value).__name__
        self.fields.setdefault(tag, list(names))
        items = tuple(self.add(getattr(value, name)) for name in names)
        return self._row((tag, *items), [tag, *items])

    def _row(self, key: tuple[object, ...], row: list[object]) -> int:
        """The index of *row*, appended where no row has the same *key*.

        The key starts with the tag, which is the type of a scalar, so ``1``,
        ``1.0`` and ``True`` are three rows. A float is keyed by its ``repr``,
        so ``-0.0`` and ``0.0`` are two.
        """
        index = self._index.get(key)
        if index is None:
            index = self._index[key] = len(self.rows)
            self.rows.append(row)
        return index


def _build(rows: list[list[object]]) -> object:
    """The value of the last row, every row built in order.

    A node is built with its fields set directly and its ``__post_init__``
    skipped. The release that wrote the document ran each of them, and what
    one freezes or folds is written in its folded form.
    """
    built: list[object] = []
    for tag, *items in rows:
        if tag == 'null':
            built.append(None)
        elif tag == 'tuple':
            built.append(tuple(built[i] for i in cast('list[int]', items[0])))
        elif tag == 'Mapping':
            keys, values = cast('list[list[int]]', items)
            built.append(Frozen({built[k]: built[v] for k, v in zip(keys, values, strict=True)}))
        elif (scalar := _VALUES.get(cast('str', tag))) is not None:
            built.append(scalar(items[0]))
        else:
            cls = NODES[cast('str', tag)]
            node: object = object.__new__(cls)
            node.__dict__.update(zip(FIELDS[cls], (built[cast('int', i)] for i in items), strict=True))
            built.append(node)
    return built[-1]

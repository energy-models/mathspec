# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""A compiled spec as JSON: the spec and its program, so a load can skip the compile.

A compiled spec has three keys. ``mathspec`` is the release that wrote it and
a digest of that release's files, ``spec`` is
[`to_dict`][mathspec.spec.Spec.to_dict], and ``program`` is the compiled
[`Program`][mathspec.program.Program] as a list of nodes:

```json
{"mathspec": {"release": "0.5.0", "source": "3f1c…"}, "spec": {"version": 0, "...": "..."},
 "program": {"nodes": [["str", "generator"], ["tuple", [0]], ["Sum", 5, 1, 1], "..."]}}
```

A node is one value of the program: a node of the Program API, a tuple, a
mapping or a scalar. It is a list whose first item is its tag, and every
other item is the index of an earlier node, so a reader builds the nodes in
order and the program is the last one. A value the program uses in many
places is one node, with its items in the order of its fields.
``1``, ``1.0`` and ``true`` are three nodes, and so are ``0.0`` and ``-0.0``.

The saved program is taken as written only where the installed mathspec
has the files that saved it. Anywhere else, [`to_spec`][mathspec.to_spec]
compiles the ``spec`` again, as it would compile the file it came from.
"""

from __future__ import annotations

import dataclasses
import datetime
import functools
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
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
"""The top-level keys of a compiled spec, none of which is a section of a spec."""

CLASSES: dict[str, type] = {
    name: cls
    for name in _program.__all__
    if isinstance(cls := getattr(_program, name), type) and dataclasses.is_dataclass(cls)
}
FIELDS = {cls: tuple(f.name for f in dataclasses.fields(cls)) for cls in CLASSES.values()}

_VALUES: dict[str, Callable[[object], object]] = {
    'str': lambda v: v,
    'int': lambda v: v,
    'float': lambda v: v,
    'bool': lambda v: v,
    'date': lambda v: datetime.date.fromisoformat(cast('str', v)),
    'datetime': lambda v: datetime.datetime.fromisoformat(cast('str', v)),
}
"""How each scalar node turns back into its value. The node of ``None`` is ``["null"]``."""


def dumps(spec_data: Mapping[str, object], program: Program) -> str:
    """The compiled spec of a spec, given as its ``to_dict()``, and its program, as JSON text."""
    from mathspec import __version__

    nodes = _Nodes()
    nodes.add(program)
    compiled = {
        'mathspec': {'release': __version__, 'source': source()},
        'spec': spec_data,
        'program': {'nodes': nodes.nodes},
    }
    return json.dumps(compiled, separators=(',', ':'), allow_nan=False)


@functools.cache
def source() -> str | None:
    """The ``digest`` of the installed package, computed once per process."""
    return digest(Path(__file__).parent)


def digest(root: Path) -> str | None:
    """The SHA-256 digest of every file under *root*, or ``None`` where it has no Python source to read.

    Each file adds its path, its length and its bytes, so a file renamed or
    moved changes the digest. ``__pycache__`` is left out, since running the
    package writes it. A build that ships no ``.py`` files has no digest,
    since two such builds would share one.
    """
    files = sorted(path for path in root.rglob('*') if path.is_file() and '__pycache__' not in path.parts)
    if not any(path.suffix == '.py' for path in files):
        return None
    hashed = hashlib.sha256()
    for path in files:
        content = path.read_bytes()
        hashed.update(f'{path.relative_to(root).as_posix()}\0{len(content)}\0'.encode())
        hashed.update(content)
    return hashed.hexdigest()


def read_compiled(path: Path) -> dict[str, object]:
    """Read the compiled spec at *path*, refused where it is not one.

    JSON is read with ``json.loads`` rather than as YAML, because a compiled
    spec parses in a thirtieth of the time (#1158). A spec is never JSON.
    """
    rewrite = 'Write a spec as YAML, in a file named .yaml.'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as e:
        msg = f'{path}:{e.lineno}: {e.msg}, so the file is not a compiled spec that Spec.to_json() saves. {rewrite}'
        raise SchemaError(msg) from None
    if not isinstance(data, dict) or not is_saved(cast('dict[str, object]', data)):
        msg = f'{path}: a .json file is a compiled spec that Spec.to_json() saves, and this one is not. {rewrite}'
        raise SchemaError(msg)
    return cast('dict[str, object]', data)


def is_saved(data: Mapping[str, object]) -> bool:
    """Whether *data* is a compiled spec rather than the sections of a spec."""
    return data.keys() == KEYS


def saved_program(data: Mapping[str, object]) -> Program | None:
    """The program a compiled spec states, or ``None`` where the installed files of mathspec did not save it.

    The release alone does not tell: an editable install keeps the version it
    was installed at while its files change.

    Raises:
        SchemaError: The installed files saved the compiled spec, and its
            program is not a list of nodes that they write.
    """
    stamp = data['mathspec']
    installed = source()
    if (
        installed is None
        or not isinstance(stamp, Mapping)
        or cast('Mapping[str, object]', stamp).get('source') != installed
    ):
        return None
    try:
        table = cast('Mapping[str, object]', data['program'])
        return cast('Program', _build(cast('list[list[object]]', table['nodes'])))
    except (KeyError, IndexError, TypeError, ValueError):
        msg = (
            'the program of the compiled spec is not one that mathspec writes. Load the spec it was saved from, '
            'and save it again with to_json().'
        )
        raise SchemaError(msg) from None


class _Nodes:
    """The nodes being written: each distinct node once, children before parents."""

    def __init__(self) -> None:
        self.nodes: list[list[object]] = []
        self._index: dict[tuple[object, ...], int] = {}

    def add(self, value: object) -> int:
        """The index of the node of *value*, written with every node it needs first."""
        if value is None:
            return self._node(('null',), ['null'])
        if isinstance(value, float):
            return self._node(('float', repr(value)), ['float', value])
        if isinstance(value, bool | int | str):
            tag = 'bool' if isinstance(value, bool) else 'int' if isinstance(value, int) else 'str'
            return self._node((tag, value), [tag, value])
        if isinstance(value, datetime.date):
            tag, text = 'datetime' if isinstance(value, datetime.datetime) else 'date', value.isoformat()
            return self._node((tag, text), [tag, text])
        if isinstance(value, tuple):
            items = tuple(self.add(item) for item in value)
            return self._node(('tuple', items), ['tuple', list(items)])
        if isinstance(value, Mapping):
            pairs = cast('Mapping[object, object]', value)
            keys = tuple(self.add(key) for key in pairs)
            values = tuple(self.add(v) for v in pairs.values())
            return self._node(('Mapping', keys, values), ['Mapping', list(keys), list(values)])
        names = FIELDS.get(type(value))
        if names is None:
            msg = f'a program holds a {type(value).__name__}, which a compiled spec has no node for.'
            raise TypeError(msg)
        tag = type(value).__name__
        items = tuple(self.add(getattr(value, name)) for name in names)
        return self._node((tag, *items), [tag, *items])

    def _node(self, key: tuple[object, ...], node: list[object]) -> int:
        """The index of *node*, appended where no node has the same *key*.

        The key starts with the tag, which is the base type of a scalar, so ``1``,
        ``1.0`` and ``True`` are three nodes. A float is keyed by its ``repr``,
        so ``-0.0`` and ``0.0`` are two.
        """
        index = self._index.get(key)
        if index is None:
            index = self._index[key] = len(self.nodes)
            self.nodes.append(node)
        return index


def _build(nodes: list[list[object]]) -> object:
    """The value of the last node, every node built in order.

    A node is built with its fields set directly and its ``__post_init__``
    skipped. The mathspec that saved the compiled spec ran each of them, and what
    one freezes or folds is written in its folded form.
    """
    built: list[object] = []
    for tag, *items in nodes:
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
            cls = CLASSES[cast('str', tag)]
            node: object = object.__new__(cls)
            node.__dict__.update(zip(FIELDS[cls], (built[cast('int', i)] for i in items), strict=True))
            built.append(node)
    return built[-1]

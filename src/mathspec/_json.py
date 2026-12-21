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
 "program": {"nodes": [["str", "generator"], ["tuple", [0]], ["Sum", [5, 1, 1]], "..."]}}
```

A node is one value of the program: a node of the Program API, a tuple, a
mapping or a scalar. It is a list whose first item is its tag. A scalar node
then has the scalar. Every other node has a list of indices of earlier nodes,
in the order of its fields, and a mapping has two, its keys and its values.
So a reader builds the nodes in order, and the program is the last one. A
value the program uses in many places is one node.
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
from collections.abc import Hashable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final, TypedDict, TypeGuard

from mathspec import program as _program
from mathspec._frozen import Frozen
from mathspec.errors import SchemaError
from mathspec.program import Program

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

type Value = (
    str | int | float | bool | datetime.date | tuple[Value, ...] | Mapping[Value, Value] | DataclassInstance | None
)
"""A value that a program holds: a node of the Program API, or what one of its fields holds."""

type Node = list[str | int | float | bool | list[int]]
"""One node as JSON writes it: its tag, then its scalar or the indices of earlier nodes."""


class Stamp(TypedDict):
    """The mathspec that saved a compiled spec."""

    release: str
    """Its version."""
    source: str | None
    """The [`digest`][] of its files, or ``None`` where it has no Python source."""


class Table(TypedDict):
    """A program as its nodes, the program being the last."""

    nodes: list[Node]
    """Each distinct value of the program once, children before parents."""


class CompiledSpec(TypedDict):
    """A spec with its program, as ``Spec.to_json()`` saves it."""

    mathspec: Stamp
    """The mathspec that saved it."""
    spec: Mapping[str, object]
    """The spec, as ``to_dict()`` returns it."""
    program: Table
    """The program compiled from the spec."""


COMPILED: Final = object()
"""The context key of a program that ``Spec.model_validate`` takes in place of compiling."""

KEYS: Final = CompiledSpec.__required_keys__
"""The top-level keys of a compiled spec, none of which is a section of a spec."""

CLASSES: Final[dict[str, type[DataclassInstance]]] = {
    name: cls
    for name in _program.__all__
    if isinstance(cls := getattr(_program, name), type) and dataclasses.is_dataclass(cls)
}
FIELDS: Final[dict[str, tuple[str, ...]]] = {
    name: tuple(f.name for f in dataclasses.fields(cls)) for name, cls in CLASSES.items()
}


def dumps(spec_data: Mapping[str, object], program: Program) -> str:
    """The compiled spec of a spec, given as its ``to_dict()``, and its program, as JSON text."""
    from mathspec import __version__

    nodes = _Nodes()
    nodes.add(program)
    compiled: CompiledSpec = {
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


def read_compiled(path: Path) -> CompiledSpec:
    """Read the compiled spec at *path*, refused where it is not one.

    JSON is read with ``json.loads`` rather than as YAML, because a compiled
    spec parses in a thirtieth of the time (#1158). A spec is never JSON.
    """
    rewrite = 'Write a spec as YAML, in a file named .yaml.'
    try:
        data: object = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as e:
        msg = f'{path}:{e.lineno}: {e.msg}, so the file is not a compiled spec that Spec.to_json() saves. {rewrite}'
        raise SchemaError(msg) from None
    if not isinstance(data, dict) or not _is_compiled(data):
        msg = f'{path}: a .json file is a compiled spec that Spec.to_json() saves, and this one is not. {rewrite}'
        raise SchemaError(msg)
    return data


def _is_compiled(data: Mapping[str, object]) -> TypeGuard[CompiledSpec]:
    """Whether *data* has the keys of a compiled spec rather than the sections of a spec.

    Only the keys are checked. [`saved_program`][] refuses a program that is
    not one mathspec writes.
    """
    return data.keys() == KEYS


def saved_program(data: CompiledSpec) -> Program | None:
    """The program a compiled spec states, or ``None`` where the installed files of mathspec did not save it.

    The release alone does not tell: an editable install keeps the version it
    was installed at while its files change.

    Raises:
        SchemaError: The installed files saved the compiled spec, and its
            program is not a list of nodes that they write.
    """
    stamp: object = data['mathspec']
    installed = source()
    if installed is None or not isinstance(stamp, dict) or stamp.get('source') != installed:
        return None
    try:
        program = _build(data['program']['nodes'])
        if not isinstance(program, Program):
            msg = 'the last node of a program is a Program.'
            raise ValueError(msg)
    except (KeyError, IndexError, TypeError, ValueError):
        msg = (
            'the program of the compiled spec is not one that mathspec writes. Load the spec it was saved from, '
            'and save it again with to_json().'
        )
        raise SchemaError(msg) from None
    return program


class _Nodes:
    """The nodes being written: each distinct node once, children before parents."""

    def __init__(self) -> None:
        self.nodes: list[Node] = []
        self._index: dict[tuple[Hashable, ...], int] = {}
        self._added: dict[int, int] = {}

    def add(self, value: Value) -> int:
        """The index of the node of *value*, written with every node it needs first."""
        index = self._added.get(id(value))
        if index is None:
            index = self._added[id(value)] = self._add(value)
        return index

    def _add(self, value: Value) -> int:
        """The index of the node of *value*, for a value [`add`][] has not met yet.

        ``add`` keys each value it has met by its ``id``, so a subtree that the
        program shares is walked once rather than once for each parent, which made
        a save five times as slow (#1158). An ``id`` stays unique while the walk
        runs because the program holds every value it reaches.
        """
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
            keys = tuple(self.add(key) for key in value)
            values = tuple(self.add(v) for v in value.values())
            return self._node(('Mapping', keys, values), ['Mapping', list(keys), list(values)])
        tag = type(value).__name__
        if CLASSES.get(tag) is not type(value):
            msg = f'a program holds a {tag}, which a compiled spec has no node for.'
            raise TypeError(msg)
        items = tuple(self.add(getattr(value, name)) for name in FIELDS[tag])
        return self._node((tag, items), [tag, list(items)])

    def _node(self, key: tuple[Hashable, ...], node: Node) -> int:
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


def _build(nodes: list[Node]) -> Value:
    """The value of the last node, every node built in order.

    A node is built with its fields set directly and its ``__post_init__``
    skipped. The mathspec that saved the compiled spec ran each of them, and what
    one freezes or folds is written in its folded form.

    Raises:
        ValueError: A node has a shape that mathspec does not write.
    """
    built: list[Value] = []
    for node in nodes:
        match node:
            case [str() as tag, list() as fields] if tag in CLASSES:
                cls = CLASSES[tag]
                value = cls.__new__(cls)
                value.__dict__.update(zip(FIELDS[tag], (built[i] for i in fields), strict=True))
                built.append(value)
            case ['null']:
                built.append(None)
            case ['str', str() as scalar] | ['int', int() as scalar] | ['float', float() as scalar]:
                built.append(scalar)
            case ['bool', bool() as scalar]:
                built.append(scalar)
            case ['date', str() as text]:
                built.append(datetime.date.fromisoformat(text))
            case ['datetime', str() as text]:
                built.append(datetime.datetime.fromisoformat(text))
            case ['tuple', list() as items]:
                built.append(tuple(built[i] for i in items))
            case ['Mapping', list() as keys, list() as values]:
                built.append(Frozen({built[k]: built[v] for k, v in zip(keys, values, strict=True)}))
            case _:
                msg = f'mathspec writes no node {node!r}.'
                raise ValueError(msg)
    return built[-1]

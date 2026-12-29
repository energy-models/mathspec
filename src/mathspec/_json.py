# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""A compiled spec as JSON: the spec and its program, so a load can skip the compile.

```json
{"mathspec": "0.5.0", "source": "3f1c…", "spec": {"version": 0, "...": "..."},
 "program": ["generator", ["tuple", [0]], 1, ["Sum", [1, 2, 2]], "..."]}
```

``program`` is a list of nodes, children first, so the program is the last one.
A string, a number, a boolean and ``null`` are nodes as JSON writes them. Any
other node is a list: its tag, then the indices of the nodes it is made of. A
class of the Program API has one per field, and a mapping has each key before
its value. A date is its tag and its ISO text. Equal values are one node, where
``1``, ``1.0`` and ``true`` differ, and so do ``0.0`` and ``-0.0``.

``source`` is the digest of the files of mathspec that saved it. The program is
taken as written only where the installed files have the same digest. The
release alone does not tell, since an editable install keeps the one it was
installed at while its files change.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Final

from mathspec import program as _program
from mathspec._frozen import Frozen
from mathspec.errors import SchemaError
from mathspec.program import Program

type Scalar = str | int | float | bool | None
"""A value that JSON writes as itself."""
type Node = Scalar | tuple[str, str | tuple[int, ...]]
"""A scalar as it is, or a tag with the text of a date or the indices of earlier nodes."""

FIELDS: Final[dict[type, tuple[str, ...]]] = {
    cls: tuple(field.name for field in dataclasses.fields(cls))
    for name in _program.__all__
    if isinstance(cls := getattr(_program, name), type) and dataclasses.is_dataclass(cls)
}
"""Each class of the Program API with the names of its fields, in order."""
CLASSES: Final = {cls.__name__: cls for cls in FIELDS}
"""Each class of the Program API by its tag."""
DATES: Final[dict[str, type[date]]] = {'date': date, 'datetime': datetime}
"""Each type of date by its tag."""


def dump_compiled(spec: Mapping[str, object], program: Program) -> str:
    """The JSON text of a compiled spec, given the ``to_dict()`` of the spec and its program."""
    from mathspec import __version__

    compiled = {'mathspec': __version__, 'source': installed_digest(), 'spec': spec, 'program': _nodes_of(program)}
    return json.dumps(compiled, separators=(',', ':'), allow_nan=False)


def read_compiled(path: Path) -> tuple[Mapping[str, object], Program | None]:
    """The spec of the compiled spec at *path*, and its program where the installed files of mathspec saved it.

    Raises:
        SchemaError: The file is not a compiled spec, or its program is not one that mathspec writes.
    """
    rewrite = 'Write a spec as YAML, in a file named .yaml.'
    try:
        compiled = json.loads(path.read_bytes())
    except json.JSONDecodeError as e:
        msg = f'{path}:{e.lineno}: {e.msg}, so the file is not a compiled spec that Spec.to_json() saves. {rewrite}'
        raise SchemaError(msg) from None
    if not isinstance(compiled, dict) or compiled.keys() != {'mathspec', 'source', 'spec', 'program'}:
        msg = f'{path}: a .json file is a compiled spec that Spec.to_json() saves, and this one is not. {rewrite}'
        raise SchemaError(msg)
    if compiled['source'] is None or compiled['source'] != installed_digest():
        return compiled['spec'], None
    try:
        return compiled['spec'], _program_of(compiled['program'])
    except (KeyError, IndexError, TypeError, ValueError):
        msg = (
            'the program of the compiled spec is not one that mathspec writes. Load the spec it was saved from, '
            'and save it again with to_json().'
        )
        raise SchemaError(msg) from None


@functools.cache
def installed_digest() -> str | None:
    """The [`digest`][] of the installed mathspec."""
    return digest(Path(__file__).parent)


def digest(package: Path) -> str | None:
    """The SHA-256 of the path and the text of every Python file of *package*, or ``None`` where it ships none.

    Two builds without Python files would share a digest. No Python file holds a NUL, so one ends each path and text.
    """
    files = sorted(package.rglob('*.py'))
    texts = (f'{file.relative_to(package).as_posix()}\0'.encode() + file.read_bytes() + b'\0' for file in files)
    return hashlib.sha256(b''.join(texts)).hexdigest() if files else None


def _nodes_of(program: Program) -> list[Node]:
    """The nodes of *program*, each distinct one once.

    ``seen`` has each object by its ``id``, so a subtree the program shares is walked once (#1163). An ``id`` stays
    unique because the program holds every object the walk reaches.
    """
    indices: dict[Node, int] = {}
    seen: dict[int, int] = {}

    def index_of(value: object) -> int:
        if id(value) not in seen:
            node = node_of(value)
            key = node if isinstance(node, tuple) else repr(node)
            seen[id(value)] = indices.setdefault(key, len(indices))
            if len(indices) > len(nodes):
                nodes.append(node)
        return seen[id(value)]

    def node_of(value: object) -> Node:
        match value:
            case None | str() | int() | float():
                return value
            case date():
                return 'datetime' if isinstance(value, datetime) else 'date', value.isoformat()
            case tuple():
                return 'tuple', tuple(index_of(item) for item in value)
            case Mapping():
                return 'Mapping', tuple(index_of(part) for item in value.items() for part in item)
            case _:
                return type(value).__name__, tuple(index_of(getattr(value, name)) for name in FIELDS[type(value)])

    nodes: list[Node] = []
    index_of(program)
    return nodes


def _program_of(nodes: list[Scalar | list[str | list[int]]]) -> Program:
    """The program that *nodes* describe.

    No ``__post_init__`` runs, because each value was saved after its own had run.

    Raises:
        ValueError: A node has a shape that mathspec does not write, or the last one is not a program.
    """
    built: list[object] = []
    for node in nodes:
        match node:
            case [str() as tag, str() as text]:
                built.append(DATES[tag].fromisoformat(text))
            case ['tuple', list() as parts]:
                built.append(tuple([built[i] for i in parts]))
            case ['Mapping', list() as parts]:
                values = [built[i] for i in parts]
                built.append(Frozen(dict(zip(values[::2], values[1::2], strict=True))))
            case [str() as tag, list() as parts]:
                cls = CLASSES[tag]
                value: object = object.__new__(cls)
                value.__dict__.update(zip(FIELDS[cls], [built[i] for i in parts], strict=True))
                built.append(value)
            case str() | int() | float() | None:
                built.append(node)
            case _:
                msg = f'mathspec writes no node {node!r}.'
                raise ValueError(msg)
    if not isinstance(program := built[-1], Program):
        msg = 'the last node of a program is a Program.'
        raise ValueError(msg)
    return program

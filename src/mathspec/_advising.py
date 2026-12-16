# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Advice — what is decidable without data and is a note rather than a refusal.

One door, [`advice`][], over every pass of that kind.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mathspec._boundedness import unbounded_notes
from mathspec._validation import to_spec
from mathspec.program import Advice, Dimension, Join, Program, walk

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from mathspec.spec import Spec


def advice(spec: str | Path | Mapping[str, object] | Spec | Program) -> tuple[Advice, ...]:
    """Everything the language advises about *spec*, decided without data.

    Advice is a note, not a refusal: a file with advice still loads.

    Args:
        spec: Anything [`to_spec`][] accepts, or a [`Program`][], read as
            it arrived. A ``piecewise:`` or ``sos:`` entry is read as the rows
            it states, so the answer is the one its expansion gets, with
            nothing expanded.

    Returns:
        The never-an-axis advice sorted by dimension name, then one note per
        entry the program reads and does not build, then the
        unboundedness advice; ``str()`` of each is its sentence.

    Raises:
        LanguageError: *spec* does not load; [`to_spec`][] says why.
        FileNotFoundError: A ``str`` with no newline that names no file.
    """
    program = spec if isinstance(spec, Program) else to_spec(spec).program
    return tuple(_never_an_axis(program) + _given(program) + unbounded_notes(program))


def _given(program: Program) -> list[Advice]:
    """One note per entry the program reads and does not build.

    A note rather than a refusal: the file is a spec somebody meant, and only
    the consumer can tell whether the model it is layered onto provides the
    name. An expression this file adds a term to is completed by `merge`
    rather than by a host, so its note says that instead.
    """
    given = program.given
    written = {entry.adds_to for entry in program.expressions.values()}
    return [
        *(Advice('given', name, _given_note('parameter', name)) for name in given.parameters),
        *(Advice('given', name, _given_note('variable', name)) for name in given.variables),
        *(
            Advice(
                'given',
                name,
                _term_note(name) if name in written else _given_note('expression', name),
            )
            for name in given.expressions
        ),
        *(Advice('given', name, _given_note('row family', name)) for name in given.constraints),
        *(Advice('given', name, _given_note('condition', name)) for name in given.conditions),
    ]


def _given_note(kind: str, name: str) -> str:
    return (
        f"{kind} '{name}' is read here and declared elsewhere: the model this one is layered onto provides it. "
        f'A tool refuses the spec where that model does not, over the same dims. merge() replaces this '
        f'entry with the one another file '
        f'declares{", or builds it from the terms other files add" if kind == "expression" else ""}.'
    )


def _term_note(name: str) -> str:
    return (
        f"expression '{name}' is read here, and this file adds a term to it. merge() sums the term with the "
        f'terms other files add under that name. Until then, the program reads it and does not build it.'
    )


def _never_an_axis(program: Program) -> list[Advice]:
    """One piece of advice per dimension nothing reaches.

    A dimension a mapping is from or onto is reached: its labels are what
    the mapping is checked against, and a ``where`` selects on them, so it is
    in use even where nothing is indexed by it. A dimension only a given entry
    indexes is reached too: the column exists, in another file. So is a
    dimension with members that a ``where`` or a join reads by name, over its
    members. Members and an
    alias are no use of their own; a reached dimension reaches its
    members, and a reached alias the dimension whose labels it has.
    """
    reached: set[str] = set()
    for entry in (
        *program.parameters.values(),
        *program.variables.values(),
        *program.constraints.values(),
        *program.given.parameters.values(),
        *program.given.variables.values(),
        *program.given.expressions.values(),
        *program.given.constraints.values(),
    ):
        reached.update(entry.dims)
        where = getattr(entry, 'where', None)
        reached.update(where.names_read & program.dimensions.keys() if where is not None else ())
    reached |= _grouped_axes(program)
    reached |= {
        d for name, lk in program.dimension_tables.items() for c in program.mappings_of(name) for d in (name, lk.dim(c))
    }
    frontier = reached
    while frontier := {d for name in frontier for d in _behind(program.dimensions[name])} - reached:
        reached |= frontier

    return [
        Advice(
            'never-an-axis',
            name,
            f"dimension '{name}' is never used: nothing is indexed by it, nothing "
            f'sums into it, and no mapping is declared under it or names it as its dim:. Remove it, or keep it '
            f'if the entries that use it are still to be written.',
        )
        for name in program.dimensions
        if name not in reached
    ]


def _behind(dimension: Dimension) -> set[str]:
    """The dimensions a label of *dimension* is made of: its members, or the dimension it aliases.

    A member may be an alias, and an alias may be of a dimension with members,
    so the caller follows these until nothing new is reached.
    """
    return {*dimension.over, *([dimension.alias] if dimension.alias is not None else [])}


def _grouped_axes(program: Program) -> set[str]:
    """The axes the expressions create beyond what any entry indexes.

    ``sum(by=)`` groups onto its target and ``at()`` spreads onto its fine
    dimension: either way, the dims the join groups by and did not join on,
    and the dimension whose dimension table it reads. A named expression
    only read back after a solve is in no root, so its body is walked too.
    """
    axes: set[str] = set()
    for node in walk(*program.roots, *(entry.expression for entry in program.expressions.values())):
        if isinstance(node, Join):
            axes.update((*node.columns.added_dims, node.columns.name))
    return axes

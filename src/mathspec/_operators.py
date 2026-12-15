# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The closed set of built-in operators and their call shapes.

One home for each signature: a composition is a macro, and the set is closed
to a file.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterable


@dataclass(frozen=True)
class Builtin:
    """The call shape of one built-in operator.

    Keyword arguments come in five kinds, and the kind decides what resolution
    turns the value into: ``dimension_kwargs`` name a dimension or a list of
    them (``sum(x, over=generator)``); ``column_kwargs`` name columns of one
    dimension table, written ``dimension[column, …]`` (``sum(x, over=generator,
    by=gen_bus[bus])``), and beside one a ``dimension_kwargs`` name is a
    column of that dimension table where it has one; ``edge_kwargs`` take a closed
    keyword or a number; ``missing_kwargs`` take the quoted keyword
    ``'absent'`` or a number;
    ``required_value_kwargs`` are ordinary values that must be present — a
    number, never a name to resolve (``shift(..., offset=1)``).

    Every operator takes one positional argument, the expression; every
    dimension or column it names arrives in a kwarg *value*, which is what
    lets a macro pass one as a formal. ``usage`` is the wording every refusal
    quotes back.
    """

    usage: str
    dimension_kwargs: tuple[str, ...] = ()
    column_kwargs: tuple[str, ...] = ()
    edge_kwargs: tuple[str, ...] = ()
    missing_kwargs: tuple[str, ...] = ()
    required_value_kwargs: tuple[str, ...] = ()
    optional_kwargs: tuple[str, ...] = ()
    with_columns: tuple[str, ...] = ()

    @property
    def required(self) -> frozenset[str]:
        """Every keyword the call must carry."""
        return (
            frozenset(self.dimension_kwargs) | frozenset(self.column_kwargs) | frozenset(self.required_value_kwargs)
        ) - frozenset(self.optional_kwargs)

    def kind_of(self, kwarg: str) -> Literal['dimension', 'columns', 'edge', 'missing', 'value'] | None:
        """What resolution turns the value of *kwarg* into, or ``None`` where the operator does not declare it."""
        if kwarg in self.dimension_kwargs:
            return 'dimension'
        if kwarg in self.column_kwargs:
            return 'columns'
        if kwarg in self.edge_kwargs:
            return 'edge'
        if kwarg in self.missing_kwargs:
            return 'missing'
        if kwarg in self.required_value_kwargs:
            return 'value'
        return None


BUILTINS: dict[str, Builtin] = {
    'sum': Builtin(
        'sum(<expr>), sum(<expr>, over=<dim>) or sum(<expr>, over=<column>, by=<dimension>[<column>])',
        dimension_kwargs=('over',),
        column_kwargs=('by',),
        optional_kwargs=('over', 'by'),
        with_columns=('over',),
    ),
    'at': Builtin(
        "at(<expr>, by=<dimension>[<column>][, missing=<number>|'absent'])",
        column_kwargs=('by',),
        missing_kwargs=('missing',),
    ),
    'sum_back': Builtin(
        "sum_back(<expr>, along=<dim>, window=<n|parameter>[, edge='wrap'][, within=<dimension>[<column>]])",
        dimension_kwargs=('along',),
        column_kwargs=('within',),
        required_value_kwargs=('window',),
        edge_kwargs=('edge',),
        optional_kwargs=('within',),
    ),
    'shift': Builtin(
        "shift(<expr>, along=<dim>, offset=<n>[, edge='wrap'|<number>][, within=<dimension>[<column>]])",
        dimension_kwargs=('along',),
        column_kwargs=('within',),
        required_value_kwargs=('offset',),
        edge_kwargs=('edge',),
        optional_kwargs=('within',),
    ),
    'dual': Builtin('dual(<constraint>)'),
}

BUILTIN_NAMES = frozenset(BUILTINS)

CONDITION_CALLS: dict[str, tuple[tuple[str, ...], str]] = {
    'shift': (('along', 'offset'), 'shift(<condition>, along=<dimension>, offset=<integer>)'),
    'at': (('by',), 'at(<condition>, by=<dimension>[<column>])'),
    'count': (('over',), 'count(<condition>, over=<dimension>) <op> <integer>'),
}
"""The operators that read a condition in a where string, each with the keywords it takes there and how a refusal spells the call."""

OPERATOR_NAMES = BUILTIN_NAMES | frozenset(CONDITION_CALLS) | {'position'}
"""Every operator a string may call, which no entry of the flat namespace is named after. ``position`` reads a dimension, on the left of a where comparison."""


class Amount(NamedTuple):
    """What the errors of an operator that steps along an axis say about the amount it takes."""

    noun: str
    negated: str
    minimum: float
    form: str


AMOUNTS: dict[str, Amount] = {
    'shift': Amount(
        'offset',
        'Negate the values of the parameter instead.',
        -math.inf,
        'must be a whole number, or the name of an integer parameter.',
    ),
    'sum_back': Amount(
        'width',
        'A width has no sign. Remove the minus.',
        1,
        'must be a whole number of at least 1, or the name of an integer parameter.',
    ),
}

EDGE_WRAP = 'wrap'
MISSING_ABSENT = 'absent'


def edge_error(name: str, given: str) -> str:
    """Why an ``edge=`` value is not one the language has."""
    return (
        f'{name}(edge={given}) is not an edge value.\n'
        f"Write edge='{EDGE_WRAP}', a number for the vacated positions, or omit edge= to drop their rows."
    )


def call_shape_error(name: str, positional: int, kwargs: Iterable[str]) -> str | None:
    """Why a call to *name* does not fit its signature; ``None`` if it fits."""
    builtin = BUILTINS[name]
    keys = set(kwargs)
    optional = {*builtin.edge_kwargs, *builtin.missing_kwargs, *builtin.optional_kwargs}
    if keys & set(builtin.column_kwargs) and (unsaid := sorted(frozenset(builtin.with_columns) - keys)):
        return (
            f'{name}() through a mapping does not name {", ".join(f"{k}=" for k in unsaid)}. A sum through a '
            f'mapping names in over= the columns it sums away.\n'
            f'Write: {builtin.usage}'
        )
    fits = positional == 1 and keys - optional == builtin.required
    return None if fits else f'{name}() expects {builtin.usage}'


def unknown_operator_message(name: str) -> str:
    """The one wording for "that is not an operator"."""
    return (
        f"Unknown operator '{name}'.\n"
        f'Available: {sorted(BUILTIN_NAMES)}\n'
        f"Define '{name}' as a macro under 'macros:' if it composes built-ins. "
        f'A file cannot add an operator: see docs/about/limits.md.'
    )

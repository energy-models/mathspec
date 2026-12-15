# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The load-time refusal of a ``where:`` OR that an ``at`` spread turns into an inner join.

An ``at`` spread onto the members of a dimension, with no ``missing=``, is
absent where the dimension lists no tuple, and arithmetic carries that absence
to the row. A branch of the OR that tests the tuples of another dimension, and
not those of the spread, admits coordinates where the row is absent, so it adds
no row there, whatever the data. Only the branches of an OR at the root of the
``where:``, and only a test of a dimension table standing as a conjunct of a
branch, are read. A branch that tests no dimension table narrows the rows as a
plain ``where:`` does, and is left alone.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from mathspec._spelling import spelled
from mathspec.program import (
    Add,
    And,
    DimensionTableDefined,
    Divide,
    ExpressionReference,
    Join,
    Multiply,
    Negate,
    Or,
    Power,
    children,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from mathspec.program import Condition, Expression, Mask


def unreached_branch_refusals(context: str, mask: Mask | None, sides: Iterable[Expression]) -> list[str]:
    """One refusal for each spread whose tuples a branch of the ``where:`` OR does not test, beside another's."""
    if mask is None or not isinstance(mask.root, Or):
        return []
    sides = tuple(sides)
    spreads = {join.columns.name: join for side in sides for join in _carried(side)}
    divided = {join.columns.name for side in sides for join in _divided(side)}
    tested = [
        {atom.name for atom in _flattened(branch, And) if isinstance(atom, DimensionTableDefined)}
        for branch in _flattened(mask.root, Or)
    ]
    return [
        _refusal(context, join, name in divided)
        for name, join in sorted(spreads.items())
        if any(t and name not in t for t in tested)
    ]


def _carried(e: Expression) -> list[Join]:
    """The unfilled spreads whose absence reaches the row of *e*.

    Only arithmetic carries it there. A sum, a window, a shift and a lookup
    read their operand elsewhere, and cases choose an operand per region, so a
    spread under one says nothing about the tuples at the row.
    """
    if isinstance(e, Join):
        return [e] if e.columns.spreads and e.fill is None else []
    if isinstance(e, Add | Multiply | Divide | Power | Negate | ExpressionReference):
        return [join for child in children(e) for join in _carried(child)]
    return []


def _divided(e: Expression) -> list[Join]:
    """The spreads of *e* carried into a divisor, where ``missing=0`` is refused (``mathspec._divisors``)."""
    if isinstance(e, Divide):
        return _carried(e.divisor) + _divided(e.numerator)
    if isinstance(e, Add | Multiply | Power | Negate | ExpressionReference):
        return [join for child in children(e) for join in _divided(child)]
    return []


def _flattened(c: Condition, kind: type[And | Or]) -> list[Condition]:
    """The operands of a chain of *kind*, at any nesting."""
    if isinstance(c, kind):
        return _flattened(c.left, kind) + _flattened(c.right, kind)
    return [c]


def _refusal(context: str, join: Join, divided: bool) -> str:
    test = f'{join.columns.name}[{", ".join(sorted(join.columns.grouped))}]'
    rewrite = (
        f"Test '{test}' in every branch."
        if divided
        else f"Keep those rows at 0 with {spelled(replace(join, fill=0.0))}, or test '{test}' in every branch."
    )
    return (
        f"{context}: where: is an OR, and a branch of it does not test '{test}', where {spelled(join)} is absent "
        f'and the row with it. That branch adds no row there. {rewrite}'
    )

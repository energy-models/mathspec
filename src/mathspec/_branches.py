# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The load-time refusal of a branch of a ``where:`` OR that can hold no row.

An ``at`` spread onto the members of a dimension, with no ``missing=``, is
absent where the dimension lists no tuple, and arithmetic carries that absence
to the row. A branch of the OR that does not test the tuples admits
coordinates where the row is absent, so it adds no row there, whatever the
data. Only the branches of an OR at the root of the ``where:``, and only a
test of the dimension's table standing as a conjunct of a branch, are read:
a guard on data says nothing about the tuples.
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
    """One refusal for each spread that some branch of the ``where:`` OR does not test the tuples of."""
    if mask is None or not isinstance(mask.root, Or):
        return []
    spreads = {join.columns.name: join for side in sides for join in _carried(side)}
    tested = [
        {atom.name for atom in _flattened(branch, And) if isinstance(atom, DimensionTableDefined)}
        for branch in _flattened(mask.root, Or)
    ]
    return [_refusal(context, join) for name, join in sorted(spreads.items()) if any(name not in t for t in tested)]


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


def _flattened(c: Condition, kind: type[And | Or]) -> list[Condition]:
    """The operands of a chain of *kind*, at any nesting."""
    if isinstance(c, kind):
        return _flattened(c.left, kind) + _flattened(c.right, kind)
    return [c]


def _refusal(context: str, join: Join) -> str:
    test = f'{join.columns.name}[{", ".join(sorted(join.columns.grouped))}]'
    return (
        f"{context}: where: is an OR, and a branch of it does not test '{test}', where {spelled(join)} is absent "
        f'and the row with it. That branch adds no row there. Keep those rows at 0 with '
        f"{spelled(replace(join, fill=0.0))}, or test '{test}' in every branch."
    )

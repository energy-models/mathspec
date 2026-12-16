# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""An expression of a program, as a file writes it."""

from __future__ import annotations

from typing import assert_never

from mathspec.program import (
    Add,
    Cases,
    Constant,
    Divide,
    Dual,
    Expression,
    ExpressionReference,
    Join,
    Multiply,
    Negate,
    ParameterReference,
    Partition,
    Power,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
)


def spelled(node: Expression) -> str:
    """The text that resolves to *node*, so that a refusal prints the operand its rewrite wraps.

    The text is one spelling of the tree, and not always the one the file
    wrote: ``a - b`` comes back as written, a sum through a dimension table names every
    dim it sums in one ``over=``, and every operand that is not a name or a
    call is in brackets.
    """
    match node:
        case Constant():
            return str(int(node.value)) if node.value.is_integer() else str(node.value)
        case ParameterReference() | VariableReference() | ExpressionReference():
            return node.name
        case Dual():
            return f'dual({node.constraint})'
        case Negate():
            return f'-{_operand(node.operand)}'
        case Add(right=Negate(operand=subtracted)):
            return f'{_operand(node.left)} - {_operand(subtracted)}'
        case Add():
            return f'{_operand(node.left)} + {_operand(node.right)}'
        case Multiply():
            return f'{_operand(node.left)} * {_operand(node.right)}'
        case Divide():
            return f'{_operand(node.numerator)} / {_operand(node.divisor)}'
        case Power():
            return f'{_operand(node.base)} ** {_operand(node.exponent)}'
        case Sum(operand=Join(columns=columns) as join) if not columns.one_row_per_group:
            over = ', '.join(columns.dropped)
            return f'sum({spelled(join.operand)}, over=[{over}], by={columns.name}[{", ".join(columns.added)}])'
        case Sum():
            return f'sum({spelled(node.operand)}, over=[{", ".join(axis.dimension for axis in node.over)}])'
        case Join(columns=columns):
            named = columns.grouped if columns.spreads else columns.dropped
            missing = '' if node.fill is None else f', missing={spelled(Constant(node.fill, dims=()))}'
            return f'at({spelled(node.operand)}, by={columns.name}[{", ".join(named)}]{missing})'
        case Translate():
            edge = "'wrap'" if node.wrap else None if node.fill is None else spelled(Constant(node.fill, dims=()))
            passed = (f'offset={node.offset}', *(() if edge is None else (f'edge={edge}',)))
            return _stepped('shift', node, passed)
        case WindowSum():
            return _stepped('sum_back', node, (f'window={node.width}', *(("edge='wrap'",) if node.wrap else ())))
        case Cases():
            return '<cases>'
        case _:
            assert_never(node)


def _operand(node: Expression) -> str:
    """*node* as one operand of an operator, in brackets unless it is a name, a number or a call."""
    text = spelled(node)
    return f'({text})' if isinstance(node, Negate | Add | Multiply | Divide | Power) else text


def _stepped(operator: str, node: Translate | WindowSum, passed: tuple[str, ...]) -> str:
    """A ``shift`` or a ``sum_back`` with the arguments *passed*, and its ``within=`` where it has a partition."""
    within = _within(node.partition)
    return f'{operator}({", ".join((spelled(node.operand), f"along={node.along}", *passed, *within))})'


def _within(partition: Partition | None) -> tuple[str, ...]:
    return () if partition is None else (f'within={partition.name}[{", ".join(partition.grouped)}]',)

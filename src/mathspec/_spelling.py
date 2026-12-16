# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""A node of a program, as a file writes it."""

from __future__ import annotations

import datetime
from typing import assert_never

from mathspec.program import (
    Add,
    And,
    BooleanLiteral,
    Cases,
    Condition,
    ConditionReference,
    Constant,
    CountComparison,
    DimensionComparison,
    DimensionPosition,
    DimensionTableComparison,
    DimensionTableDefined,
    DimensionTablePairComparison,
    Divide,
    Dual,
    Expression,
    ExpressionComparison,
    ExpressionReference,
    Join,
    JoinColumns,
    JoinedCondition,
    Mask,
    Multiply,
    Negate,
    Not,
    Or,
    ParameterComparison,
    ParameterDefined,
    ParameterReference,
    Partition,
    Power,
    Sum,
    Translate,
    TranslatedCondition,
    VariableDefined,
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
            return _number(node.value)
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
            missing = '' if node.fill is None else f', missing={_number(node.fill)}'
            return f'at({spelled(node.operand)}, by={_read(columns)}{missing})'
        case Translate():
            edge = "'wrap'" if node.wrap else None if node.fill is None else _number(node.fill)
            passed = (f'offset={node.offset}', *(() if edge is None else (f'edge={edge}',)))
            return _stepped('shift', node, passed)
        case WindowSum():
            return _stepped('sum_back', node, (f'window={node.width}', *(("edge='wrap'",) if node.wrap else ())))
        case Cases():
            return '<cases>'
        case _:
            assert_never(node)


def spelled_condition(node: Condition | Mask) -> str:
    """The text that resolves to *node*, as a ``where:`` writes it.

    A connective that would regroup when read back is in brackets, and so is
    a right-hand ``AND`` or ``OR`` of its own kind, so the text reads back as
    the same tree.
    """
    match node:
        case Mask():
            return spelled_condition(node.root)
        case BooleanLiteral():
            return str(node.value)
        case ParameterDefined() | VariableDefined() | ConditionReference():
            return node.name
        case ParameterComparison() | DimensionComparison():
            return f'{node.name} {node.op} {_value(node.value)}'
        case ExpressionComparison():
            return f'{spelled(node.left)} {node.op} {spelled(node.right)}'
        case DimensionPosition():
            return f'position({", ".join((node.name, *_within(node.partition)))}) {node.op} {node.position}'
        case DimensionTableComparison():
            return f'{node.name}[{node.column}] {node.op} {_value(node.value)}'
        case DimensionTablePairComparison():
            return f'{node.name}[{node.column}] {node.op} {node.other}[{node.other_column}]'
        case DimensionTableDefined():
            return f'{node.name}[{node.column if node.column is not None else ", ".join(node.dims)}]'
        case CountComparison():
            over = node.over[0] if len(node.over) == 1 else f'[{", ".join(node.over)}]'
            return f'count({spelled_condition(node.condition)}, over={over}) {node.op} {_number(node.value)}'
        case TranslatedCondition():
            return f'shift({spelled_condition(node.operand)}, along={node.along}, offset={node.offset})'
        case JoinedCondition():
            return f'at({spelled_condition(node.operand)}, by={_read(node.columns)})'
        case Not():
            return f'NOT {_term(node.operand, And | Or | Not)}'
        case And():
            return f'{_term(node.left, Or)} AND {_term(node.right, And | Or)}'
        case Or():
            return f'{_term(node.left, ())} OR {_term(node.right, Or)}'
        case _:
            assert_never(node)


def _term(node: Condition, bracketed: type | tuple[type, ...]) -> str:
    """One operand of a connective, in brackets where it is of a kind in *bracketed*."""
    text = spelled_condition(node)
    return f'({text})' if isinstance(node, bracketed) else text


def _read(columns: JoinColumns) -> str:
    """The ``by=`` of a lookup or a spread: the columns it reads at, or the members it spreads onto."""
    named = columns.grouped if columns.spreads else columns.dropped
    return f'{columns.name}[{", ".join(named)}]'


def _number(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


def _value(value: float | str | datetime.date) -> str:
    """A literal as a comparison writes it: a number bare, a label or a date quoted."""
    if isinstance(value, datetime.date):
        value = value.isoformat()
    if isinstance(value, str):
        escaped = value.replace('\\', '\\\\').replace("'", "\\'").replace('\n', '\\n').replace('\r', '\\r')
        return f"'{escaped}'"
    return _number(value)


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

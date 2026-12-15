# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The wording that mathspec's own refusals share, so every message reads the same."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mathspec.errors import LanguageError, SchemaError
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

if TYPE_CHECKING:
    from collections.abc import Iterable

    from pydantic import ValidationError

    from mathspec.spec import Spec


def listed(items: Iterable[str], *, quoted: bool = True) -> str:
    """``'a'``, ``'a' and 'b'``, ``'a', 'b' and 'c'``: one rule, so every message reads the same.

    *quoted* off joins the items as written, as a message lists YAML to write.
    """
    words = [f"'{item}'" if quoted else item for item in items]
    if len(words) <= 1:
        return words[0] if words else 'nothing'
    return f'{", ".join(words[:-1])} and {words[-1]}'


def tuples_of(dimension: str, members: Iterable[str]) -> str:
    """``connection[port, unit]``: the condition true at the tuples *dimension* lists, which names every member."""
    return f'{dimension}[{", ".join(sorted(members))}]'


def unordered(context: str, construct: str, dimension: str, spec: Spec) -> str | None:
    """The refusal for *construct* reading the order of *dimension*, or ``None`` where *spec* declares it ordered.

    An alias takes its order from the dimension it aliases, so the rewrite
    names that one, and the entry over the members where the dimension has them.
    """
    declared = spec.dimensions[dimension]
    alias = declared.alias
    if spec.dimensions.get(alias or dimension, declared).ordered:
        return None
    if over := sorted(declared.members):
        return (
            f"{context}: {construct} reads the order of '{dimension}', which lists its members, and mathspec "
            f'orders no dimension with members. Declare the entry over {over}, with '
            f'`where: "{tuples_of(dimension, over)}"`, and step along a member that is declared ordered.'
        )
    owner = alias or dimension
    named = f"'{dimension}', an alias of '{alias}'" if alias else f"'{dimension}'"
    return (
        f'{context}: {construct} reads the order of {named}, which is not declared ordered, so the '
        f'order would come from the row order of the data. Declare '
        f"'{owner}: {{ordered: true}}' under dimensions:."
    )


def schema_error(exc: ValidationError) -> LanguageError:
    """A pydantic ``ValidationError`` as one of ours: the [`LanguageError`][] a lone error carries, else a [`SchemaError`][]."""
    errors = exc.errors()
    lines = []
    for error in errors:
        message = error.get('msg', '').removeprefix('Value error, ')
        where = '.'.join(str(part) for part in error.get('loc', ()))
        lines.append(f'{where}: {message}' if where else message)
    text = '\n'.join(lines) or str(exc)

    if len(errors) == 1:
        original = errors[0].get('ctx', {}).get('error')
        if isinstance(original, LanguageError):
            return type(original)(text)
    return SchemaError(text)


def prefixed(context: str, e: ValueError) -> str:
    """*e* under *context*, once — an expansion error already carries it."""
    return str(e) if str(e).startswith(context) else f'{context}: {e}'


def case_context(name: str, label: str | None) -> str:
    """The context an error in the arm *label* of the cased expression *name* is reported under; ``None`` is ``otherwise:``."""
    where = 'otherwise' if label is None else f"case '{label}'"
    return f"Named expression '{name}', {where}"


# ---------------------------------------------------------------------------
# an expression of a program, as a file writes it
# ---------------------------------------------------------------------------


def spelled(node: Expression) -> str:
    """The text that resolves to *node*, so that a refusal prints the operand its rewrite wraps.

    One spelling of the tree, not always the file's: every operand that is not a
    name or a call is in brackets.
    """
    match node:
        case Constant(value=int() | float() as value):
            return str(int(value)) if float(value).is_integer() else str(value)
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
            return _step_text('shift', node, passed)
        case WindowSum():
            return _step_text('sum_back', node, (f'window={node.width}', *(("edge='wrap'",) if node.wrap else ())))
        case Cases():
            return '<cases>'
    msg = f'{node!r} is a condition or a literal no arithmetic spells'
    raise AssertionError(msg)


def _operand(node: Expression) -> str:
    """*node* as one operand of an operator, in brackets unless it is a name, a number or a call."""
    text = spelled(node)
    return f'({text})' if isinstance(node, Negate | Add | Multiply | Divide | Power) else text


def _step_text(operator: str, node: Translate | WindowSum, passed: tuple[str, ...]) -> str:
    """A ``shift`` or a ``sum_back`` with the arguments *passed*, and its ``within=`` where it has a partition."""
    within = _within(node.partition)
    return f'{operator}({", ".join((spelled(node.operand), f"along={node.along}", *passed, *within))})'


def _within(partition: Partition | None) -> tuple[str, ...]:
    return () if partition is None else (f'within={partition.name}[{", ".join(partition.grouped)}]',)

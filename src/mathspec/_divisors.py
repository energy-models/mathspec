# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The load-time refusal of a divisor that the file itself makes 0.

Three things put that 0 in: a missing row of a ``missing: 0`` parameter, the
edge of a shift written ``edge=0``, and a lookup written ``missing=0`` where it
reads nothing. No data can repair any of them. A guard
spares a divisor of the first kind where it is false at every missing row: a
conjunct of the ``where`` of the declaration, of the ``when`` of a case, or of
the mask of a ``missing: absent`` variable that is a factor of the quotient,
since an absent factor makes the whole product absent. A guard holds only at
the coordinate it is read at, so a sum, a window, a shift or a lookup drops
every guard from outside it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mathspec.program import (
    Add,
    And,
    Cases,
    ConditionReference,
    Divide,
    ExpressionReference,
    Join,
    Mask,
    Multiply,
    Negate,
    ParameterComparison,
    ParameterDefined,
    ParameterReference,
    Power,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
    children,
)
from mathspec.spec import MissingBySpec

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from mathspec.program import ComparisonOperator, Condition, Expression
    from mathspec.spec import ParameterSpec


def zero_divisor_refusals(
    expression: Expression,
    context: str,
    parameters: Mapping[str, ParameterSpec],
    guards: Mapping[str, frozenset[str]],
    where: Mask | None = None,
) -> list[str]:
    """A refusal for each ``missing: 0`` parameter or ``edge=0`` shift that can make a divisor under *expression* 0.

    *guards* holds what [`spared_by`][] reads off the ``where`` mask of each
    variable that is absent outside it, and *where* is the mask of the
    declaration that holds *expression*. A named expression is not entered:
    it is read over its own frame, so it is checked as its own entry.
    """
    causes = dict.fromkeys(_zero_divisors(expression, parameters, guards, spared_by(where)))
    return [f'{context}: the divisor {cause}' for cause in causes]


def _missing_zero(name: str, declared: ParameterSpec) -> str:
    """Why a missing row of *name* makes the divisor 0, and the three rewrites that remove it.

    Under a reading per label, the 0 comes from the keys that read 0, so the rewrite changes those.
    """
    guard = f'or guard the quotient with a where such as "{name} > 0".'
    if not isinstance(declared.missing, MissingBySpec):
        return (
            f"contains '{name}', which is declared missing: 0, so a missing row of '{name}' makes the divisor 0. "
            f'Declare missing: refused, absent, or a value other than 0, {guard}'
        )
    keys = declared.missing.keys_reading(0)
    which = 'the reading' if len(keys) == 1 else 'each reading'
    return (
        f"contains '{name}', whose missing: reads 0 under {' and '.join(keys)}, so a missing row of '{name}' there "
        f'makes the divisor 0. Change {which} to refused, absent, or a value other than 0, {guard}'
    )


def _edge_zero(along: str) -> str:
    """Why the edge of an ``edge=0`` shift makes the divisor 0. No guard spares it, so the rewrite is the edge."""
    return f"is 0 where shift(along={along}, edge=0) vacates. Write edge='wrap', or an edge= value other than 0."


def _fill_zero(dimension: str) -> str:
    """Why an ``at(missing=0)`` makes the divisor 0. No guard spares it, so the rewrite is the fill."""
    return (
        f"is 0 where the at(missing=0) through '{dimension}' reads nothing. Leave missing= out, so the row drops "
        f'there, or write a value other than 0.'
    )


def _zero_divisors(
    e: Expression, parameters: Mapping[str, ParameterSpec], guards: Mapping[str, frozenset[str]], spared: frozenset[str]
) -> Iterator[str]:
    """Why each divisor under *e* can be 0, for each cause *spared* does not leave out."""
    match e:
        case Multiply() | Divide():
            for factor in _factors(e):
                if isinstance(factor, VariableReference):
                    spared |= guards.get(factor.name, frozenset())
            if isinstance(e, Divide) and (cause := _zero_in(e.divisor, parameters, spared)) is not None:
                yield cause
        case Cases(regions=regions):
            for region in regions:
                yield from _zero_divisors(region.value, parameters, guards, spared | spared_by(region.when))
            return
        case Sum() | WindowSum() | Translate() | Join():
            spared = frozenset()
        case ExpressionReference():
            return
    for child in children(e):
        yield from _zero_divisors(child, parameters, guards, spared)


def _factors(e: Expression) -> tuple[Expression, ...]:
    """The factors of the product *e* heads, through a negation; a divisor is no factor, since it never is absent alone."""
    match e:
        case Multiply(left=left, right=right):
            return _factors(left) + _factors(right)
        case Divide(numerator=numerator):
            return _factors(numerator)
        case Negate(operand=operand):
            return _factors(operand)
    return (e,)


def _zero_in(e: Expression, parameters: Mapping[str, ParameterSpec], spared: frozenset[str]) -> str | None:
    """Why the file can make *e* 0, or ``None`` where it cannot.

    The cause is a ``missing: 0`` parameter not in *spared*, or a shift
    written ``edge=0`` or a lookup written ``missing=0``, which no guard
    spares. A factor, the numerator of a
    quotient, the base of a power, and the operand of a sum, a shift, a lookup
    or a named expression make *e* 0 where they are 0; a sum of terms only
    where every term is, so ``p + 1`` never is; a case where any region is.
    """
    match e:
        case ParameterReference(name=name):
            declared = parameters.get(name)
            if declared is None or 0 not in declared.readings or name in spared:
                return None
            return _missing_zero(name, declared)
        case Translate(along=along, fill=fill) if fill == 0:
            return _edge_zero(along)
        case Join(columns=columns, fill=fill) if fill == 0:
            return _fill_zero(columns.name)
        case Sum(operand=operand) | WindowSum(operand=operand) | Translate(operand=operand) | Join(operand=operand):
            return _zero_in(operand, parameters, frozenset())
        case Negate(operand=operand) | ExpressionReference(body=operand):
            return _zero_in(operand, parameters, spared)
        case Multiply(left=left, right=right):
            return _zero_in(left, parameters, spared) or _zero_in(right, parameters, spared)
        case Divide(numerator=numerator):
            return _zero_in(numerator, parameters, spared)
        case Power(base=base):
            return _zero_in(base, parameters, spared)
        case Add(left=left, right=right):
            cause = _zero_in(left, parameters, spared)
            return cause if cause is not None and _zero_in(right, parameters, spared) is not None else None
        case Cases(regions=regions):
            return next(
                (c for r in regions if (c := _zero_in(r.value, parameters, spared | spared_by(r.when)))),
                None,
            )
    return None


def spared_by(mask: Mask | None) -> frozenset[str]:
    """The parameters whose every missing row *mask* leaves out, read off its ``AND`` spine."""
    return frozenset() if mask is None else _left_out(mask.root)


def _left_out(condition: Condition) -> frozenset[str]:
    """The parameters *condition* is false at wherever their row is missing and reads as 0, down its ``AND`` spine.

    A named condition's body was folded when the entry was read, so its spine
    is read as it stands.
    """
    match condition:
        case And(left=left, right=right):
            return _left_out(left) | _left_out(right)
        case ParameterDefined(name=name):
            return frozenset({name})
        case ParameterComparison(name=name, op=op, value=float() | int() as value) if not _holds(0.0, op, value):
            return frozenset({name})
        case ConditionReference(body=body):
            return _left_out(body)
    return frozenset()


def _holds(left: float, op: ComparisonOperator, right: float) -> bool:
    """Whether ``left <op> right`` holds."""
    match op:
        case '<':
            return left < right
        case '<=':
            return left <= right
        case '>':
            return left > right
        case '>=':
            return left >= right
        case '==':
            return left == right
        case '!=':
            return left != right

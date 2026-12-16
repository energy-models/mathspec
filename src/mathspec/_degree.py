# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""What the math admits at one position: the degree ceiling, no dual, and no divisor the file makes 0.

Degree 2 in an objective or a constraint, 1 in what stands beside it. Each
check reads the resolved tree, so a dual or a product reached through a macro
or a named expression is caught too.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from mathspec.errors import LanguageError
from mathspec.program import (
    Add,
    And,
    Cases,
    Comparison,
    Constant,
    Defined,
    Divide,
    Dual,
    Expression,
    ExpressionReference,
    Join,
    Multiply,
    Negate,
    ParameterReference,
    Power,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
    carries_variable,
    children,
    walk,
)
from mathspec.spec import MissingBySpec

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from mathspec.program import ComparisonOperator, Mask
    from mathspec.spec import ParameterSpec


def check_binary(node: Multiply | Divide | Power, context: str, *, ceiling: int) -> None:
    """Check that *node* stays inside the *ceiling* its position allows: 2 in an objective or a constraint, 1 elsewhere.

    Raises:
        LanguageError: A product of two variable-carrying factors above the
            ceiling or of two sums of terms, a variable under a power, or a
            divisor carrying a variable.
    """
    where = f'{context}: ' if context else ''
    if isinstance(node, Power):
        if carries_variable(node):
            raise LanguageError(
                f'{where}`**` has a variable in its base or exponent.\n'
                f'Write the product out, such as `x * x` for a square, or precompute the factor as a parameter. '
                f'See docs/about/limits.md.'
            )
        return
    if isinstance(node, Divide):
        if carries_variable(node.divisor):
            raise LanguageError(
                f'{where}the divisor contains variables, which is not affine. '
                f'Divide by a parameter, or precompute the reciprocal as one.'
            )
        return
    if not (carries_variable(node.left) and carries_variable(node.right)):
        return
    if ceiling < 2:
        raise LanguageError(
            f'{where}both factors of a product contain variables, which is degree 2, and only the objective '
            f'and constraints allow degree 2.\n'
            f'Multiply the variable by a parameter instead, or write the product in a constraint of its own, '
            f'with a variable holding the result.'
        )
    if (degree := _degree(node)) > ceiling:
        raise LanguageError(
            f'{where}this product is degree {degree}, and the limit is degree 2.\n'
            f'Multiply by a parameter instead, or declare a variable constrained to equal the inner product.'
        )
    if _multi_term(node.left) and _multi_term(node.right):
        raise LanguageError(
            f'{where}both factors of this product are sums of more than one term, which makes an outer product.\n'
            f'Multiply before you reduce: write ``sum(x * y, over=d)``, not '
            f'``sum(x, over=d) * sum(y, over=d)``.'
        )


def _degree(node: Expression) -> int:
    """The polynomial degree *node* stands for, counted structurally: a product adds, a division keeps the dividend's."""
    if isinstance(node, VariableReference):
        return 1
    if isinstance(node, Multiply):
        return _degree(node.left) + _degree(node.right)
    if isinstance(node, Divide):
        return _degree(node.numerator)
    return max((_degree(child) for child in children(node)), default=0)


def _multi_term(node: Expression) -> bool:
    """Whether *node* stands for more than one variable term at a coordinate; a coefficient does not multiply the count.

    A reduction over a variable makes several terms of one, and so does a sum of two variable-carrying sides.
    """
    return any(
        carries_variable(n.operand)
        if isinstance(n, Sum | WindowSum)
        else isinstance(n, Add) and carries_variable(n.left) and carries_variable(n.right)
        for n in walk(node)
    )


def check_expression(node: Expression, context: str, *, ceiling: int = 1) -> None:
    """What the math admits at one position: no dual anywhere under *node*, then [`check_binary`][] everywhere in it.

    Asked of the resolved tree, so a dual reached through a macro or a named
    expression is caught too.

    Raises:
        LanguageError: A dual, which exists only after a solve; or what
            [`check_binary`][] refuses.
    """
    for found in walk(node):
        if isinstance(found, Dual):
            raise LanguageError(
                f'{context}: a dual exists only after a solve, so it cannot stand here. Keep the entry '
                f'that reads it out of constraints, the objective, bounds and where.'
            )
        if isinstance(found, Multiply | Divide | Power):
            check_binary(found, context, ceiling=ceiling)


def calls_dual(node: Expression) -> bool:
    """Whether a [`Dual`][mathspec.program.Dual] stands anywhere under *node*."""
    return any(isinstance(found, Dual) for found in walk(node))


# ---------------------------------------------------------------------------
# a divisor that the file itself makes 0
# ---------------------------------------------------------------------------


def zero_divisor_refusals(
    expression: Expression,
    context: str,
    parameters: Mapping[str, ParameterSpec],
    guards: Mapping[str, frozenset[str]],
    where: Mask | None = None,
) -> list[str]:
    """A refusal for each ``missing: 0`` parameter or ``edge=0`` shift that can make a divisor under *expression* 0.

    *guards* holds what [`spared_by`][] reads off the mask of each variable
    absent outside it, and *where* is the declaration's mask. A named
    expression is checked as its own entry.
    """
    causes = dict.fromkeys(_zero_divisors(expression, parameters, guards, spared_by(where)))
    return [f'{context}: the divisor {cause}' for cause in causes]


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


def _zero_parameter(name: str, declared: ParameterSpec | None) -> str | None:
    """Why a missing row of the parameter *name* reads 0, or ``None`` where none does."""
    if declared is None or 0 not in declared.readings:
        return None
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


def _zero_in(e: Expression, parameters: Mapping[str, ParameterSpec], spared: frozenset[str]) -> str | None:
    """Why the file can make *e* 0, or ``None`` where it cannot.

    The cause is a ``missing: 0`` parameter not in *spared*, or an ``edge=0`` or
    ``missing=0``, which no guard spares. A sum of terms is 0 only where every
    term is; a case where any region is.
    """
    match e:
        case ParameterReference(name=name):
            return None if name in spared else _zero_parameter(name, parameters.get(name))
        case Translate(along=along, fill=fill) if fill == 0:
            return (
                f"is 0 where shift(along={along}, edge=0) vacates. Write edge='wrap', or an edge= value other than 0."
            )
        case Join(columns=columns, fill=fill) if fill == 0:
            return (
                f"is 0 where the at(missing=0) through '{columns.name}' reads nothing. Leave missing= out, so the row drops "
                f'there, or write a value other than 0.'
            )
        case Sum(operand=operand) | WindowSum(operand=operand) | Translate(operand=operand) | Join(operand=operand):
            return _zero_in(operand, parameters, frozenset())
        case (
            Negate(operand=operand)
            | ExpressionReference(body=operand)
            | Divide(numerator=operand)
            | Power(base=operand)
        ):
            return _zero_in(operand, parameters, spared)
        case Multiply(left=left, right=right):
            return _zero_in(left, parameters, spared) or _zero_in(right, parameters, spared)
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


def _left_out(condition: Expression) -> frozenset[str]:
    """The parameters *condition* is false at wherever their row is missing and reads as 0, down its ``AND`` spine."""
    match condition:
        case And(left=left, right=right):
            return _left_out(left) | _left_out(right)
        case Defined(operand=ParameterReference(name=name)):
            return frozenset({name})
        case Comparison(left=ParameterReference(name=name), op=op, right=Constant(value=float() | int() as value)) if (
            not holds(0.0, op, value)
        ):
            return frozenset({name})
        case ExpressionReference(body=body):
            return _left_out(body)
    return frozenset()


def holds[T: (float, str, datetime.date)](left: T, op: ComparisonOperator, right: T) -> bool:
    """Whether ``left <op> right`` holds, for two values of one kind: the kinds a literal comes in."""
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

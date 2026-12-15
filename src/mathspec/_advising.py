# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Advice — what is decidable without data and is a note rather than a refusal.

One door, [`advice`][], over every pass of that kind.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, assert_never

from mathspec._validation import to_spec
from mathspec.program import (
    Add,
    Advice,
    Cases,
    Constant,
    Dimension,
    Divide,
    Dual,
    Expression,
    ExpressionReference,
    Join,
    Multiply,
    Negate,
    ParameterReference,
    Power,
    Program,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
    children,
    variables_of,
    walk,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from mathspec.spec import Spec

Sign = Literal['+', '-'] | None

BoundSide = Literal['lower', 'upper']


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

    Only the consumer can tell whether the model a file is layered onto provides
    the name. An expression the file adds a term to is completed by `merge`.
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

    A dimension a mapping is from or onto is reached, and so is one only a given
    entry indexes, or one with members that a ``where`` or a join reads by name.
    A reached dimension reaches its members, and a reached alias its dimension.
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
    """The dimensions a label of *dimension* is made of: its members, or the dimension it aliases."""
    return {*dimension.over, *([dimension.alias] if dimension.alias is not None else [])}


def _grouped_axes(program: Program) -> set[str]:
    """The axes a join creates beyond what any entry indexes: the dims it groups by, and its dimension table."""
    axes: set[str] = set()
    for node in walk(*program.roots):
        if isinstance(node, Join):
            axes.update((*node.columns.added_dims, node.columns.name))
    return axes


# ---------------------------------------------------------------------------
# unboundedness
# ---------------------------------------------------------------------------


def unbounded_notes(program: Program) -> list[Advice]:
    """Name every variable the objective can drive to infinity unopposed.

    A variable is unbounded when no constraint names it and its bound is open on
    the side its objective term improves toward: under ``minimize`` a ``+v`` term
    runs down toward ``lower``. A curve's links and a set's variable count as
    named. A sign that data decides, and a bound that names a parameter, claim
    nothing.
    """
    if program.objective is None:
        return []
    signs: dict[str, Sign] = {}
    _record_signs(program.objective.expression, '+', signs)
    constrained = _named_by_a_row(program)
    sense = program.objective.sense
    notes: list[Advice] = []
    for name, sign in signs.items():
        if sign is None or name in constrained or name not in program.variables:
            continue
        side: BoundSide = 'lower' if (sense == 'minimize') == (sign == '+') else 'upper'
        if getattr(program.variables[name], side) is None:
            notes.append(
                Advice(
                    'unbounded',
                    name,
                    f"Variable '{name}' makes this spec unbounded: no constraint names it, and "
                    f'bounds.{side} is open, and the {sign}{name} term in the {sense} '
                    f'objective improves toward it.\n'
                    f'Give it a finite bounds.{side}, or the constraint that was meant to define it.',
                )
            )
    return notes


def _named_by_a_row(program: Program) -> set[str]:
    constrained = {entry.variable for entry in program.sos.values()}
    for curve in program.piecewise.values():
        constrained |= variables_of(*(link.expression for link in curve.links))
    for constraint in program.constraints.values():
        constrained |= variables_of(constraint.lhs, constraint.rhs)
    return constrained


def _flip(sign: Sign) -> Sign:
    return None if sign is None else ('-' if sign == '+' else '+')


def _times(sign: Sign, other: Sign) -> Sign:
    return None if sign is None or other is None else ('+' if sign == other else '-')


def _coefficient_sign(node: Expression) -> Sign:
    """The sign *node* scales a term by, or ``None`` unless it is a signed constant.

    Zero is ``None``: a term multiplied away drives its variable nowhere.
    """
    if isinstance(node, Negate):
        return _flip(_coefficient_sign(node.operand))
    if isinstance(node, ExpressionReference):
        return _coefficient_sign(node.body)
    if isinstance(node, Constant) and node.value != 0:
        return '+' if node.value > 0 else '-'
    return None


def _record_signs(node: Expression, sign: Sign, signs: dict[str, Sign]) -> None:
    """Record the sign each variable under *node* carries into the objective.

    A variable reached with two signs, or an undecidable one, lands on ``None``,
    which claims nothing.
    """
    if isinstance(node, VariableReference):
        signs[node.name] = sign if signs.setdefault(node.name, sign) == sign else None
        return
    if isinstance(node, Constant | ParameterReference | Dual):
        return
    if isinstance(node, Negate):
        _record_signs(node.operand, _flip(sign), signs)
        return
    if isinstance(node, Add):
        _record_signs(node.left, sign, signs)
        _record_signs(node.right, sign, signs)
        return
    if isinstance(node, Multiply):
        _record_signs(node.left, _times(sign, _coefficient_sign(node.right)), signs)
        _record_signs(node.right, _times(sign, _coefficient_sign(node.left)), signs)
        return
    if isinstance(node, Divide):
        _record_signs(node.numerator, _times(sign, _coefficient_sign(node.divisor)), signs)
        _record_signs(node.divisor, None, signs)
        return
    if isinstance(node, Power):
        _record_signs(node.base, None, signs)
        _record_signs(node.exponent, None, signs)
        return
    if isinstance(node, Sum | Join | Translate | WindowSum | Cases | ExpressionReference):
        for child in children(node):
            _record_signs(child, sign, signs)
        return
    assert_never(node)

# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The program: what a file declares, with names resolved and shapes fixed.

The second public state, and the one a consumer reads. A [`Program`][] is
the file typed, section for section: every entry it makes, with names
resolved, shapes fixed and every rule decidable without data checked, and no
data at all. Lowering, as a [`Spec`][mathspec.spec.Spec] loads, is the only
thing that builds one, so nothing here re-checks a hand-built one.

Node and entry classes are matched with ``isinstance``. The rules a
node's structure does not show is [`children`][]; the questions over the walk
are [`walk_regions`][], [`walk`][] and the filters beside them. A
resolved ``where`` arrives as a [`Mask`][], and what
[`advice`][mathspec.advice] says about a program as [`Advice`][]. ``str()`` of an expression node,
a condition node or a mask is the text that loads to it, and [`Program.to_dict`][] writes the whole
program back as spec data. Frozen dataclasses only — no
execution logic, and nothing imported from a consumer. How a consumer reads
one: ``docs/reference/reading.md``.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from functools import cached_property
from typing import TYPE_CHECKING, Literal, assert_never

import yaml

from mathspec._frozen import Frozen
from mathspec.errors import did_you_mean

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator


__all__ = [
    'Add',
    'Advice',
    'AdviceKind',
    'And',
    'Assumption',
    'Axis',
    'BooleanLiteral',
    'Cases',
    'Column',
    'ComparisonOperator',
    'Condition',
    'ConditionReference',
    'Connective',
    'Constant',
    'Constraint',
    'ConstraintSense',
    'CountComparison',
    'DeclaredDtype',
    'Dimension',
    'DimensionComparison',
    'DimensionDtype',
    'DimensionPosition',
    'DimensionTable',
    'DimensionTableComparison',
    'DimensionTableDefined',
    'DimensionTablePairComparison',
    'Divide',
    'Dual',
    'Expression',
    'ExpressionComparison',
    'ExpressionReference',
    'Footprint',
    'Gate',
    'Given',
    'GivenParameter',
    'GivenTargets',
    'GivenVariable',
    'Join',
    'JoinColumns',
    'JoinedCondition',
    'LabelMissing',
    'Link',
    'Mask',
    'MissingBy',
    'Multiply',
    'NamedCondition',
    'NamedExpression',
    'Negate',
    'Not',
    'Objective',
    'ObjectiveSense',
    'Or',
    'Parameter',
    'ParameterComparison',
    'ParameterDefined',
    'ParameterDtype',
    'ParameterMissing',
    'ParameterReading',
    'ParameterReference',
    'Partition',
    'Piecewise',
    'PiecewiseMethod',
    'Power',
    'Program',
    'QuadraticPosition',
    'Reach',
    'Region',
    'Separability',
    'Sos',
    'SosType',
    'Sum',
    'Translate',
    'TranslatedCondition',
    'TypedCondition',
    'Variable',
    'VariableDefined',
    'VariableDomain',
    'VariableMissing',
    'VariableReference',
    'WindowSum',
    'assumption_message',
    'carries_variable',
    'children',
    'condition_children',
    'is_quadratic',
    'parameters_of',
    'variables_of',
    'walk',
    'walk_regions',
]


ConstraintSense = Literal['<=', '>=', '==']

QuadraticPosition = Literal['objective', 'constraint']
"""Where the math may contain a product of two variables: the objective or a constraint. A bound and a ``piecewise:`` link
are affine.
"""

DimensionDtype = Literal['float', 'int', 'str', 'datetime']
"""The dtypes a dimension may declare, which set what its labels are. Only a dimension may declare ``datetime``."""

ParameterDtype = Literal['float', 'int', 'bool', 'str']
"""The dtypes a parameter may declare, which set the dtype of its data column. Only a parameter may declare ``bool``."""

DeclaredDtype = ParameterDtype | DimensionDtype
"""The dtype of a name that a comparison in a condition tests. A parameter and a dimension declare it, and a dimension
table column has the dtype of its dimension.
"""

VariableDomain = Literal['continuous', 'integer', 'binary']
"""The domains a variable may declare."""

LabelMissing = Literal['refused', 'absent']
"""The values of ``missing:`` on a mapping and on a dimension with members. Under ``refused``, a tool refuses data that
leaves out a label of the mapping or a combination of the members. Under ``absent``, the data may leave it out.
"""

ParameterReading = LabelMissing | bool | float
"""What a missing row of a parameter reads as: a value of [`LabelMissing`][], or the value that the row takes."""


@dataclass(frozen=True)
class MissingBy:
    """A ``missing:`` that reads a missing row by the label a mapping gives its coordinate.

    At a coordinate with no row, the parameter reads as the [`fill`][] of the
    label that the mapping [`column`][] of the dimension table [`by`][] gives
    that coordinate, and as [`otherwise`][] where [`fill`][] names no such label.
    """

    by: str
    """The dimension table that gives each coordinate its label, by name. The parameter is over the dimension of that
    name, or over its members, and then the dimension table is read in its
    [`flat`][mathspec.program.DimensionTable.flat] view.
    """
    column: str
    """The mapping or the member of [`by`][] that holds the label."""
    fill: Mapping[str, ParameterReading]
    """The reading of a missing row, per label of [`column`][]."""
    otherwise: ParameterReading = 'refused'
    """The reading of a missing row at a label that [`fill`][] does not name, or at a key with no row in [`by`][]."""

    @property
    def readings(self) -> tuple[ParameterReading, ...]:
        """Every reading a missing row may take, by label, [`otherwise`][] last."""
        return (*self.fill.values(), self.otherwise)

    def to_dict(self) -> dict[str, object]:
        """The ``missing:`` as a parameter writes it."""
        written = _written(by=f'{self.by}[{self.column}]', fill=dict(self.fill))
        return written if self.otherwise == 'refused' else {**written, 'otherwise': self.otherwise}


ParameterMissing = ParameterReading | MissingBy
"""The values of ``missing:`` on a parameter: one reading for every missing row, or a [`MissingBy`][]."""

VariableMissing = Literal['absent'] | float
"""The values of ``missing:`` on a variable. Under ``absent``, the default, a term that contains the variable has no row
where its ``where`` is false. A number is the value of the variable there, so the term takes that number and keeps its
row.
"""

ObjectiveSense = Literal['minimize', 'maximize']
"""The directions an objective may declare."""

SosType = Literal[1, 2]
"""The types of special ordered set: 1 or 2."""

PiecewiseMethod = Literal['adjacency', 'sos2', 'incremental', 'convex', 'lp']
"""The methods a ``piecewise:`` entry may declare to restrict its interpolation weights.
The language reference lists what each method adds ([`method`][method]).
"""


# --------------------------------------------------------------------------
# Affine expressions
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Constant:
    """A scalar constant."""

    value: float
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return _number(self.value)


@dataclass(frozen=True)
class ParameterReference:
    """A parameter reference — contributes to the constant part."""

    name: str
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class VariableReference:
    """A variable reference — one term per existing variable row."""

    name: str
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class Dual:
    """A constraint's dual — the rate the optimal objective rises with the constraint's right side, read after the solve.

    Of ``lhs <= rhs`` it is the rate in ``d`` of ``lhs <= rhs + d``, for every
    comparator and under either sense. Stands only under an
    [`NamedExpression`][] the math never reads: the loader refuses
    ``dual()`` anywhere a solver ingests. One value per coordinate of the named
    constraint's own ``dims`` frame: the leaf reshapes nothing, like a
    parameter.
    """

    constraint: str
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return f'dual({self.constraint})'


@dataclass(frozen=True)
class Negate:
    operand: Expression
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return f'-{_operand(self.operand)}'


@dataclass(frozen=True)
class Add:
    left: Expression
    right: Expression
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        if isinstance(self.right, Negate):
            return f'{_operand(self.left)} - {_operand(self.right.operand)}'
        return f'{_operand(self.left)} + {_operand(self.right)}'


@dataclass(frozen=True)
class Multiply:
    """Product of two operands.

    Affine where at least one factor is variable-free; degree 2 where neither
    is, which ``mathspec._degree`` admits in a [`QuadraticPosition`][] alone.
    """

    left: Expression
    right: Expression
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return f'{_operand(self.left)} * {_operand(self.right)}'


@dataclass(frozen=True)
class Power:
    """``base ** exponent``, both variable-free wherever the math reads it.

    The language refuses a variable anywhere under it (``mathspec._degree``),
    so in the program a solver sees it is degree 0 and folds to one number per
    coordinate like any other parameter arithmetic.
    """

    base: Expression
    exponent: Expression
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return f'{_operand(self.base)} ** {_operand(self.exponent)}'


@dataclass(frozen=True)
class Divide:
    """Quotient ``numerator / divisor``, the divisor variable-free wherever the math reads it (``mathspec._degree``)."""

    numerator: Expression
    divisor: Expression
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return f'{_operand(self.numerator)} / {_operand(self.divisor)}'


@dataclass(frozen=True)
class Column:
    """One column of a dimension table: the name of the dimension table, and the name of the column."""

    table: str
    name: str

    def __str__(self) -> str:
        """The column as a file writes it, ``dimension[column]``."""
        return f'{self.table}[{self.name}]'


@dataclass(frozen=True)
class Axis:
    """A position in a frame: the dimension whose labels it runs over, and the dimension table column it stands for.

    A declared dimension is the axis ``Axis(dimension)``. A [`Join`][]
    opens ``Axis(dimension, column)`` for each column it drops, so a column
    dropped and a column added over one dimension are two axes of one frame.
    Two axes are equal where both fields are, so a frame holds a dimension's
    own axis at most once however many join axes run over the same labels.
    """

    dimension: str
    column: Column | None = None

    def __str__(self) -> str:
        """The dimension's name, or the column's ``dimension[column]`` for a join's axis."""
        return self.dimension if self.column is None else str(self.column)


@dataclass(frozen=True)
class Sum:
    """Sum ``operand`` over the axes in ``over``, removing them from the result.

    An axis in ``over`` is a dimension's own, or one a [`Join`][] under it
    opens ([`JoinColumns.axes`][]): ``sum(x, over=a, by=dimension[b])``
    lowers to a ``Sum`` over a ``Join``, over the axis of each column the join
    does not group by. This node is the group-by that follows the join.
    """

    operand: Expression
    over: tuple[Axis, ...]
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        if isinstance(join := self.operand, Join) and not join.columns.one_row_per_group:
            columns = join.columns
            return f'sum({join.operand}, over=[{", ".join(columns.dropped)}], by={columns.name}[{", ".join(columns.added)}])'
        return f'sum({self.operand}, over=[{", ".join(axis.dimension for axis in self.over)}])'


@dataclass(frozen=True)
class Join:
    """Join ``operand`` to a dimension table on the columns ``columns`` joins on, one row per matching row of the dimension table.

    The operand carries every dim joined on. The result has the operand's
    dims, less the dims joined on, plus the dims grouped by, plus one axis
    per column joined on and not grouped by ([`JoinColumns.axes`][]), which
    stands for the dimension table's column and runs over its dimension. So a column
    dropped and a column added over one dimension stay two axes. A [`Sum`][] over
    those axes is the group-by that follows the join, which is how
    ``sum(x, over=a, by=dimension[b])`` lowers. Where the grouped columns
    hold the dimension table's whole key, they determine every other column, the
    join opens no axis, and the bare ``Join`` is ``at(x,
    by=dimension[a])``: one value per row of the result, fanned out where
    several key tuples share the values joined on.

    Where ``columns.spreads``, the bare ``Join`` spreads an operand over a
    dimension with members onto the members: the dimension goes and its
    members arrive. The result is absent at a combination of member
    labels that is no label of the dimension, where the ``Sum`` over the same
    join is 0.

    An axis is never a dim: a join that opens axes states the ``dims`` of the
    sum that closes them, and that sum removes only the dims its plain axes
    name.
    """

    operand: Expression
    columns: JoinColumns
    dims: tuple[str, ...] = field(kw_only=True)
    fill: float | None = field(default=None, kw_only=True)
    """What ``at(x, by=…, missing=)`` stands for where the bare ``Join`` is absent: where the dimension table has no row
    for the coordinate, where the row reads a coordinate the operand lacks, or where the operand is absent there.
    ``None`` leaves the result absent, so the row drops; a number makes it present with that value. Always ``None``
    on a join that opens axes.
    """

    def __str__(self) -> str:
        missing = '' if self.fill is None else f', missing={_number(self.fill)}'
        return f'at({self.operand}, by={_read(self.columns)}{missing})'


@dataclass(frozen=True)
class Translate:
    """Re-index along one dimension: the result at *t* is ``operand`` at *t - offset*.

    ``wrap`` is ``edge='wrap'`` in the file: periodic, and stated on every
    node. ``fill`` is what an acyclic shift leaves behind: ``None`` leaves the
    vacated positions absent, so the row drops; a number makes them present
    and contribute it. Always ``None`` under ``wrap``.

    ``offset`` is an integer, or the name of an integer parameter that does
    not depend on ``along`` and carries its sign in the values.

    ``partition`` reads a dimension table with a key column over ``along``
    ([`Partition`][]), and the translation then happens inside each group
    its ``within=`` columns make: the neighbour is the one before in the same
    group, the edge is the group's, and a wrap closes each group onto itself.
    A coordinate the dimension table sends nowhere reaches nothing.
    """

    operand: Expression
    along: str
    offset: int | str
    wrap: bool
    fill: float | None = None
    partition: Partition | None = None
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        edge = "'wrap'" if self.wrap else None if self.fill is None else _number(self.fill)
        passed = (f'offset={self.offset}', *(() if edge is None else (f'edge={edge}',)))
        return _stepped('shift', self, passed)


@dataclass(frozen=True)
class WindowSum:
    """Sum ``operand`` over a trailing window along one dimension.

    The result at *t* is the sum of the operand at every position from
    *t - width + 1* through *t*, so a width of 1 is the operand itself. The
    dimension survives: this replicates terms onto the positions that can see
    them rather than reducing anything away.

    ``width`` is a whole number, or the name of an integer parameter when the
    window differs per entity — a minimum up time, a rolling budget, a delivery
    horizon. A named width may not depend on the dimension being summed over.

    ``wrap`` says whether the window reaches around the start of the axis
    instead of stopping short at it, and is stated on every node.

    ``partition`` reads a dimension table with a key column over that dimension, and the window then stops
    at each group's edge. Positions are counted inside the group, so a
    coordinate the dimension table places nowhere reaches nothing — not even itself.
    """

    operand: Expression
    along: str
    width: int | str
    wrap: bool
    partition: Partition | None = None
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return _stepped('sum_back', self, (f'window={self.width}', *(("edge='wrap'",) if self.wrap else ())))


@dataclass(frozen=True)
class Region:
    """One region of a [`Cases`][]: where it applies, and the value there.

    ``when`` is stated on every region; the one the file wrote as
    ``otherwise:`` carries the negation of the others.
    """

    when: Mask
    value: Expression
    name: str | None = field(default=None, kw_only=True)
    """The name the file gave the case under ``cases:``, or ``None`` for ``otherwise:``."""


@dataclass(frozen=True)
class Cases:
    """A value defined by region — exactly one region applies at each coordinate.

    The regions are disjoint and total, so a consumer adds them rather than
    ranking them. Not a shape operator: every region spans the dims the
    expression does.
    """

    regions: tuple[Region, ...]
    dims: tuple[str, ...] = field(kw_only=True)

    def to_dict(self) -> dict[str, object]:
        """The ``dims:``, ``cases:`` and ``otherwise:`` of the entry that writes this value, as ``to_spec`` reads them."""
        named = {r.name: {'when': str(r.when), 'expression': str(r.value)} for r in self.regions if r.name is not None}
        otherwise = next(str(r.value) for r in self.regions if r.name is None)
        return {'dims': [*self.dims], 'cases': named, 'otherwise': otherwise}

    def __str__(self) -> str:
        return _flow(self.to_dict())


@dataclass(frozen=True)
class ExpressionReference:
    """A use of an ``expressions:`` entry, standing where its name was written, with the entry's body under it.

    Its value is its body's: a consumer building rows steps through it, as
    [`children`][] does. It is kept as a node rather than written in so the
    typesetter can print the symbol where the name stood and define it once.
    Every use of one entry holds the one node resolution built for it, whose
    [`body`][] is the [`NamedExpression.expression`][] of that entry.
    """

    name: str
    body: Expression
    dims: tuple[str, ...] = field(kw_only=True)

    def __str__(self) -> str:
        return self.name


Expression = (
    Constant
    | ParameterReference
    | VariableReference
    | Dual
    | Negate
    | Add
    | Multiply
    | Power
    | Divide
    | Sum
    | Join
    | Translate
    | WindowSum
    | Cases
    | ExpressionReference
)
"""The union of every expression node, which a walk over an expression takes. The set is closed, so a walk can end in
``assert_never``. Every node has ``dims``, the dimensions it is indexed over. Lowering sorts them by name, and a node
built by hand has the dims it was given. An
[`ExpressionReference`][] has the ``dims`` of its body. [`Program.roots`][], a bound and a named expression that is
``in_math`` are affine, except that at a [`QuadraticPosition`][] a [`Multiply`][] may have a variable on both sides.
"""


def children(expression: Expression) -> tuple[Expression, ...]:
    """The sub-expressions of *expression* — what every walk recurses through."""
    if isinstance(expression, ExpressionReference):
        return (expression.body,)
    if isinstance(expression, Negate):
        return (expression.operand,)
    if isinstance(expression, (Add, Multiply)):
        return (expression.left, expression.right)
    if isinstance(expression, Divide):
        return (expression.numerator, expression.divisor)
    if isinstance(expression, Power):
        return (expression.base, expression.exponent)
    if isinstance(expression, (Sum, Join, Translate, WindowSum)):
        return (expression.operand,)
    if isinstance(expression, Cases):
        return tuple(region.value for region in expression.regions)
    if isinstance(expression, (Constant, ParameterReference, VariableReference, Dual)):
        return ()
    assert_never(expression)


# --------------------------------------------------------------------------
# Entries
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class DimensionTable:
    """One row per label of a dimension, with a column per member, aliased dimension or alias, and a column per mapping.

    ``columns`` maps each column to its dimension, the key's columns first and
    each side sorted by name. ``key`` is the columns a row is identified by,
    and [`values`][] the rest. [`Program.dimension_tables`][] holds the dimension table of a
    dimension under the name of the dimension, keyed by the dimension itself:
    its non-key columns are its members, the dimension it aliases or its
    aliases, each named after its dimension, and its mappings. An alias has
    the mappings of the dimension it aliases.

    The data has one source per dimension, named after it, with its labels, or
    one column per member and one row per tuple. Each mapping has its own
    source, named ``subject.mapping``: the key of the subject and a column
    named after the mapping, with one row per label at most. The column of an
    alias named after a mapping of its dimension has no source of its own and
    reads that one. A label with no
    row has no label, which a mapping in [`partial`][] allows. A tool refuses
    a null, and a value that is no label of its column's dimension, which
    keeps a mistyped label from silently dropping its terms in the join that
    places them.
    """

    columns: tuple[tuple[str, str], ...]
    key: tuple[str, ...]
    missing: LabelMissing = 'refused'
    """Whether every combination of the key needs a row: ``refused`` or ``absent``. It is ``refused`` in a dimension
    table keyed by its dimension, where every label has a row, and the ``missing:`` of the dimension in a [`flat`][]
    view.
    """
    partial: tuple[str, ...] = ()
    """The mappings under ``missing: absent``, sorted by name: the non-key columns in which a row may have no label."""
    flat: DimensionTable | None = None
    """The same dimension table keyed by the members of the dimension, or ``None`` for a dimension without members. Its
    key is the members, its non-key columns are the mappings, and the dimension itself is no column of it. A ``sum``, a
    ``within=`` and a condition read this view where their operand or frame is not over the dimension. A call or a
    partition that does so has this view as its ``table``, and a condition atom that does so has the members, not the
    dimension, in its ``dims``.
    """

    @property
    def roles(self) -> tuple[str, ...]:
        return tuple(role for role, _ in self.columns)

    @property
    def dims(self) -> tuple[str, ...]:
        """Every dimension a column is over, once, sorted by name."""
        return tuple(sorted({dim for _, dim in self.columns}))

    @property
    def values(self) -> tuple[str, ...]:
        """The columns the key determines."""
        return tuple(role for role in self.roles if role not in self.key)

    @cached_property
    def _dim_of(self) -> Mapping[str, str]:
        """Each column's dimension, built once: [`dim`][] is called per column inside loops over columns."""
        return dict(self.columns)

    def dim(self, role: str) -> str:
        return self._dim_of[role]

    def missing_at(self, roles: Iterable[str]) -> LabelMissing:
        """``absent`` where a read of the columns *roles* may find nothing: the dimension table may lack the row, or a mapping its label."""
        return 'absent' if self.missing == 'absent' or set(roles) & set(self.partial) else 'refused'

    def view(self, dims: Iterable[str]) -> DimensionTable:
        """The view of this dimension table, keyed by its dimension, that a read at *dims* uses.

        It is this dimension table where *dims* has the dimension or the dimension table has no
        [`flat`][] view, and the flat view otherwise.
        """
        return self if self.flat is None or set(self.key) <= set(dims) else self.flat

    def in_order(self, roles: Iterable[str]) -> tuple[str, ...]:
        """*roles* as [`columns`][] orders them: the key's first, each side sorted by name."""
        given = tuple(roles)
        return (*sorted(r for r in given if r in self.key), *sorted(r for r in given if r not in self.key))


@dataclass(frozen=True)
class JoinColumns:
    """One dimension table as one call joins it: the columns joined on, and the columns grouped by.

    The entry fixes no direction; the call does, and this is the one it
    named. ``name`` is the dimension table's, as [`Program.dimension_tables`][] keys it.
    ``joined`` and ``grouped`` are *roles*, which are column names of
    ``table``. ``table`` is the view the call reads: the dimension table keyed by its
    dimension, or its [`flat`][DimensionTable.flat] view where a ``sum`` reads an
    operand that is not over the dimension, or an ``at`` reads one over a
    member that the call does not name. It maps every role to its
    dimension and names the key. ``joined`` is
    every column the join matches the operand on: the columns that leave the
    frame, and every key column the call does not name. ``grouped`` is every
    column of the dimension table the result keeps: the columns that arrive, and the
    same unnamed key columns. Both are in the order of the dimension table's
    ``columns``: the key's first, each side sorted by role. A column in neither
    is not read, so a dimension table may gain a non-key column without changing what a
    call means.

    A column both joined on and grouped by stays in the frame. One joined on
    and not grouped by is [`dropped`][], and one grouped by and not joined
    on is [`added`][], so the frame after the call is the operand's dims,
    less the dims joined on, plus the dims grouped by.

    A call that [`spreads`][] is the exception: it joins on the key column,
    which is the dimension, groups by every member, and keeps no key column.
    """

    name: str
    table: DimensionTable
    joined: tuple[str, ...]
    grouped: tuple[str, ...]
    spreads: bool = False
    """Whether the call is ``at(x, by=connection[unit, port])`` on an operand over ``connection``, a dimension with members.
    The call joins on the dimension and groups by every member. A tuple of member labels is at most one label of the
    dimension, so each group is at most one row, and the result is absent where the dimension has no such label.
    """

    def dim(self, role: str) -> str:
        """The dimension *role* ranges over."""
        return self.table.dim(role)

    @property
    def dropped(self) -> tuple[str, ...]:
        """The roles joined on and not grouped by: what the call sums away or looks up."""
        return tuple(role for role in self.joined if role not in self.grouped)

    @property
    def added(self) -> tuple[str, ...]:
        """The roles grouped by and not joined on: what the call brings into the frame."""
        return tuple(role for role in self.grouped if role not in self.joined)

    @property
    def kept(self) -> tuple[str, ...]:
        """The roles both joined on and grouped by: the key columns the call did not name."""
        return tuple(role for role in self.joined if role in self.grouped)

    @property
    def joined_dims(self) -> tuple[str, ...]:
        return tuple(self.dim(role) for role in self.joined)

    @property
    def grouped_dims(self) -> tuple[str, ...]:
        return tuple(self.dim(role) for role in self.grouped)

    @property
    def dropped_dims(self) -> tuple[str, ...]:
        return tuple(self.dim(role) for role in self.dropped)

    @property
    def added_dims(self) -> tuple[str, ...]:
        return tuple(self.dim(role) for role in self.added)

    @property
    def one_row_per_group(self) -> bool:
        """Whether each group is one row: a lookup, not a sum.

        The grouped columns then hold the dimension table's whole key, or the call
        ``spreads``.
        """
        return self.spreads or set(self.table.key) <= set(self.grouped)

    @property
    def axes(self) -> tuple[Axis, ...]:
        """The axis the join opens for each column it drops, empty where each group is one row.

        Each runs over the column's dimension and stands for the column, so it
        never equals that dimension's own axis. A column the grouped columns
        determine opens none: in a lookup they hold the key, and the key
        determines every column.
        """
        if self.one_row_per_group:
            return ()
        return tuple(Axis(self.dim(role), Column(self.name, role)) for role in self.dropped)


@dataclass(frozen=True)
class Partition:
    """One dimension table as a partition steps along it: the key column it steps along, the columns it partitions by, and the key columns it joins on.

    ``name`` is the dimension table's, as [`Program.dimension_tables`][] keys it.
    ``along``, ``grouped`` and ``joined`` are *roles*, which are column names
    of ``table``. ``table`` is the view the partition reads, as
    [`JoinColumns.table`][] is, and maps every role to its dimension and names
    the key.
    ``along`` is the one key column over the dimension stepped along, and
    the frame keeps it. ``grouped`` is the non-key columns ``within=`` named,
    read at the row's key: the partition's group. ``joined`` is the other key
    columns, whose dimensions the frame carries. No column is dropped and
    none is added: the frame does not change.
    """

    name: str
    table: DimensionTable
    along: str
    grouped: tuple[str, ...]
    joined: tuple[str, ...]

    def dim(self, role: str) -> str:
        """The dimension *role* ranges over."""
        return self.table.dim(role)

    @property
    def along_dim(self) -> str:
        return self.dim(self.along)

    @property
    def joined_dims(self) -> tuple[str, ...]:
        return tuple(self.dim(role) for role in self.joined)


@dataclass(frozen=True)
class Dimension:
    """A dimension, as the file declares it."""

    dtype: DimensionDtype = 'str'
    """The dtype of the labels, as the file declares it. A tool checks the column of labels against it, as it checks a
    non-key column against ``Parameter.dtype``. It is ``str`` when the file lists the labels under ``one_of``.
    """
    one_of: tuple[str, ...] | None = None
    """The labels that the file lists under ``one_of:``, sorted by name, or ``None`` when it lists none. With data
    attached, a tool refuses any other label, in the dimension table and in every column over it.
    """
    ordered: bool = False
    """Whether the order of the labels is part of the spec. When it is, a tool keeps the labels in the order the data gives
    them.
    """
    alias: str | None = None
    """The dimension whose labels this one has, or ``None``. A tool reads no labels for an alias: it has the labels,
    dtype and order of that dimension, which ``dtype``, ``one_of`` and ``ordered`` repeat. Its dimension table in
    [`Program.dimension_tables`][mathspec.program.Program.dimension_tables] sends each label to itself, and so does
    the column named after the alias in the dimension table of that dimension. Each other column of its dimension table
    is a mapping of that dimension, read from the source of the mapping.
    """
    description: str | None = None
    over: tuple[str, ...] = ()
    """The members of the dimension, sorted by name, or empty when the file lists none. A label is then one tuple of
    member labels, which ``dtype`` does not describe. The dimension table of the same name in
    [`Program.dimension_tables`][mathspec.program.Program.dimension_tables] has one non-key column per member.
    """
    missing: LabelMissing = 'refused'
    """Whether every combination of member labels needs a tuple: ``absent`` or ``refused``. It has no meaning for a
    dimension without members.
    """
    mapping_descriptions: tuple[tuple[str, str], ...] = ()
    """The ``description:`` of each mapping of this dimension that sets one, by the name of the mapping, sorted by name."""

    def to_dict(self) -> dict[str, object]:
        """The entry as ``dimensions:`` writes it, a key at its default left out."""
        if self.alias is not None:
            return _written(alias=self.alias, description=self.description)
        return _written(
            dtype=None if self.one_of is not None or self.dtype == 'str' else self.dtype,
            one_of=None if self.one_of is None else [*self.one_of],
            ordered=self.ordered or None,
            over=[*self.over] or None,
            missing=None if self.missing == 'refused' else self.missing,
            description=self.description,
        )


@dataclass(frozen=True)
class Assumption:
    """A condition the file states of its data, under the name it wrote in ``assumptions:``.

    ``holds`` is true at every coordinate of its frame — the product of
    every dim the two masks name — that ``where`` admits, a missing row
    reading as false as it does in any mask. Nothing here is decidable at
    load: both sides are the data's, which is why the consumer attaching it
    checks.
    """

    holds: Mask
    where: Mask | None = None
    description: str | None = None
    """The ``description:`` that the file sets, or the sentence that a ``piecewise:`` method implies. A tool quotes it in a
    refusal, after the names of the columns, to say why the rule exists.
    """
    piecewise: str | None = None
    """The ``piecewise:`` entry whose method implies the assumption, or ``None`` for an entry of ``assumptions:``."""

    def to_dict(self) -> dict[str, object]:
        """The entry as ``assumptions:`` writes it, a key at its default left out."""
        return _written(holds=str(self.holds), where=_text(self.where), description=self.description)


def assumption_message(name: str, assumption: Assumption) -> str:
    """The sentence a consumer raises when the data attached to *assumption*, called *name*, fails it.

    The language's own wording, so every consumer refuses in the same words;
    a consumer appends the coordinates it saw. Where the file wrote a
    ``description:``, or a ``piecewise:`` method implied one, it trails the
    sentence: the names say which columns are wrong, and the description says
    why the rule is there.
    """
    read = ', '.join(f"'{n}'" for n in sorted(assumption.holds.names_read))
    sentence = f"assumption '{name}' does not hold for the data attached to {read}"
    return f'{sentence}: {assumption.description}' if assumption.description else sentence


@dataclass(frozen=True)
class Parameter:
    """The shape of a column; data is attached at execution time by name.

    ``dtype`` is what the entry claims the values are, and a consumer
    attaching data refuses a column that is not it — so the *entry* is
    what is read, rather than whatever the column happens to hold. It
    refuses a null, NaN or infinite value too: a coordinate with no value
    has no row, and ``missing`` sets what a missing row means.
    """

    dims: tuple[str, ...]
    dtype: ParameterDtype = 'float'
    missing: ParameterMissing = 'refused'
    """What a missing row means where the parameter has coordinates, or the value it takes wherever an expression uses a
    value. A bare numeric name in a ``where`` is still true only where the data has a row.
    """
    description: str | None = None
    where: Mask | None = None
    """The condition that limits the coordinates of the parameter, or ``None`` when it has every coordinate of its
    ``dims``. Where the condition is false, the parameter is absent and a tool drops its rows of data there. ``missing``
    applies where the condition is true.
    """

    @property
    def readings(self) -> tuple[ParameterReading, ...]:
        """Every reading a missing row may take: the one ``missing`` names, or each of a [`MissingBy`][]."""
        return self.missing.readings if isinstance(self.missing, MissingBy) else (self.missing,)

    def to_dict(self) -> dict[str, object]:
        """The entry as ``parameters:`` writes it, a key at its default left out."""
        missing = self.missing.to_dict() if isinstance(self.missing, MissingBy) else self.missing
        return _written(
            dims=[*self.dims],
            dtype=None if self.dtype == 'float' else self.dtype,
            where=_text(self.where),
            missing=None if isinstance(missing, str) and missing == 'refused' else missing,
            description=self.description,
        )


@dataclass(frozen=True)
class Variable:
    dims: tuple[str, ...]
    where: Mask | None = None
    lower: Expression | None = None
    """A number, a parameter, a [`Join`][] of a parameter that ``at`` reads through a dimension table, or ``None`` when
    that side is open. An engine decides how an open side enters the model.
    """
    upper: Expression | None = None
    """As [`lower`][], for the upper side."""
    domain: VariableDomain = 'continuous'
    missing: VariableMissing = 'absent'
    description: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The entry as ``variables:`` writes it, a key at its default left out. A binary writes no bounds, which its domain sets."""
        bounds: dict[str, object] = (
            {} if self.domain == 'binary' else _written(lower=_bound(self.lower), upper=_bound(self.upper))
        )
        return _written(
            dims=[*self.dims],
            where=_text(self.where),
            bounds=bounds or None,
            domain=None if self.domain == 'continuous' else self.domain,
            missing=None if self.missing == 'absent' else self.missing,
            description=self.description,
        )


@dataclass(frozen=True)
class Given:
    """A column or a row family this program reads and does not build.

    The frame is the whole entry. A consumer looks the name up in the
    model this one is layered onto, checks the frame against what it finds,
    and refuses a name the host does not provide.
    """

    dims: tuple[str, ...]
    description: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The entry as a section of ``given:`` writes it, a key at its default left out."""
        return _written(dims=[*self.dims], description=self.description)


@dataclass(frozen=True)
class GivenParameter:
    """Data this program reads and another file declares: the frame the dim rules read, and the dtype a where compares against.

    What a missing row means is the declaring file's ``missing:``, so it is not here.
    """

    dims: tuple[str, ...]
    dtype: ParameterDtype = 'float'
    description: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The entry as ``given.parameters:`` writes it, a key at its default left out."""
        return _written(
            dims=[*self.dims], dtype=None if self.dtype == 'float' else self.dtype, description=self.description
        )


@dataclass(frozen=True)
class GivenVariable:
    """A variable this program reads and the host model provides: its frame, and the domain the file states for it."""

    dims: tuple[str, ...]
    domain: VariableDomain = 'continuous'
    description: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The entry as ``given.variables:`` writes it, a key at its default left out."""
        return _written(
            dims=[*self.dims],
            domain=None if self.domain == 'continuous' else self.domain,
            description=self.description,
        )


@dataclass(frozen=True)
class GivenTargets:
    """What a program reads and does not build, by kind.

    Every group is empty in a program built from one whole spec. Every group
    is frozen at construction, like every group of [`Program`][].
    """

    parameters: Mapping[str, GivenParameter] = Frozen({})
    """The parameters another file declares, by name, with the dtype that a comparison in a condition tests."""
    variables: Mapping[str, GivenVariable] = Frozen({})
    """The variables the host model provides, by name."""
    constraints: Mapping[str, Given] = Frozen({})
    """The constraints the host model builds, by name. A tool reads them back after the solver runs."""
    expressions: Mapping[str, Given] = Frozen({})
    """The named expressions the host model defines, by name."""
    conditions: Mapping[str, Given] = Frozen({})
    """The named conditions the host model defines, by name. In a condition, one is data: a [`ParameterDefined`][] of a
    boolean over its dimensions.
    """

    def __post_init__(self) -> None:
        for f in fields(self):
            object.__setattr__(self, f.name, Frozen(getattr(self, f.name)))

    def __bool__(self) -> bool:
        """Whether the program reads anything it does not build."""
        return bool(self.parameters or self.variables or self.constraints or self.expressions or self.conditions)

    def to_dict(self) -> dict[str, object]:
        """The ``given:`` section, an empty kind left out."""
        return {
            f.name: {name: entry.to_dict() for name, entry in group.items()}
            for f in fields(self)
            if (group := getattr(self, f.name))
        }


@dataclass(frozen=True)
class Constraint:
    """``lhs sense rhs`` for each coord combination of ``dims``.

    Either side may carry variables and constants alike; which side a
    consumer gathers them onto is its own arrangement and not stated here.
    ``where`` masks out coord combinations (row absence, like variables).
    """

    dims: tuple[str, ...]
    lhs: Expression
    sense: ConstraintSense
    rhs: Expression
    where: Mask | None = None
    description: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The entry as ``constraints:`` writes it, a key at its default left out."""
        return _written(
            dims=[*self.dims],
            expression=f'{self.lhs} {self.sense} {self.rhs}',
            where=_text(self.where),
            description=self.description,
        )


@dataclass(frozen=True)
class Sos:
    """One special-ordered set per coordinate of the variable's ``dims`` minus ``along``.

    The only entry that adds neither a column nor a row: it names
    columns a consumer already has and says what may be nonzero among them. Which
    dims those are is the variable's own ``dims`` and is read from it: a
    copy here would be a second home for a fact
    ([`Program.variables`][]).
    """

    variable: str
    along: str
    sos_type: SosType
    description: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The entry as ``sos:`` writes it, a key at its default left out."""
        return _written(variable=self.variable, along=self.along, type=self.sos_type, description=self.description)


@dataclass(frozen=True)
class Objective:
    """Objective — scalar, every reduction in it one the file wrote."""

    sense: ObjectiveSense
    expression: Expression
    description: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The ``objective:`` as the file writes it."""
        return _written(sense=self.sense, expression=str(self.expression), description=self.description)


@dataclass(frozen=True)
class NamedExpression:
    """A named quantity — one the math reads, or one only read back after a solve.

    ``in_math`` where the objective, a constraint or a term of a given
    expression reads it, directly or through another entry or a macro, and
    where it is such a term itself; its body then stands inside
    [`Program.roots`][] and is held to the degree rules where it is
    read. Otherwise nothing a solver sees contains it: it is a reported
    quantity, its body held to no degree, the one place a [`Dual`][] may
    stand. A bound and a ``where`` name no entry, so neither decides this.
    """

    expression: Expression
    dims: tuple[str, ...]
    """The dimensions of the entry: the ``dims:`` that an entry with cases declares, or the dimensions of the body of a
    plain entry.
    """
    in_math: bool
    description: str | None = None
    adds_to: str | None = None
    """The sum this entry adds to as a term, or ``None``."""

    def to_dict(self) -> dict[str, object]:
        """The entry as ``expressions:`` writes it, a key at its default left out."""
        body = (
            {**self.expression.to_dict(), 'dims': [*self.dims]}
            if isinstance(self.expression, Cases)
            else {'expression': str(self.expression)}
        )
        return {**body, **_written(adds_to=self.adds_to, description=self.description)}


@dataclass(frozen=True)
class NamedCondition:
    """A named condition — a ``conditions:`` entry, read wherever a ``where``, a ``when`` or a ``holds`` names it.

    It builds nothing of its own: every use stands as a [`ConditionReference`][] with
    this condition under it, so a consumer reading a condition never looks the
    name up here.
    """

    condition: Mask
    dims: tuple[str, ...]
    """The dimensions of the condition, sorted by name."""
    description: str | None = None

    def to_dict(self) -> dict[str, object]:
        """The entry as ``conditions:`` writes it, a key at its default left out."""
        return _written(condition=str(self.condition), description=self.description)


@dataclass(frozen=True)
class Link:
    """One link of a ``piecewise:`` entry: an expression tied to the breakpoints a values parameter holds.

    ``name`` is the link's key in the entry, and ``<entry>_<name>`` is the row
    the expansion writes for it. ``sign`` is ``'=='`` where the link is pinned
    to the curve, and one side of it where the link is bounded by the curve
    instead. A link that walks a mapping reads the curve's weights through
    it, as ``at(..., by=)`` reads an array: ``by`` is the ``subject[mapping]``
    the file wrote, and ``walk`` the join it resolves to. ``dims`` is the row
    the link builds: the entry's frame, or, for a walked link, that frame with
    the dims the join drops replaced by the ones it adds. ``reads`` says
    whether that row reads the entry's ``where`` through the dimension table, which
    it does when the mask carries every dim the join drops or keeps.
    """

    name: str
    expression: Expression
    values: str
    dims: tuple[str, ...]
    sign: ConstraintSense = '=='
    by: str | None = None
    walk: JoinColumns | None = None
    reads: bool = False

    @property
    def walks(self) -> bool:
        """Whether the link reads the curve's weights through a mapping, rather than on the entry's own frame."""
        return self.walk is not None

    def to_dict(self) -> dict[str, object]:
        """The link as a ``piecewise:`` entry writes it under ``links:``."""
        return _written(
            expression=str(self.expression),
            values=self.values,
            sign=None if self.sign == '==' else self.sign,
            by=self.by,
        )


@dataclass(frozen=True)
class Gate:
    """The variable that switches a ``piecewise:`` entry's curves on, as each curve reads it.

    ``variable`` is the variable the file named: a binary, or an integer under
    ``method: incremental``, which turns the curve off at 0 and, from 1 up,
    moves it by its point at the first breakpoint once per unit above 1.
    ``read`` is the gate at one curve: the variable on the entry's own frame,
    or the variable read through a dimension table, as ``at(..., by=)`` reads it.
    ``exists`` is where a curve reads the gate, and the curve is ungated
    elsewhere, its weights summing to 1; it is ``None`` where every curve
    reads it. A masked variable exists only on its mask, and a dimension table
    declared ``missing: absent`` may have no row for a curve, so both leave
    curves ungated; ``missing: 0`` reads the variable as 0 off its mask
    instead, which pins those curves off. Under the dimension table's
    ``missing: refused`` every curve has a row.
    """

    variable: str
    read: Expression
    exists: Mask | None = None


@dataclass(frozen=True)
class Piecewise:
    """A ``piecewise:`` entry as the curve it states, which [`expand`][mathspec.spec.Spec.expand] writes out as rows.

    A program of a spec that still declares one carries it here, typed; a
    program of the expanded spec carries the rows instead, under
    [`Program.variables`][] and [`Program.constraints`][], and what the
    method assumes of the breakpoints under [`Program.assumptions`][]. A
    consumer building rows takes the expanded spec.

    Attributes:
        along: The dimension each curve runs along.
        links: The links, in the order the file wrote them, each with the row
            it builds.
        method: How the weights are restricted.
        frame: The ``dims:`` the entry builds one curve per coordinate of, in
            the order the file wrote them.
        where: Which coordinates of ``frame`` have a curve — and, where it
            reads ``along`` too, how far each runs — or ``None`` where every
            coordinate has a whole curve.
        activity: The gate the weights sum to, or ``None`` where they sum
            to 1.
        description: What the file wrote under ``description:``, or ``None``.
    """

    along: str
    links: tuple[Link, ...]
    method: PiecewiseMethod
    frame: tuple[str, ...]
    where: Mask | None = None
    activity: Gate | None = None
    description: str | None = None

    @property
    def ragged(self) -> bool:
        """Whether ``where`` reads ``along``, and so says how far each curve runs rather than only which exist."""
        return self.where is not None and self.along in self.where.dims

    @property
    def curve(self) -> tuple[Link, Link]:
        """The two links as ``(x, y)``, the bounded one last. Two-link entries only."""
        x, y = self.links
        return (y, x) if x.sign != '==' else (x, y)

    def to_dict(self) -> dict[str, object]:
        """The entry as ``piecewise:`` writes it, a key at its default left out."""
        return _written(
            along=self.along,
            dims=[*self.frame],
            links={link.name: link.to_dict() for link in self.links},
            where=_text(self.where),
            method=None if self.method == 'adjacency' else self.method,
            activity=None if self.activity is None else self.activity.variable,
            description=self.description,
        )


@dataclass(frozen=True)
class Footprint:
    """Which of the language's constructs one program uses.

    A subset, never the whole: an empty field says this program does not use
    the construct.

    Attributes:
        quadratic: Each position a product of two variable-carrying operands
            stands in; empty is affine throughout.
        domains: Every domain declared.
        sos_types: The order of each special-ordered set declared.
        kinds: Every expression node kind that appears in a row or a variable bound.
        spreads: Every dimension a row or a variable bound spreads onto its
            members, as ``at(x, by=connection[unit, port])`` does. A spread is
            a [`Join`][] among ``kinds``, and only this field tells it from a
            lookup or a sum.
        fills: Every dimension table a row or a variable bound reads through with
            ``at(x, by=…, missing=0)``. A filled read is a [`Join`][] among
            ``kinds`` whose [`fill`][Join.fill] is set, and only this field
            tells it from one that drops the row.
    """

    quadratic: frozenset[QuadraticPosition]
    domains: frozenset[VariableDomain]
    sos_types: frozenset[SosType]
    kinds: frozenset[type[Expression]]
    spreads: frozenset[str]
    fills: frozenset[str]


@dataclass(frozen=True)
class Reach:
    """One read along an axis whose distance only data can say.

    Attributes:
        label: The entry reading, as the lowering's messages label it.
        name: The parameter or dimension table that says how far.
        kind: An ``offset`` is a parameter's values, which
            [`Separability.resolved`][] folds in; a ``partition`` and a
            ``coordinate`` are a dimension table's groups, which it does not.
    """

    label: str
    name: str
    kind: Literal['offset', 'partition', 'coordinate']


@dataclass(frozen=True)
class Separability:
    """What building one dimension a window at a time asks of a driver, and what it would break.

    A rolling-horizon or myopic driver cuts an axis into windows and builds
    each on its own, and a decomposition cuts the same axis and solves each
    piece on its own. What the program can say is whether every row it builds
    is then complete inside one window: how far a row reads ahead along the
    axis, which entries tie the axis together so that no window holds
    them, and — the same fact read as a set — which rows and columns are left
    over as the border every window shares. It cannot say whether the windowed
    answer is the one a whole-horizon solve would give — a store carried over
    one row windows cleanly, and a rolling solve of it is still a different
    answer — which is the driver's design and not the spec's.

    What a row reads *behind* is not reported. A window starts where the
    driver puts it, and what its first rows meet there is the edge policy:
    the opening state a rolling horizon seeds, and the driver's to carry.

    Attributes:
        dimension: The axis asked about.
        ahead: Coordinates a window must see after its last row for every row
            it builds to be complete — what a negative ``shift`` reads. ``0``
            is pointwise; a ``shift`` of ``-2`` is ``2``.
        coupled: Each entry that ties the axis together, to what ties it
            and the one change to the spec that would not: a sum over the axis
            in a constraint, a grouping that sums it away, a wrapped
            translation, a set. No window satisfies these, and no rewrite here
            would keep the spec's meaning, so the remedy is named rather than
            applied.
        undecided: Each read along the axis whose reach only data can say —
            a named offset, a partition whose groups a window may cut, a read
            through a dimension table at a coordinate the data chooses.
            [`resolved`][] folds a parameter's values in.
        restarts: Each entry counting a position along the axis, which a
            window restarts at its first row. Whether that is wanted — a seed
            once per window, or once per horizon — is for the spec's author to decide, so it is
            reported rather than refused.
        linking_rows: Each constraint no one window holds whole, in entry
            order: one the axis does not index, whose row stands in every
            window, and one [`coupled`][] names. A reach the data decides is
            not one, so a row waiting on [`undecided`][] may span two windows.
        linking_columns: Each variable the axis does not index, in entry
            order, whose column every window reads. A decomposition calls a
            window a block, and with [`linking_rows`][] this is the border of
            a bordered block-diagonal form cut along the axis, whole where
            nothing is [`undecided`][] and no set runs through it. A set
            couples the axis without building a row, so it stands in neither
            field. The form is exactly that where [`ahead`][] is ``0``: a
            positive lookahead is neighbouring blocks overlapping by that much.

    A dimension with members runs over each member, so an entry over it is
    indexed by each member, and a sum over it ties each member it does not
    group by.
    """

    dimension: str
    ahead: int
    coupled: Mapping[str, str]
    undecided: tuple[Reach, ...]
    restarts: Mapping[str, str]
    linking_rows: tuple[str, ...]
    linking_columns: tuple[str, ...]

    @property
    def windowable(self) -> bool:
        """Whether every row builds complete inside a window looking [`ahead`][] past its last row.

        ``False`` while a reach is [`undecided`][], which a driver holding
        the data may resolve; [`restarts`][] do not count against it.
        """
        return not self.coupled and not self.undecided

    def resolved(self, least: Mapping[str, int]) -> Separability:
        """The same verdict with each named offset folded into [`ahead`][].

        A driver holding the data reads the least value of each parameter an
        [`undecided`][] reach names and hands it here, so the rule that
        turns a value into a reach — a negative offset reads ahead by that
        much, a positive one reads behind and asks nothing — has one home.

        Args:
            least: Parameter name to the least of its values. A reach through
                a dimension table — a partition, a coordinate — cannot be folded this
                way and stays undecided, as does a parameter left out.

        Raises:
            KeyError: A name no undecided reach along this axis waits on.
        """
        waiting = {reach.name for reach in self.undecided if reach.kind == 'offset'}
        for name in least:
            if name not in waiting:
                raise KeyError(
                    f"'{name}' is not a parameter that an undecided reach along '{self.dimension}' waits on. "
                    + did_you_mean(name, sorted(waiting))
                )
        folded = {reach for reach in self.undecided if reach.kind == 'offset' and reach.name in least}
        ahead = max([self.ahead, *(-least[reach.name] for reach in folded)])
        return replace(self, ahead=ahead, undecided=tuple(r for r in self.undecided if r not in folded))


@dataclass(frozen=True, kw_only=True)
class Program:
    """A complete declarative description of a mathematical program, with no data in it.

    Every group of entries is keyed by the name the file wrote, sorted by
    name, and is read-only: the mappings are wrapped at
    construction, so a consumer cannot rewrite what another consumer reads.
    Every ``dims`` and ``frame`` in it is sorted by name, whatever order the
    file writes them in. A whole program is not hashable — the entries and expression nodes
    inside it are, which is what dedup and memoisation ask for.
    """

    parameters: Mapping[str, Parameter]
    variables: Mapping[str, Variable]
    constraints: Mapping[str, Constraint]
    objective: Objective | None
    """The objective, or ``None`` when the file declares none. A solver then only tests whether the constraints can be met.
    """
    dimensions: Mapping[str, Dimension] = Frozen({})
    dimension_tables: Mapping[str, DimensionTable] = Frozen({})
    """The dimension table of each dimension with members or mappings, and of each alias and its dimension, under the
    name of the dimension and keyed by it. The data has a dimension table for a dimension with members
    or mappings. A column between an alias and its dimension has no data: a tool builds it from the labels, each sent to
    itself. [`dimension_table`][] returns the view a condition reads.
    """
    sos: Mapping[str, Sos] = Frozen({})
    piecewise: Mapping[str, Piecewise] = Frozen({})
    """Each ``piecewise:`` entry of the spec, as the curve it states. It is empty for the program of a spec whose curves
    are expanded.
    """
    assumptions: Mapping[str, Assumption] = Frozen({})
    """What the data must satisfy, by the name that a tool quotes when it refuses data: each ``assumptions:`` entry of the
    file, then what the method of each ``piecewise:`` entry assumes of its breakpoints. mathspec checks none of them at
    load. A tool checks each when it attaches data, and refuses with [`assumption_message`][].
    """
    expressions: Mapping[str, NamedExpression] = Frozen({})
    """The ``expressions:`` that the file declares, each with whether the math uses it. None of them has a row of its own,
    and where the math uses one, it contains an [`ExpressionReference`][]. mathspec compiles every named expression, so
    it refuses at load a file whose named expression is outside the language, even one the math does not use.
    """
    conditions: Mapping[str, NamedCondition] = Frozen({})
    """The ``conditions:`` that the file declares. Each use in the program is a [`ConditionReference`][], so a tool that
    builds rows needs nothing from this mapping.
    """
    given: GivenTargets = GivenTargets()
    """What this program uses and does not build ([`GivenTargets`][]), for the host model to provide."""
    description: str | None = None
    """The ``description:`` of the file as a whole."""
    version: int = 0
    """The language version the file is written against, which [`to_dict`][] writes back."""

    def __post_init__(self) -> None:
        """Freeze every group, so a program handed out cannot be written to."""
        for f in fields(self):
            group = getattr(self, f.name)
            if isinstance(group, Mapping):
                object.__setattr__(self, f.name, Frozen(group))

    def to_dict(self) -> dict[str, object]:
        """The spec this program is the program of, as plain data that [`to_spec`][mathspec.to_spec] reads.

        Loading it gives a program equal to this one. A key at its default is
        left out, as is a section with no entries and what a ``piecewise:``
        method assumes, which the curve states again. ``version`` is always
        written. A macro the file called is written out
        as the text it expanded to.
        """
        mappings: dict[str, dict[str, object]] = {}
        for dimension in self.dimensions:
            table = self.dimension_tables.get(dimension)
            for name in self.mappings_of(dimension):
                assert table is not None, 'a dimension with mappings has a dimension table'
                missing = 'absent' if name in table.partial else None
                description = dict(self.dimensions[dimension].mapping_descriptions).get(name)
                mappings.setdefault(dimension, {})[name] = _written(
                    dim=table.dim(name), missing=missing, description=description
                )
        sections: dict[str, object] = {
            'description': self.description,
            'given': self.given.to_dict(),
            'dimensions': {name: entry.to_dict() for name, entry in self.dimensions.items()},
            'mappings': mappings,
            'parameters': {name: entry.to_dict() for name, entry in self.parameters.items()},
            'conditions': {name: entry.to_dict() for name, entry in self.conditions.items()},
            'variables': {name: entry.to_dict() for name, entry in self.variables.items()},
            'expressions': {name: entry.to_dict() for name, entry in self.expressions.items()},
            'objective': None if self.objective is None else self.objective.to_dict(),
            'constraints': {name: entry.to_dict() for name, entry in self.constraints.items()},
            'sos': {name: entry.to_dict() for name, entry in self.sos.items()},
            'piecewise': {name: entry.to_dict() for name, entry in self.piecewise.items()},
            'assumptions': {
                name: entry.to_dict() for name, entry in self.assumptions.items() if entry.piecewise is None
            },
        }
        return {'version': self.version, **{key: value for key, value in sections.items() if value}}

    def _by_position(self) -> Iterator[tuple[QuadraticPosition, tuple[Expression, ...]]]:
        """The row-building expressions, grouped by the position they stand in."""
        yield 'objective', (self.objective.expression,) if self.objective is not None else ()
        yield 'constraint', tuple(side for c in self.constraints.values() for side in (c.lhs, c.rhs))

    def mappings_of(self, dimension: str) -> tuple[str, ...]:
        """The mappings that *dimension* is the subject of, sorted by name, and none where it has none."""
        if (table := self.dimension_tables.get(dimension)) is None:
            return ()
        entry = self.dimensions[dimension]
        if entry.alias is not None:
            return ()
        aliases = {name for name, d in self.dimensions.items() if d.alias == dimension}
        return tuple(c for c in table.values if c not in {*entry.over, *aliases})

    def dimension_table(self, name: str, dims: Iterable[str]) -> DimensionTable:
        """The view of dimension table *name* that a read at *dims* uses, where *dims* is the ``dims`` of a condition atom.

        The view is the dimension table keyed by its dimension where *dims* has that
        dimension, or the dimension table has no other view. It is the
        [`flat`][DimensionTable.flat] view, keyed by the members, where *dims* has the
        members instead.
        """
        return self.dimension_tables[name].view(dims)

    @property
    def roots(self) -> tuple[Expression, ...]:
        """Every tree a row is built from — the objective and both sides of each constraint.

        An [`expressions`][] entry builds no row and is not among them. Nor is
        a curve still under [`piecewise`][]: it is not a row until
        [`expand`][mathspec.spec.Spec.expand] writes it out, and its rows are in
        the program of the expansion.
        """
        return tuple(e for _, group in self._by_position() for e in group)

    @cached_property
    def footprint(self) -> Footprint:
        """Which constructs this program uses — walked once, then held.

        It answers for the rows and the variable bounds this program holds. A
        curve still under [`piecewise`][] is not counted, so a ``sos2`` curve
        adds no set order here; ask the program of
        ``spec.expand('piecewise')`` for its rows.
        """
        bounds = [b for v in self.variables.values() for b in (v.lower, v.upper) if b is not None]
        nodes = list(walk(*self.roots, *bounds))
        return Footprint(
            quadratic=frozenset(
                position for position, group in self._by_position() if any(is_quadratic(e) for e in group)
            ),
            domains=frozenset(v.domain for v in self.variables.values()),
            sos_types=frozenset(s.sos_type for s in self.sos.values()),
            kinds=frozenset(type(node) for node in nodes),
            spreads=frozenset(n.columns.name for n in nodes if isinstance(n, Join) and n.columns.spreads),
            fills=frozenset(n.columns.name for n in nodes if isinstance(n, Join) and n.fill is not None),
        )

    @cached_property
    def separability(self) -> Mapping[str, Separability]:
        """Every axis, to what building it a window at a time asks and what it would break.

        The locality :doc:`the ceiling </about/ceiling>` argues in — pointwise,
        bounded halo, global — asked about the axes rather than about the
        operators, so a driver may know before it cuts a horizon whether every
        row it builds is complete inside some window.

        **A reduction means opposite things by position**, which is the whole of
        the care: in a constraint a sum over the axis ties every window to every
        other, and in the objective it is additively separable, an objective
        being a sum already.

        Every declared dimension has an entry, an axis nothing mentions being
        trivially windowable. Walked once and held, like [`footprint`][] and
        for the same reason — a program cannot change after construction — and
        answering for every axis costs what answering for one did, every
        construct that ties an axis naming the axis it ties (#248).

        It answers for the rows this program holds, as [`footprint`][] does.
        A curve still under [`piecewise`][] ties nothing here, although its
        rows sum over its breakpoint dimension; ask the program of
        ``spec.expand('piecewise')``.
        """
        from mathspec._separability import separabilities

        return Frozen(separabilities(self))


# --------------------------------------------------------------------------
# Walks, and the questions asked through them
# --------------------------------------------------------------------------


def walk_regions(*expressions: Expression) -> Iterator[tuple[Expression, tuple[Mask, ...]]]:
    """Every node under *expressions*, each with the regions it stands inside, outermost first.

    The traversal every *question* about a program is a filter of — which names
    it mentions, whether a variable stands under it, which divisions it
    contains, which rows a piece owes data at. One generator rather than that
    five-line recursion once per question: how a program is traversed is one
    fact, so a node kind [`children`][] learns to descend into reaches every
    caller at once rather than the callers that remembered.

    The regions are the ``when`` of every [`Cases`][] region the node's
    value stands under, the outermost first, which is the order the masks
    conjoin in. A node outside any ``cases:`` carries the empty tuple,
    and a ``Cases`` node carries only the regions above it, not its own. The
    tuple rather than one conjoined mask: what a consumer does with the
    regions is its own, and the conjunction is one ``&`` away.
    """
    yield from _walk_regions(expressions, ())


def _walk_regions(
    expressions: tuple[Expression, ...], above: tuple[Mask, ...]
) -> Iterator[tuple[Expression, tuple[Mask, ...]]]:
    """The recursion under [`walk_regions`][], with the regions above *expressions* carried down.

    A ``Cases`` descends by its regions rather than by [`children`][], because
    only the region pairs a value with its ``when``; every other node kind
    descends by [`children`][], which stays the one home of what sits under
    a node.
    """
    for expression in expressions:
        yield expression, above
        if isinstance(expression, Cases):
            for region in expression.regions:
                yield from _walk_regions((region.value,), (*above, region.when))
        else:
            yield from _walk_regions(children(expression), above)


def walk(*expressions: Expression) -> Iterator[Expression]:
    """Every node under *expressions*, each expression itself included, parents first.

    [`walk_regions`][] with the regions dropped, for the questions that do
    not ask where a node stands.
    """
    return (node for node, _ in walk_regions(*expressions))


def is_quadratic(expression: Expression) -> bool:
    """Whether *expression* contains a product of two variable-carrying operands.

    A structural question over the program, and unrelated consumers ask it —
    what a solver must support, which entries to build last, whether this
    form can be represented at all — so it is answered once here beside the
    other walks rather than once per consumer in its own terms.

    Whether a degree *may be written* is the language's verdict, and this is
    not a second opinion on it: by the time a program exists the question is
    which shape the expression has, and the program is what is in hand to
    answer it.
    """
    return any(
        isinstance(node, Multiply) and all(carries_variable(side) for side in (node.left, node.right))
        for node in walk(expression)
    )


def carries_variable(expression: Expression) -> bool:
    """Whether a variable appears anywhere under *expression*."""
    return any(isinstance(node, VariableReference) for node in walk(expression))


def parameters_of(*expressions: Expression) -> frozenset[str]:
    """Every parameter named anywhere under *expressions*."""
    return frozenset(node.name for node in walk(*expressions) if isinstance(node, ParameterReference))


def variables_of(*expressions: Expression) -> frozenset[str]:
    """Every variable named anywhere under *expressions*."""
    return frozenset(node.name for node in walk(*expressions) if isinstance(node, VariableReference))


# ---------------------------------------------------------------------------
# the resolved where vocabulary
# ---------------------------------------------------------------------------


ComparisonOperator = Literal['<=', '>=', '==', '!=', '<', '>']


@dataclass(frozen=True)
class BooleanLiteral:
    value: bool

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class ParameterDefined:
    """True wherever the data of the named parameter has a row.

    ``dims`` is the parameter's own, copied off the entry during
    resolution; every leaf below that names an entry carries its dims
    (or ``over``) the same way.
    """

    name: str
    dims: tuple[str, ...]

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class VariableDefined:
    """True at the coordinates where the named variable exists."""

    name: str
    dims: tuple[str, ...]

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class ParameterComparison:
    """Compare a parameter against a literal, element-wise."""

    name: str
    op: ComparisonOperator
    value: float | str
    dims: tuple[str, ...]

    def __str__(self) -> str:
        return f'{self.name} {self.op} {_value(self.value)}'


@dataclass(frozen=True)
class ExpressionComparison:
    """Compare two variable-free expressions, coordinate by coordinate — ``p_min <= 0.5 * p_max``.

    ``dims`` is every dim either side carries. A side whose value is absent at
    a coordinate — a parameter row missing, a translation that vacated it —
    makes the comparison false there, as a null does in every other
    comparison; under a summing operator the absent term is one fewer.
    """

    left: Expression
    op: ComparisonOperator
    right: Expression
    dims: tuple[str, ...]

    def __str__(self) -> str:
        return f'{self.left} {self.op} {self.right}'


@dataclass(frozen=True)
class DimensionComparison:
    """Compare a dimension's own coordinates against a literal."""

    name: str
    op: ComparisonOperator
    value: float | str | datetime.date

    def __str__(self) -> str:
        return f'{self.name} {self.op} {_value(self.value)}'


@dataclass(frozen=True)
class DimensionPosition:
    """Compare where a row sits along a dimension against a position — ``position(snapshot) == 0``.

    Both sides are integers, negative counting from the end. With a
    ``partition`` the position is counted within each group the dimension table makes
    ([`Partition`][]), whose joined columns' dimensions the frame carries.
    """

    name: str
    op: ComparisonOperator
    position: int
    partition: Partition | None = None

    def __str__(self) -> str:
        return f'position({", ".join((self.name, *_within(self.partition)))}) {self.op} {self.position}'


@dataclass(frozen=True)
class DimensionTableComparison:
    """Compare one non-key column of a dimension table against a literal — ``snapshot[period] == 2030``.

    ``column`` is the column read, a member or a mapping, and ``dims`` the
    dimensions of the key of the view read ([`Program.dimension_table`][]): the leaf is
    read at them, one label per coordinate. It is false where the row is
    missing, or the mapping gives the row no label.
    """

    name: str
    column: str
    op: ComparisonOperator
    value: float | str | datetime.date
    dims: tuple[str, ...] = ()

    def __str__(self) -> str:
        return f'{self.name}[{self.column}] {self.op} {_value(self.value)}'


@dataclass(frozen=True)
class DimensionTablePairComparison:
    """Compare a non-key column of one dimension table with one of another, or of the same — ``line[bus0] != line[bus1]`` — row by row on the key.

    Both keys are over the same ``dims``, and the two columns are over one
    dimension, so a match is possible at all. Each dimension table is read in the view
    whose key is over ``dims`` ([`Program.dimension_table`][]). The comparison is false
    where either side has no label.
    """

    name: str
    column: str
    other: str
    other_column: str
    op: ComparisonOperator
    dims: tuple[str, ...] = ()

    def __str__(self) -> str:
        return f'{self.name}[{self.column}] {self.op} {self.other}[{self.other_column}]'


@dataclass(frozen=True)
class DimensionTableDefined:
    """True where the dimension table has a row at the frame's coordinates, and with ``column`` set, a label in that mapping.

    ``dims`` is what the frame supplies: the dimensions of the key of the view
    read ([`Program.dimension_table`][]). A dimension with members named with every
    member, such as ``connection[port, unit]`` in an entry over its members,
    sets no ``column`` and is true at the tuples the dimension lists. ``subject[mapping]`` alone sets
    ``column``, as ``outage[line]`` does.
    """

    name: str
    dims: tuple[str, ...] = ()
    column: str | None = None

    def __str__(self) -> str:
        return f'{self.name}[{self.column if self.column is not None else ", ".join(self.dims)}]'


@dataclass(frozen=True)
class CountComparison:
    """How many coordinates *condition* admits along *over*, against a literal — ``count(points, over=bp) >= 2``.

    *over* is one dimension or several, sorted by name; over several, the
    count is of the combinations of their labels. The count is one number per
    coordinate of ``dims``, which is every dim *condition* reads minus *over*,
    so a claim about each curve is written without saying "each curve". A condition a leaf reads arrives as a
    [`Mask`][], where a connective's operand is a bare [`Condition`][]:
    a walk recurses through the second and stops at the first.
    """

    condition: Mask
    over: tuple[str, ...]
    op: ComparisonOperator
    value: float
    dims: tuple[str, ...]

    def __str__(self) -> str:
        over = self.over[0] if len(self.over) == 1 else f'[{", ".join(self.over)}]'
        return f'count({self.condition}, over={over}) {self.op} {_number(self.value)}'


@dataclass(frozen=True)
class TranslatedCondition:
    """*operand* read ``offset`` coordinates back along one dimension — ``shift(points, along=bp, offset=1)``.

    A negative ``offset`` reads forward. Where the shift reads past the edge,
    the condition is false, as a missing row is false in any condition, so the
    file states no ``edge=``.
    """

    operand: Mask
    along: str
    offset: int
    dims: tuple[str, ...]

    def __str__(self) -> str:
        return f'shift({self.operand}, along={self.along}, offset={self.offset})'


@dataclass(frozen=True)
class JoinedCondition:
    """*operand* read through a dimension table, written ``at(has_curve, by=converter_of[converter])``: a lookup [`Join`][] of a condition.

    True at a coordinate where the dimension table has a row and *operand* holds at
    the coordinate that row reads. False where the dimension table has no row, which
    is what a missing row already means in a mask. The dims ``columns``
    joins on go and the dims it groups by arrive, as a lookup
    [`Join`][]'s do. Where ``columns.spreads``, the condition is false at a
    combination of member labels that is no label of the dimension.
    """

    operand: Mask
    columns: JoinColumns
    dims: tuple[str, ...]

    def __str__(self) -> str:
        return f'at({self.operand}, by={_read(self.columns)})'


@dataclass(frozen=True)
class Not:
    operand: Condition

    def __str__(self) -> str:
        return f'NOT {_bracketed(self.operand, And | Or | Not)}'


@dataclass(frozen=True)
class And:
    left: Condition
    right: Condition

    def __str__(self) -> str:
        return f'{_bracketed(self.left, Or)} AND {_bracketed(self.right, And | Or)}'


@dataclass(frozen=True)
class Or:
    left: Condition
    right: Condition

    def __str__(self) -> str:
        return f'{self.left} OR {_bracketed(self.right, Or)}'


@dataclass(frozen=True)
class ConditionReference:
    """A use of a ``conditions:`` entry, standing where its name was written, with the entry's condition under it.

    Its truth is its body's: a consumer steps through it, as
    [`condition_children`][] does. It is kept as a node rather than written in so
    the typesetter can print the symbol where the name stood and define it
    once, as [`ExpressionReference`][] does for an expression.
    """

    name: str
    body: Condition

    def __str__(self) -> str:
        return self.name


TypedCondition = (
    ParameterComparison
    | ExpressionComparison
    | ParameterDefined
    | VariableDefined
    | DimensionComparison
    | DimensionPosition
    | DimensionTableComparison
    | DimensionTablePairComparison
    | DimensionTableDefined
    | CountComparison
    | TranslatedCondition
    | JoinedCondition
)
"""The condition nodes that refer to an entry whose kind mathspec knows at load."""

Connective = Not | And | Or
"""The boolean connectives. With [`ConditionReference`][], they are the only condition nodes that contain other condition
nodes, so a walk over a condition recurses only into these.
"""

Condition = BooleanLiteral | TypedCondition | Connective | ConditionReference
"""The union of every condition node in a program. The parser's nodes are not part of it, because mathspec
replaces them at load.
"""


def condition_children(condition: Condition) -> tuple[Condition, ...]:
    """The conditions under *condition* — a connective's operands, a named condition's body, and nothing under a leaf.

    What every walk over a condition recurses through, as [`children`][] is
    for an expression.
    """
    if isinstance(condition, Not):
        return (condition.operand,)
    if isinstance(condition, (And, Or)):
        return (condition.left, condition.right)
    if isinstance(condition, ConditionReference):
        return (condition.body,)
    return ()


def _atoms(where: Condition) -> Iterator[TypedCondition]:
    """Every node in *where* that reads an entry, connectives removed.

    A boolean literal yields nothing.

    Raises:
        AssertionError: An unresolved node reached the walk.
    """
    if isinstance(where, TypedCondition):
        yield where
    elif isinstance(where, BooleanLiteral | Connective | ConditionReference):
        for child in condition_children(where):
            yield from _atoms(child)
    else:
        msg = f'{type(where).__name__} reached a condition walk unresolved.'
        raise AssertionError(msg)


def _atom_dims(atom: TypedCondition) -> frozenset[str]:
    """One leaf's dims — the rule [`Mask.dims`][] is the union of.

    A parameter or variable leaf carries its own dims off the entry; a
    comparison on a dimension is read through that dimension, and a dimension table
    through the dimensions of the columns it is read at — its key for a
    comparison, every column for a bare existence.
    Separate from the union because the load-time frame check reports per
    leaf. Closed by ``assert_never``: a condition node added without a reading
    is a type error here, at the one place that has to grow a branch, rather
    than a wrong dim set at the first spec to use it.
    """
    match atom:
        case (
            ParameterComparison()
            | ExpressionComparison()
            | ParameterDefined()
            | VariableDefined()
            | CountComparison()
            | TranslatedCondition()
            | DimensionTableComparison()
            | DimensionTablePairComparison()
            | DimensionTableDefined()
            | JoinedCondition()
        ):
            return frozenset(atom.dims)
        case DimensionComparison():
            return frozenset({atom.name})
        case DimensionPosition():
            return frozenset({atom.name, *(atom.partition.joined_dims if atom.partition is not None else ())})
        case _:
            assert_never(atom)


def _atom_names(atom: TypedCondition) -> frozenset[str]:
    """One leaf's entries, its dimension apart — the rule [`Mask.names_read`][] is the union of.

    A comparison on a dimension names no entry — a coordinate is not
    data to feed — a dimension table pair names both dimension tables it compares, and a
    comparison of expressions names every parameter and dimension table its sides
    read, answered on the program's form of it since only a program mask is
    asked. ``assert_never``-closed for the reason [`_atom_dims`][] is: a condition
    node added without a reading is a type error at this one branch rather
    than a name silently dropped at the first spec to use it.
    """
    match atom:
        case (
            ParameterComparison()
            | ParameterDefined()
            | VariableDefined()
            | DimensionTableComparison()
            | DimensionTableDefined()
        ):
            return frozenset({atom.name})
        case DimensionTablePairComparison():
            return frozenset({atom.name, atom.other})
        case ExpressionComparison():
            return _names_under(atom.left, atom.right)
        case CountComparison():
            return atom.condition.names_read
        case TranslatedCondition():
            return atom.operand.names_read
        case JoinedCondition():
            return atom.operand.names_read | {atom.columns.name}
        case DimensionComparison() | DimensionPosition():
            return frozenset()
        case _:
            assert_never(atom)


def _names_under(*expressions: Expression) -> frozenset[str]:
    """Every parameter and dimension table the data has to supply for *expressions* — what a mask's ``names_read`` promises.

    [`parameters_of`][] alone misses the data an operator reads beside its
    operand: the dimension table a grouping or a lookup reads through, the one a
    translation or a window is partitioned by, the parameter a named offset or
    width is read from, and whatever decides which region of a cased value
    applies.
    """
    names: set[str] = set(parameters_of(*expressions))
    for node in walk(*expressions):
        if isinstance(node, Cases):
            names.update(*(region.when.names_read for region in node.regions))
        elif isinstance(node, Join):
            names.add(node.columns.name)
        elif isinstance(node, (Translate, WindowSum)):
            if node.partition is not None:
                names.add(node.partition.name)
            amount = node.offset if isinstance(node, Translate) else node.width
            if isinstance(amount, str):
                names.add(amount)
    return frozenset(names)


def _conjuncts(where: Condition) -> tuple[Condition, ...]:
    """The flatten rule behind [`Mask.conjuncts`][] — the one home of the split.

    ``a AND b AND c`` gives three, and a condition that is not an ``AND`` gives
    itself. The walk stops at the first node that is not an ``AND``: the
    conjuncts of ``a AND (b OR c)`` are ``a`` and ``b OR c``, and of
    ``NOT (a AND b)`` the single ``NOT`` — neither an ``OR`` nor a ``NOT`` is a
    claim the condition makes on its own, so neither is split.
    """
    if isinstance(where, And):
        return _conjuncts(where.left) + _conjuncts(where.right)
    return (where,)


def _fold(node: Condition) -> Condition:
    """*node* with every connective a literal or a double negation decides evaluated away.

    ``X AND True`` is ``X``, ``X OR True`` is every row, ``X AND False`` is
    none, ``NOT True`` is ``False`` and ``NOT NOT X`` is ``X``. What survives
    is a condition over data, or the one literal the whole mask reduces to —
    the invariant [`Mask`][] applies at construction, so it holds wherever
    a mask is built. A [`ConditionReference`][] is left whole: its body was folded
    when the entry was read, and refused there where it folded to a literal.
    """
    if isinstance(node, Not):
        operand = _fold(node.operand)
        if isinstance(operand, BooleanLiteral):
            return BooleanLiteral(not operand.value)
        if isinstance(operand, Not):
            return operand.operand
        return Not(operand)
    if isinstance(node, And):
        left, right = _fold(node.left), _fold(node.right)
        if isinstance(left, BooleanLiteral):
            return right if left.value else left
        if isinstance(right, BooleanLiteral):
            return left if right.value else right
        return And(left, right)
    if isinstance(node, Or):
        left, right = _fold(node.left), _fold(node.right)
        if isinstance(left, BooleanLiteral):
            return left if left.value else right
        if isinstance(right, BooleanLiteral):
            return right if right.value else left
        return Or(left, right)
    return node


@dataclass(frozen=True)
class Mask:
    """A resolved ``where`` and the questions the language answers about it.

    ``root`` is the condition a consumer dispatches on with ``isinstance``;
    every question below is derived from it. Construction folds, so a boolean
    literal stands at the root or nowhere in it, and refuses an unresolved
    tree.

    Attributes:
        root: The resolved condition the mask restricts rows by, folded.
    """

    root: Condition

    def __post_init__(self) -> None:
        object.__setattr__(self, 'root', _fold(self.root))
        _ = self.atoms  # the walk is the refusal, and runs after the fold

    @cached_property
    def atoms(self) -> tuple[TypedCondition, ...]:
        """The mask's leaves, connectives removed — the one walk the other questions read.

        Held rather than re-walked: construction takes this walk anyway, to
        refuse an unresolved tree, and a mask cannot change afterwards.
        """
        return tuple(_atoms(self.root))

    @property
    def conjuncts(self) -> tuple[Condition, ...]:
        """The conditions the mask joins with ``AND`` — its ``AND`` spine flattened, stopping at an ``OR`` or a ``NOT``."""
        return _conjuncts(self.root)

    @property
    def names_read(self) -> frozenset[str]:
        """The parameters, dimension tables and variables the mask names."""
        return frozenset(name for atom in self.atoms for name in _atom_names(atom))

    @property
    def dims(self) -> tuple[str, ...]:
        """The dims the mask is read at, sorted by name — the union of what each leaf carries.

        Empty for a mask over nothing but literals. Read off the leaves, which
        resolution stamped with their entries' dims, so a condition built
        from resolved pieces answers exactly as an entry's own does.
        """
        return tuple(sorted({dim for atom in self.atoms for dim in _atom_dims(atom)}))

    def __invert__(self) -> Mask:
        """The mask admitting exactly the rows this one refuses — construction folds a double negation or a literal flip."""
        return Mask(Not(self.root))

    def __and__(self, other: Mask) -> Mask:
        """Both masks at once — construction absorbs a literal side rather than burying it."""
        return Mask(And(self.root, other.root))

    def __or__(self, other: Mask) -> Mask:
        """Either mask — construction absorbs a literal side rather than burying it."""
        return Mask(Or(self.root, other.root))

    def __str__(self) -> str:
        return str(self.root)


# --------------------------------------------------------------------------
# Advice
# --------------------------------------------------------------------------


AdviceKind = Literal['never-an-axis', 'given', 'unbounded']
"""The checks that an [`Advice`][] comes from. The set is closed, so a tool that filters on it can list every value."""


@dataclass(frozen=True)
class Advice:
    """One thing the language advises about a file it accepts.

    Never an error: each is what a half-written spec looks like too. A
    consumer prints it, or filters on ``kind`` and ``subject``; the text is the
    language's, so no consumer writes its own.

    Attributes:
        kind: The pass that said it.
        subject: The entry it is about — a dimension name, a variable name.
        text: The sentence, naming the rewrite.
    """

    kind: AdviceKind
    subject: str
    text: str

    def __str__(self) -> str:
        return self.text


# --------------------------------------------------------------------------
# The text a node prints as
# --------------------------------------------------------------------------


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
    return f'({node})' if isinstance(node, Negate | Add | Multiply | Divide | Power) else str(node)


def _bracketed(node: Condition, kinds: type | tuple[type, ...]) -> str:
    """One operand of a connective, in brackets where it is of a kind in *kinds*, so it reads back as the same tree."""
    return f'({node})' if isinstance(node, kinds) else str(node)


def _read(columns: JoinColumns) -> str:
    """The ``by=`` of a lookup or a spread: the columns it reads at, or the members it spreads onto."""
    named = columns.grouped if columns.spreads else columns.dropped
    return f'{columns.name}[{", ".join(named)}]'


def _stepped(operator: str, node: Translate | WindowSum, passed: tuple[str, ...]) -> str:
    """A ``shift`` or a ``sum_back`` with the arguments *passed*, and its ``within=`` where it has a partition."""
    return f'{operator}({", ".join((str(node.operand), f"along={node.along}", *passed, *_within(node.partition)))})'


def _within(partition: Partition | None) -> tuple[str, ...]:
    return () if partition is None else (f'within={partition.name}[{", ".join(partition.grouped)}]',)


def _flow(data: dict[str, object]) -> str:
    """*data* as one line of flow YAML."""
    return yaml.safe_dump(data, default_flow_style=True, width=float('inf'), sort_keys=False).strip()


def _written(**keys: object) -> dict[str, object]:
    """*keys* as an entry writes them, every key whose value is ``None`` left out."""
    return {key: value for key, value in keys.items() if value is not None}


def _text(node: Mask | Expression | None) -> str | None:
    return None if node is None else str(node)


def _bound(node: Expression | None) -> float | str | None:
    """A variable bound as ``bounds:`` writes it: a number as a number, anything else as its text."""
    if node is None or isinstance(node, Constant):
        return None if node is None else node.value
    return str(node)

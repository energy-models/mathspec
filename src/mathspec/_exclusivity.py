# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Can two of a named expression's cases claim one coordinate? Decided without data.

Each ``when`` is read over cells: regions of one subject's value on which every
atom is constant. The cells of the pair's subjects are multiplied out, both
masks are evaluated on each, and a cell where both hold is a witness.
Independence between subjects over-approximates, so it can manufacture a
witness but never hide one. The rule itself is stated in
``docs/reference/language/expressions.md``.
"""

from __future__ import annotations

import datetime
import itertools
import math
from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING, Literal, assert_never

from mathspec.errors import listed
from mathspec.program import (
    And,
    BooleanLiteral,
    ConditionReference,
    Constant,
    CountComparison,
    DimensionComparison,
    DimensionPosition,
    DimensionTableComparison,
    DimensionTableDefined,
    DimensionTablePairComparison,
    ExpressionComparison,
    JoinedCondition,
    Mask,
    Negate,
    Not,
    Or,
    ParameterComparison,
    ParameterDefined,
    ParameterReference,
    TranslatedCondition,
    TypedCondition,
    VariableDefined,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from mathspec.program import (
        ComparisonOperator,
        Condition,
        DeclaredDtype,
        Expression,
        JoinColumns,
        ParameterReading,
    )

CELL_BUDGET = 8192

type Default = bool | float | tuple[ParameterReading, ...]
"""What a missing row of a parameter reads as: the value a plain ``missing:`` names, or each reading of a reading per
label."""


class Undecidable(Exception):  # noqa: N818
    """A pair this procedure will not reason about. Carries the rewrite."""


def overlapping(
    cases: Mapping[str, Condition],
    dtypes: Mapping[str, DeclaredDtype],
    defaults: Mapping[str, Default],
) -> Iterator[str]:
    """One refusal per pair of cases that could both claim a coordinate.

    Args:
        cases: The ``when`` of every case, keyed by the case's name. The
            entry's ``otherwise`` is not among them: it claims what the rest
            leave, so it overlaps nothing by construction.
        dtypes: The declared dtype of every name a mask compares against.
        defaults: The value a missing row reads as, for every parameter whose
            ``missing:`` names one, and every reading of a reading per label.

    Yields:
        A sentence per pair, naming both cases and either a coordinate they
        both claim or what stopped the pair being decided. Empty where every
        pair is proved apart.
    """
    for (first, left), (second, right) in itertools.combinations(cases.items(), 2):
        try:
            witness = _witness(left, right, dtypes, defaults)
        except Undecidable as exc:
            yield (f"cases '{first}' and '{second}' cannot be told apart before the data arrives: {exc}.")
            continue
        if witness is not None:
            yield (
                f"cases '{first}' and '{second}' both claim the value where {witness}. "
                f'Narrow one of the two `when:` strings by the negation of the other, or drop the wider one '
                f'and let `otherwise:` cover that region.'
            )


def _witness(
    first: Condition,
    second: Condition,
    dtypes: Mapping[str, DeclaredDtype],
    defaults: Mapping[str, Default],
) -> str | None:
    """A coordinate both masks claim, rendered — ``None`` where no cell holds both."""
    masks = (Mask(first), Mask(second))
    grid = _Grid.of(masks, dtypes, defaults)
    if grid.size > CELL_BUDGET:
        raise Undecidable(_over_budget(grid))
    cell = _first_shared_cell(masks, grid)
    return None if cell is None else grid.witness(cell)


def _first_shared_cell(masks: tuple[Mask, Mask], grid: _Grid) -> dict[Subject, Cell] | None:
    """The first cell in product order where both masks hold, or ``None``.

    The grid holds up to ``CELL_BUDGET`` cells, and a pair is usually told
    apart by its first few subjects. So the search fixes one subject at a time
    and drops a branch once either mask is false on the subjects fixed so far.
    A mask false there is false in every cell below, so no witness is lost and
    the first one found is the first in product order.
    """
    subjects = list(grid.domains)
    cell: dict[Subject, Cell] = {}

    def below(depth: int) -> dict[Subject, Cell] | None:
        if depth == len(subjects):
            return dict(cell)
        subject = subjects[depth]
        for value in grid.domains[subject]:
            cell[subject] = value
            if all(_evaluate(mask.root, cell, grid) is not False for mask in masks):
                found = below(depth + 1)
                if found is not None:
                    return found
        del cell[subject]
        return None

    return below(0)


def _over_budget(grid: _Grid) -> str:
    """Why *grid* is not checked, and the rewrite: the readings of a missing row where only they put it over."""
    head = f'{grid.size} regions to check exceeds the budget of {CELL_BUDGET}'
    readings = {s: n for s, cells in grid.domains.items() if (n := sum(map(_no_row, cells))) > 1}
    plain = math.prod(len(cells) - readings.get(s, 1) + 1 for s, cells in grid.domains.items())
    if plain > CELL_BUDGET:
        return f'{head}. Split this into fewer, wider cases, or into named expressions of its own'
    names = listed(sorted({s.name for s in readings}))
    return (
        f'{head}, because a missing row of {names} reads as one of several values. Give fewer distinct values under '
        f'fill: and otherwise:, or split the cases by the label that sets the value'
    )


# ---------------------------------------------------------------------------
# cells
# ---------------------------------------------------------------------------


class Special(Enum):
    """Values a cell can hold that are not values of the subject's own type."""

    NULL = 'null'
    POS_INF = '+inf'
    NEG_INF = '-inf'
    OTHER = 'other'


@dataclass(frozen=True)
class NoRow:
    """A cell where a parameter with a reading per label has no row, and the row reads as *reading*."""

    reading: float


Cell = float | str | bool | int | datetime.date | Special | NoRow

_Literal = float | str | datetime.date


@dataclass(frozen=True)
class Subject:
    """What an atom talks about — the key its cells are built for.

    ``kind`` separates the namespaces that could otherwise collide: a
    dimension's coordinates and its *rank* are two subjects over one name, and
    a rank is further split by the ``within=`` columns it is counted within.
    A comparison on a dimension table is split by the column it reads, because two
    columns of one row hold two values. The dimension table's own subject, with no
    column, is whether it has a row, and every comparison on it reads that too.
    A comparison of two columns is split by both columns, in one order
    whichever side each was written on. ``through`` is the rows an ``at`` read
    through to reach the label the subject is read at, outermost first.
    """

    kind: Literal['param', 'expression', 'dim', 'rank', 'table', 'table_pair', 'variable']
    name: str
    qualifier: str | None = None
    group: tuple[str, ...] = ()
    through: tuple[Lookup, ...] = ()

    def __str__(self) -> str:
        return self._bare() + ''.join(f' through {lookup}' for lookup in reversed(self.through))

    def _bare(self) -> str:
        if self.kind == 'rank':
            within = f' within {self.qualifier}' if self.qualifier else ''
            return f'the position of {self.name}{within}'
        if self.kind == 'table_pair':
            column, other_column = self.group
            return f'{self.name}[{column}] vs {self.qualifier}[{other_column}]'
        if self.kind == 'table' and self.qualifier:
            return f'{self.name}[{self.qualifier}]'
        return self.name


@dataclass(frozen=True)
class Lookup:
    """One ``at(<condition>, by=dimension[columns])``, kept to what decides the label it reaches.

    ``at`` names non-key columns and groups by the whole key, so a coordinate
    reads one row. A spread groups by every member instead, and a tuple of
    member labels is at most one row too, which is absent where the
    dimension does not list the tuple. Two reads that name the same dimension table
    and columns read that row, and so reach the same label.
    """

    table: str
    roles: tuple[str, ...]
    label: str | None = None

    @classmethod
    def of(cls, join: JoinColumns) -> Lookup:
        if join.spreads:
            return cls(join.name, join.grouped)
        return cls(join.name, join.dropped, join.dropped[0] if len(join.dropped) == 1 else None)

    def reached(self, through: tuple[Lookup, ...]) -> Subject:
        """What the read is false without: the label of the one mapping it names, or else the row."""
        return Subject('table', self.table, self.label, through=through)

    def __str__(self) -> str:
        return f'{self.table}[{", ".join(self.roles)}]'


@dataclass(frozen=True)
class _Grid:
    """The cells to check, and what reading an atom on one of them needs.

    ``subjects`` is keyed by ``id(node)``: the condition nodes are ``@dataclass``
    with ``eq=True`` and so unhashable. One node can sit under a read through a
    dimension table and outside it, so the key carries the rows read to reach it. The
    memo is valid while the masks are alive.
    """

    domains: dict[Subject, list[Cell]]
    subjects: dict[tuple[tuple[Lookup, ...], int], Subject]
    defaults: Mapping[str, Default]

    @classmethod
    def of(cls, masks: Iterable[Mask], dtypes: Mapping[str, DeclaredDtype], defaults: Mapping[str, Default]) -> _Grid:
        values: dict[Subject, set[_Literal]] = {}
        subjects: dict[tuple[tuple[Lookup, ...], int], Subject] = {}
        for mask in masks:
            for node, through in _every_atom(mask.atoms, ()):
                for table in _rows_read(node):
                    values.setdefault(Subject('table', table, through=through), set())
                for label in _labels_read(node):
                    values.setdefault(replace(label, through=through), set())
                subject = replace(_subject_of(node), through=through)
                subjects[through, id(node)] = subject
                _observe(node, subject, values.setdefault(subject, set()))
        domains = {
            s: _cells_for(s, seen, dtypes, defaults.get(s.name) if s.kind == 'param' else None)
            for s, seen in values.items()
        }
        return cls(domains, subjects, defaults)

    @property
    def size(self) -> int:
        return math.prod(len(cells) for cells in self.domains.values())

    def witness(self, cell: dict[Subject, Cell]) -> str:
        """*cell* in words. A column names a value only where its row and its labels exist, and a value says the row exists.

        A comparison of two columns that is shown says both have a label, so a
        column no literal names is not listed beside it.
        """
        shown = [
            subject
            for subject in cell
            if all(_has_row(row, cell) for row in _rows_holding(subject))
            and all(cell.get(label) is not Special.NULL for label in _pair_labels(subject))
        ]
        read = {row for subject in shown for row in _rows_holding(subject)}
        paired = {label for subject in shown for label in _pair_labels(subject)}
        return ', '.join(
            _clause(subject, cell[subject], named=not self._unnamed(subject))
            for subject in shown
            if subject not in read and not (subject in paired and self._unnamed(subject))
        )

    def _unnamed(self, subject: Subject) -> bool:
        """Whether *subject* is a column no literal names, so its cells are only "a label" and "none"."""
        return self.domains[subject] == [Special.OTHER, Special.NULL]


_FLIPPED: Mapping[ComparisonOperator, ComparisonOperator] = {
    '<': '>',
    '>': '<',
    '<=': '>=',
    '>=': '<=',
    '==': '==',
    '!=': '!=',
}


def _expression_rewrite(node: ExpressionComparison) -> str:
    """Why a comparison of expressions is not decided, and what to write instead.

    A parameter against a literal is decided, and the same test with its sides
    swapped is not — so that one is named as the order it is, rather than told
    to do what it already does. Only the literal-first order needs naming: the
    other resolves to a [`ParameterComparison`][] and
    never reaches here, and a quoted label cannot stand on the left at all.
    """
    left, right = node.left, node.right
    number = _signed_literal(left)
    if number is not None and isinstance(right, ParameterReference):
        return (
            f'the literal is on the left, where a comparison reads as arithmetic. Write the same test '
            f'the other way round, {right.name} {_FLIPPED[node.op]} '
            f'{int(number) if number.is_integer() else number}'
        )
    return (
        'it compares expressions, whose values only the data decides. Compare one parameter against a '
        'literal, or precompute the test as a boolean parameter and test that'
    )


def _signed_literal(node: Expression) -> float | None:
    """The number *node* is, its sign folded in — ``None`` where it is not a literal."""
    if isinstance(node, Constant):
        return node.value
    if isinstance(node, Negate) and isinstance(node.operand, Constant):
        return -node.operand.value
    return None


def _observe(node: TypedCondition, subject: Subject, values: set[_Literal]) -> None:
    """Record what *node* says about its subject: a position, or a literal.

    ``position()`` converts the dimension to an integer, so an inequality on a
    rank is one on integers and every comparator is admitted there.
    """
    if isinstance(node, ExpressionComparison):
        raise Undecidable(_expression_rewrite(node))
    if isinstance(node, CountComparison):
        msg = (
            'it counts the coordinates a condition admits, which only the data decides. Test a parameter '
            'against a literal, or precompute the count as a parameter and test that'
        )
        raise Undecidable(msg)
    if isinstance(node, TranslatedCondition):
        msg = (
            'it reads a condition at a neighbouring coordinate, which only the data decides. '
            'Test this row, or precompute the neighbour as a boolean parameter and test that'
        )
        raise Undecidable(msg)
    if isinstance(node, DimensionPosition):
        values.add(node.position)
    elif isinstance(node, DimensionTablePairComparison):
        if node.op not in ('==', '!='):
            msg = (
                f'{subject} uses {node.op!r}, and this analysis does not decide an inequality between two '
                'columns. Compare them with == or !=, or precompute the comparison as a boolean '
                'parameter and test that'
            )
            raise Undecidable(msg)
    elif isinstance(node, ParameterComparison | DimensionComparison | DimensionTableComparison):
        values.add(node.value)


def _every_atom(
    atoms: Iterable[TypedCondition], through: tuple[Lookup, ...]
) -> Iterator[tuple[TypedCondition, tuple[Lookup, ...]]]:
    """Every atom, and every atom a read through a dimension table holds, with the rows read to reach it."""
    for node in atoms:
        yield node, through
        if isinstance(node, JoinedCondition):
            yield from _every_atom(node.operand.atoms, (*through, Lookup.of(node.columns)))


def _rows_read(node: TypedCondition) -> tuple[str, ...]:
    """The dimension tables whose row *node* reads a column of, and so is false without.

    A dimension table keyed by its dimension has a row at every label, so only a read
    of the view keyed by the members is one.
    """
    match node:
        case DimensionTableComparison(name=name, dims=dims) | DimensionTableDefined(name=name, dims=dims, column=str()):
            return () if name in dims else (name,)
        case DimensionTablePairComparison(name=name, other=other, dims=dims):
            return tuple(table for table in (name, other) if table not in dims)
        case _:
            return ()


def _labels_read(node: TypedCondition) -> tuple[Subject, ...]:
    """The columns whose label *node* compares, and so is false without, beyond the label of its own subject."""
    if isinstance(node, DimensionTablePairComparison):
        return (Subject('table', node.name, node.column), Subject('table', node.other, node.other_column))
    return ()


def _pair_labels(subject: Subject) -> tuple[Subject, ...]:
    """The two labels a comparison of two columns compares, so a cell without either gives it no value."""
    if subject.kind != 'table_pair' or subject.qualifier is None:
        return ()
    (column, other_column), other = subject.group, subject.qualifier
    return (
        Subject('table', subject.name, column, through=subject.through),
        Subject('table', other, other_column, through=subject.through),
    )


def _rows_holding(subject: Subject) -> tuple[Subject, ...]:
    """The rows that hold *subject*'s value, so a cell without one of them gives it none.

    That is each row an ``at`` read through to reach it, and the row of each
    dimension table column it is.
    """
    through = subject.through
    rows = tuple(lookup.reached(through[:depth]) for depth, lookup in enumerate(through))
    if subject.kind == 'table_pair' and subject.qualifier is not None:
        return (
            *rows,
            Subject('table', subject.name, through=through),
            Subject('table', subject.qualifier, through=through),
        )
    if subject.kind == 'table' and subject.qualifier is not None:
        return (*rows, Subject('table', subject.name, through=through))
    return rows


def _has_row(row: Subject, cell: dict[Subject, Cell]) -> bool:
    """Whether *row* is there in *cell*. A row no atom reads as missing is always there."""
    return cell.get(row) is not Special.NULL


def _subject_of(node: TypedCondition) -> Subject:
    match node:
        case ParameterDefined(name=name) | ParameterComparison(name=name):
            return Subject('param', name)
        case VariableDefined(name=name):
            return Subject('variable', name)
        case DimensionComparison(name=name):
            return Subject('dim', name)
        case DimensionPosition(name=name, partition=partition):
            if partition is None:
                return Subject('rank', name)
            return Subject('rank', name, f'{partition.name}[{", ".join(partition.grouped)}]', partition.grouped)
        case DimensionTableDefined(name=name, column=column):
            return Subject('table', name, column)
        case DimensionTableComparison(name=name, column=column):
            return Subject('table', name, column)
        case DimensionTablePairComparison(name=name, column=column, other=other, other_column=other_column):
            (first, first_column), (second, second_column) = sorted([(name, column), (other, other_column)])
            return Subject('table_pair', first, second, (first_column, second_column))
        case ExpressionComparison():
            return Subject('expression', 'a comparison of expressions')
        case CountComparison():
            return Subject('expression', 'a count of the coordinates a condition admits')
        case TranslatedCondition():
            return Subject('expression', 'a condition read at a neighbouring coordinate')
        case JoinedCondition(columns=columns):
            return Lookup.of(columns).reached(())
        case _:
            assert_never(node)


def _cells_for(
    subject: Subject, values: set[_Literal], dtypes: Mapping[str, DeclaredDtype], default: Default | None
) -> list[Cell]:
    """Every region *subject*'s value can sit in — ordinary values first.

    The order is the order [`_witness`][] searches, so a refusal names an
    absent value or an infinity only where nothing plainer is a witness.
    """
    if subject.kind == 'rank':
        return _rank_cells(subject, {int(v) for v in _numbers(values)})
    if subject.kind in ('table_pair', 'variable'):
        return [True, False]
    if subject.kind == 'table' and subject.qualifier is None:
        return [True, Special.NULL]
    dtype = None if subject.kind == 'table' else dtypes.get(subject.name)
    if dtype == 'bool':
        if values:
            msg = f'{subject} has dtype bool and is compared to a literal. Write the bare name, or `not {subject}`'
            raise Undecidable(msg)
        return [True, False, *_no_row_cells(default, set())]
    numeric = _numeric(dtype, values)
    cells: list[Cell]
    if numeric:
        cells = list(_numeric_cells(_numbers(values), discrete=dtype == 'int'))
    elif _dated(values):
        cells = list(_dated_cells({v for v in values if isinstance(v, datetime.date)}))
    else:
        cells = _label_cells(values)
    cells.extend(_absence_cells(subject, default, _numbers(values) if numeric else set(), numeric=numeric))
    return cells


def _absence_cells(subject: Subject, default: Default | None, literals: set[float], *, numeric: bool) -> list[Cell]:
    """The regions where *subject* has no ordinary value.

    A dimension's coordinates have no null. A mapping may give a row no
    label, so a column has one, beside the row itself, which is a subject of
    its own. ``defined``
    excludes an infinity, so a magnitude needs a region where every comparison
    still reads normally and the bare name is false.
    """
    if subject.kind == 'dim':
        return []
    if subject.kind == 'table':
        return [Special.NULL]
    infinities = [Special.NEG_INF, Special.POS_INF] if numeric else []
    return [*_no_row_cells(default, literals), *infinities]


def _no_row_cells(default: Default | None, literals: set[float]) -> list[Cell]:
    """The regions where a parameter has no row: one null, or one per reading of a reading per label a mask tells apart.

    A plain ``missing:`` keeps the one null, which a comparison reads as its
    value. Of a reading per label, ``refused`` adds no cell, since the data
    has that row, and ``absent`` is the null. A value is a [`NoRow`][] cell,
    one per region of *literals*, since two values in one region compare
    alike. A ``bool`` value reads as the cell of that value, and with no
    literal a value reads only as no row, which the null is.
    """
    if not isinstance(default, tuple):
        return [Special.NULL]
    regions: dict[tuple[int, ...], float] = {}
    for reading in default:
        if not isinstance(reading, str | bool):
            regions.setdefault(tuple((reading > x) - (reading < x) for x in sorted(literals)), reading)
    null: list[Cell] = [Special.NULL] if 'absent' in default or (regions and not literals) else []
    return [*null, *(NoRow(reading) for reading in regions.values())] if literals else null


def _no_row(cell: Cell) -> bool:
    return cell is Special.NULL or isinstance(cell, NoRow)


def _numeric(dtype: DeclaredDtype | None, literals: set[_Literal]) -> bool:
    """Is this subject a magnitude? The entry says so where it is known."""
    if dtype is not None:
        return dtype in ('float', 'int')
    return bool(literals) and all(isinstance(value, int | float) and not isinstance(value, bool) for value in literals)


def _dated(literals: set[_Literal]) -> bool:
    return bool(literals) and all(isinstance(value, datetime.date) for value in literals)


def _numbers(literals: set[_Literal]) -> set[float]:
    """The literals of a magnitude, as the numbers the dtype rules guarantee they are."""
    numbers = {float(value) for value in literals if isinstance(value, int | float)}
    assert len(numbers) == len(literals), 'a label or a date reached a magnitude; the dtype rules keep them apart'
    return numbers


def _numeric_cells(literals: set[float], *, discrete: bool) -> list[float]:
    """Each number, and one representative of the gap on either side of it.

    An ``int`` subject has a value between two literals only where the gap is
    wider than one.
    """
    if not literals:
        return [0.0]
    values = sorted(literals)
    cells = [values[0] - 1.0]
    for value, following in itertools.zip_longest(values, values[1:]):
        cells.append(value)
        if following is None:
            continue
        if not discrete:
            cells.append((value + following) / 2.0)
        elif following - value > 1.0:
            cells.append(value + 1.0)
    cells.append(values[-1] + 1.0)
    return cells


def _dated_cells(literals: set[datetime.date]) -> list[datetime.date]:
    """Each date, and one representative of the gap on either side of it.

    A date steps by a day and a datetime by a second, and there is a value
    between two literals only where the gap is wider than one step.
    """
    values = sorted(literals)
    step = datetime.timedelta(seconds=1) if isinstance(values[0], datetime.datetime) else datetime.timedelta(days=1)
    cells = [values[0] - step]
    for value, following in itertools.zip_longest(values, values[1:]):
        cells.append(value)
        if following is not None and following - value > step:
            cells.append(value + step)
    cells.append(values[-1] + step)
    return cells


def _label_cells(literals: set[_Literal]) -> list[Cell]:
    """Every named label, and one standing for all the labels not named."""
    return [*sorted(literals, key=str), Special.OTHER]


def _rank_cells(subject: Subject, positions_seen: set[int]) -> list[Cell]:
    """Representative ranks, counted from one end — the front, or the back.

    ``position(dim) == 0`` and ``position(dim) == -1`` are the same row on a
    one-member axis, and a file never says how many members an axis has: its
    coordinates are data. So the two frames cannot be told apart, and a pair
    mixing them is refused with the one rewrite left — split at one end.

    Within one frame the cells are its own mirror image: counting from the
    front the open end is *after* the last position named, counting from the
    back it is *before* the first, since nothing follows -1.
    """
    positions = sorted(positions_seen)
    if positions and positions[0] < 0 <= positions[-1]:
        within = f' within each {subject.qualifier} group' if subject.qualifier else ''
        msg = (
            f'{subject.name} is split at positions counted from both ends{within} '
            f'({", ".join(str(position) for position in positions)}), which name the same row when it '
            f'has one member. Count from one end only'
        )
        raise Undecidable(msg)
    if not positions:
        return [0]
    cells: list[Cell] = []
    if positions[0] != 0:
        cells.append(positions[0] - 1)
    for position, following in itertools.zip_longest(positions, positions[1:]):
        cells.append(position)
        if following is not None and following - position > 1:
            cells.append(position + 1)
    if positions[-1] != -1:
        # nothing follows -1, so the open end is only ever after the last position counted from the front
        cells.append(positions[-1] + 1)
    return cells


def _clause(subject: Subject, value: Cell, *, named: bool = True) -> str:
    """*subject* in one cell, in words. A null cell says the data has no row or label, never a ``missing:`` reading's name.

    A column compared against no literal has only the cells "a label" and
    "none", so where *named* is false its label is not "anything else" but
    simply there.
    """
    label = subject.kind == 'table' and subject.qualifier is not None
    if value is Special.NULL:
        if subject.kind == 'expression':
            return f'{subject} has no value'
        return f'{subject} has no label' if label else f'{subject} has no row'
    if label and value is Special.OTHER and not named:
        return f'{subject} has a label'
    if isinstance(value, NoRow):
        return f'{subject} has no row and reads {value.reading!r}'
    if subject.kind == 'table' and subject.qualifier is None:
        return f'{subject} has a row'
    return f'{subject} is {_shown(subject, value)}'


def _shown(subject: Subject, value: Cell) -> str:
    if subject.kind == 'rank':
        return str(value)
    if subject.kind == 'table_pair':
        return 'equal' if value else 'different'
    if isinstance(value, Special):
        return 'anything else' if value is Special.OTHER else value.value
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return f'{value!r}'


# ---------------------------------------------------------------------------
# evaluating a mask on one cell
# ---------------------------------------------------------------------------


def _evaluate(node: Condition, cell: dict[Subject, Cell], grid: _Grid, through: tuple[Lookup, ...] = ()) -> bool | None:
    """Is *node* true in this cell, read at the label *through* reaches? ``None`` where the subjects *cell* leaves out decide it."""
    if isinstance(node, TypedCondition):
        return _atom(node, cell, grid, through)
    match node:
        case BooleanLiteral(value=value):
            return value
        case Not(operand=operand):
            value = _evaluate(operand, cell, grid, through)
            return None if value is None else not value
        case And(left=left, right=right):
            if (first := _evaluate(left, cell, grid, through)) is False:
                return False
            if (second := _evaluate(right, cell, grid, through)) is False:
                return False
            return True if first and second else None
        case Or(left=left, right=right):
            if (first := _evaluate(left, cell, grid, through)) is True:
                return True
            if (second := _evaluate(right, cell, grid, through)) is True:
                return True
            return False if first is False and second is False else None
        case ConditionReference(body=body):
            return _evaluate(body, cell, grid, through)
        case _:
            assert_never(node)


def _atom(node: TypedCondition, cell: dict[Subject, Cell], grid: _Grid, through: tuple[Lookup, ...]) -> bool | None:
    rows = [cell.get(Subject('table', table, through=through)) for table in _rows_read(node)]
    labels = [cell.get(replace(label, through=through)) for label in _labels_read(node)]
    if Special.NULL in rows or Special.NULL in labels:
        return False
    subject = grid.subjects[through, id(node)]
    if None in rows or None in labels or subject not in cell:
        return None
    value = _read(node, cell[subject], grid)
    match node:
        case JoinedCondition(operand=operand, columns=columns):
            return value is not Special.NULL and _evaluate(operand.root, cell, grid, (*through, Lookup.of(columns)))
        case ParameterDefined() | DimensionTableDefined():
            if isinstance(value, bool):
                return value
            return value not in (Special.NULL, Special.POS_INF, Special.NEG_INF)
        case VariableDefined():
            return bool(value)
        case DimensionTablePairComparison(op=op):
            return bool(value) if op == '==' else not value
        case ExpressionComparison():
            msg = 'a comparison of expressions is refused as undecidable before any cell is read'
            raise AssertionError(msg)
        case CountComparison() | TranslatedCondition():
            msg = 'a condition read as a count or at a neighbour is refused as undecidable before any cell is read'
            raise AssertionError(msg)
        case DimensionPosition(op=op, position=position):
            return _compare(value, op, position)
        case ParameterComparison(op=op, value=literal) | DimensionTableComparison(op=op, value=literal):
            if value is Special.NULL:
                return False
            return _compare(value, op, literal)
        case DimensionComparison(op=op, value=literal):
            return _compare(value, op, literal)
        case _:
            assert_never(node)


def _read(node: TypedCondition, value: Cell, grid: _Grid) -> Cell:
    """What *node* reads in a cell where its parameter has no row: in a comparison, the value ``missing:`` names.

    A bare name keeps the null. A numeric one asks whether the data has a row.
    A ``bool`` one reads that value there, and the cell holding that value is
    already in the grid, so the null cell adds no witness either way. A
    [`NoRow`][] cell holds its own reading, and the null of a reading per
    label is ``absent``.
    """
    if isinstance(value, NoRow):
        return value.reading if isinstance(node, ParameterComparison) else Special.NULL
    if value is Special.NULL and isinstance(node, ParameterComparison):
        default = grid.defaults.get(node.name)
        if default is not None and not isinstance(default, tuple):
            return default
    return value


def _compare(value: Cell, op: ComparisonOperator, literal: _Literal) -> bool:
    """One atom's truth in one cell. Both sides are already this cell's frame.

    A label none of the masks names meets only == and !=, because the loader
    refuses an inequality on a ``str``.

    Raises:
        AssertionError: The cell and the literal are of different kinds, which
            the dtype rules keep apart before a mask is proved.
    """
    if isinstance(value, Special):
        if value is Special.OTHER:
            return op == '!='
        value = math.inf if value is Special.POS_INF else -math.inf
    if isinstance(value, int | float) and isinstance(literal, int | float):
        return _ordered(float(value), op, float(literal))
    if isinstance(value, str) and isinstance(literal, str):
        return _ordered(value, op, literal)
    if isinstance(value, datetime.date) and isinstance(literal, datetime.date):
        return _ordered(value, op, literal)
    msg = f'{value!r} is compared with {literal!r}, and the two are of different kinds'
    raise AssertionError(msg)


def _ordered[T: (float, str, datetime.date)](left: T, op: ComparisonOperator, right: T) -> bool:
    """One comparison between two values of one kind — the kinds a literal comes in."""
    match op:
        case '==':
            return left == right
        case '!=':
            return left != right
        case '<':
            return left < right
        case '<=':
            return left <= right
        case '>':
            return left > right
        case '>=':
            return left >= right

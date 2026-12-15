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
from typing import TYPE_CHECKING, Literal, NoReturn, cast

from mathspec._messages import listed
from mathspec.program import (
    And,
    Column,
    Comparison,
    Constant,
    Count,
    Defined,
    ExpressionReference,
    Join,
    Label,
    Mask,
    Negate,
    Not,
    Or,
    ParameterReference,
    Position,
    Translate,
    VariableReference,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from mathspec.program import (
        ComparisonOperator,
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
    cases: Mapping[str, Expression],
    dtypes: Mapping[str, DeclaredDtype],
    defaults: Mapping[str, Default],
) -> Iterator[str]:
    """One refusal per pair of cases that could both claim a coordinate.

    Args:
        cases: The ``when`` of every case but ``otherwise``, which claims what
            the rest leave, keyed by the case's name.
        dtypes: The declared dtype of every name a mask compares against.
        defaults: The value a missing row reads as, for every parameter whose
            ``missing:`` names one, and every reading of a reading per label.

    Yields:
        A sentence per pair, naming both cases and a coordinate they both
        claim or what stopped the pair being decided. A pair over the budget
        names the rewrite: the readings of a missing row, where only they put
        it over.
    """
    for (first, left), (second, right) in itertools.combinations(cases.items(), 2):
        try:
            masks = (Mask(left), Mask(right))
            grid = _Cells.of(masks, dtypes, defaults)
            _check_cell_count(grid)
            cell = _first_cell(masks, grid)
            witness = None if cell is None else grid.witness(cell)
        except Undecidable as exc:
            yield (f"cases '{first}' and '{second}' cannot be told apart before the data arrives: {exc}.")
            continue
        if witness is not None:
            yield (
                f"cases '{first}' and '{second}' both claim the value where {witness}. "
                f'Narrow one of the two `when:` strings by the negation of the other, or drop the wider one '
                f'and let `otherwise:` cover that region.'
            )


def _check_cell_count(grid: _Cells) -> None:
    """Refuse a pair over the budget, naming the rewrite: the readings of a missing row, where only they put it over."""
    if grid.size <= CELL_BUDGET:
        return
    head = f'{grid.size} regions to check exceeds the budget of {CELL_BUDGET}'
    readings = {
        s: n
        for s, cells in grid.domains.items()
        if (n := sum(c is Special.NULL or isinstance(c, NoRow) for c in cells)) > 1
    }
    plain = math.prod(len(cells) - readings.get(s, 1) + 1 for s, cells in grid.domains.items())
    if plain > CELL_BUDGET:
        raise Undecidable(f'{head}. Split this into fewer, wider cases, or into named expressions of its own')
    raise Undecidable(
        f'{head}, because a missing row of {listed(sorted({s.name for s in readings}))} reads as one of '
        f'several values. Give fewer distinct values under fill: and otherwise:, or split the cases by '
        f'the label that sets the value'
    )


def _first_cell(masks: tuple[Mask, Mask], grid: _Cells) -> dict[Subject, Cell] | None:
    """The first cell in product order where both masks hold, or ``None``.

    Fixes one subject at a time and drops a branch once either mask is false on
    the subjects fixed so far, since it is false in every cell below.
    """
    subjects = list(grid.domains)
    cell: dict[Subject, Cell] = {}

    def below(depth: int) -> dict[Subject, Cell] | None:
        if depth == len(subjects):
            return dict(cell)
        subject = subjects[depth]
        for value in grid.domains[subject]:
            cell[subject] = value
            if all(_holds_in(mask.root, cell, grid) is not False for mask in masks):
                found = below(depth + 1)
                if found is not None:
                    return found
        del cell[subject]
        return None

    return below(0)


# ---------------------------------------------------------------------------
# cells
# ---------------------------------------------------------------------------


class Special(Enum):
    """Values a cell can hold that are not values of the subject's own type."""

    NULL = 'null'
    OTHER = 'other'


@dataclass(frozen=True)
class NoRow:
    """A cell where a parameter with a reading per label has no row, and the row reads as *reading*."""

    reading: float


Cell = float | str | bool | int | datetime.date | Special | NoRow

_Literal = float | str | datetime.date


@dataclass(frozen=True)
class Subject:
    """What an atom talks about, the key its cells are built for.

    ``kind`` separates the namespaces that could collide: a dimension's
    coordinates and its rank, the rank split by its ``within=`` columns, and a
    dimension table split by the column it reads, its own subject being whether
    it has a row. ``through`` is the rows an ``at`` read through, outermost first.
    """

    kind: Literal['param', 'expression', 'dim', 'rank', 'table', 'table_pair', 'variable']
    name: str
    qualifier: str | None = None
    group: tuple[str, ...] = ()
    through: tuple[Lookup, ...] = ()

    def __str__(self) -> str:
        if self.kind == 'rank':
            within = f' within {self.qualifier}' if self.qualifier else ''
            bare = f'the position of {self.name}{within}'
        elif self.kind == 'table_pair':
            column, other_column = self.group
            bare = f'{self.name}[{column}] vs {self.qualifier}[{other_column}]'
        elif self.kind == 'table' and self.qualifier:
            bare = f'{self.name}[{self.qualifier}]'
        else:
            bare = self.name
        return bare + ''.join(f' through {lookup}' for lookup in reversed(self.through))


@dataclass(frozen=True)
class Lookup:
    """One ``at(<condition>, by=dimension[columns])``, kept to what decides the label it reaches.

    A coordinate reads one row, so two reads naming the same table and columns
    reach the same label.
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
class _Cells:
    """The cells to check, and what reading an atom on one of them needs.

    ``subjects`` is keyed by ``id(node)``, since condition nodes are unhashable,
    with the rows read to reach the node; the memo is valid while the masks live.
    """

    domains: dict[Subject, list[Cell]]
    subjects: dict[tuple[tuple[Lookup, ...], int], Subject]
    defaults: Mapping[str, Default]

    @classmethod
    def of(cls, masks: Iterable[Mask], dtypes: Mapping[str, DeclaredDtype], defaults: Mapping[str, Default]) -> _Cells:
        values: dict[Subject, set[_Literal]] = {}
        subjects: dict[tuple[tuple[Lookup, ...], int], Subject] = {}
        for mask in masks:
            for node, through in _atoms(mask.atoms, ()):
                for table in _rows_read(node):
                    values.setdefault(Subject('table', table, through=through), set())
                for label in _labels_read(node):
                    values.setdefault(replace(label, through=through), set())
                subject = replace(_subject_of(node), through=through)
                subjects[through, id(node)] = subject
                _read_atom(node, subject, values.setdefault(subject, set()))
        domains = {
            s: _cells_for(s, seen, dtypes, defaults.get(s.name) if s.kind == 'param' else None)
            for s, seen in values.items()
        }
        return cls(domains, subjects, defaults)

    @property
    def size(self) -> int:
        return math.prod(len(cells) for cells in self.domains.values())

    def witness(self, cell: dict[Subject, Cell]) -> str:
        """*cell* in words. A column names a value only where its row and its labels exist, and a value says the row exists."""
        shown = _shown_subjects(cell)
        read = {row for subject in shown for row in _rows_of(subject)}
        paired = {label for subject in shown for label in _pair_labels(subject)}
        return ', '.join(
            _subject_text(subject, cell[subject], named=not self._unnamed(subject))
            for subject in shown
            if subject not in read and not (subject in paired and self._unnamed(subject))
        )

    def _unnamed(self, subject: Subject) -> bool:
        """Whether *subject* is a column no literal names, so its cells are only "a label" and "none"."""
        return self.domains[subject] == [Special.OTHER, Special.NULL]


def _shown_subjects(cell: dict[Subject, Cell]) -> list[Subject]:
    """The subjects of *cell* whose rows and labels exist, the only ones a value can be named for."""
    return [
        subject
        for subject in cell
        if all(cell.get(row) is not Special.NULL for row in _rows_of(subject))
        and all(cell.get(label) is not Special.NULL for label in _pair_labels(subject))
    ]


def _check_expression_comparison(node: Comparison) -> NoReturn:
    """Refuse a comparison of expressions; one with a literal first, a sign folded into it, is named as the swap."""
    left, right = node.left, node.right
    match left:
        case Constant(value=float() | int() as value):
            number = float(value)
        case Negate(operand=Constant(value=float() | int() as value)):
            number = -float(value)
        case _:
            number = None
    if number is not None and isinstance(right, ParameterReference):
        flipped = {'<': '>', '>': '<', '<=': '>=', '>=': '<='}.get(node.op, node.op)
        msg = (
            f'the literal is on the left, where a comparison reads as arithmetic. Write the same test '
            f'the other way round, {right.name} {flipped} {int(number) if number.is_integer() else number}'
        )
        raise Undecidable(msg)
    msg = (
        'it compares expressions, whose values only the data decides. Compare one parameter against a '
        'literal, or precompute the test as a boolean parameter and test that'
    )
    raise Undecidable(msg)


def _read_atom(node: Expression, subject: Subject, values: set[_Literal]) -> None:
    """Record what *node* says about its subject: a position, or a literal; a rank admits every comparator."""
    match node:
        case Comparison(left=Count()):
            msg = (
                'it counts the coordinates a condition admits, which only the data decides. Test a parameter '
                'against a literal, or precompute the count as a parameter and test that'
            )
            raise Undecidable(msg)
        case Translate():
            msg = (
                'it reads a condition at a neighbouring coordinate, which only the data decides. '
                'Test this row, or precompute the neighbour as a boolean parameter and test that'
            )
            raise Undecidable(msg)
        case Comparison(left=Label(column=Column()), right=Label()):
            if node.op not in ('==', '!='):
                msg = (
                    f'{subject} uses {node.op!r}, and this analysis does not decide an inequality between two '
                    'columns. Compare them with == or !=, or precompute the comparison as a boolean '
                    'parameter and test that'
                )
                raise Undecidable(msg)
        case Comparison(left=ParameterReference() | Label() | Position(), right=Constant(value=value)):
            values.add(cast('_Literal', value))
        case Comparison():
            _check_expression_comparison(node)


def _atoms(atoms: Iterable[Expression], through: tuple[Lookup, ...]) -> Iterator[tuple[Expression, tuple[Lookup, ...]]]:
    """Every atom, and every atom a read through a dimension table holds, with the rows read to reach it."""
    for node in atoms:
        yield node, through
        if isinstance(node, Join):
            yield from _atoms(Mask(node.operand).atoms, (*through, Lookup.of(node.columns)))


def _rows_read(node: Expression) -> tuple[str, ...]:
    """The dimension tables whose row *node* reads a column of, and so is false without: only a members-keyed view."""
    match node:
        case (
            Comparison(left=Label(column=Column() as column, dims=dims) as label, right=Constant())
            | Defined(operand=Label(column=Column() as column, dims=dims) as label)
        ) if not label.tests_tuples:
            return () if column.table in dims else (column.table,)
        case Comparison(left=Label(column=Column() as column), right=Label(column=Column() as other)):
            return tuple(table for table in (column.table, other.table) if table not in node.dims)
        case _:
            return ()


def _labels_read(node: Expression) -> tuple[Subject, ...]:
    """The columns whose label *node* compares, and so is false without, beyond the label of its own subject."""
    match node:
        case Comparison(left=Label(column=Column() as column), right=Label(column=Column() as other)):
            return (Subject('table', column.table, column.name), Subject('table', other.table, other.name))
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


def _rows_of(subject: Subject) -> tuple[Subject, ...]:
    """The rows that hold *subject*'s value: each row an ``at`` read through, and the row of each table column it is."""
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


def _subject_of(node: Expression) -> Subject:
    match node:
        case ParameterReference(name=name) | Defined(operand=ParameterReference(name=name)):
            return Subject('param', name)
        case Comparison(left=ParameterReference(name=name), right=Constant()):
            return Subject('param', name)
        case Defined(operand=VariableReference(name=name)):
            return Subject('variable', name)
        case Comparison(left=Label(column=None, dimension=name), right=Constant()):
            return Subject('dim', name)
        case Comparison(left=Position(dimension=name, partition=partition), right=Constant()):
            if partition is None:
                return Subject('rank', name)
            return Subject('rank', name, f'{partition.name}[{", ".join(partition.grouped)}]', partition.grouped)
        case Defined(operand=Label(column=Column() as column) as label):
            return Subject('table', column.table, None if label.tests_tuples else column.name)
        case Comparison(left=Label(column=Column() as column), right=Constant()):
            return Subject('table', column.table, column.name)
        case Comparison(left=Label(column=Column() as column), right=Label(column=Column() as other)):
            (first, first_column), (second, second_column) = sorted(
                [(column.table, column.name), (other.table, other.name)]
            )
            return Subject('table_pair', first, second, (first_column, second_column))
        case Comparison(left=Count()):
            return Subject('expression', 'a count of the coordinates a condition admits')
        case Comparison():
            return Subject('expression', 'a comparison of expressions')
        case Translate():
            return Subject('expression', 'a condition read at a neighbouring coordinate')
        case Join(columns=columns):
            return Lookup.of(columns).reached(())
    msg = f'{node!r} is no atom of a condition'
    raise AssertionError(msg)


def _cells_for(
    subject: Subject, values: set[_Literal], dtypes: Mapping[str, DeclaredDtype], default: Default | None
) -> list[Cell]:
    """Every region *subject*'s value can sit in, ordinary values first, so a refusal names an absent value last.

    A column's missing label is a region, a coordinate's never is.
    """
    if subject.kind == 'rank':
        return _position_cells(subject, {int(v) for v in _literal_values(values)})
    if subject.kind in ('table_pair', 'variable'):
        return [True, False]
    if subject.kind == 'table' and subject.qualifier is None:
        return [True, Special.NULL]
    dtype = None if subject.kind == 'table' else dtypes.get(subject.name)
    numeric = _numeric(dtype, values)
    if dtype == 'bool':
        if values:
            msg = f'{subject} has dtype bool and is compared to a literal. Write the bare name, or `not {subject}`'
            raise Undecidable(msg)
        return [True, False, *_no_row_cells(default, set())]
    cells = _value_cells(values, dtype, numeric=numeric)
    if subject.kind == 'table':
        cells.append(Special.NULL)
    elif subject.kind != 'dim':
        cells.extend(_no_row_cells(default, _literal_values(values) if numeric else set()))
    return cells


def _value_cells(values: set[_Literal], dtype: DeclaredDtype | None, *, numeric: bool) -> list[Cell]:
    """The regions a value sits in: around each number, around each date, or each label and every other one."""
    if numeric:
        return list(_numeric_cells(_literal_values(values), discrete=dtype == 'int'))
    if values and all(isinstance(value, datetime.date) for value in values):
        return list(_dated_cells({v for v in values if isinstance(v, datetime.date)}))
    return [*sorted(values, key=str), Special.OTHER]


def _no_row_cells(default: Default | None, literals: set[float]) -> list[Cell]:
    """The regions where a parameter has no row: one null, or one per reading of a reading per label a mask tells apart.

    ``refused`` adds no cell, ``absent`` is the null, and a value is a
    [`NoRow`][] cell per region of *literals*, since two values in one region
    compare alike.
    """
    if not isinstance(default, tuple):
        return [Special.NULL]
    regions: dict[tuple[int, ...], float] = {}
    for reading in default:
        if not isinstance(reading, str | bool):
            regions.setdefault(tuple((reading > x) - (reading < x) for x in sorted(literals)), reading)
    null: list[Cell] = [Special.NULL] if 'absent' in default or (regions and not literals) else []
    return [*null, *(NoRow(reading) for reading in regions.values())] if literals else null


def _literal_values(literals: set[_Literal]) -> set[float]:
    """The literals of a magnitude, as the numbers the dtype rules guarantee they are."""
    numbers = {float(value) for value in literals if isinstance(value, int | float)}
    assert len(numbers) == len(literals), 'a label or a date reached a magnitude; the dtype rules keep them apart'
    return numbers


def _numeric(dtype: DeclaredDtype | None, literals: set[_Literal]) -> bool:
    """Is this subject a magnitude? The entry says so where it is known."""
    if dtype is not None:
        return dtype in ('float', 'int')
    return bool(literals) and all(isinstance(value, int | float) and not isinstance(value, bool) for value in literals)


def _numeric_cells(literals: set[float], *, discrete: bool) -> list[float]:
    """Each number, and one representative of the gap on either side of it, where an ``int`` gap has room."""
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
    """Each date, and one representative of the gap on either side of it, a date stepping by a day and a datetime by a second."""
    values = sorted(literals)
    step = datetime.timedelta(seconds=1) if isinstance(values[0], datetime.datetime) else datetime.timedelta(days=1)
    cells = [values[0] - step]
    for value, following in itertools.zip_longest(values, values[1:]):
        cells.append(value)
        if following is not None and following - value > step:
            cells.append(value + step)
    cells.append(values[-1] + step)
    return cells


def _position_cells(subject: Subject, positions_seen: set[int]) -> list[Cell]:
    """Representative ranks, counted from one end, the front or the back.

    A file never says how many members an axis has, so ``position(d) == 0``
    and ``== -1`` may be one row, and a pair mixing the two ends is refused.
    """
    positions = sorted(positions_seen)
    _check_positions(subject, positions)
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


def _check_positions(subject: Subject, positions: list[int]) -> None:
    """Refuse positions counted from both ends, which name the same row when the axis has one member."""
    if positions and positions[0] < 0 <= positions[-1]:
        within = f' within each {subject.qualifier} group' if subject.qualifier else ''
        msg = (
            f'{subject.name} is split at positions counted from both ends{within} '
            f'({", ".join(str(position) for position in positions)}), which name the same row when it '
            f'has one member. Count from one end only'
        )
        raise Undecidable(msg)


def _subject_text(subject: Subject, value: Cell, *, named: bool = True) -> str:
    """*subject* in one cell, in words; a null cell says the data has no row or label."""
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
    return f'{subject} is {_value_text(subject, value)}'


def _value_text(subject: Subject, value: Cell) -> str:
    """The value of *subject* in one cell, as a refusal names it."""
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


def _holds_in(
    node: Expression, cell: dict[Subject, Cell], grid: _Cells, through: tuple[Lookup, ...] = ()
) -> bool | None:
    """Is *node* true in this cell, read at the label *through* reaches? ``None`` where the subjects *cell* leaves out decide it."""
    match node:
        case Constant(value=bool() as value):
            return value
        case Not(operand=operand):
            value = _holds_in(operand, cell, grid, through)
            return None if value is None else not value
        case And() | Or():
            return _connective_holds(node, cell, grid, through)
        case ExpressionReference(body=body):
            return _holds_in(body, cell, grid, through)
    return _atom(node, cell, grid, through)


def _connective_holds(
    node: And | Or, cell: dict[Subject, Cell], grid: _Cells, through: tuple[Lookup, ...]
) -> bool | None:
    """An ``AND`` false where a side is false, an ``OR`` true where a side is true, the right side read only if needed."""
    decides = isinstance(node, Or)
    if (first := _holds_in(node.left, cell, grid, through)) is decides:
        return decides
    if (second := _holds_in(node.right, cell, grid, through)) is decides:
        return decides
    return (not decides) if first is (not decides) and second is (not decides) else None


def _atom(node: Expression, cell: dict[Subject, Cell], grid: _Cells, through: tuple[Lookup, ...]) -> bool | None:
    """*node*'s truth in *cell*: false without a row or a label it reads, and a joined condition reads on through its lookup."""
    rows = [cell.get(Subject('table', table, through=through)) for table in _rows_read(node)]
    labels = [cell.get(replace(label, through=through)) for label in _labels_read(node)]
    if Special.NULL in rows or Special.NULL in labels:
        return False
    subject = grid.subjects[through, id(node)]
    if None in rows or None in labels or subject not in cell:
        return None
    return _value_holds(node, _read(node, cell[subject], grid), cell, grid, through)


def _value_holds(
    node: Expression, value: Cell, cell: dict[Subject, Cell], grid: _Cells, through: tuple[Lookup, ...]
) -> bool | None:
    """*node*'s truth where its subject reads *value*."""
    match node:
        case Join(operand=operand, columns=columns):
            return value is not Special.NULL and _holds_in(operand, cell, grid, (*through, Lookup.of(columns)))
        case ParameterReference() | Defined(operand=ParameterReference() | Label()):
            return value if isinstance(value, bool) else value is not Special.NULL
        case Defined(operand=VariableReference()):
            return bool(value)
        case Comparison(left=Label(column=Column()), op=op, right=Label()):
            return bool(value) if op == '==' else not value
        case Comparison(left=Position() | Label(column=None), op=op, right=Constant(value=literal)):
            return _comparison_holds(value, op, cast('_Literal', literal))
        case Comparison(left=ParameterReference() | Label(), op=op, right=Constant(value=literal)):
            return value is not Special.NULL and _comparison_holds(value, op, cast('_Literal', literal))
    msg = 'a comparison of expressions, a count or a neighbour is refused as undecidable before any cell is read'
    raise AssertionError(msg)


def _read(node: Expression, value: Cell, grid: _Cells) -> Cell:
    """What *node* reads in a cell where its parameter has no row: in a comparison, the value ``missing:`` names."""
    if not (isinstance(node, Comparison) and isinstance(node.left, ParameterReference)):
        return Special.NULL if isinstance(value, NoRow) else value
    if isinstance(value, NoRow):
        return value.reading
    default = grid.defaults.get(node.left.name)
    if value is Special.NULL and default is not None and not isinstance(default, tuple):
        return default
    return value


def _comparison_holds(value: Cell, op: ComparisonOperator, literal: _Literal) -> bool:
    """One atom's truth in one cell, both sides in this cell's frame; an unnamed label meets only == and !=."""
    if value is Special.OTHER:
        return op == '!='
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

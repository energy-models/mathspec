# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""What the exclusivity check proves apart, what it refuses, and what it will not decide.

A pair it cannot decide is refused exactly as an overlapping one is, so a test
asserting "there is a refusal" has not said which of the two happened. Every
test here matches the sentence.
"""

from __future__ import annotations

import itertools
import operator
import random
from typing import TYPE_CHECKING, Any, ClassVar

import pytest

from mathspec._exclusivity import CELL_BUDGET, NoRow, Special, Subject, _Cells, _holds_in, overlapping
from mathspec._resolution import Namespace, resolve_condition_text
from mathspec._validation import to_spec
from mathspec.program import (
    And,
    Column,
    Comparison,
    Constant,
    Defined,
    ExpressionReference,
    Join,
    Label,
    Mask,
    Not,
    Or,
    ParameterReference,
)
from tests.fixtures import varied

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mathspec.program import Expression
    from mathspec.spec import Spec

#: A storage model carrying one atom of every kind a `when` can be built from.
#: Every axis takes its coordinates from data, so nothing here sizes one.
STORAGE: dict[str, Any] = {
    'dimensions': {
        'snapshot': {'dtype': 'int', 'ordered': True},
        'storage': {'ordered': True},
        'period': {'dtype': 'int'},
    },
    'mappings': {'snapshot': {'period': {'dim': 'period'}}},
    'parameters': {
        'cyclic': {'dims': ['storage'], 'dtype': 'bool'},
        'committable': {'dims': ['storage'], 'dtype': 'bool'},
        'kind': {'dims': ['storage'], 'dtype': 'str', 'missing': 'absent'},
        'soc_initial': {'dims': ['storage']},
        'capacity': {'dims': ['storage']},
        'age': {'dims': ['storage'], 'dtype': 'int'},
    },
    'variables': {'soc': {'dims': ['snapshot', 'storage']}},
    'constraints': {'balance': {'dims': ['snapshot', 'storage'], 'expression': 'soc == 1'}},
}


#: A line has a label at each end, or none, and each comparison on an end reads that one label.
END = {'dim': 'bus', 'missing': 'absent'}
NETWORK: dict[str, Any] = {
    'dimensions': {'line': {}, 'bus': {}},
    'mappings': {'line': {'bus0': END, 'bus1': END}},
    'variables': {'flow': {'dims': ['line']}},
    'constraints': {'c': {'dims': ['line'], 'expression': 'flow >= 0'}},
}

#: The same network with a third end, so two pairs of columns can share one.
THREE_ENDS: dict[str, Any] = varied(NETWORK, **{'mappings.line.bus2': END})

#: A unit reads `kind` at its technology, through `tech` or through `backup`, and a
#: technology reads it at its parent through `parent`, so one read can sit inside another.
#: `is_a` is one condition a case can test at a technology and read through a mapping.
SOME_TECH = {'dim': 'tech', 'missing': 'absent'}
FLEET: dict[str, Any] = {
    'dimensions': {'unit': {}, 'tech': {}},
    'conditions': {'is_a': {'condition': "kind == 'a'"}},
    'mappings': {
        'unit': {'tech': SOME_TECH, 'backup': SOME_TECH},
        'tech': {'parent': SOME_TECH},
    },
    'parameters': {'kind': {'dims': ['tech'], 'dtype': 'str', 'missing': 'absent'}, 'cap': {'dims': ['unit']}},
    'variables': {'p': {'dims': ['unit']}},
    'constraints': {'c': {'dims': ['unit'], 'expression': 'p >= 0'}},
}


@pytest.fixture(scope='module')
def spec() -> Spec:
    return to_spec(STORAGE)


def refusals(spec: Spec, cases: dict[str, str]) -> list[str]:
    """Resolve each case's `when` against *spec*, then decide every pair."""
    namespace = Namespace(spec)
    return list(
        overlapping(
            {name: _mask(when, namespace, name) for name, when in cases.items()},
            namespace.dtypes,
            namespace.defaults,
        )
    )


def _mask(text: str, namespace: Namespace, name: str) -> Expression:
    """Resolved but not folded, which is the shape a case's `when` reaches the prover in."""
    errors: list[str] = []
    mask = resolve_condition_text(text, namespace, f"case '{name}'", errors)
    assert not errors, errors
    assert mask is not None
    return mask


_Table = dict[tuple[str, ...], Any]

_OPERATORS = {'==': operator.eq, '!=': operator.ne}


def _fleets() -> Iterator[tuple[dict[str, str], dict[str, _Table]]]:
    """Every coordinate of one unit in every fleet over t1 and t2: each label there or not, each kind a, b, c or absent."""
    techs = ('t1', 't2')
    targets = [*techs, None]
    for own, mine, backup, parents, kinds in itertools.product(
        techs,
        targets,
        targets,
        itertools.product(targets, repeat=2),
        itertools.product(['a', 'b', 'c', None], repeat=2),
    ):
        data = {
            'unit': {('u',): {'tech': mine, 'backup': backup}},
            'tech': {(tech,): {'parent': parent} for tech, parent in zip(techs, parents, strict=True)},
            'kind': {(tech,): kind for tech, kind in zip(techs, kinds, strict=True) if kind},
        }
        yield {'unit': 'u', 'tech': own}, data


def _holds(node: Expression, at: dict[str, str], data: dict[str, _Table]) -> bool:
    """Whether *node* holds at the coordinate *at*, read off *data* without the prover."""
    match node:
        case Not(operand=operand):
            return not _holds(operand, at, data)
        case And(left=left, right=right):
            return _holds(left, at, data) and _holds(right, at, data)
        case Or(left=left, right=right):
            return _holds(left, at, data) or _holds(right, at, data)
        case ExpressionReference(body=body):
            return _holds(body, at, data)
        case Defined(operand=ParameterReference(name=name, dims=dims)):
            return _key(at, dims) in data[name]
        case Defined(operand=Label(column=Column(table=name, name=column), dims=dims)):
            return data[name][_key(at, dims)][column] is not None
        case Comparison(left=ParameterReference(name=name, dims=dims), op=op, right=Constant(value=value)):
            read = data[name].get(_key(at, dims))
            return read is not None and _OPERATORS[op](read, value)
        case Comparison(
            left=Label(column=Column(table=name, name=column), dims=dims), op=op, right=Constant(value=value)
        ):
            label = data[name][_key(at, dims)][column]
            return label is not None and _OPERATORS[op](label, value)
        case Comparison(left=Label(column=None, dimension=name), op=op, right=Constant(value=value)):
            return _OPERATORS[op](at[name], value)
        case Join(operand=operand, columns=columns):
            row = data[columns.name][_key(at, tuple(columns.dim(role) for role in columns.table.key))]
            if None in (row[role] for role in columns.dropped):
                return False
            return _holds(operand, at | {columns.dim(role): row[role] for role in columns.dropped}, data)
        case _:
            msg = f'{node} is not read off a fleet'
            raise TypeError(msg)


def _key(at: dict[str, str], dims: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(at[dim] for dim in dims)


class TestProvesApart:
    @pytest.mark.parametrize(
        ('cases', 'claim'),
        [
            pytest.param(
                {
                    'first_ts': 'not cyclic and position(snapshot) == 0',
                    'all_other_ts': '(not cyclic and position(snapshot) != 0) or cyclic',
                },
                'the two regimes are exact complements, spelled as the issue spells them less '
                "`cyclic_state_of_charge == True`, which is a load error: a bool's bare name is its value",
                id='the-storage-split-from-the-issue',
            ),
            pytest.param(
                {'battery': "kind == 'battery'", 'hydrogen': "kind == 'h2'"},
                'a storage carries one kind, so two labels are apart where a propositional reading invents a '
                'storage that is both',
                id='a-category-split',
            ),
            pytest.param(
                {'first': 'position(snapshot) == 0', 'rest': 'position(snapshot) > 0'},
                'no row sits at rank 0 and past it at once, whatever order the coordinates arrive in (#32)',
                id='an-ordering-on-a-position',
            ),
            pytest.param(
                {'final_two': 'position(snapshot) >= -2', 'earlier': 'position(snapshot) < -2'},
                'a rank is inside the last two or before them: ranks run away from -1, and nothing follows it',
                id='a-band-counted-from-the-back',
            ),
            pytest.param(
                {'small': 'capacity and capacity <= 10', 'large': 'capacity and capacity > 10'},
                'a capacity is at most 10 or above it, with the absent capacity a region of its own',
                id='numeric-bands',
            ),
            pytest.param(
                {'new': 'age < 1', 'old': 'age > 0'},
                '`age` is declared int, so the bands are complements over the integers; a midpoint invented in '
                'the gap is a coordinate the subject cannot take, and the refusal it manufactures names 0.5 — '
                'a value no data produces, with a rewrite the file has already followed',
                id='an-integer-admits-no-value-between-its-bands',
            ),
            pytest.param(
                {'big': '+capacity > 10', 'small': 'capacity <= 10'},
                'a unary plus is the parameter it signs, so the case tests a parameter against a literal; it was '
                'refused as a comparison of expressions while each comparison had a class of its own',
                id='a-unary-plus-on-a-parameter',
            ),
        ],
    )
    def test_a_pair_that_shares_no_coordinate_is_proved_apart(self, spec: Spec, cases: dict[str, str], claim: str):
        assert refusals(spec, cases) == [], claim

    @pytest.mark.parametrize(
        'cases',
        [
            pytest.param({'boundary': 'position(snapshot) == 0'}, id='boundary'),
            pytest.param({'modular': 'cyclic'}, id='modular'),
            pytest.param(
                {'always_on': 'not committable', 'boundary': 'committable and position(snapshot) == 0'},
                id='always_on',
            ),
        ],
    )
    def test_the_ramp_regimes_from_the_issue(self, spec: Spec, cases: dict[str, str]):
        """The three quantities #2 factors a PyPSA ramp limit into, less each one's `otherwise`."""
        assert refusals(spec, cases) == [], f'{cases} claims no coordinate twice'

    def test_a_magnitude_still_admits_one(self, spec: Spec):
        """The mirror: `capacity` is a float, so 0.5 is a coordinate it can take."""
        cases = {'small': 'capacity < 1', 'large': 'capacity > 0'}
        assert refusals(spec, cases), 'a float between the two bands is claimed by both'

    def test_a_when_of_true_is_not_a_fallback(self, spec: Spec):
        """The fallback is the entry's `otherwise:`, and nothing inside `cases:` stands in for it.

        A mask that happens to be true everywhere is read as any other mask is,
        so it collides with every case beside it.
        """
        cases = {'first': 'position(snapshot) == 0', 'everything': 'True'}
        assert refusals(spec, cases), 'a case whose `when` is True claims every coordinate'


@pytest.fixture(scope='module')
def overlap(spec: Spec) -> str:
    """The one refusal a bool against a label draws, read once for every fragment asserted on it."""
    [refusal] = refusals(spec, {'cyclic': 'cyclic', 'battery': "kind == 'battery'"})
    return refusal


class TestRefuses:
    @pytest.mark.parametrize(
        'fragment',
        [
            pytest.param("cases 'cyclic' and 'battery' both claim the value where", id='both-cases'),
            pytest.param('cyclic is true', id='a-witness'),
            pytest.param('Narrow one of the two `when:` strings by the negation of the other', id='the-rewrite'),
        ],
    )
    def test_an_overlap_names_both_cases_a_witness_and_the_rewrite(self, overlap: str, fragment: str):
        assert fragment in overlap

    def test_every_overlapping_pair_is_named(self, spec: Spec):
        """Not the first: a set with three problems has three sentences."""
        cases = {'a': 'cyclic', 'b': 'committable', 'c': "kind == 'battery'"}
        assert len(refusals(spec, cases)) == 3, 'each of the three pairs overlaps'

    def test_defined_is_not_non_zero(self, spec: Spec):
        """A bare name and `== 0` are different questions, so a zero capacity is in both."""
        [refusal] = refusals(spec, {'has_initial': 'soc_initial', 'zero': 'soc_initial == 0'})
        assert 'soc_initial is 0.0' in refusal


class TestWillNotDecide:
    def test_both_ends_of_one_axis(self, spec: Spec):
        """The one that matters: first and last are the same row on a one-member
        horizon, and how many members an axis has is data.
        """
        [refusal] = refusals(spec, {'first': 'position(snapshot) == 0', 'last': 'position(snapshot) == -1'})
        assert 'cannot be told apart before the data arrives' in refusal
        assert 'Count from one end only' in refusal

    def test_a_group_is_named_as_the_group_it_is(self, spec: Spec):
        """`within=` counts within each group, and the refusal says which."""
        cases = {
            'first': 'position(snapshot, within=snapshot[period]) == 0',
            'last': 'position(snapshot, within=snapshot[period]) == -1',
        }
        [refusal] = refusals(spec, cases)
        assert 'within each snapshot[period] group' in refusal

    def test_a_literal_written_first_is_named_as_the_order_it_is(self, spec: Spec):
        """The advice was to do what the author had already done.

        `capacity > 2` is a parameter against a literal and proves apart;
        `2 < capacity` is the same test with the sides swapped, and it reached
        the general refusal for a comparison of expressions — which told the
        author to compare one parameter against a literal.
        """
        [refusal] = refusals(spec, {'big': '2 < capacity', 'small': '2 >= capacity'})
        assert "cases 'big' and 'small'" in refusal, 'the pair is refused once, not each case on its own'
        assert 'the literal is on the left' in refusal
        assert 'capacity > 2.0' not in refusal, 'the rewrite quotes the number as the file wrote it'
        assert 'capacity > 2' in refusal, 'the rewrite is the same test written the other way round'

    @pytest.mark.parametrize(
        ('when', 'rewrite'),
        [
            pytest.param('-2 < capacity', 'capacity > -2', id='a-signed-literal'),
            pytest.param('2.5 >= capacity', 'capacity <= 2.5', id='a-fraction-and-a-flipped-comparator'),
            pytest.param('0 != age', 'age != 0', id='a-comparator-that-is-its-own-mirror'),
            pytest.param('123456789 < capacity', 'capacity > 123456789', id='a-literal-longer-than-six-digits'),
        ],
    )
    def test_the_rewrite_is_the_same_test_with_the_sides_swapped(self, spec: Spec, when: str, rewrite: str):
        """The literal is quoted as the file wrote it: rounded to six digits, `123456789` became `1.23457e+08`, a different test."""
        [refusal] = refusals(spec, {'one': when, 'two': 'cyclic'})
        assert rewrite in refusal

    def test_a_comparison_of_real_expressions_keeps_the_general_refusal(self, spec: Spec):
        """Only the plain shape is named; anything else is still the data's to decide."""
        [refusal] = refusals(spec, {'over': 'capacity > soc_initial', 'under': 'capacity <= soc_initial'})
        assert 'it compares expressions, whose values only the data decides' in refusal

    def test_a_pair_with_more_regions_than_the_budget(self):
        """Cells multiply across subjects, and a pair wide enough to blow the
        budget is several expressions wearing one name.
        """
        bands = ' or '.join(f'p{axis} == {value}' for axis in range(4) for value in range(8))
        model = {
            'dimensions': {'generator': {}},
            'parameters': {f'p{axis}': {'dims': ['generator']} for axis in range(4)},
            'variables': {'x': {'dims': ['generator']}},
            'constraints': {'c': {'dims': ['generator'], 'expression': 'x >= 0'}},
        }
        [refusal] = refusals(to_spec(model), {'wide': bands, 'rest': 'not (' + bands + ')'})
        assert f'exceeds the budget of {CELL_BUDGET}' in refusal

    def test_a_bool_compared_to_a_number(self, spec: Spec):
        """Resolution admits it, and truth is not a magnitude to put in order."""
        [refusal] = refusals(spec, {'on': 'cyclic == 1', 'off': 'not cyclic'})
        assert 'Write the bare name, or `not cyclic`' in refusal


class TestSoundness:
    """A pair proved apart must stay apart on a grid finer than the cells it reasoned on.

    The claim the check rests on is that its regions cover every value a
    subject can take, so "no witness among the cells" means "no witness". This
    walks a concrete grid — several points inside single cells, both
    infinities, a missing row read as each value `missing:` may name, labels
    the masks never name — and asserts that
    nothing it proved apart has a point claimed by both. Only pairs the check
    proves apart are walked; a complement pair asserts X and not X and cannot
    fail.
    """

    ATOMS: ClassVar[tuple[str, ...]] = (
        'capacity',
        'capacity > 0',
        'capacity <= 10',
        'capacity == 0',
        'cyclic',
        'kind',
        "kind == 'battery'",
        "kind != 'h2'",
        'position(storage) == 0',
        'position(storage) != 0',
        'position(storage) == -1',
        'position(storage) > 0',
    )

    #: Finer than the cells: two points inside bands the masks cannot tell
    #: apart, absence, and labels no mask names.
    GRID: ClassVar[dict[str, list[Any]]] = {
        'capacity': [Special.NULL, -1e9, -5.0, -0.5, 0.0, 0.5, 9.5, 10.0, 10.5, 1e9],
        'cyclic': [Special.NULL, True, False],
        'kind': [Special.NULL, 'battery', 'h2', 'coal', 'nuclear'],
        'storage': [0, 1, 2],
    }

    #: What a missing row reads as, drawn per pair: one of these as a plain
    #: `missing:`, up to two as a reading per label, or none, which has no
    #: value. A value sits on a literal, between two, or past them. `absent`
    #: has no value, and under `refused` the data has the row.
    READINGS: ClassVar[dict[str, list[Any]]] = {
        'capacity': [0.0, 7.0, 10.0, 1e9, 'absent', 'refused'],
        'cyclic': [True, False, 'absent', 'refused'],
    }

    def _drawn(self, rng: random.Random, values: list[Any]) -> Any:
        """A plain value, a reading per label, or `None` for no value."""
        form = rng.choice(['none', 'plain', 'by'])
        if form == 'plain':
            return rng.choice([v for v in values if not isinstance(v, str)])
        return tuple(rng.sample(values, rng.randint(1, 2))) if form == 'by' else None

    @staticmethod
    def _no_row(default: Any) -> list[Any]:
        """The points where the parameter has no row: one per reading of a reading per label."""
        if not isinstance(default, tuple):
            return [Special.NULL]
        values = [r if isinstance(r, bool) else NoRow(r) for r in default if not isinstance(r, str)]
        return [Special.NULL] * ('absent' in default) + values

    def _random_mask(self, rng: random.Random, atoms: list[Any], depth: int = 0) -> Any:
        if depth >= 2 or rng.random() < 0.45:
            atom = rng.choice(atoms)
            return Not(atom) if rng.random() < 0.25 else atom
        left = self._random_mask(rng, atoms, depth + 1)
        right = self._random_mask(rng, atoms, depth + 1)
        node = And(left, right) if rng.random() < 0.5 else Or(left, right)
        return Not(node) if rng.random() < 0.15 else node

    @pytest.mark.parametrize('seed', [1, 7])
    def test_a_pair_proved_apart_stays_apart_on_a_finer_grid(self, spec: Spec, seed: int):
        namespace = Namespace(spec)
        atoms = [_mask(text, namespace, 'a probe') for text in self.ATOMS]
        subjects = {
            'capacity': Subject('param', 'capacity'),
            'cyclic': Subject('param', 'cyclic'),
            'kind': Subject('param', 'kind'),
            'storage': Subject('rank', 'storage'),
        }
        rng = random.Random(seed)
        dtypes = namespace.dtypes
        proved = 0
        for _ in range(2000):
            first, second = self._random_mask(rng, atoms), self._random_mask(rng, atoms)
            drawn = {name: self._drawn(rng, values) for name, values in self.READINGS.items()}
            defaults = {name: value for name, value in drawn.items() if value is not None}
            if list(overlapping({'a': first, 'b': second}, dtypes, defaults)):
                continue
            proved += 1
            cells = _Cells.of([Mask(first), Mask(second)], dtypes, defaults)
            points = {
                name: [v for v in values if v is not Special.NULL] + self._no_row(defaults.get(name))
                if name in self.READINGS
                else values
                for name, values in self.GRID.items()
            }
            for combination in itertools.product(*points.values()):
                point = {subjects[name]: value for name, value in zip(points, combination, strict=True)}
                both = _holds_in(first, point, cells) and _holds_in(second, point, cells)
                assert not both, f'both cases claim {point} under {defaults} — the cells hid a witness'
        assert proved > 150, f'only {proved} pairs proved apart; the fuzz is not exercising the check'

    MAPPING_ATOMS: ClassVar[tuple[str, ...]] = (
        'line[bus0]',
        'line[bus2]',
        "line[bus0] == 'north'",
        "line[bus0] != 'north'",
        "line[bus1] == 'south'",
        'line[bus0] == line[bus1]',
        'line[bus0] != line[bus1]',
        'line[bus0] != line[bus2]',
        'line[bus2] == line[bus1]',
    )

    @pytest.mark.parametrize('seed', [1, 7])
    def test_mappings_proved_apart_stay_apart_on_every_row(self, seed: int):
        """The same walk over the mappings of a line: each holds no label, or one the masks name or never name."""
        namespace = Namespace(to_spec(THREE_ENDS))
        atoms = [_mask(text, namespace, 'a probe') for text in self.MAPPING_ATOMS]
        columns = ('bus0', 'bus1', 'bus2')
        pairs = list(itertools.combinations(columns, 2))
        grid = [
            {
                **{Subject('table', 'line', column): label for column, label in zip(columns, labels, strict=True)},
                **{
                    Subject('table_pair', 'line', 'line', pair): labels[columns.index(pair[0])]
                    == labels[columns.index(pair[1])]
                    for pair in pairs
                },
            }
            for labels in itertools.product(['north', 'south', 'east', Special.NULL], repeat=len(columns))
        ]

        rng = random.Random(seed)
        proved = 0
        for _ in range(2000):
            first, second = self._random_mask(rng, atoms), self._random_mask(rng, atoms)
            if list(overlapping({'a': first, 'b': second}, namespace.dtypes, namespace.defaults)):
                continue
            proved += 1
            cells = _Cells.of([Mask(first), Mask(second)], namespace.dtypes, namespace.defaults)
            for point in grid:
                both = _holds_in(first, point, cells) and _holds_in(second, point, cells)
                assert not both, f'both cases claim {point} — the cells hid a witness'
        assert proved > 150, f'only {proved} pairs proved apart; the fuzz is not exercising the check'

    JOINED_ATOMS: ClassVar[tuple[str, ...]] = (
        'unit[tech]',
        'kind',
        "kind == 'a'",
        "kind != 'b'",
        'is_a',
        "tech == 't1'",
        "unit[tech] == 't1'",
        'at(kind, by=unit[tech])',
        "at(kind == 'a', by=unit[tech])",
        "at(kind != 'b', by=unit[tech])",
        'at(is_a, by=unit[tech])',
        "at(tech == 't1', by=unit[tech])",
        "at(kind == 'b', by=unit[backup])",
        "at(kind == 'a', by=tech[parent])",
        'at(not is_a, by=tech[parent])',
        "at(tech[parent] and kind == 'b', by=unit[tech])",
        "at(at(kind == 'a', by=tech[parent]), by=unit[tech])",
    )

    @pytest.mark.parametrize('seed', [1, 7])
    def test_a_read_through_a_mapping_proved_apart_stays_apart_in_every_fleet(self, seed: int):
        """The same walk, with each atom read straight off every fleet of one unit and two technologies.

        Reads through two mappings, one read nested in another, and the same
        parameter read at the coordinate can all reach one technology.
        """
        namespace = Namespace(to_spec(FLEET))
        atoms = [_mask(text, namespace, 'a probe') for text in self.JOINED_ATOMS]
        fleets = list(_fleets())
        everywhere = (1 << len(fleets)) - 1
        held = {
            id(atom): sum(1 << i for i, (at, data) in enumerate(fleets) if _holds(atom, at, data)) for atom in atoms
        }

        def claimed(node: Expression) -> int:
            match node:
                case Not(operand=operand):
                    return everywhere & ~claimed(operand)
                case And(left=left, right=right):
                    return claimed(left) & claimed(right)
                case Or(left=left, right=right):
                    return claimed(left) | claimed(right)
                case _:
                    return held[id(node)]

        rng = random.Random(seed)
        proved = 0
        for _ in range(2000):
            first, second = self._random_mask(rng, atoms), self._random_mask(rng, atoms)
            if list(overlapping({'a': first, 'b': second}, namespace.dtypes, namespace.defaults)):
                continue
            proved += 1
            both = claimed(first) & claimed(second)
            assert not both, f'both cases claim {fleets[both.bit_length() - 1]}'
        assert proved > 150, f'only {proved} pairs proved apart; the fuzz is not exercising the check'


class TestAMissingRow:
    CASES: ClassVar[dict[str, str]] = {'lossless': 'efficiency == 1', 'not_given': 'not efficiency'}

    def test_a_missing_row_compares_as_the_value_it_reads_as(self):
        """Both cases claim a storage with no `efficiency` row: it is not given, and it reads 1.

        The prover read a missing row as false in every comparison, so it proved
        the two apart, and a coordinate the data leaves out had two values. The
        witness said `efficiency is absent`, the name of a reading this
        parameter does not have.
        """
        spec = to_spec(varied(STORAGE, **{'parameters.efficiency': {'dims': ['storage'], 'missing': 1}}))
        [refusal] = refusals(spec, self.CASES)
        assert 'efficiency has no row' in refusal, 'the witness is the missing row'
        assert 'absent' not in refusal, 'the witness does not use the name of a reading for a missing row'

    @pytest.mark.parametrize('reading', ['refused', 'absent'])
    def test_under_a_reading_a_missing_row_compares_false(self, reading: str):
        spec = to_spec(varied(STORAGE, **{'parameters.efficiency': {'dims': ['storage'], 'missing': reading}}))
        assert refusals(spec, self.CASES) == [], 'a missing row with no value is in neither case'


class TestAMappingWithNoLabel:
    """A comparison on a mapping is false where the mapping gives no label, whatever its operator."""

    @pytest.mark.parametrize(
        'cases',
        [
            pytest.param(
                {'same': 'not line[bus0] == line[bus1]', 'different': 'not line[bus0] != line[bus1]'},
                id='two-columns',
            ),
            pytest.param(
                {'north': "not line[bus0] == 'north'", 'elsewhere': "not line[bus0] != 'north'"},
                id='a-column-and-a-label',
            ),
        ],
    )
    def test_the_negations_of_two_complements_both_claim_a_missing_label(self, cases: dict[str, str]):
        """Both cases claim a line with no `bus0`: `==` and `!=` are both false there.

        The prover read `line[bus0] == line[bus1]` as true or false on every
        line, so it proved the two negations apart, and a line with no `bus0`
        had two values.
        """
        [refusal] = refusals(to_spec(NETWORK), cases)
        assert 'has no label' in refusal, 'the witness is a missing label'

    @pytest.mark.parametrize(
        ('cases', 'model'),
        [
            pytest.param({'kept': "line[bus0] != 'north'", 'left_out': 'not line[bus0]'}, NETWORK, id='a-label'),
            pytest.param({'kept': 'line[bus0] != line[bus1]', 'left_out': 'not line[bus0]'}, NETWORK, id='two-columns'),
            pytest.param(
                {'later': 'snapshot[period] != 2030', 'left_out': 'not snapshot[period]'},
                varied(STORAGE, **{'mappings.snapshot.period.missing': 'absent'}),
                id='a-number',
            ),
        ],
    )
    def test_a_comparison_and_the_missing_label_are_apart(self, cases: dict[str, str], model: dict[str, Any]):
        """A comparison is true only where the mapping gives a label, so `not` of the bare read excludes it.

        The prover read the label a comparison needs and the label the bare
        read asks for as two facts, and refused the pair with a witness where
        the mapping gives no label and still holds a value.
        """
        assert refusals(to_spec(model), cases) == [], 'no line both has a label and has none'

    @pytest.mark.parametrize(
        ('cases', 'witness'),
        [
            pytest.param(
                {'loop': 'line[bus0] == line[bus1]', 'north': "line[bus0] == 'north'"},
                "where line[bus0] is 'north', line[bus0] vs line[bus1] is equal.",
                id='a-column-value-says-the-label-exists',
            ),
            pytest.param(
                {'listed': 'line[bus0]', 'again': 'line[bus0]'},
                'where line[bus0] has a label.',
                id='the-bare-read-says-it',
            ),
        ],
    )
    def test_a_label_both_cases_read_is_still_found(self, cases: dict[str, str], witness: str):
        """The mirror: the label is there for both cases, and the witness says so once."""
        [refusal] = refusals(to_spec(NETWORK), cases)
        assert witness in refusal


class TestTwoPairsOfColumns:
    """Each pair of columns is its own fact: a line can have `bus0 == bus1` and `bus0 != bus2` at once."""

    def test_two_pairs_that_share_a_column_both_claim_a_line(self):
        """Both cases claim a line whose `bus0` is its `bus1` but not its `bus2`.

        The prover keyed a comparison of two columns by the two dimension table names
        and dropped the columns, so `line[bus0] == line[bus1]` and
        `line[bus0] != line[bus2]` read one fact and were proved apart.
        """
        [refusal] = refusals(to_spec(THREE_ENDS), {'a': 'line[bus0] == line[bus1]', 'b': 'line[bus0] != line[bus2]'})
        assert 'line[bus0] vs line[bus1] is equal' in refusal, 'the witness names the columns of each pair'
        assert 'line[bus0] vs line[bus2] is different' in refusal, 'the witness names the columns of each pair'

    @pytest.mark.parametrize(
        'swapped',
        [
            pytest.param('line[bus1] != line[bus0]', id='the-columns-swapped'),
            pytest.param('not line[bus1] == line[bus0]', id='the-columns-swapped-and-negated'),
        ],
    )
    def test_one_pair_written_either_way_round_is_one_fact(self, swapped: str):
        """`line[bus1] != line[bus0]` is the negation of `line[bus0] == line[bus1]`, so the two are apart."""
        assert refusals(to_spec(THREE_ENDS), {'same': 'line[bus0] == line[bus1]', 'other': swapped}) == [], (
            'a line has its two columns equal or different, not both'
        )


class TestAConditionReadThroughAMapping:
    """`at(<condition>, by=d[c])` reads one row of `d`, so two reads through one `by=` reach one label."""

    @pytest.mark.parametrize(
        'cases',
        [
            pytest.param(
                {'a': "at(kind == 'a', by=unit[tech])", 'b': "at(kind == 'b', by=unit[tech])"},
                id='two-labels-through-one-row',
            ),
            pytest.param(
                {'a': "at(kind == 'a', by=unit[tech])", 'rest': "not at(kind == 'a', by=unit[tech])"},
                id='a-read-and-its-negation',
            ),
            pytest.param(
                {'a': "at(kind == 'a', by=unit[tech])", 'left_out': 'not unit[tech]'},
                id='a-read-and-the-missing-label',
            ),
            pytest.param(
                {'a': "at(kind == 'a', by=unit[tech]) and cap > 1", 'b': "at(kind == 'b', by=unit[tech])"},
                id='a-read-beside-an-atom-of-the-unit',
            ),
            pytest.param(
                {
                    'a': "at(at(kind == 'a', by=tech[parent]), by=unit[tech])",
                    'b': "at(at(kind == 'b', by=tech[parent]), by=unit[tech])",
                },
                id='one-read-inside-another-on-both-sides',
            ),
        ],
    )
    def test_reads_through_one_row_are_told_apart_by_what_they_read(self, cases: dict[str, str]):
        """A unit's technology has one kind, so the two cases claim no unit together.

        The prover refused every condition read through a mapping as
        undecidable, so the cases did not load.
        """
        assert refusals(to_spec(FLEET), cases) == [], 'one row of unit[tech] reaches one kind'

    @pytest.mark.parametrize(
        ('cases', 'witness'),
        [
            pytest.param(
                {'a': "at(kind == 'a', by=unit[tech])", 'not_b': "at(kind != 'b', by=unit[tech])"},
                "where kind through unit[tech] is 'a'.",
                id='overlapping-reads-through-one-row',
            ),
            pytest.param(
                {'a': "at(kind == 'a', by=unit[tech])", 'b': "at(kind == 'b', by=unit[backup])"},
                "where kind through unit[tech] is 'a', kind through unit[backup] is 'b'.",
                id='reads-through-two-mappings',
            ),
            pytest.param(
                {'a': "at(kind == 'a', by=unit[tech])", 'b': "kind == 'b'"},
                "where kind through unit[tech] is 'a', kind is 'b'.",
                id='a-read-and-the-same-parameter-at-the-coordinate',
            ),
            pytest.param(
                {'own': 'not is_a', 'read': 'at(is_a, by=unit[tech])'},
                "where kind is anything else, kind through unit[tech] is 'a'.",
                id='one-condition-at-the-coordinate-and-through-a-row',
            ),
            pytest.param(
                {'a': "at(at(kind == 'a', by=tech[parent]), by=unit[tech])", 'b': "at(kind == 'b', by=tech[parent])"},
                "where kind through tech[parent] through unit[tech] is 'a', kind through tech[parent] is 'b'.",
                id='a-read-inside-another-and-the-inner-read-alone',
            ),
        ],
    )
    def test_reads_that_can_reach_two_labels_still_overlap(self, cases: dict[str, str], witness: str):
        """A unit is claimed by both where its reads reach labels both cases admit."""
        [refusal] = refusals(to_spec(FLEET), cases)
        assert witness in refusal

# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""`sos:` as a formulation: what a set is written out as, and what it may not lose.

Every claim here is one `Spec.expand` reaches with no data attached — which
entries a set emits, which coefficient links them, and that the adjacency
method is the same rows under the same names.
"""

from __future__ import annotations

import pytest

from mathspec.errors import SchemaError
from mathspec.program import Join, Translate, VariableReference, WindowSum, walk
from tests.fixtures import SMALL_MODEL, expanded, spec_of, varied

#: A set over a bounded element, which is the smallest model `expand('sos')` acts on.
PICKED = varied(
    SMALL_MODEL,
    **{
        'parameters.floor': {'dims': ['g']},
        'parameters.ch': {'dims': ['h']},
        'variables.p.bounds': {'lower': 0, 'upper': 10},
        'constraints': {'used': {'dims': ['g'], 'expression': 'p <= c'}},
        'sos': {'pick': {'variable': 'p', 'along': 'g', 'type': 1}},
    },
)

#: The curve of `examples/sos.yaml`, as a dict a test can vary.
CURVE = {
    'dimensions': {'snapshot': {'dtype': 'int'}, 'bp': {'dtype': 'int', 'ordered': True}},
    'parameters': {'load': {'dims': ['snapshot']}, 'bp_x': {'dims': ['bp']}, 'bp_y': {'dims': ['bp']}},
    'variables': {
        'p': {'dims': ['snapshot'], 'bounds': {'lower': 0, 'upper': 100}},
        'op_cost': {'dims': ['snapshot'], 'bounds': {'lower': 0}},
    },
    'piecewise': {
        'cost_curve': {
            'along': 'bp',
            'dims': ['snapshot'],
            'method': 'sos2',
            'links': {'p': ['p', 'bp_x'], 'op_cost': ['op_cost', 'bp_y']},
        }
    },
    'constraints': {'balance': {'dims': ['snapshot'], 'expression': 'p == load'}},
    'objective': {'sense': 'minimize', 'expression': 'sum(op_cost, over=snapshot)'},
}


@pytest.mark.parametrize(
    ('bounds', 'rows'),
    [
        pytest.param(
            {'lower': 0, 'upper': 10},
            {'pick_nonzero': 'p <= 10.0 * (pick_segment)'},
            id='an-element-that-starts-at-zero-needs-one-row',
        ),
        pytest.param(
            {'lower': -5, 'upper': 10},
            {'pick_nonzero': 'p <= 10.0 * (pick_segment)', 'pick_nonzero_below': 'p >= -5.0 * (pick_segment)'},
            id='an-element-that-may-go-negative-is-held-from-below-too',
        ),
        pytest.param(
            {'lower': 'floor', 'upper': 'c'},
            {'pick_nonzero': 'p <= c * (pick_segment)', 'pick_nonzero_below': 'p >= floor * (pick_segment)'},
            id='a-bound-the-data-carries-is-a-coefficient-like-any-other',
        ),
        pytest.param(
            {'lower': 0, 'upper': 'at(ch, by=g[h])'},
            {'pick_nonzero': 'p <= at(ch, by=g[h]) * (pick_segment)'},
            id='a-bound-looked-up-through-a-mapping-is-a-coefficient-too',
        ),
    ],
)
def test_an_unpicked_element_is_held_at_zero_from_the_sides_its_bounds_state(bounds, rows):
    """A row multiplies by a bound rather than reading it, so a parameter needs no
    load-time knowledge of its value; and `x >= 0 * segment` is what the variable's own
    bound already says, so the second row is written only where it says more."""
    spec = spec_of(varied(PICKED, **{'variables.p.bounds': bounds}))
    expanded = spec.expand('sos')

    written = {name: c.expression for name, c in expanded.constraints.items() if name.startswith('pick_nonzero')}
    assert written == rows, 'the rows a set states, and no row that states nothing'


ABSENT_C = {'parameters.c.missing': 'absent'}
ABSENT_MAPPING = {'mappings.g.h.missing': 'absent'}
ABSENT_CH = {'parameters.ch.missing': 'absent'}
LOOKUP = {'variables.p.bounds': {'lower': 0, 'upper': 'at(ch, by=g[h])'}}
OVER_Q = {'variables.q.dims': ['g'], 'variables.p.where': 'q'}


@pytest.mark.parametrize(
    ('patch', 'assumed'),
    [
        pytest.param({'variables.p.bounds': {'lower': 0, 'upper': 10}}, {}, id='a-number-has-a-value-everywhere'),
        pytest.param({'variables.p.domain': 'binary'}, {}, id='a-binary-is-bounded-by-its-domain'),
        pytest.param(
            {'variables.p.bounds': {'lower': 0, 'upper': 'c'}},
            {},
            id='a-parameter-that-refuses-a-missing-row-needs-none',
        ),
        pytest.param(
            {**ABSENT_C, 'variables.p.bounds': {'lower': 0, 'upper': 'c'}},
            {'pick_bounds_complete': ('c', None)},
            id='an-absent-parameter-above-is-assumed-to-have-a-row',
        ),
        pytest.param(
            {**ABSENT_C, 'parameters.floor.missing': 'absent', 'variables.p.bounds': {'lower': 'floor', 'upper': 'c'}},
            {'pick_bounds_complete': ('c AND floor', None)},
            id='an-absent-parameter-on-each-side-is-assumed-on-each',
        ),
        pytest.param(
            {**ABSENT_C, 'variables.p.bounds': {'lower': 'floor', 'upper': 'c'}},
            {'pick_bounds_complete': ('c', None)},
            id='only-the-side-that-may-lack-a-row-is-assumed',
        ),
        pytest.param(
            {**ABSENT_C, 'variables.p.bounds': {'lower': 'c', 'upper': 'c'}},
            {'pick_bounds_complete': ('c', None)},
            id='one-parameter-on-both-sides-is-assumed-once',
        ),
        pytest.param(
            {**ABSENT_C, 'variables.p.bounds': {'lower': 0, 'upper': 'c'}, 'variables.p.where': 'flag'},
            {'pick_bounds_complete': ('c', 'flag')},
            id='an-element-that-does-not-exist-needs-no-bound',
        ),
        pytest.param(
            {'parameters.c.missing': 0, 'variables.p.bounds': {'lower': 0, 'upper': 'c'}},
            {},
            id='a-parameter-that-fills-a-missing-row-needs-none',
        ),
        pytest.param(
            {**ABSENT_C, 'variables.p.bounds': {'lower': 0, 'upper': 'c'}, **OVER_Q, 'variables.q.where': 'flag'},
            {},
            id='a-where-that-names-a-variable-assumes-nothing',
        ),
        pytest.param(
            {**ABSENT_C, 'variables.p.bounds': {'lower': 0, 'upper': 'c'}, **OVER_Q, 'variables.p.where': 'q AND flag'},
            {},
            id='a-where-that-reads-a-variable-and-data-assumes-nothing',
        ),
        pytest.param(
            {
                **ABSENT_C,
                'variables.p.bounds': {'lower': 0, 'upper': 'c'},
                **OVER_Q,
                'variables.p.where': 'on',
                'conditions.on': 'q',
            },
            {},
            id='a-variable-named-through-a-condition-assumes-nothing',
        ),
        pytest.param(
            {
                **ABSENT_C,
                'variables.p.bounds': {'lower': 0, 'upper': 'c'},
                'variables.q.dims': ['g', 'h'],
                'variables.p.where': 'count(q, over=h) >= 1',
            },
            {},
            id='a-count-over-a-variable-assumes-nothing',
        ),
        pytest.param(
            {
                **ABSENT_C,
                'variables.p.bounds': {'lower': 0, 'upper': 'c'},
                'given.variables.built': {'dims': ['g']},
                'variables.p.where': 'built',
            },
            {},
            id='a-where-that-names-a-given-variable-assumes-nothing',
        ),
        pytest.param(
            {'given.parameters.cap': {'dims': ['g']}, 'variables.p.bounds': {'lower': 0, 'upper': 'cap'}},
            {},
            id='a-given-parameter-is-left-to-the-file-that-declares-it',
        ),
        pytest.param(
            {
                **ABSENT_C,
                'variables.p.bounds': {'lower': 0, 'upper': 'c'},
                'variables.p.where': 'on',
                'conditions.on': 'flag',
            },
            {'pick_bounds_complete': ('c', 'on')},
            id='a-condition-that-reads-no-variable-is-kept-by-name',
        ),
        pytest.param(LOOKUP, {}, id='a-lookup-with-a-value-everywhere-needs-none'),
        pytest.param({'parameters.ch.missing': 0, **LOOKUP}, {}, id='a-lookup-of-a-parameter-that-fills-needs-none'),
        pytest.param(
            {**ABSENT_MAPPING, **LOOKUP},
            {'pick_bounds_complete': ('g[h]', None)},
            id='a-lookup-through-an-absent-mapping-is-assumed-to-find-a-label',
        ),
        pytest.param(
            {**ABSENT_CH, **LOOKUP},
            {'pick_bounds_complete': ('at(ch, by=g[h])', None)},
            id='a-lookup-of-an-absent-parameter-is-assumed-to-find-a-row',
        ),
        pytest.param(
            {**ABSENT_MAPPING, **ABSENT_CH, **LOOKUP},
            {'pick_bounds_complete': ('g[h] AND at(ch, by=g[h])', None)},
            id='a-lookup-absent-twice-is-assumed-on-both',
        ),
        pytest.param(
            {**ABSENT_MAPPING, **ABSENT_CH, 'variables.p.bounds': {'lower': 0, 'upper': 'at(ch, by=g[h], missing=0)'}},
            {},
            id='a-lookup-that-fills-has-a-value-everywhere',
        ),
    ],
)
def test_a_set_assumes_a_bound_that_may_lack_a_value_has_one(patch, assumed):
    """The linking row multiplies a binary by the bound, so where the data gives it no value the row is absent, and nothing held the element at zero (#616)."""
    spec = spec_of(varied(PICKED, **patch))

    written_out = {name: (a.holds, a.where) for name, a in spec.expand('sos').assumptions.items()}
    assert written_out == assumed, 'one assumption per set, over the bounds the data may give no value'
    assert spec.program.assumptions.keys() == spec.expand('sos').program.assumptions.keys(), (
        'the spec as loaded assumes what its expansion writes'
    )


def test_a_set_refuses_an_assumption_its_expansion_writes():
    """The assumption is written under the set's name, so a file that already declares it is refused, not overwritten."""
    with pytest.raises(SchemaError) as refused:
        spec_of(
            varied(
                PICKED,
                **{
                    **ABSENT_C,
                    'variables.p.bounds': {'lower': 0, 'upper': 'c'},
                    'assumptions': {'pick_bounds_complete': 'c > 0'},
                },
            )
        )

    assert (
        "Sos 'pick': its expansion writes assumption 'pick_bounds_complete', which this file already declares under "
        "'assumptions:'. Rename one of them." in str(refused.value)
    )


def test_a_bound_looked_up_through_an_absent_mapping_is_absent_where_the_mapping_has_no_row():
    """`missing: absent` on `g[h]` leaves `at(ch, by=g[h])` with no value at an element `g[h]` has no row for.

    The bound then leaves that side open there, and the linking row that
    multiplies by it is absent, as for a `missing: absent` parameter.
    """
    spec = spec_of(varied(PICKED, **{'mappings.g.h.missing': 'absent', 'variables.p.bounds.upper': 'at(ch, by=g[h])'}))
    upper = spec.program.variables['p'].upper

    assert isinstance(upper, Join) and upper.columns.table.partial == ('h',), 'the bound reads the mapping as declared'
    assert spec.expand('sos').constraints['pick_nonzero'].expression == 'p <= at(ch, by=g[h]) * (pick_segment)'


def test_a_set_carries_no_coefficient_of_its_own():
    """`bound:` replaced the element's upper bound in the linking row. Below it the row
    capped a picked element the set does not cap; above it the row was a looser big-M;
    a solver taking the set natively ignored it either way. So the coefficient is the
    element's own bound and nothing else, and the key is not in the language."""
    with pytest.raises(SchemaError, match="unknown key 'bound' in a sos entry"):
        spec_of(varied(PICKED, **{'sos.pick.bound': 500}))


def test_a_coefficient_of_one_is_left_out_of_the_row_rather_than_printed():
    """A binary carries no `bounds:`, and its upper bound is 1 all the same — which multiplies nothing."""
    spec = spec_of(varied(PICKED, **{'variables.p': {'dims': ['g'], 'domain': 'binary'}}))

    assert spec.expand('sos').constraints['pick_nonzero'].expression == 'p <= (pick_segment)'


def test_the_emitted_binary_carries_the_elements_own_mask():
    """An element that does not exist is not in the set, so its binary is not there either."""
    spec = spec_of(varied(PICKED, **{'variables.p.where': 'flag'}))

    assert spec.expand('sos').variables['pick_segment'].where == 'flag'


def test_an_element_whose_neighbour_is_left_out_keeps_its_adjacency_row():
    """An absent input to `shift` takes the row with it (#993), so an element after one
    left out had no row and could be nonzero beside any picked segment. The row
    reads `segment_ending`, which exists at every position, and no binary through `shift`;
    `segment_ending` passes on the binary of the element before that exists (#1144)."""
    spec = spec_of(varied(PICKED, **{'variables.p.where': 'flag', 'sos.pick.type': 2}))
    written_out = spec.expand('sos')
    row = written_out.program.constraints['pick_adjacency']

    assert not [node for node in walk(row.rhs) if isinstance(node, Translate | WindowSum)], (
        'no read of a binary along g in the row itself'
    )
    assert {node.name for node in walk(row.rhs) if isinstance(node, VariableReference)} == {
        'pick_segment',
        'pick_segment_ending',
    }, 'the row admits an element by the segment starting there and the one ending there'
    assert written_out.variables['pick_segment_ending'].where is None, (
        'segment_ending passes through the elements that are left out'
    )


def test_a_set_emits_no_parameter_so_the_same_sources_bind_both():
    program, written_out = spec_of(PICKED).program, spec_of(PICKED).expand('sos').program

    assert set(written_out.parameters) == set(program.parameters), 'a set states rows and columns, never data'


def test_the_adjacency_method_is_the_sos2_curve_with_its_set_written_out():
    """The one spelling of the binaries, so the two methods cannot drift apart."""
    sos2 = spec_of(CURVE).expand().program
    adjacency = expanded(varied(CURVE, **{'piecewise.cost_curve.method': 'adjacency'}), 'piecewise').program

    assert sos2.variables == adjacency.variables
    assert sos2.constraints == adjacency.constraints
    assert not sos2.sos and not adjacency.sos, 'neither hands a solver a set'


@pytest.mark.parametrize(
    ('kinds', 'sets', 'curves'),
    [
        pytest.param(('piecewise',), ['cost_curve'], [], id='curves-only-leaves-the-set-it-emitted'),
        pytest.param(('sos',), [], ['cost_curve'], id='sets-only-reaches-no-set-a-curve-has-not-emitted-yet'),
        pytest.param((), [], [], id='both-writes-out-the-set-the-curve-emitted'),
    ],
)
def test_a_curve_emits_a_set_and_no_set_emits_a_curve(kinds, sets, curves):
    """Which is why the order is fixed rather than the caller's."""
    expanded = spec_of(CURVE).expand(*kinds)

    assert sorted(expanded.sos) == sets
    assert sorted(expanded.piecewise) == curves

# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Dim sets are a type system, checked before any data is attached."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, cast, get_args

import pytest

from mathspec._dimensions import DimensionError, _check_condition_dims
from mathspec._resolution import Namespace
from mathspec._validation import to_spec
from mathspec.errors import SchemaError
from mathspec.program import (
    Axis,
    Cases,
    Column,
    Constant,
    DimensionTable,
    DimensionTablePairComparison,
    Dual,
    Expression,
    ExpressionReference,
    Join,
    Mask,
    ParameterReference,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
    children,
)
from tests.fixtures import (
    DISPATCH_MODEL,
    EXAMPLES,
    SPECS,
    entries_reversed,
    expression_of,
    sets_reversed,
    spec_of,
    varied,
    where_of,
)

#: Every class an expression node is an instance of.
EXPRESSION_NODES = get_args(Expression)

if TYPE_CHECKING:
    from mathspec.spec import Spec

#: `fixtures.DISPATCH_MODEL` plus buses: a dim rule is mostly about an
#: expression carrying a dim its frame does not, which needs three dims to
#: state. `snap_bus` is over `snapshot` so it can partition the axis the
#: translations step along; `spinup` and `horizon` are the named amount that
#: does not span that axis and the one that does, which only a window takes; `bus_lead` is
#: over a dim `p` does not carry, so it is readable only through a `by=`. `near_bus`
#: is an alias of `bus`, so a partition into it leaves `bus` to the operand.
BASE = {
    'dimensions': {
        'snapshot': {'dtype': 'int', 'ordered': True},
        'generator': {'dtype': 'str', 'ordered': True},
        'bus': {'dtype': 'str'},
        'near_bus': {'alias': 'bus'},
        'zone': {'dtype': 'str'},
        'gen_zone': {'over': ['generator', 'snapshot'], 'missing': 'refused'},
    },
    'mappings': {
        'generator': {
            'bus': {'dim': 'bus'},
            'gen_bz_bus': {'dim': 'bus'},
            'zone': {'dim': 'zone'},
            'b0': {'dim': 'bus'},
            'b1': {'dim': 'bus'},
        },
        'snapshot': {'bus': {'dim': 'bus'}, 'near': {'dim': 'near_bus'}, 'rep': {'dim': 'snapshot'}},
        'gen_zone': {'zone': {'dim': 'zone'}},
    },
    'parameters': {
        'p_max': {'dims': ['generator']},
        'cost': {'dims': ['generator'], 'missing': 'absent'},
        'load': {'dims': ['snapshot', 'bus']},
        'zone_cap': {'dims': ['zone']},
        'zone_load': {'dims': ['snapshot', 'zone']},
        'bz': {'dims': ['bus', 'zone']},
        'spinup': {'dims': ['generator'], 'dtype': 'int'},
        'horizon': {'dims': ['snapshot'], 'dtype': 'int'},
        'bus_lead': {'dims': ['bus'], 'dtype': 'int'},
    },
    'variables': {'p': {'dims': ['snapshot', 'generator'], 'bounds': {'lower': 0, 'upper': 'p_max'}}},
    'constraints': {
        'balance': {
            'dims': ['snapshot', 'bus'],
            'expression': 'sum(p, over=generator, by=generator[bus]) == load',
        }
    },
    'objective': {'sense': 'minimize', 'expression': 'sum(p * cost)'},
}


def _spec(**overrides) -> Spec:
    return spec_of(BASE, **overrides)


def _dims(expr: str) -> frozenset[str]:
    s = _spec()
    return frozenset(expression_of(expr, Namespace(s), 't').dims)


@pytest.fixture
def namespace() -> Namespace:
    return Namespace(_spec())


# ---------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('expr', 'expected'),
    [
        ('7', set()),
        ('cost', {'generator'}),
        ('p', {'snapshot', 'generator'}),
        ('-p', {'snapshot', 'generator'}),
        ('p * cost', {'snapshot', 'generator'}),
        ('sum(p)', set()),
        ('sum(p * cost)', set()),
        ('sum(p, over=generator)', {'snapshot'}),
        ('sum(p * cost, over=generator)', {'snapshot'}),
        pytest.param('sum(p, over=[snapshot, generator])', set(), id='a-list-sums-every-dim-it-names'),
        pytest.param('sum(p, over=[generator])', {'snapshot'}, id='a-list-of-one-is-that-dim'),
        ('sum(p, over=generator, by=generator[bus])', {'snapshot', 'bus'}),
        ("shift(p, along=snapshot, offset=1, edge='wrap')", {'snapshot', 'generator'}),
        ("shift(p, along=snapshot, offset=spinup, edge='wrap')", {'snapshot', 'generator'}),
        ('sum_back(p, along=snapshot, window=spinup)', {'snapshot', 'generator'}),
        pytest.param(
            'sum_back(p, along=snapshot, window=horizon)',
            {'snapshot', 'generator'},
            id='a-named-width-varies-along-the-summed-axis',
        ),
        pytest.param(
            "shift(p, along=snapshot, offset=bus_lead, edge='wrap', within=snapshot[bus])",
            {'snapshot', 'generator'},
            id='a-by-makes-an-offset-over-another-dim-readable-one-lag-per-group',
        ),
        pytest.param(
            'sum_back(p, along=snapshot, window=bus_lead, within=snapshot[bus])',
            {'snapshot', 'generator'},
            id='a-by-makes-a-width-over-another-dim-readable-one-window-per-group',
        ),
        pytest.param(
            "shift(load, along=snapshot, offset=bus_lead, edge='wrap', within=snapshot[near])",
            {'snapshot', 'bus'},
            id='a-partition-into-an-alias-leaves-the-offset-to-the-row',
        ),
        pytest.param(
            'sum_back(load, along=snapshot, window=bus_lead, within=snapshot[near])',
            {'snapshot', 'bus'},
            id='a-partition-into-an-alias-leaves-the-width-to-the-row',
        ),
        pytest.param('p + 1', {'snapshot', 'generator'}, id='a-scalar-broadcasts'),
        pytest.param(
            'sum(p, over=generator, by=gen_zone[zone])',
            {'snapshot', 'zone'},
            id='a-mapping-of-a-dimension-with-members-sums-away-the-key-it-names-and-keeps-the-other',
        ),
        pytest.param(
            'sum(p, over=snapshot, by=gen_zone[zone])',
            {'generator', 'zone'},
            id='the-same-table-read-along-its-other-key',
        ),
        pytest.param(
            'at(zone_load, by=gen_zone[zone])',
            {'snapshot', 'generator'},
            id='its-lookup-keeps-the-joined-key-too',
        ),
        pytest.param(
            "shift(p, along=generator, offset=1, edge='wrap', within=gen_zone[zone])",
            {'snapshot', 'generator'},
            id='a-partition-along-one-key-joined-on-the-other',
        ),
        pytest.param(
            "shift(p, along=generator, offset=1, edge='wrap', within=generator[gen_bz_bus])",
            {'snapshot', 'generator'},
            id='a-partition-grouped-by-one-value-column-of-a-two-value-table',
        ),
        pytest.param(
            'sum_back(p, along=generator, window=2, within=generator[gen_bz_bus, zone])',
            {'snapshot', 'generator'},
            id='a-window-grouped-by-both-value-columns-named',
        ),
        pytest.param(
            "shift(p, along=generator, offset=1, edge='wrap', within=generator[b0, b1])",
            {'snapshot', 'generator'},
            id='a-partition-grouped-by-two-columns-over-one-dimension-adds-nothing',
        ),
        pytest.param(
            'sum(p, over=generator, by=generator[bus])',
            {'snapshot', 'bus'},
            id='the-dot-is-legal-on-a-mapping',
        ),
        pytest.param(
            'sum(p, over=generator, by=generator[gen_bz_bus, zone])',
            {'snapshot', 'bus', 'zone'},
            id='a-to-list-lands-on-a-product-from-one-table',
        ),
        pytest.param(
            'at(bz, by=generator[gen_bz_bus, zone])',
            {'generator'},
            id='a-from-list-reads-two-value-columns-at-once',
        ),
        pytest.param(
            'sum(p, over=[generator, snapshot], by=gen_zone[zone])',
            {'zone'},
            id='an-over-list-joins-on-two-key-columns-at-once',
        ),
        pytest.param(
            'sum(p, over=generator, by=generator[gen_bz_bus])',
            {'snapshot', 'bus'},
            id='a-value-column-not-named-is-not-read',
        ),
        pytest.param(
            'sum(p, over=generator, by=generator[gen_bz_bus])',
            {'snapshot', 'bus'},
            id='by-and-over-compose',
        ),
        pytest.param(
            'sum(p, over=snapshot, by=snapshot[rep])',
            {'snapshot', 'generator'},
            id='a-map-into-its-own-dimension-keeps-the-frame',
        ),
        pytest.param('at(p, by=snapshot[rep])', {'snapshot', 'generator'}, id='and-so-does-its-lookup'),
        pytest.param('sum(p, over=[generator, snapshot])', set(), id='a-plain-sum-over-a-list'),
        pytest.param(
            'sum(p, over=[generator, snapshot], by=generator[bus])',
            {'bus'},
            id='a-dim-the-mapping-has-no-column-over-is-summed-after-the-group-by',
        ),
        pytest.param(
            "shift(p, along=snapshot, offset=1, edge='wrap', within=snapshot[rep])",
            {'snapshot', 'generator'},
            id='a-partition-into-its-own-dimension',
        ),
    ],
)
def test_dim_inference(expr, expected):
    assert _dims(expr) == expected


def _dims_with(expr: str, **overrides) -> frozenset[str]:
    s = _spec(**overrides)
    return frozenset(expression_of(expr, Namespace(s), 't').dims)


@pytest.mark.parametrize(
    ('expr', 'expected'),
    [
        pytest.param(
            'sum(p, over=generator, by=connection[bus])',
            {'snapshot', 'bus'},
            id='a-sum-through-a-dimension-with-members-groups-by-a-key-column',
        ),
        pytest.param(
            'sum(load, over=bus, by=connection[generator])',
            {'snapshot', 'generator'},
            id='and-the-same-table-summed-the-other-way',
        ),
    ],
)
def test_a_dimension_with_members_is_summed_between_its_key_columns(expr, expected):
    """A dimension with members holds no value column, so the column a sum groups by is a key column."""
    assert (
        _dims_with(expr, **{'dimensions.connection': {'over': ['generator', 'bus'], 'missing': 'refused'}}) == expected
    )


def test_a_value_column_added_to_a_mapping_changes_no_call():
    """A name in `over=` is a column of the mapping, so `rep_of` gaining `alt` over `snapshot` leaves every call as it was.

    `over=snapshot` read as a dimension would match two columns once `alt`
    arrives, and the call that loaded would stop loading. Read as a column,
    it is the key column either way, and the new column is named where it
    is meant.
    """
    wider = {'mappings.snapshot.rep': {'dim': 'snapshot'}, 'mappings.snapshot.alt': {'dim': 'snapshot'}}
    before = _dims('sum(p, over=snapshot, by=snapshot[rep])')
    assert _dims_with('sum(p, over=snapshot, by=snapshot[rep])', **wider) == before == {'snapshot', 'generator'}
    assert _dims_with('sum(p, over=snapshot, by=snapshot[alt])', **wider) == before, (
        'the new column is grouped by where it is named'
    )


def test_a_lookup_carries_the_whole_key_and_what_the_operand_brings_beside_it():
    """A lookup groups by the key however the call splits it, and a dim the operand carries and the lookup does not join on rides along.

    `gen_bz` is keyed by `generator` alone, so the whole key is grouped by; the
    operand's `snapshot` is neither joined on nor part of the key, and the
    result keeps it.
    """
    assert _dims('at(zone_load, by=generator[zone])') == {'generator', 'snapshot'}


def test_a_join_opens_an_axis_for_the_column_it_drops_and_the_sum_over_it_closes_it():
    """A map into its own dimension drops and adds one dimension, so the axis the join opens stands for the column.

    The dropped column's axis runs over `snapshot` and stands for
    `snapshot[snapshot]`, so it is not the dimension's own axis. The sum over
    the join closes it, and the frame keeps the `snapshot` the row groups by.
    """
    s = _spec()
    node = expression_of('sum(p, over=snapshot, by=snapshot[rep])', Namespace(s), 't')
    assert isinstance(node, Sum) and isinstance(node.operand, Join)
    assert node.over == (Axis('snapshot', Column('snapshot', 'snapshot')),), (
        'the sum stands over the axis the join opens'
    )
    assert set(node.dims) == {'generator', 'snapshot'}, 'and the sum over it leaves the frame the row keeps'


def test_a_sum_joins_on_a_key_column_and_a_value_column_together():
    """The columns a sum joins on and sums away are not one kind: it needs one key column, and may name a value column beside it."""
    assert _dims('sum(p * load, over=[generator, bus], by=generator[zone])') == {'snapshot', 'zone'}


def test_a_dual_carries_the_constraints_own_frame():
    """`dual(c)` is a row dual at every coordinate of the constraint's declared `dims`."""
    s = _spec()
    assert _dims_with('dual(balance)') == frozenset(s.constraints['balance'].dims) == {'snapshot', 'bus'}


def test_a_bare_name_reaches_the_variable_a_dual_the_same_named_constraint():
    """Constraints sit outside the flat namespace, so only `dual()` reads the constraint store — a bare name never does, even one a constraint shares (#74)."""
    shadowing = {'variables.balance': {'dims': ['snapshot'], 'bounds': {'lower': 0}}}
    assert _dims_with('balance', **shadowing) == {'snapshot'}, 'a bare name resolves to the variable of that name'
    assert _dims_with('dual(balance)', **shadowing) == {'snapshot', 'bus'}, 'dual() alone reaches the constraint'


@pytest.mark.parametrize(
    ('expr', 'error', 'match'),
    [
        pytest.param(
            'sum(p, over=bus)',
            DimensionError,
            r'sum\(over=bus\) but the expression has only the dims',
            id='sum-over-an-absent-dim-is-an-error-not-a-noop',
        ),
        pytest.param(
            'sum(p, over=[generator, bus])',
            DimensionError,
            r'sum\(over=bus\) but the expression has only the dims',
            id='and-so-is-one-absent-dim-in-a-list',
        ),
        pytest.param(
            'sum(sum(p))',
            SchemaError,
            r'its operand has no dimensions to sum over',
            id='a-bare-sum-of-a-scalar-is-an-error-not-a-noop',
        ),
        pytest.param(
            'sum(sum(p, over=bus))',
            DimensionError,
            r'sum\(over=bus\) but the expression has only the dims',
            id='a-dim-fault-under-a-bare-sum',
        ),
        pytest.param(
            'sum(sum(p, over=bus), over=generator)',
            DimensionError,
            r'sum\(over=bus\) but the expression has only the dims',
            id='and-the-same-fault-under-a-sum-over-a-named-dim',
        ),
        pytest.param(
            'sum(load, over=generator, by=generator[bus])',
            DimensionError,
            r"sum\(by=generator\[bus\]\) joins on \['generator'\] to sum it away",
            id='sum-requires-the-grouped-dim',
        ),
        pytest.param(
            "shift(cost, along=snapshot, offset=1, edge='wrap')",
            DimensionError,
            r'shift\(along=snapshot\) but the expression has only the dims',
            id='shift-requires-the-dim',
        ),
        pytest.param(
            "shift(p, along=snapshot, offset=cost, edge='wrap')",
            SchemaError,
            r'declared dtype: float',
            id='a-named-offset-is-integral-58',
        ),
        pytest.param(
            "shift(p, along=snapshot, offset=horizon, edge='wrap')",
            DimensionError,
            r"Declare 'horizon' over dims without 'snapshot'",
            id='a-named-offset-does-not-span-the-axis-it-steps-along',
        ),
        pytest.param(
            'sum_back(p, along=snapshot, window=cost)',
            SchemaError,
            r'declared dtype: float',
            id='a-named-width-is-integral',
        ),
        pytest.param(
            'sum_back(p, along=snapshot, window=horizon, within=snapshot[rep])',
            DimensionError,
            r"'horizon' varies over \['snapshot'\], which the expression carries and within= groups into",
            id='a-width-along-the-axis-is-not-read-at-the-row-and-at-its-group',
        ),
        pytest.param(
            'sum_back(load, along=snapshot, window=bus_lead, within=snapshot[bus])',
            DimensionError,
            r"can give different windows\. Use an alias of \['bus'\]",
            id='a-width-is-not-read-at-the-row-and-at-its-group',
        ),
        pytest.param(
            "shift(load, along=snapshot, offset=bus_lead, edge='wrap', within=snapshot[bus])",
            DimensionError,
            r"can give different offsets\. Use an alias of \['bus'\]",
            id='an-offset-is-not-read-at-the-row-and-at-its-group',
        ),
        pytest.param(
            "shift(p, along=snapshot, offset=-spinup, edge='wrap')",
            SchemaError,
            r'negates a named offset',
            id='a-named-offset-is-not-negated-at-the-call-62',
        ),
        pytest.param(
            'sum_back(p, along=snapshot, window=-spinup)',
            SchemaError,
            r'A width has no sign',
            id='a-named-width-has-no-direction-to-negate',
        ),
        pytest.param(
            "shift(p, along=snapshot, offset=bus_lead, edge='wrap')",
            DimensionError,
            r"varies over \['bus'\], which the expression does not carry",
            id='a-named-offset-is-read-where-the-expression-has-a-coordinate',
        ),
        pytest.param(
            'sum(cost, over=generator, by=gen_zone[zone])',
            DimensionError,
            r"the operand is over 'generator' and not over 'snapshot'.*sum\(at\(cost, by=gen_zone\[generator\]\)",
            id='a-grouped-sum-needs-the-keys-it-joins-on',
        ),
        pytest.param(
            "shift(cost, along=generator, offset=1, edge='wrap', within=gen_zone[zone])",
            DimensionError,
            r"within=gen_zone\[zone\]\) joins on \['snapshot'\]",
            id='a-partition-needs-the-keys-it-joins-on',
        ),
    ],
)
def test_an_ill_dimensioned_expression_is_rejected(expr, error, match):
    """The class says what is wrong: a dim rule broken is a `DimensionError`, and anything else a `SchemaError`.

    A dim fault under a bare `sum()` was a `SchemaError`, because the bare sum
    met it while it was built, and the same fault under a sum over a named dim
    was a `DimensionError`.
    """
    with pytest.raises(error, match=match):
        _dims(expr)


@pytest.mark.parametrize(
    ('expression', 'dims'),
    [
        pytest.param('at(zone_cap, by=gen_zone[zone])', {'gen_zone'}, id='an-operand-over-no-member-lands-on-it'),
        pytest.param(
            'at(at(zone_cap, by=gen_zone[zone]), by=gen_zone[generator, snapshot])',
            {'generator', 'snapshot'},
            id='a-second-at-spreads-it-onto-the-members',
        ),
        pytest.param(
            'at(zone_load, by=gen_zone[zone])', {'generator', 'snapshot'}, id='an-operand-over-a-member-stays-flat'
        ),
        pytest.param(
            'at(zone_load, by=gen_zone[snapshot, zone])', {'gen_zone'}, id='an-operand-read-at-a-named-member-lands'
        ),
    ],
)
def test_a_lookup_through_a_mapping_of_a_dimension_with_members_is_over_it_or_over_its_members(expression, dims):
    assert _dims(expression) == dims


def test_an_outer_product_is_legal_and_carries_both_dim_sets():
    """Binary ops union. Requiring subset instead would reject the convex
    piecewise epigraph, which multiplies a per-segment slope by a per-snapshot
    variable on purpose. The guard is the constraint rule below: the *frame*
    has to declare the result."""
    assert _dims('cost + load') == {'generator', 'snapshot', 'bus'}, (
        'a binary operator unions its two sides rather than requiring one to contain the other'
    )


# ---------------------------------------------------------------------------
# entry-level rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('patch', 'match'),
    [
        pytest.param(
            {'constraints.stray': {'dims': ['snapshot'], 'expression': 'p <= p_max'}},
            r"carries dims \['generator'\] that are not in its dims:",
            id='stray-dim-in-a-constraint',
        ),
        pytest.param(
            {'constraints.unused': {'dims': ['snapshot', 'generator', 'bus'], 'expression': 'p <= p_max'}},
            r"does not carry \['bus'\]",
            id='dims-dim-the-equation-never-uses',
        ),
        pytest.param(
            {'variables.cap': {'dims': ['generator'], 'where': 'load > 0'}},
            r"where-parameter 'load' reads dims \['bus', 'snapshot'\]",
            id='where-dim-outside-the-frame',
        ),
        pytest.param(
            {'variables.cap': {'dims': ['generator'], 'where': 'snapshot > 0'}},
            "where-dimension 'snapshot'",
            id='where-comparison-on-a-dim-outside-the-frame',
        ),
        pytest.param(
            {'variables.cap': {'dims': ['generator'], 'bounds': {'lower': 0, 'upper': 'load'}}},
            r"bounds.upper parameter 'load' has dims \['bus', 'snapshot'\]",
            id='bound-parameter-dim-outside-dims',
        ),
        pytest.param(
            {'variables.cap': {'dims': ['generator'], 'domain': 'binary', 'bounds': {'upper': 'load'}}},
            r"bounds.upper parameter 'load' has dims \['bus', 'snapshot'\]",
            id='bound-parameter-dim-outside-dims-on-a-binary',
        ),
    ],
)
def test_an_ill_dimensioned_entry_is_rejected(patch, match):
    with pytest.raises(DimensionError, match=match):
        _spec(**patch)


class TestTheEdgeRulesAreDecidedAtLoad:
    """A file accepted by one door and refused by the next is the bug these close (#193).

    Every rule here is decidable from the file: whether the operand carries a
    variable, whether the offset is named, what the edge is written as.
    """

    BASE: ClassVar[dict[str, Any]] = {
        'dimensions': {'t': {'dtype': 'int', 'ordered': True}, 'g': {'dtype': 'str', 'ordered': True}},
        'parameters': {'cap': {'dims': ['g']}, 'lead': {'dims': ['g'], 'dtype': 'int'}},
        'variables': {'p': {'dims': ['t', 'g'], 'bounds': {'lower': 0, 'upper': 1}}},
        'constraints': {'k': {'dims': ['t', 'g'], 'expression': 'p <= 1'}},
    }

    def _refused(self, expression: str) -> str:
        """The message `to_spec` refuses *expression* with — a `SchemaError`, since every rule here is resolution's."""
        raw = varied(self.BASE, **{'constraints.k.expression': expression})
        with pytest.raises(SchemaError) as caught:
            to_spec(raw)
        return str(caught.value)

    @pytest.mark.parametrize(
        ('expression', 'fragment'),
        [
            pytest.param(
                'p <= shift(cap, along=g, offset=1)',
                'leaves the vacated positions with no value',
                id='a-shift-over-data-with-no-edge',
            ),
            pytest.param(
                'p <= shift(p, along=t, offset=lead)',
                'a named offset cannot leave its vacated positions absent yet',
                id='a-named-offset-with-no-edge',
            ),
            pytest.param(
                'p <= shift(p, along=t, offset=1, edge=2)',
                'over a variable only edge=0 is allowed',
                id='a-nonzero-edge-over-a-variable',
            ),
            pytest.param(
                'p <= sum_back(p, along=t, window=2, edge=0)',
                "takes 'wrap' or nothing",
                id='a-numeric-edge-on-a-window',
            ),
            pytest.param(
                "p <= shift(p, along=t, offset=1.5, edge='wrap')",
                'must be a whole number',
                id='a-fractional-amount',
            ),
        ],
    )
    def test_an_edge_rule_is_refused_by_to_spec(self, expression, fragment):
        assert fragment in self._refused(expression)

    @pytest.mark.parametrize('width', ['0', '1.5', '-2'], ids=['zero', 'fractional', 'negative'])
    def test_a_literal_width_below_one_is_refused_by_to_spec(self, width):
        """A negative literal once slipped past the load-time test.

        The sign was stripped before the `at least 1` comparison, so `-2` was
        tested as `2` and reached lowering, which asserted (#222).
        """
        assert 'at least 1' in self._refused(f'p <= sum_back(p, along=t, window={width})')

    def test_a_zero_step_vacates_nothing_and_needs_no_edge(self):
        """`shift(x, offset=0)` reaches every coordinate from itself.

        The refusal above exists because vacated positions have no value; a
        literal zero vacates none, so there is nothing for an `edge=` to answer
        for. A *named* offset may be zero in the data and is not known here.
        """
        to_spec(varied(self.BASE, **{'constraints.k.expression': 'p <= shift(cap, along=g, offset=0)'}))


# ---------------------------------------------------------------------------
# what a condition reads
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('condition', 'expected'),
    [
        pytest.param('p_max > 0', {'generator'}, id='a-parameter-through-its-own-dims'),
        pytest.param('snapshot == 0', {'snapshot'}, id='a-dimension-through-itself'),
        pytest.param('position(snapshot) == 0', {'snapshot'}, id='a-position-through-the-axis-it-counts'),
        pytest.param('snapshot[bus] == "b1"', {'snapshot'}, id='a-mapping-through-the-dim-it-maps-out-of'),
        pytest.param(
            'gen_zone[zone] == "z1"',
            {'generator', 'snapshot'},
            id='a-mapping-of-a-dimension-with-members-through-both-keys',
        ),
        pytest.param(
            'gen_zone[generator, snapshot]', {'generator', 'snapshot'}, id='a-dimension-with-members-the-same'
        ),
        pytest.param('snapshot[rep] == 3', {'snapshot'}, id='a-map-into-its-own-dimension-through-its-key'),
        pytest.param(
            'position(snapshot, within=snapshot[rep]) == 0', {'snapshot'}, id='a-position-within-a-representative'
        ),
        pytest.param(
            'position(generator, within=gen_zone[zone]) == 0',
            {'generator', 'snapshot'},
            id='a-position-within-a-group-of-a-mapping-of-a-dimension-with-members-reads-both-keys',
        ),
        pytest.param(
            'position(generator, within=generator[zone]) == 0',
            {'generator'},
            id='a-position-within-one-named-value-column-reads-the-key',
        ),
        pytest.param('p_max > 0 AND snapshot == 0', {'generator', 'snapshot'}, id='a-conjunction-reads-both-sides'),
        pytest.param('NOT p_max > 0', {'generator'}, id='a-negation-reads-what-it-negates'),
        pytest.param('False', set(), id='a-literal-reads-nothing'),
    ],
)
def test_a_condition_is_read_at_the_coordinates_its_leaves_are_read_at(namespace, condition, expected):
    """The dim rule for the condition side."""
    where = where_of(condition, namespace, 'test')

    assert where is not None, 'a condition the connectives cannot settle survives the fold'
    assert where.dims == tuple(sorted(expected))


def test_a_condition_that_admits_every_row_has_no_leaves_left_to_read(namespace):
    """`where_of` folds an always-true mask to `None`, so there is no node to ask."""
    assert where_of('True', namespace, 'test') is None, 'folded away, not a condition over nothing'


def test_the_frame_check_and_the_reading_walk_the_same_leaves(namespace):
    """One rule, two readers — the check reports per leaf and so cannot take the union.

    A condition outside the frame is refused by the *name* of the leaf that
    left it, and that leaf is one `Mask.dims` counted: a check passing a mask
    the builder then reads wider would be the divergence this shares a walk to
    prevent.
    """
    where = where_of('p_max > 0', namespace, 'test')
    assert where is not None

    assert where.dims == ('generator',), 'read at the generator axis'
    with pytest.raises(DimensionError, match=r"where-parameter 'p_max' reads dims \['generator'\]"):
        _check_condition_dims(where, frozenset({'snapshot'}), 'test', namespace.spec)


@pytest.mark.parametrize(
    ('condition', 'expected'),
    [
        pytest.param('p_max > 0', {'p_max'}, id='a-parameter-comparison-names-the-parameter'),
        pytest.param('cost', {'cost'}, id='a-parameter-bare-names-the-parameter'),
        pytest.param('p', {'p'}, id='a-variable-bare-names-the-variable'),
        pytest.param('snapshot[bus] == "b1"', {'snapshot'}, id='a-mapping-comparison-names-the-mapping'),
        pytest.param('gen_zone[generator, snapshot]', {'gen_zone'}, id='a-dimension-named-by-its-members-names-it'),
        pytest.param('snapshot == 0', set(), id='a-dimension-names-nothing-it-is-a-coordinate'),
        pytest.param('position(snapshot) == 0', set(), id='a-position-names-nothing'),
        pytest.param('p_max > 0 AND snapshot == 0', {'p_max'}, id='a-conjunction-drops-the-dimension-side'),
        pytest.param(
            'p_max > 0 AND snapshot[bus] == "b1"', {'p_max', 'snapshot'}, id='a-conjunction-unions-both-names'
        ),
        pytest.param('NOT p_max > 0', {'p_max'}, id='a-negation-names-what-it-negates'),
        pytest.param('False', set(), id='a-literal-names-nothing'),
    ],
)
def test_a_condition_names_the_entries_its_leaves_test(namespace, condition, expected):
    """A dimension names no entry — it is a coordinate — so `names_read` drops it where `dims` keeps it."""
    where = where_of(condition, namespace, 'test')

    assert where is not None, 'a condition the connectives cannot settle survives the fold'
    assert where.names_read == expected


def test_names_read_takes_both_sides_of_a_column_pair():
    """The one leaf that names two entries — two maps compared on the dimension they share.

    BASE has one mapping per dimension, so the pair is built directly rather than
    resolved from a condition string.
    """
    where = DimensionTablePairComparison('from_bus', 'bus', 'to_bus', 'bus', '!=', ('line',))

    assert Mask(where).names_read == {'from_bus', 'to_bus'}, 'a column pair names both maps it compares'


# ---------------------------------------------------------------------------
# a named expression's declared frame
# ---------------------------------------------------------------------------

#: A quantity over every snapshot and generator, with its dims declared.
FRAMED = varied(DISPATCH_MODEL, **{'expressions.limit': {'dims': ['snapshot', 'generator'], 'expression': 'p * p_max'}})


def test_a_declared_frame_is_the_frame_as_written():
    """A plain entry's frame was its body's, in file order; declared, it is the dims: as written."""
    spec = to_spec(
        varied(FRAMED, **{'expressions.limit': {'dims': ['generator', 'snapshot'], 'expression': 'p * p_max'}})
    )
    assert spec.program.expressions['limit'].dims == ('generator', 'snapshot')
    assert spec.to_dict()['expressions']['limit']['dims'] == ['generator', 'snapshot'], 'and it round-trips'


def test_a_body_outside_its_declared_frame_is_refused():
    wide = varied(DISPATCH_MODEL, **{'expressions.limit': {'dims': ['generator'], 'expression': 'p * p_max'}})
    with pytest.raises(DimensionError, match=r"the body carries dims \['snapshot'\] outside the dims: \['generator'\]"):
        to_spec(wide)


@pytest.mark.parametrize(
    ('patch', 'extra', 'subject'),
    [
        pytest.param(
            {'expressions.limit': {'dims': ['snapshot', 'generator'], 'expression': 'p_max'}},
            "['snapshot']",
            'the expression is not',
            id='a-plain-expression',
        ),
        pytest.param(
            {
                'parameters.flag': {'dims': ['generator'], 'dtype': 'bool'},
                'expressions.limit': {
                    'dims': ['snapshot', 'generator'],
                    'cases': {'flagged': {'when': 'flag', 'expression': 'p_max'}},
                    'otherwise': 5,
                },
            },
            "['snapshot']",
            'no case value and no `when:` is',
            id='cases',
        ),
    ],
)
def test_a_dims_that_gives_a_dim_the_expression_is_not_indexed_over_is_refused(patch, extra, subject):
    """Such a `dims:` loaded, and a reference read the expression as constant along the extra dim.

    Substituted where the name stands, the expression did not load: `sum(limit, over=snapshot)` loaded where
    `sum(p_max, over=snapshot)` is refused, and specsolve could not build it. In a constraint the extra dim
    only built the same row once per snapshot.
    """
    with pytest.raises(
        DimensionError,
        match=re.escape(f"Named expression 'limit': dims: gives {extra}, but {subject} indexed over {extra}"),
    ):
        to_spec(varied(DISPATCH_MODEL, **patch))


def test_a_row_over_more_dims_than_the_entry_it_reads_is_refused():
    """A row over `snapshot` that reads an entry over `generator` alone would be the same row once per snapshot."""
    row = {'constraints.capped': {'dims': ['snapshot', 'generator'], 'expression': 'cap <= 10'}}
    with pytest.raises(DimensionError, match=r"does not carry \['snapshot'\], which its dims: declares"):
        to_spec(varied(DISPATCH_MODEL, **row, **{'expressions.cap': 'sum(p, over=snapshot) - p_max'}))


# ---------------------------------------------------------------------------
# every expression node states its dims
# ---------------------------------------------------------------------------

#: Every spec in the repository, before and after each expansion pair.
EVERY_SPEC = [
    *SPECS,
    *sorted((Path(__file__).parent / 'expand').glob('*/*.yaml')),
    Path(__file__).parent / 'typesetting' / 'golden' / 'model.yaml',
]


def _derived(node: Expression, spec: Spec) -> frozenset[str]:
    """The dims of *node* by the rules of the language reference, derived from the spec without reading ``dims``."""
    if isinstance(node, Constant):
        return frozenset()
    if isinstance(node, ParameterReference):
        return frozenset({**spec.parameters, **spec.given.parameters}[node.name].dims)
    if isinstance(node, VariableReference):
        return frozenset({**spec.variables, **spec.given.variables, **spec.given.expressions}[node.name].dims or ())
    if isinstance(node, Dual):
        return frozenset({**spec.constraints, **spec.given.constraints}[node.constraint].dims)
    if isinstance(node, ExpressionReference):
        return _derived(node.body, spec)
    if isinstance(node, Cases):
        return frozenset().union(*(_derived(r.value, spec) | frozenset(r.when.dims) for r in node.regions))
    if isinstance(node, Join):
        joined = _derived(node.operand, spec) - set(node.columns.joined_dims)
        return joined | set(node.columns.grouped_dims)
    if isinstance(node, Sum):
        return _derived(node.operand, spec) - {axis.dimension for axis in node.over if axis.column is None}
    if isinstance(node, Translate | WindowSum):
        return _derived(node.operand, spec)
    return frozenset().union(*(_derived(child, spec) for child in children(node)))


def _expressions(root: object) -> Iterator[Expression]:
    """Every expression node reachable from *root*, a program or any part of one, each once."""
    seen: set[int] = set()
    stack = [root]
    while stack:
        item = stack.pop()
        if id(item) in seen or isinstance(item, str | int | float | bool | None):
            continue
        seen.add(id(item))
        if isinstance(item, EXPRESSION_NODES):
            yield cast('Expression', item)
        if isinstance(item, Mapping):
            stack.extend(item.values())
        elif isinstance(item, tuple | list | frozenset):
            stack.extend(item)
        elif is_dataclass(item):
            stack.extend(getattr(item, f.name) for f in fields(item))


@pytest.mark.parametrize('path', EVERY_SPEC, ids=lambda path: str(path.relative_to(Path(__file__).parent.parent)))
def test_every_expression_node_states_its_dims_sorted_by_name(path):
    """A consumer read a node's dims by deriving them again, as the loader did to check them and then threw away."""
    spec = spec_of(path)
    for loaded in (spec, spec.expand()):
        nodes = list(_expressions(loaded.program))
        assert nodes, f'{path.name} lowers to no expression node'
        for node in nodes:
            derived = _derived(node, loaded)
            assert node.dims == tuple(sorted(derived)), (
                f'{type(node).__name__} in {path.name} states {node.dims}, and the rules give {sorted(derived)}, '
                f'sorted by name'
            )


#: Two operator faults, each in an entry of its own.
TWO_DIM_FAULTS = {
    'constraints.over_bus': {'dims': [], 'expression': 'sum(sum(p, over=bus), over=generator) <= 1'},
    'constraints.along_bus': {
        'dims': ['generator'],
        'expression': "shift(cost, along=snapshot, offset=1, edge='wrap') <= 1",
    },
}


@pytest.mark.parametrize(
    ('patch', 'error', 'listed'),
    [
        pytest.param(TWO_DIM_FAULTS, DimensionError, ['sum(over=bus)', 'shift(along=snapshot)'], id='two-dim-faults'),
        pytest.param(
            {**TWO_DIM_FAULTS, 'constraints.typo': {'dims': [], 'expression': 'sum(nothing) <= 1'}},
            SchemaError,
            ['sum(over=bus)', 'shift(along=snapshot)', "'nothing'"],
            id='and-a-name-nothing-declares',
        ),
        pytest.param(
            {
                'constraints.read': {
                    'dims': ['generator'],
                    'where': 'at(cost > 0, by=generator[bus])',
                    'expression': 'sum(p, over=snapshot) <= 1',
                }
            },
            DimensionError,
            ["joins on ['bus'], which the condition does not carry"],
            id='a-condition-read-through-a-dim-it-lacks',
        ),
    ],
)
def test_every_fault_resolution_meets_is_listed_under_the_class_of_what_is_wrong(patch, error, listed):
    """A dim fault met while a node was built was a `SchemaError`, and the same fault met later a `DimensionError`."""
    with pytest.raises(error) as raised:
        _spec(**patch)
    missing = [text for text in listed if text not in str(raised.value)]
    assert not missing, f'every fault is listed, not the first: {missing} are absent'


@pytest.mark.parametrize('path', SPECS, ids=lambda path: str(path.relative_to(EXAMPLES)))
def test_the_order_a_file_writes_dimensions_in_reaches_no_value_of_the_program(path):
    """An entry kept the order its `dims:` wrote, and a frame the loader derived took the order `dimensions:`
    declares. Two files that differ only in those orders loaded to different programs."""
    spec = to_spec(path)
    data = sets_reversed(spec.to_dict())
    reversed_order = to_spec({**data, 'dimensions': dict(reversed(cast('dict', data['dimensions']).items()))})
    assert reversed_order.program == spec.program, 'the order of dimensions: and of every dims: changes no value'
    assert reversed_order.expand().program == spec.expand().program, 'nor of the program its expansion lowers to'


@pytest.mark.parametrize('path', SPECS, ids=lambda path: str(path.relative_to(EXAMPLES)))
def test_the_order_a_file_writes_a_list_in_reaches_no_value_of_the_spec(path):
    """A spec held each `dims:` list and each side of a mapping as its file wrote them, so two files that state
    one spec loaded to two specs, and wrote back two texts."""
    spec = to_spec(path)
    backwards = to_spec(sets_reversed(spec.to_dict()))
    assert backwards == spec, (
        'every dims:, one_of: and kwargs: list and each side of a mapping is sorted as the spec loads'
    )
    assert backwards.to_yaml() == spec.to_yaml(), 'so the spec writes back one text'


@pytest.mark.parametrize('path', SPECS, ids=lambda path: str(path.relative_to(EXAMPLES)))
def test_the_order_a_file_lists_its_entries_in_reaches_no_value_of_the_spec(path):
    """A spec held each section's entries in the order its file listed them, so two files that state one spec
    wrote back two texts and lowered to programs that list their entries in two orders."""
    spec = to_spec(path)
    backwards = to_spec(entries_reversed(spec.to_dict()))
    assert backwards.to_yaml() == spec.to_yaml(), 'the entries of each section are sorted as the spec loads'
    for section in (
        'dimensions',
        'dimension_tables',
        'parameters',
        'conditions',
        'variables',
        'expressions',
        'constraints',
        'sos',
        'piecewise',
        'assumptions',
    ):
        assert list(getattr(backwards.program, section)) == list(getattr(spec.program, section)), (
            f'so the program lists its {section} in one order'
        )


def _dims_tuples(root: object) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Every ``dims`` and ``frame`` a program holds, at any depth, under the name of the class that holds it.

    `Mask.dims` and `DimensionTable.dims` are properties rather than fields, so the walk asks for them.
    """
    seen: set[int] = set()
    stack = [root]
    while stack:
        item = stack.pop()
        if id(item) in seen or isinstance(item, str | int | float | bool | None):
            continue
        seen.add(id(item))
        if isinstance(item, Mask | DimensionTable):
            yield type(item).__name__, item.dims
        if isinstance(item, Mapping):
            stack.extend(item.values())
        elif isinstance(item, tuple | list | frozenset):
            stack.extend(item)
        elif is_dataclass(item) and not isinstance(item, type):
            for f in fields(item):
                value = getattr(item, f.name)
                if f.name in ('dims', 'frame') and isinstance(value, tuple):
                    yield type(item).__name__, value
                else:
                    stack.append(value)


@pytest.mark.parametrize('path', SPECS, ids=lambda path: str(path.relative_to(EXAMPLES)))
def test_every_dims_of_the_program_is_sorted_by_name(path):
    spec = to_spec(path)
    for loaded in (spec, spec.expand()):
        found = list(_dims_tuples(loaded.program))
        assert found, f'{path.name} holds no dims'
        unsorted = [(holder, dims) for holder, dims in found if list(dims) != sorted(dims)]
        assert not unsorted, f'{path.name}: these dims are not sorted by name: {unsorted[:3]}'


@pytest.mark.parametrize(
    'condition',
    [
        pytest.param('zone_of[generator, snapshot]', id='the-members-of-the-dimension'),
        pytest.param("zone_of[zone] == 'north'", id='a-mapping-against-a-label'),
        pytest.param('zone_of[zone] == home_of[zone]', id='a-mapping-against-another'),
    ],
)
def test_a_condition_on_a_table_states_its_key_dims_sorted_by_name(condition):
    """A condition on a mapping stated the dims in the order the mapping lists its key."""
    backwards = {'over': ['snapshot', 'generator'], 'missing': 'absent'}
    patch = {
        'dimensions.zone_of': backwards,
        'dimensions.home_of': backwards,
        'mappings.zone_of.zone': {'dim': 'zone'},
        'mappings.home_of.zone': {'dim': 'zone'},
        'variables.p.where': condition,
    }
    where = _spec(**patch).program.variables['p'].where
    assert where is not None
    assert [dims for _, dims in _dims_tuples(where.root)] == [('generator', 'snapshot')], (
        'the condition states the key dims of the flat view, sorted by name'
    )


def test_a_dimension_takes_no_float_labels():
    """A label is matched by equality, which a float computed two ways does not keep."""
    with pytest.raises(SchemaError, match=r"dimensions\.snapshot\.dtype: Input should be 'int', 'str' or 'datetime'"):
        _spec(**{'dimensions.snapshot.dtype': 'float'})

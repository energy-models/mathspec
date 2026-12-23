# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""A dimension that is an alias of another: the same labels under a second name, so an entry is over them twice."""

from typing import Any

import pytest
import yaml

from mathspec import advice, to_spec, typeset
from mathspec.errors import LanguageError
from tests.fixtures import SMALL_MODEL, varied

#: `g` twice: `from_g` is an alias of it, `link` a parameter over both, and a constraint reading the far end.
TWICE: dict[str, Any] = varied(
    SMALL_MODEL,
    **{
        'dimensions.from_g': {'alias': 'g'},
        'parameters.link': {'dims': ['from_g', 'g'], 'missing': 0},
        'constraints.inflow': {'dims': ['g'], 'expression': 'p == sum(link * at(p, by=from_g[g]), over=from_g)'},
    },
)


def test_an_alias_has_the_labels_dtype_and_order_of_its_dimension():
    dimension = to_spec(TWICE).program.dimensions['from_g']
    assert dimension.alias == 'g', 'the program names the dimension whose labels the alias has'
    assert (dimension.dtype, dimension.ordered) == ('str', True), 'dtype and order come from g'


def test_an_alias_is_ordered_where_its_dimension_is():
    """`shift` along an alias steps as it does along the dimension it aliases."""
    ramp = {'dims': ['from_g'], 'expression': 'x >= shift(x, along=from_g, offset=1, edge=0)'}
    to_spec(varied(TWICE, **{'variables.x': {'dims': ['from_g']}, 'constraints.ramp': ramp}))


def test_an_alias_writes_back_only_its_alias():
    spec = to_spec(TWICE)
    assert yaml.safe_load(spec.to_yaml())['dimensions']['from_g'] == {'alias': 'g'}, 'the alias sets nothing else'
    assert to_spec(spec.to_yaml()) == spec, 'the file round-trips'


@pytest.mark.parametrize('fmt', ['markdown', 'latex', 'typst'])
def test_an_alias_prints_as_a_primed_index_over_the_same_set(fmt: str):
    """The read through the alias is the identity, so the far end prints at the primed index, not through a function."""
    out = typeset(to_spec(TWICE), fmt)
    assert "g'" in out, 'the alias is the index of g, primed'
    assert 'from_g(' not in out and 'g(' not in out.replace("g'", ''), 'the identity table prints no function'


@pytest.mark.parametrize(
    ('patch', 'message'),
    [
        pytest.param(
            {'dimensions.from_g': {'alias': 'g', 'dtype': 'int'}},
            "is an alias of 'g', and takes its dtype, labels and order from it. Delete dtype:, or set it on 'g'.",
            id='a-dtype-of-its-own',
        ),
        pytest.param(
            {'dimensions.from_g': {'alias': 'g', 'ordered': False}},
            'Delete ordered:',
            id='an-order-of-its-own',
        ),
        pytest.param(
            {'dimensions.from_g': {'alias': 'g', 'over': ['g'], 'missing': 'absent'}},
            'Delete over:',
            id='members-of-its-own',
        ),
        pytest.param(
            {'dimensions.from_g': {'alias': 'nope'}},
            "Dimension 'from_g': alias: 'nope' is no declared dimension.",
            id='an-undeclared-dimension',
        ),
        pytest.param(
            {'dimensions.from_g': {'alias': 'from_g'}},
            "Dimension 'from_g': alias: 'from_g' is the dimension itself.",
            id='itself',
        ),
        pytest.param(
            {'dimensions.from_g': {'alias': 'g'}, 'dimensions.to_g': {'alias': 'from_g'}},
            "Dimension 'to_g': alias: 'from_g' is an alias of 'g' itself. Write alias: g.",
            id='an-alias-of-an-alias',
        ),
        pytest.param(
            {'dimensions.from_g': {'alias': 'g'}, 'mappings.from_g.h': {'dim': 'h'}},
            "mappings: 'from_g' is an alias of 'g', and an alias has no mappings of its own. Declare them on the "
            'dimension it is an alias of: mappings: g:.',
            id='a-mapping-under-the-alias',
        ),
    ],
)
def test_an_alias_that_says_more_or_less_than_its_dimension_is_refused(patch: dict[str, Any], message: str):
    with pytest.raises(LanguageError) as caught:
        to_spec(varied(SMALL_MODEL, **patch))
    assert message in str(caught.value)


@pytest.mark.parametrize(
    ('frame', 'expression', 'indexed'),
    [
        pytest.param(['g'], 'p == sum(sum(w, over=g), over=from_g, by=from_g[g])', "w_{g',g''}", id='under-g'),
        pytest.param(['from_g', 'g'], 'x == sum(sum(w, over=g), over=from_g)', "w_{g'',g'''}", id='under-both'),
        pytest.param(['from_g', 'g'], 'x == sum(sum(w, over=from_g), over=g)', "w_{g''',g''}", id='under-both-swapped'),
    ],
)
def test_a_sum_inside_an_entry_over_the_alias_takes_an_index_of_its_own(
    frame: list[str], expression: str, indexed: str
):
    """A sum over `g` inside a sum over its alias printed `w_{g',g'}`: its dummy took the alias's own index.

    The alias prints as `g'`, and a reduction primes its dummy once per
    enclosing use of the dimension, so the sum over `g` under `∀ g` also
    printed `g'`, and the two indices of `w` read as one. Under `∀ g', g`
    both sums printed `g''`: the inner dummy skipped every dimension's index
    but not the dummy of the sum around it.
    """
    spec = to_spec(
        varied(
            SMALL_MODEL,
            **{
                'dimensions.from_g': {'alias': 'g'},
                'variables.w': {'dims': ['from_g', 'g']},
                'variables.x': {'dims': ['from_g', 'g']},
                'constraints.out': {'dims': frame, 'expression': expression},
            },
        )
    )
    assert indexed in typeset(spec, 'markdown'), 'each sum takes an index no dimension and no enclosing sum prints'


#: `from_h` is an alias of `h`, and no mapping and no entry other than `p` is over either.
ALIASED_H: dict[str, Any] = varied(
    SMALL_MODEL, mappings={}, variables={'p': {'dims': ['g']}}, **{'dimensions.from_h': {'alias': 'h'}}
)


@pytest.mark.parametrize(
    ('patch', 'unused'),
    [
        pytest.param({}, ['from_h', 'h'], id='nothing-uses-the-alias'),
        pytest.param({'variables.w': {'dims': ['from_h']}}, [], id='an-entry-is-over-the-alias'),
    ],
)
def test_the_table_an_alias_implies_reaches_no_dimension(patch: dict[str, Any], unused: list[str]):
    """An alias nothing used drew no advice: the mapping it implies counted as a column over both dimensions."""
    notes = advice(varied(ALIASED_H, **patch))
    assert [n.subject for n in notes if n.kind == 'never-an-axis'] == unused, (
        'an unused alias is advised, and an alias in use reaches the dimension whose labels it has'
    )


def test_a_condition_compares_the_label_an_alias_reads():
    """`from_g[g] == 'a'` was refused as a column of a dimension: a condition did not read the mapping the alias implies."""
    out = typeset(to_spec(varied(TWICE, **{'parameters.link.where': "from_g[g] == 'a'"})), 'markdown')
    assert "only where $`g' = " in out, 'the condition reads the label at the primed index'


@pytest.mark.parametrize(
    ('over', 'call', 'frame', 'indexed'),
    [
        pytest.param('from_g', 'at(w, by=g[from_g])', 'g', 'w_{g}', id='onto-the-dimension'),
        pytest.param('g', 'at(w, by=from_g[g])', 'from_g', "w_{g'}", id='onto-the-alias'),
    ],
)
def test_a_dimension_and_its_alias_each_read_the_other(over: str, call: str, frame: str, indexed: str):
    """`at(w, by=g[from_g])` was refused: `g` had no dimension table, so the rename went one way only."""
    spec = to_spec(
        varied(
            TWICE,
            **{
                'variables.w': {'dims': [over]},
                'variables.y': {'dims': [frame]},
                'constraints.renamed': {'dims': [frame], 'expression': f'y == {call}'},
            },
        )
    )
    assert spec.program.constraints['renamed'].rhs.dims == (frame,), 'the rename carries w onto the other name'
    assert f'= {indexed}' in typeset(spec, 'markdown'), 'the identity prints as the index it is read at'


def test_the_rename_onto_the_dimension_is_the_sum_it_replaces():
    """`at(w, by=g[from_g])` is over what `sum(w, over=from_g, by=from_g[g])` is over, and loads back from its YAML."""
    renamed = {
        form: to_spec(
            varied(
                TWICE,
                **{
                    'variables.w': {'dims': ['from_g', 'h']},
                    'constraints.renamed': {'dims': ['g', 'h'], 'expression': f'q == {form}'},
                },
            )
        )
        for form in ('at(w, by=g[from_g])', 'sum(w, over=from_g, by=from_g[g])')
    }
    at, summed = renamed.values()
    assert at.program.constraints['renamed'].rhs.dims == summed.program.constraints['renamed'].rhs.dims == ('g', 'h')
    assert to_spec(at.to_yaml()) == at, 'the rename writes back and loads as itself'


@pytest.mark.parametrize('dim', ['from_g', 'h'])
def test_a_mapping_named_after_an_alias_of_its_subject_is_refused(dim: str):
    """`g[from_g]` is the identity onto the alias, so a mapping of `g` takes the name of no alias of `g`."""
    with pytest.raises(LanguageError) as caught:
        to_spec(varied(TWICE, **{'mappings.g.from_g': {'dim': dim}}))
    assert (
        f"Mapping 'g[from_g]' has the name of 'from_g', an alias of 'g', and g[from_g] is already the column of "
        f'that alias. Give the mapping another name: g: {{<name>: {{dim: {dim}}}}}.'
    ) in str(caught.value)


def test_a_mapping_named_after_an_alias_of_another_dimension_loads():
    spec = to_spec(varied(TWICE, **{'mappings.h.from_g': {'dim': 'from_g'}}))
    assert spec.program.mappings_of('h') == ('from_g',), 'the alias of g is a free mapping name under h'


@pytest.mark.parametrize(
    ('patch', 'message'),
    [
        pytest.param(
            {
                'mappings.g.zone': {'dim': 'h'},
                'expressions.e': {'dims': ['h'], 'expression': 'sum(r, over=h, by=g[zone])'},
            },
            "sum(by=g[zone]): the columns this sum groups by, ['g', 'zone'], hold the whole key ['g']",
            id='a-mapping-beside-an-alias',
        ),
        pytest.param(
            {
                'variables.w': {'dims': ['from_g', 'g']},
                'expressions.e': {'dims': ['g'], 'expression': 'at(w, by=g[from_g])'},
            },
            "at(by=g[from_g]) reads through 'g', and the expression carries both 'g' and its alias ['from_g']",
            id='the-dimension-beside-its-alias',
        ),
        pytest.param(
            {
                'variables.w': {'dims': ['from_g', 'g']},
                'expressions.e': {'dims': ['g'], 'expression': 'at(w, by=from_g[g])'},
            },
            "and the expression carries both 'from_g' and its dimension ['g']",
            id='the-alias-beside-its-dimension',
        ),
    ],
)
def test_a_refusal_names_an_alias_as_an_alias(patch: dict[str, Any], message: str):
    """An alias was named as a member, and a mapping beside an alias was refused as a member of the dimension."""
    with pytest.raises(LanguageError) as caught:
        to_spec(varied(TWICE, **patch))
    assert message in str(caught.value)


@pytest.mark.parametrize(
    ('stepped', 'message'),
    [
        pytest.param(
            {'dims': ['g'], 'expression': 'p >= shift(p, along=g, offset=1, edge=0, within=g[from_g])'},
            "Constraint 'stepped': shift(within=g[from_g]): g[from_g] sends each label to itself, so each group has "
            "one label and every shift lands at the edge. Delete within=, or group by a mapping of 'g'.",
            id='shift-within-the-dimension',
        ),
        pytest.param(
            {'dims': ['from_g'], 'expression': 'x >= shift(x, along=from_g, offset=1, edge=0, within=from_g[g])'},
            "Constraint 'stepped': shift(within=from_g[g]): from_g[g] sends each label to itself, so each group has "
            "one label and every shift lands at the edge. Delete within=, or group by a mapping of 'g'.",
            id='shift-within-the-alias',
        ),
        pytest.param(
            {'dims': ['g'], 'expression': 'p >= sum_back(p, along=g, window=2, within=g[from_g])'},
            'so each group has one label and every window ends at the edge.',
            id='sum_back',
        ),
        pytest.param(
            {'dims': ['g'], 'expression': 'p >= 0', 'where': 'position(g, within=g[from_g]) == 0'},
            'so each group has one label and every label is at position 0.',
            id='position',
        ),
    ],
)
def test_a_step_within_a_dimension_and_its_alias_is_refused(stepped: dict[str, Any], message: str):
    """A shift within `g[from_g]` loaded: each group has one label, so it always landed at the edge."""
    with pytest.raises(LanguageError) as caught:
        to_spec(varied(TWICE, **{'variables.x': {'dims': ['from_g']}, 'constraints.stepped': stepped}))
    assert message in str(caught.value)


@pytest.mark.parametrize('dim', ['g', 'from_g'])
@pytest.mark.parametrize(
    'stepped',
    [
        pytest.param({'expression': 'v >= shift(v, along={d}, offset=1, edge=0, within={d}[h])'}, id='shift'),
        pytest.param({'expression': 'v >= sum_back(v, along={d}, window=2, within={d}[h])'}, id='sum_back'),
        pytest.param({'expression': 'v >= 0', 'where': 'position({d}, within={d}[h]) == 0'}, id='position'),
    ],
)
def test_a_step_within_a_mapping_beside_an_alias_loads(stepped: dict[str, str], dim: str):
    """The alias reads the mapping of its dimension, so it groups by one as its dimension does."""
    entry = {key: text.format(d=dim) for key, text in stepped.items()}
    to_spec(varied(TWICE, **{'variables.v': {'dims': [dim]}, 'constraints.stepped': {'dims': [dim], **entry}}))


def test_an_alias_reads_the_mappings_of_its_dimension():
    """`from_g[h]` was refused as no column of `from_g`: an entry over the alias read `g[h]` in two steps."""
    spec = to_spec(
        varied(
            TWICE,
            **{'constraints.through': {'dims': ['from_g'], 'expression': 'sum(p, over=g) >= at(r, by=from_g[h])'}},
        )
    )
    assert spec.program.constraints['through'].rhs.dims == ('from_g',), 'the read keeps the alias as its key'
    assert "r_{\\mathrm{h}(g')}" in typeset(spec, 'markdown'), 'the mapping prints applied to the primed index'


def test_the_one_step_read_is_the_two_step_read():
    """`at(r, by=from_g[h])` prints the row `at(at(r, by=g[h]), by=from_g[g])` prints."""
    reads = [
        to_spec(
            varied(TWICE, **{'constraints.through': {'dims': ['from_g'], 'expression': f'sum(p, over=g) == {call}'}})
        )
        for call in ('at(r, by=from_g[h])', 'at(at(r, by=g[h]), by=from_g[g])')
    ]
    one, two = (typeset(spec, 'latex').split('\\forall')[1] for spec in reads)
    assert one == two, 'both reads print the same row'


def test_a_condition_reads_a_mapping_through_an_alias():
    out = typeset(to_spec(varied(TWICE, **{'parameters.link.where': "from_g[h] == 'a'"})), 'markdown')
    assert "\\mathrm{h}(g') = " in out, 'the condition reads the mapping at the primed index'


@pytest.mark.parametrize('missing', ['absent', 'refused'])
def test_an_alias_reads_a_mapping_as_partial_as_its_dimension(missing: str):
    program = to_spec(varied(TWICE, **{'mappings.g.h.missing': missing})).program
    tables = program.dimension_tables
    assert tables['from_g'].partial == tables['g'].partial, 'the alias reads the same mapping, with its gaps'
    assert tables['from_g'].dim('h') == 'h', 'the column is over the dimension the mapping is onto'
    assert program.mappings_of('from_g') == (), 'an alias is the subject of no mapping'


def test_a_sum_by_a_mapping_through_an_alias_reads_the_operand_at_the_alias_first():
    """The refusal named `g` a member of `from_g`: `g` is the dimension `from_g` is an alias of."""
    with pytest.raises(LanguageError) as caught:
        to_spec(varied(TWICE, **{'constraints.c': {'dims': ['h'], 'expression': 'r >= sum(p, over=g, by=from_g[h])'}}))
    rewrite = 'sum(at(p, by=from_g[g]), over=from_g, by=from_g[h])'
    assert f"over=g names the dimension of 'from_g', which is one dimension here. Write {rewrite}." in str(caught.value)
    to_spec(varied(TWICE, **{'constraints.c': {'dims': ['h'], 'expression': f'r >= {rewrite}'}}))

# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The symbol table."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mathspec._typesetting import SymbolTable, to_latex, to_markdown, to_typst, typeset, typeset_symbols
from mathspec._typesetting.format import number
from mathspec._validation import to_spec
from mathspec.errors import SchemaError
from tests.fixtures import DISPATCH_MODEL, varied
from tests.typesetting import golden
from tests.typesetting.fixtures import EVERY_FORMAT, TYPST_SYMBOLS

if TYPE_CHECKING:
    from mathspec._typesetting import FormatName
    from mathspec._typesetting.format import Format
    from mathspec.spec import Spec


WITH_MARGINAL_COST = varied(
    DISPATCH_MODEL,
    **{'parameters.marginal_cost': {'dims': ['generator']}, 'objective.expression': 'sum(p * marginal_cost)'},
)


@pytest.mark.parametrize(
    ('render', 'symbols', 'fragments'),
    [
        pytest.param(
            to_latex,
            {
                'notation': 'latex',
                'dimensions': {'generator': {'index': 'u', 'set': r'\mathcal{U}'}},
                'names': {'p': r'\pi', 'marginal_cost': r'c^{\mathrm{marg}}'},
            },
            (r'\pi_{u,t}', r'c^{\mathrm{marg}}_{u}', r'u \in \mathcal{U}', r'\mathrm{load}_{t}'),
            id='latex',
        ),
        pytest.param(
            to_typst,
            TYPST_SYMBOLS,
            ('pi_(u,t)', 'bar(p)_(u)', 'u in cal(U)', 'upright("load")_(t)'),
            id='typst',
        ),
    ],
)
def test_the_table_prints_verbatim_and_the_rest_is_still_derived(render, symbols, fragments):
    """A symbol the table supplies, with its subscripts, is printed as written;
    `load` is in no table, so it is still derived."""
    out = render(WITH_MARGINAL_COST, symbols=symbols, legend=False)
    for fragment in fragments:
        assert fragment in out


DESCRIBED = varied(
    DISPATCH_MODEL,
    **{
        'dimensions.generator.description': 'dispatchable units',
        'parameters.p_max.description': 'installed capacity',
        'variables.p.description': 'output of a generator in a snapshot',
        'expressions.spend': {'expression': 'sum(p * cost, over=generator)', 'description': 'what a snapshot costs'},
        'objective.expression': 'sum(spend)',
    },
)


@EVERY_FORMAT
def test_a_description_reaches_the_legend_without_hiding_the_name(name: FormatName, fmt: Format):
    """The entry's own `description:` is what the legend reads — no
    sidecar involved, so a model carries its prose wherever it goes."""
    out = typeset(DESCRIBED, name)
    for text in (
        'dispatchable units',
        'installed capacity',
        'output of a generator in a snapshot',
        'what a snapshot costs',
    ):
        assert text in out
    assert 'generator' in out, 'the description sits beside the name, it does not replace it'


@EVERY_FORMAT
def test_a_named_expression_has_a_legend_row_exactly_while_its_symbol_prints(name: FormatName, fmt: Format):
    """The legend explains the symbols the equations print.

    Inlined, `spend` is substituted into the objective that reads it and prints
    no symbol, so it earns no row.
    """
    assert 'what a snapshot costs' in typeset(DESCRIBED, name)
    assert 'what a snapshot costs' not in typeset(DESCRIBED, name, inline_expressions=True)


DEFAULTED = varied(
    DISPATCH_MODEL,
    **{
        'dimensions.bus': {'dtype': 'str'},
        'mappings.generator.bus': {'dim': 'bus', 'missing': 'absent'},
        'parameters.p_max.missing': 1000,
        'parameters.cost.missing': 1,
        'parameters.load.missing': 0,
        'parameters.floor': {'dims': [], 'missing': -1},
        'parameters.online': {'dims': ['generator'], 'dtype': 'bool', 'missing': True},
        'parameters.p_set': {'dims': ['generator'], 'missing': 'absent'},
        'parameters.ramp': {'dims': ['generator']},
    },
)


@EVERY_FORMAT
def test_the_legend_prints_what_a_missing_row_means(name: FormatName, fmt: Format):
    """The legend printed a value and left out a reading, so `absent`, `0` and a partial map looked complete."""
    out = typeset(DEFAULTED, name)
    for shown in (
        fmt.math(number(1000, fmt)),
        fmt.math(number(-1, fmt)),
        fmt.math('1'),
        fmt.mono('true'),
        fmt.math(number(0, fmt)),
        fmt.mono('absent'),
    ):
        assert f'{shown} where the data has no row' in out
    absent = f'{fmt.mono("generator[bus]")} is {fmt.mono("absent")} where the data gives no label'
    assert absent in out, 'a mapping that may give no label says so beside its subject'
    assert out.count('where the data has no row') == 6, (
        'six parameters say what a missing row means; `ramp` keeps the default, refused, and says nothing'
    )
    assert out.count('where the data gives no label') == 2, (
        'the mapping says it under its subject and under its dimension'
    )


#: The dispatch model with a masked variable of each reading.
MASKED = varied(
    DISPATCH_MODEL,
    **{
        'parameters.on': {'dims': ['generator'], 'dtype': 'bool', 'missing': False},
        'variables.spill': {'dims': ['snapshot', 'generator'], 'where': 'on', 'missing': 0},
        'variables.store': {'dims': ['snapshot', 'generator'], 'where': 'on'},
    },
)


@EVERY_FORMAT
def test_the_legend_prints_what_a_masked_out_variable_means(name: FormatName, fmt: Format):
    """The legend printed a parameter's reading and not a variable's, so `missing: 0` on a variable was unseen."""
    out = typeset(MASKED, name)
    [row] = [line for line in out.splitlines() if fmt.mono('spill') in line and ' over ' in line]
    assert (
        f'{fmt.mono("spill")} over ' in row and f', {fmt.math(number(0, fmt))} where the mask leaves it out' in row
    ), row
    assert out.count('where the mask leaves it out') == 1, '`store` keeps the default, absent, and says nothing'


#: The dispatch model with a curve on it, so one model has two readings and one
#: table has to spell both.
CURVED = varied(
    DISPATCH_MODEL,
    **{
        'dimensions.bp': {'dtype': 'int', 'ordered': True},
        'parameters.bp_x': {'dims': ['generator', 'bp']},
        'parameters.bp_y': {'dims': ['generator', 'bp']},
        'variables.op_cost': {'dims': ['snapshot', 'generator'], 'bounds': {'lower': 0}},
        'piecewise.curve': {
            'along': 'bp',
            'dims': ['snapshot', 'generator'],
            'links': {'p': ['p', 'bp_x'], 'op_cost': ['op_cost', 'bp_y']},
        },
    },
)


def test_one_table_spells_the_entries_a_file_states_and_the_rows_they_state():
    """The weights are named after the entry, which no equation can carry, and the
    table that renames them has to render the file they came from too."""
    spec = to_spec(CURVED)
    table = {'notation': 'latex', 'names': {'curve_lam': r'\lambda'}}

    assert r'\lambda' not in to_latex(spec, symbols=table, legend=False), 'no weight stands where the curve prints'
    assert r'\lambda_{b,g,t}' in to_latex(spec.expand(), symbols=table, legend=False)


def test_a_misspelled_name_is_still_a_typo_where_a_formulation_could_have_emitted_it():
    with pytest.raises(SchemaError, match="Did you mean 'curve_lam'"):
        to_latex(CURVED, symbols={'notation': 'latex', 'names': {'curve_laam': 'x'}})


def test_a_table_spells_what_a_masked_curve_writes_for_a_left_out_element():
    """The set of a masked curve writes `_segment_ending`, and the table refused the name as not declared by the spec."""
    spec = to_spec(
        varied(CURVED, **{'parameters.flag': {'dims': ['generator'], 'dtype': 'bool'}, 'piecewise.curve.where': 'flag'})
    )
    table = {'notation': 'latex', 'names': {'curve_segment_ending': r'\zeta'}}

    assert r'\zeta' not in to_latex(spec, symbols=table, legend=False), 'no ending binary stands where the curve prints'
    assert r'\zeta' in to_latex(spec.expand(), symbols=table, legend=False), 'the ending binary prints under its symbol'


def _names(spec: Spec) -> set[str]:
    return {*spec.parameters, *spec.variables, *spec.expressions, *spec.constraints}


@pytest.mark.parametrize(
    'patch',
    [
        pytest.param({}, id='adjacency'),
        pytest.param({'piecewise.curve.method': 'sos2'}, id='sos2'),
        pytest.param({'piecewise.curve.method': 'convex'}, id='convex'),
        pytest.param(
            {
                'piecewise.curve.method': 'lp',
                'piecewise.curve.links': {'p': ['p', 'bp_x'], 'op_cost': ['op_cost', 'bp_y', '>=']},
            },
            id='lp',
        ),
        pytest.param(
            {
                'variables.u': {'dims': ['generator'], 'domain': 'binary', 'where': 'p_max > 0'},
                'piecewise.curve.activity': 'u',
            },
            id='a-gate-that-leaves-coordinates-ungated',
        ),
    ],
)
def test_a_table_spells_the_names_the_expansion_declares_and_no_other(patch):
    """A name any method could write counted as declared, so a table naming the
    chord of a curve that has none, or the curve's own set, was ignored rather
    than refused."""
    spec = to_spec(varied(CURVED, **patch))
    written = _names(spec.expand()) - _names(spec)
    reserved = {
        'curve',
        *(f'curve_{s}' for s in ('lam', 'convexity', 'convexity_ungated', 'chord', 'domain_lo', 'domain_hi')),
        *(f'curve_{s}' for s in ('segment', 'at_most_one', 'adjacency', 'adjacency_below', 'p', 'op_cost')),
        *(f'curve_{s}' for s in ('complete', 'increasing')),
    }
    assert written <= reserved, 'the reserved names cover every name the expansion writes'

    def accepted(name: str) -> bool:
        try:
            to_latex(spec, symbols={'notation': 'latex', 'names': {name: 'x'}}, legend=False)
        except SchemaError:
            return False
        return True

    assert {n for n in reserved if accepted(n)} == written


@pytest.mark.parametrize(
    ('symbols', 'match'),
    [
        pytest.param({'names': {'p_maxx': 'x'}}, "Did you mean 'p_max'", id='a-misspelled-name'),
        pytest.param(
            {'dimensions': {'generatr': {'index': 'g'}}},
            "Did you mean 'generator'",
            id='a-misspelled-dimension',
        ),
        pytest.param({'symbols': {'p': 'x'}}, 'unknown section', id='an-unknown-section'),
        pytest.param(
            {'descriptions': {'p': 'the output'}},
            r"unknown section\(s\) \['descriptions'\]",
            id='a-table-still-carrying-descriptions',
        ),
        pytest.param({'dimensions': {'generator': {'letter': 'g'}}}, 'unknown key', id='an-unknown-key'),
        pytest.param({'dimensions': ['generator']}, 'dimensions: must be a mapping', id='a-section-that-is-a-list'),
        pytest.param({'names': 'p_max'}, 'names: must be a mapping', id='a-section-that-is-a-string'),
    ],
)
def test_an_entry_naming_nothing_is_an_error_with_the_near_miss(symbols, match):
    """A silent typo means a symbol that never applies and a reader who never
    finds out — so it fails, and says what it probably meant."""
    with pytest.raises(SchemaError, match=match):
        to_latex(DISPATCH_MODEL, symbols={'notation': 'latex', **symbols})


@pytest.mark.parametrize(
    ('render', 'symbols', 'match'),
    [
        pytest.param(
            to_typst,
            {'notation': 'latex', 'names': {'p_max': r'\bar p'}},
            'written in latex, but this render is typst',
            id='a-latex-table-into-typst',
        ),
        pytest.param(to_latex, TYPST_SYMBOLS, 'written in typst, but this render is latex', id='typst-table-latex'),
        pytest.param(
            to_markdown, TYPST_SYMBOLS, 'written in typst, but this render is latex', id='typst-table-markdown'
        ),
        pytest.param(to_latex, {'names': {'p': 'x'}}, "'notation:' is missing", id='a-table-that-does-not-say'),
        pytest.param(
            to_latex,
            {'notation': 'latx', 'names': {'p': 'x'}},
            "unknown notation 'latx'. Valid notations",
            id='a-notation-outside-the-vocabulary',
        ),
    ],
)
def test_a_table_in_the_wrong_notation_refuses(render, symbols, match):
    """#321 was this failing silently — LaTeX passed into a Typst document,
    breaking three tools later; now it stops at the call, naming both notations."""
    with pytest.raises(SchemaError, match=match):
        render(DISPATCH_MODEL, symbols=symbols)


def test_notation_is_case_insensitive():
    assert to_latex(DISPATCH_MODEL, symbols={'notation': 'LaTeX', 'names': {'p': r'\pi'}}) == to_latex(
        DISPATCH_MODEL, symbols={'notation': 'latex', 'names': {'p': r'\pi'}}
    ), 'load lower-cases the notation, so casing never changes the render'


def test_an_empty_override_is_used_not_fallen_through():
    tex = to_latex(DISPATCH_MODEL, symbols={'notation': 'latex', 'names': {'p_max': ''}})
    assert r'p^{\mathrm{max}}' not in tex, 'an entry in the table is used verbatim, even empty — never re-derived'


def test_a_model_renders_identically_with_an_empty_table():
    assert to_latex(DISPATCH_MODEL) == to_latex(DISPATCH_MODEL, symbols=SymbolTable('latex'))


@EVERY_FORMAT
def test_typeset_symbols_returns_the_symbols_the_document_prints(name: FormatName, fmt: Format):
    """A tool that lays out its own legend reads each symbol as `typeset` prints it."""
    symbols = typeset_symbols(golden.MODEL, name)
    printed = typeset(golden.MODEL, name)
    returned = [*symbols.name.values(), *symbols.index.values(), *symbols.set.values()]
    assert [s for s in returned if s not in printed] == [], 'every returned symbol appears in the typeset document'


def test_a_derived_index_letter_leaves_the_letters_the_table_chose():
    """`generation` took `g` before `generator` was read, and the table then gave `generator` the same `g`.

    Dimensions are read in name order, so a dimension the table says nothing
    about derived a letter the table chose for a later one, and two sets
    printed under one symbol.
    """
    spec = to_spec(
        varied(DISPATCH_MODEL, **{'dimensions.generation': {'over': ['generator', 'snapshot'], 'missing': 'absent'}})
    )
    table = {'notation': 'latex', 'dimensions': {'generator': {'index': 'g'}}}
    symbols = typeset_symbols(spec, 'latex', symbols=table)
    assert symbols.index['generator'] == 'g'
    assert symbols.index['generation'] != 'g', 'the derived letter is one the table left free'
    assert symbols.set['generation'] != symbols.set['generator'], 'and so is the derived set'

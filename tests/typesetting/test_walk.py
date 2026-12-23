# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Properties of the walk, asserted for every format; and the symbol derivation."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest

from mathspec._typesetting import FORMATS, SymbolTable, to_latex, to_markdown, typeset, typeset_line
from mathspec._typesetting.format import OPERATOR_NAMES
from mathspec._typesetting.symbols import _default_name_symbol, chosen_expressions, resolve
from mathspec._validation import to_spec
from mathspec.errors import LanguageError
from tests.fixtures import DISPATCH_MODEL, EXAMPLES, OPERATOR_PROBES, SPECS, entries_reversed, sets_reversed, varied
from tests.typesetting import golden
from tests.typesetting.fixtures import EVERY_FORMAT, LATEX

if TYPE_CHECKING:
    from mathspec._typesetting import FormatName
    from mathspec._typesetting.format import Format


@EVERY_FORMAT
def test_a_format_spells_every_operator_the_walk_can_emit(name: FormatName, fmt: Format):
    """A missing spelling is a KeyError deep in a walk, on whichever model
    first happens to use that operator. Checking the table instead makes it a
    failure the format's own author sees.

    This is also what keeps `OperatorName` and `OPERATOR_SPELLINGS` in step:
    a spelling for a name the vocabulary does not have is a type error at its
    own row, and a name with no spelling anywhere is this."""
    assert set(fmt.operators) == OPERATOR_NAMES


@EVERY_FORMAT
def test_a_dimension_index_never_steals_a_letter_a_variable_owns(name: FormatName, fmt: Format):
    """With `plant` -> `p` and a variable `p`, the output was `p_{t,p}` and no
    reader could tell which `p` was which."""
    model = {
        'dimensions': {'plant': {'dtype': 'str'}, 'snapshot': {'dtype': 'int', 'ordered': True}},
        'parameters': {'cost': {'dims': ['plant']}},
        'variables': {'p': {'dims': ['snapshot', 'plant'], 'bounds': {'lower': 0}}},
        'objective': {'expression': 'sum(p * cost)'},
    }
    text = typeset(model, name)
    assert fmt.subscript('p', ['t', 'p']) not in text, 'the dimension index took the letter the variable owns'
    assert fmt.subscript('p', ['l', 't']) in text


@EVERY_FORMAT
def test_a_where_lands_on_the_quantifier_not_in_the_equation(name: FormatName, fmt: Format):
    """A mask is row absence, so it belongs to the ∀ that names the rows."""
    model = varied(DISPATCH_MODEL, **{'variables.p.where': 'p_max > 0'})
    text = typeset(model, name, legend=False)
    forall, such_that = fmt.operators['forall'], fmt.operators['such_that']
    masked = [line for line in text.splitlines() if such_that in line]
    assert len(masked) == 1, 'one entry carries a mask, so exactly one line says so'
    assert masked[0].index(forall) < masked[0].index(such_that), 'the mask follows the quantifier, not the equation'


def _masked(dtype: str) -> dict[str, object]:
    """One model per mask dtype: a bare parameter atom is the whole `where`."""
    return {
        'dimensions': {'g': {'dtype': 'str', 'ordered': True}},
        'parameters': {'flag': {'dims': ['g'], 'dtype': dtype, 'missing': 'absent'}},
        'variables': {
            'keep': {'dims': ['g'], 'where': 'flag', 'bounds': {'lower': 0, 'upper': 1}},
            'drop': {'dims': ['g'], 'where': 'NOT flag', 'bounds': {'lower': 0, 'upper': 1}},
        },
        'objective': {'sense': 'minimize', 'expression': 'sum(keep, over=g)'},
    }


@EVERY_FORMAT
@pytest.mark.parametrize(
    ('dtype', 'defined'),
    [
        pytest.param('bool', False, id='a-boolean-is-the-condition'),
        pytest.param('float', True, id='any-other-dtype-is-definedness'),
    ],
)
def test_a_mask_reads_as_definedness_unless_its_parameter_is_boolean(
    name: FormatName, fmt: Format, dtype: str, defined: bool
):
    """`where: flag` on a bool keeps the true rows, not the present ones (#834).

    A bool that is present and false is excluded, so "is defined" describes a
    different model than the one that solves, and a reader deriving from the
    page cannot tell. Every other dtype genuinely does mean "wherever a value
    exists" — `tsp_mtz`'s `where: distance`. `NOT flag` negates whichever
    reading applies: `¬` takes no bracket, so before #834 the prose sat outside
    it and the line printed `¬ flag is defined` — read as "flag is missing",
    the opposite grouping to the one the model builds.
    """
    text = typeset(_masked(dtype), name, legend=False)
    negated = f'{fmt.operators["not"]} {fmt.subscript(fmt.upright("flag"), ["g"])}'
    assert (fmt.prose(' is defined') in text) is defined, 'a boolean mask filters on truth, any other on presence'
    assert (negated in text) is not defined, 'the negation sits on the bare condition only where that is the whole mask'
    assert f'{negated} {fmt.prose(" is defined")}' not in text, (
        'the negation must not scope over prose it cannot bracket'
    )


def _storage(shift: str) -> dict[str, object]:
    """A state-of-charge balance, `soc == shift(soc, along=snapshot, <shift>)`: one model per translation policy.

    No parameter, so it is also the model the "given" convention has nothing to say about.
    """
    return {
        'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}},
        'variables': {'soc': {'dims': ['snapshot'], 'bounds': {'lower': 0, 'upper': 100}}},
        'constraints': {'balance': {'dims': ['snapshot'], 'expression': f'soc == shift(soc, along=snapshot, {shift})'}},
    }


@EVERY_FORMAT
@pytest.mark.parametrize(
    ('shift', 'present', 'fill', 'absent'),
    [
        pytest.param('offset=1', 'minus', None, ['cyclic_minus', 'edge_minus'], id='bare'),
        pytest.param("offset=1, edge='wrap'", 'cyclic_minus', None, ['edge_minus'], id='wrap'),
        pytest.param('offset=1, edge=0', 'edge_minus', '0', ['cyclic_minus'], id='fill'),
        pytest.param('offset=-1, edge=0', 'edge_plus', '0', ['edge_minus'], id='forwards'),
    ],
)
def test_each_edge_policy_is_its_own_translation_symbol(
    name: FormatName, fmt: Format, shift: str, present: str, fill, absent
):
    """The edge policies are different models, so they are different renderings.

    A bare shift drops the row the translation vacates; ``edge='wrap'`` wraps;
    ``edge=v`` keeps the row and puts *v* there.
    """
    text = typeset(_storage(shift), name, legend=False)
    symbol = fmt.operators[present]
    assert (fmt.subscript(symbol, [fill]) if fill else symbol) in text, 'the policy prints as its own symbol'
    for name in absent:
        assert fmt.operators[name] not in text, 'a shift under one edge policy borrowed the spelling of another'


@EVERY_FORMAT
def test_a_fill_and_a_group_take_the_operators_two_slots(name: FormatName, fmt: Format):
    """The fill subscripts the operator; the group superscripts it.

    One slot each, so neither `\\boxminus_{0}_{season(t)}` — a *Double
    subscript* error that stopped the page compiling — nor
    `\\boxminus_{0,season(t)}`, which compiles and leaves a reader to guess
    which of the two is the value standing at the boundary and which is the
    group the translation stays inside.
    """
    model = {
        'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}, 'season': {'dtype': 'str'}},
        'mappings': {'snapshot': {'season': {'dim': 'season'}}},
        'variables': {'p': {'dims': ['snapshot'], 'bounds': {'lower': 0}}},
        'constraints': {
            'held': {
                'dims': ['snapshot'],
                'expression': 'p <= shift(p, along=snapshot, offset=1, edge=0, within=snapshot[season])',
            }
        },
        'objective': {'sense': 'minimize', 'expression': 'sum(p)'},
    }
    text = typeset(model, name, legend=False)
    group = fmt.apply(fmt.upright('season'), 't')
    filled = fmt.subscript(fmt.operators['edge_minus'], ['0'])
    assert fmt.superscript(filled, group) in text, 'the fill and the group are not in their own slots'
    assert fmt.subscript(fmt.operators['edge_minus'], ['0', group]) not in text, (
        'the fill and the group are sharing one subscript again'
    )


@pytest.mark.parametrize('name', ['latex', 'typst', 'markdown'])
def test_a_translation_by_nothing_takes_no_legend_row(name: FormatName):
    """A shift by 0 prints no operator, but the legend read every partitioned
    translation as printed and explained a grouped operator the page never shows."""
    model = {
        'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}, 'season': {'dtype': 'str'}},
        'mappings': {'snapshot': {'season': {'dim': 'season'}}},
        'variables': {'p': {'dims': ['snapshot'], 'bounds': {'lower': 0}}},
        'constraints': {
            'held': {
                'dims': ['snapshot'],
                'expression': 'p <= shift(p, along=snapshot, offset=0, edge=0, within=snapshot[season])',
            }
        },
        'objective': {'sense': 'minimize', 'expression': 'sum(p)'},
    }
    text = typeset(model, name)
    assert 'inside the group of' not in text, 'no group row for a translation that moves nothing'
    assert 'past the edge' not in text, 'no fill row for a translation that vacates nothing'


@EVERY_FORMAT
def test_a_translation_under_a_lookup_survives_it(name: FormatName, fmt: Format):
    """``at`` and ``shift`` both re-index at the leaf, and the leaf has one subscript.

    Whoever wrote it last used to win: ``at(shift(cap, along=period, offset=1,
    edge=0), by=snapshot[period])`` printed `cap_{period(t)}`, dropping a
    translation the plan builds. The subscript is a composition, so it renders
    as one.
    """
    model = {
        'dimensions': {
            'snapshot': {'dtype': 'int', 'ordered': True},
            'period': {'dtype': 'int', 'ordered': True},
        },
        'mappings': {'snapshot': {'period': {'dim': 'period'}}},
        'parameters': {'cap': {'dims': ['period']}},
        'variables': {'p': {'dims': ['snapshot'], 'bounds': {'lower': 0}}},
        'constraints': {
            'within': {
                'dims': ['snapshot'],
                'expression': 'p <= at(shift(cap, along=period, offset=1, edge=0), by=snapshot[period])',
            }
        },
    }
    text = typeset(model, name, legend=False)
    assert fmt.operators['edge_minus'] in text, 'the shift under the at was dropped from the subscript'
    assert fmt.apply(fmt.upright('period'), 't') in text, 'the lookup itself was dropped'


@EVERY_FORMAT
def test_translations_that_disagree_at_the_edge_do_not_merge(name: FormatName, fmt: Format):
    """Two shifts on one dim collapse to one offset only when they are the same shift.

    ``shift(shift(x, offset=1, edge='wrap'), offset=1)`` used to print `t ⊖ 2`, which
    the legend defines as *both* steps taken modulo the dimension — while the
    outer one drops its vacated row instead. Composition renders as
    composition; only identical policies add.
    """
    model = {
        'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}},
        'variables': {'soc': {'dims': ['snapshot'], 'bounds': {'lower': 0}}},
        'constraints': {
            'b': {
                'dims': ['snapshot'],
                'expression': "soc <= shift(shift(soc, along=snapshot, offset=1, edge='wrap'), along=snapshot, offset=1)",
            }
        },
    }
    text = typeset(model, name, legend=False)
    assert f'{fmt.operators["cyclic_minus"]} 2' not in text, 'an acyclic step was absorbed into a cyclic offset'
    assert fmt.operators['cyclic_minus'] in text, 'the inner wrap keeps its own symbol'
    assert fmt.operators['minus'] in text, 'the outer acyclic step keeps its own symbol'


@EVERY_FORMAT
def test_a_negation_under_a_plus_is_the_subtraction_it_means(name: FormatName, fmt: Format):
    """`a + -b` is a spelling nobody uses, and the walk was printing it."""
    model = varied(DISPATCH_MODEL, **{'objective.expression': 'sum(p) + -sum(p)'})
    text = typeset(model, name)
    assert f'{fmt.operators["plus"]} {fmt.operators["minus"]}' not in text, 'a plus over a negation is a subtraction'
    assert fmt.operators['minus'] in text, 'the subtraction it folded into should still print'


@EVERY_FORMAT
def test_a_sum_over_a_list_prints_as_the_bare_sum_over_the_same_dims(name: FormatName, fmt: Format):
    """One sum over both sets, in the operand's index order, whatever order the list names them in."""

    def printed(expression: str) -> str:
        return typeset(varied(DISPATCH_MODEL, **{'objective.expression': expression}), name, legend=False)

    assert printed('sum(p, over=[generator, snapshot])') == printed('sum(p)'), 'the list reorders or splits the sum'


@EVERY_FORMAT
def test_a_base_that_adds_is_bracketed_and_a_divisor_that_adds_is_not(name: FormatName, fmt: Format):
    """A superscript binds tighter than a plus, and a fraction's bar already groups its denominator."""
    model = varied(DISPATCH_MODEL, **{'objective.expression': 'sum(p * (1 + cost) ** 2 + p / (cost + p_max))'})
    text = typeset(model, name, legend=False)
    opener = fmt.parenthesise(f'1 {fmt.operators["plus"]} BASE').split('BASE')[0]
    closer = fmt.superscript(fmt.parenthesise('BASE'), '2').split('BASE')[1]
    assert opener in text, 'the base opens its bracket before the sum'
    assert closer in text, 'the bracket closes before the exponent'
    bar = fmt.fraction('TOP', 'BOTTOM').split('TOP')[1].split('BOTTOM')[0]
    assert bar in text, 'the quotient prints as a fraction'
    assert bar + fmt.parenthesise('BOTTOM').split('BOTTOM')[0] not in text, 'the denominator needs no bracket'


@EVERY_FORMAT
def test_a_mask_that_is_only_true_prints_no_condition(name: FormatName, fmt: Format):
    """The language says `True` is the same as no `where`, so a `\\top` on the
    quantifier would put a condition on the page that reads as one and is not.

    Nested it printed — `\\top \\wedge x` — while the program lowered the same
    mask to `x`: two readers of one file disagreeing about what it says.
    """
    always = varied(DISPATCH_MODEL, **{'constraints.balance.where': 'True'})
    assert typeset(always, name) == typeset(DISPATCH_MODEL, name), 'a mask every row passes is no mask at all'
    nested = varied(DISPATCH_MODEL, **{'constraints.balance.where': 'True AND load > 0'})
    plain = varied(DISPATCH_MODEL, **{'constraints.balance.where': 'load > 0'})
    assert typeset(nested, name) == typeset(plain, name), 'a literal under a connective is folded before it prints'


@EVERY_FORMAT
def test_a_negative_fill_prints(name: FormatName, fmt: Format):
    """`edge=-1` lowered to `fill=-1.0` and typeset as an AssertionError.

    The parser reads a negated literal as a unary minus over a number, and
    every reader of an `offset=` or `edge=` peeled that sign for itself —
    lowering did, the walk's step did not.
    """
    model = {
        'dimensions': {'g': {'ordered': True}},
        'parameters': {'cap': {'dims': ['g']}},
        'variables': {'p': {'dims': ['g']}},
        'constraints': {'k': {'dims': ['g'], 'expression': 'p <= shift(cap, along=g, offset=1, edge=-1)'}},
    }
    assert fmt.operators['edge_minus'] in typeset(model, name, legend=False)


def _selected(mask: str) -> dict[str, Any]:
    """One constraint carrying *mask*, over a dimension a mapping groups."""
    return {
        'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}, 'season': {'dtype': 'str'}},
        'mappings': {'snapshot': {'season': {'dim': 'season'}}},
        'variables': {'soc': {'dims': ['snapshot'], 'bounds': {'lower': 0}}},
        'constraints': {'seed': {'dims': ['snapshot'], 'where': mask, 'expression': 'soc == 0'}},
    }


@EVERY_FORMAT
def test_a_position_from_the_end_prints_against_the_size(name: FormatName, fmt: Format):
    """``-1`` is not a position, and the page has already said so.

    The sign is known where it prints, so the page says what the file means.
    """
    text = typeset(_selected('position(snapshot) == -1'), name)
    assert f'{fmt.cardinality(fmt.script("T"))} {fmt.operators["minus"]} 1' in text
    assert f'{fmt.operators["equal"]} -1' not in text, 'a position from the end is not printed as index sugar'


@EVERY_FORMAT
def test_a_grouped_position_rides_a_subscript_rather_than_a_second_argument(name: FormatName, fmt: Format):
    """The group is a modifier — which order is counted — not another position.

    As ``pos(t, season(t))`` the second argument sits where a reader of the
    first one expects an integer, and nothing says it means "within".
    """
    text = typeset(_selected('position(snapshot, within=snapshot[season]) == 0'), name)
    applied = fmt.apply(fmt.upright('season'), 't')
    assert fmt.apply(fmt.subscript(fmt.operators['position'], [applied]), 't') in text


@EVERY_FORMAT
def test_a_dimension_compared_against_a_number_says_what_its_coordinates_are(name: FormatName, fmt: Format):
    """``t >= 3`` is the line the convention this notation inverts reads wrong.

    A comparison against a numeric label is the one that could be taken for a
    position.
    """
    text = typeset(_selected('snapshot >= 3'), name)
    assert f'({fmt.mono("int")} coordinates)' in text
    assert f'({fmt.mono("str")} coordinates)' not in text, 'season is compared against nothing'


@EVERY_FORMAT
@pytest.mark.parametrize(
    ('row', 'printing', 'silent'),
    [
        pytest.param('cyclic', _storage("offset=1, edge='wrap'"), DISPATCH_MODEL, id='wraparound'),
        pytest.param('counted from', _selected('position(snapshot) == 0'), DISPATCH_MODEL, id='a-position'),
        pytest.param(
            'inside its group',
            _selected('position(snapshot, within=snapshot[season]) == 0'),
            _selected('position(snapshot) == 0'),
            id='a-grouped-position',
        ),
        pytest.param(
            'is the last position',
            _selected('position(snapshot) == -1'),
            _selected('position(snapshot) == 0'),
            id='a-position-from-the-end',
        ),
        pytest.param(
            'coordinates)', _selected('snapshot >= 3'), _selected('position(snapshot) == 0'), id='numeric-coordinates'
        ),
    ],
)
def test_a_legend_row_prints_only_where_its_symbol_does(
    name: FormatName, fmt: Format, row: str, printing: dict, silent: dict
):
    """Each row is introduced where its symbol is used, and nowhere else.

    The position row is the one the page cannot go without: a reader arrives
    from papers whose index *is* the ordinal, so a page printing both
    ``pos(t) = 0`` and ``t >= 3`` has to say once which of the two is the
    coordinate.
    """
    assert row in typeset(printing, name), 'the symbol prints, so the legend explains it'
    assert row not in typeset(silent, name), 'a row explaining a contrast the page does not draw is a dead end'


@EVERY_FORMAT
def test_a_description_is_joined_to_its_name_by_a_dash_the_format_renders(name: FormatName, fmt: Format):
    """``---`` is TeX's em-dash ligature and Typst's, and nothing in Markdown.

    So the legend row that reads "`cost` over G --- marginal cost" set as a
    dash in two of the three outputs and as three hyphens in the one whose
    whole promise is that it renders where it lands.
    """
    described = varied(DISPATCH_MODEL, **{'parameters.cost.description': 'marginal cost'})
    text = typeset(described, name)
    assert f'{fmt.dash} marginal cost' in text
    if fmt is FORMATS['markdown']:
        assert '---' not in text.replace('|---|---|', ''), 'markdown renders the ligature literally'


@EVERY_FORMAT
def test_a_named_expression_prints_once_as_a_definition_and_by_symbol_where_used(name: FormatName, fmt: Format):
    """The file names the quantity, so the page does: a use prints the symbol
    and the body prints once under Definitions. A macro is sugar with no
    identity of its own, so it is expanded away either way."""
    model = varied(
        DISPATCH_MODEL,
        **{'expressions.supply': 'sum(p, over=generator)', 'constraints.balance.expression': 'supply == load'},
    )
    symbol = fmt.subscript(fmt.italic('supply'), ['t'])
    text = typeset(model, name, legend=False)
    assert text.count(symbol) == 2, 'once where the constraint uses it, once defining it'


@EVERY_FORMAT
def test_inlining_substitutes_a_named_expression_where_it_is_used(name: FormatName, fmt: Format):
    """What prints then is the math a backend builds, not the name it was spelled with."""
    model = varied(
        DISPATCH_MODEL,
        **{'expressions.supply': 'sum(p, over=generator)', 'constraints.balance.expression': 'supply == load'},
    )
    assert 'supply' not in typeset(model, name, legend=False, inline_expressions=True), (
        'inlined, so its name never prints'
    )


@EVERY_FORMAT
def test_inlining_keeps_the_symbol_of_a_named_condition(name: FormatName, fmt: Format):
    """Only a named expression is substituted; a condition reads as its symbol, defined once."""
    model = varied(
        DISPATCH_MODEL,
        **{
            'conditions.priced': 'cost > 0',
            'constraints.cap': {'dims': ['snapshot', 'generator'], 'expression': 'p <= p_max', 'where': 'priced'},
        },
    )
    text = typeset(model, name, legend=False, inline_expressions=True)
    assert text.count(fmt.subscript(fmt.upright('priced'), ['g'])) == 2, 'once in the where, once defining it'


@EVERY_FORMAT
def test_an_invalid_model_is_refused_before_anything_renders(name: FormatName, fmt: Format):
    broken = varied(DISPATCH_MODEL, **{'objective.expression': 'p * nonexistent'})
    with pytest.raises(LanguageError):
        typeset(broken, name)


@EVERY_FORMAT
def test_inlining_keeps_the_definition_of_an_entry_the_math_never_reads(name: FormatName, fmt: Format):
    """Substitution has nowhere to put it: nothing in the objective or a
    constraint names it, so dropping its definition would drop the quantity
    from the page entirely."""
    model = varied(
        DISPATCH_MODEL,
        **{
            'expressions.supply': 'sum(p, over=generator)',
            'expressions.lcoe': 'sum(p * cost) / sum(p)',
            'constraints.balance.expression': 'supply == load',
        },
    )
    inlined = typeset(model, name, legend=False, inline_expressions=True)
    assert fmt.italic('lcoe') in inlined, 'an entry the math never reads still prints under its own name'
    assert 'supply' not in inlined, 'while one the math reads is substituted where it is read'


@EVERY_FORMAT
def test_a_dual_prints_the_constraint_symbol_not_a_same_named_variable(name: FormatName, fmt: Format):
    """`dual(c)` subscripts λ from a map of its own, so a variable sharing the
    constraint's name — a legal collision, constraints sit outside the flat
    namespace (#74) — cannot lend the dual its italic letter."""
    model = varied(
        DISPATCH_MODEL,
        **{
            'variables.balance': {'dims': ['snapshot'], 'bounds': {'lower': 0}},
            'expressions.mp': 'dual(balance)',
        },
    )
    text = typeset(model, name, legend=False)
    assert fmt.subscript(fmt.operators['dual'], [fmt.upright('balance'), 't']) in text, (
        'the dual takes the constraint symbol, upright'
    )
    assert fmt.subscript(fmt.operators['dual'], [fmt.italic('balance'), 't']) not in text, (
        'the dual must not borrow the same-named variable italic symbol'
    )


@EVERY_FORMAT
def test_an_entry_reading_a_dual_prints_italic(name: FormatName, fmt: Format):
    """Upright is what the model is given, and a shadow price is not: no data
    hands it over, the solve settles it — the same reason a variable is italic,
    though a dual carries no variable for `carries_variable` to find."""
    model = varied(DISPATCH_MODEL, **{'expressions.mp': 'dual(balance)'})
    assert fmt.subscript(fmt.italic('mp'), ['t']) in typeset(model, name, legend=False), (
        'the entry is read off the solution, so its own symbol is italic'
    )


# ---------------------------------------------------------------------------
# derivation: unambiguous by default
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        pytest.param('p_max', r'p^{\mathrm{max}}', id='single-letter-head-so-the-tail-is-a-qualifier'),
        pytest.param('soc_max', r'\mathit{soc}^{\mathrm{max}}', id='declared-head-so-the-tail-is-a-qualifier'),
        pytest.param('marginal_cost', r'\mathit{marginal\_cost}', id='neither-so-it-stays-one-word'),
        pytest.param('shut_down', r'\mathit{shut\_down}', id='neither-even-when-the-tail-reads-like-a-qualifier'),
        pytest.param('theta', r'\theta', id='a-name-that-is-a-greek-letter-is-the-letter'),
        pytest.param('theta_max', r'\theta^{\mathrm{max}}', id='and-is-a-head-a-qualifier-may-hang-off'),
        pytest.param('thetas', r'\mathit{thetas}', id='but-only-when-the-whole-name-is-the-letter'),
    ],
)
def test_an_underscore_is_only_a_qualifier_when_its_head_is_a_symbol(name: str, expected: str):
    """`marginal_cost` is not *marginal* raised to *cost*. Splitting every
    underscore turned about a third of real names into nonsense."""
    assert _default_name_symbol(name, frozenset({'p', 'soc'}), LATEX) == expected


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        pytest.param('cost', r'\mathrm{cost}', id='a-word'),
        pytest.param('p', r'\mathrm{p}', id='and-a-single-letter-too'),
        pytest.param('p_max', r'\mathrm{p}^{\mathrm{max}}', id='the-head-of-a-qualifier-with-it'),
        pytest.param('eta', r'\mathrm{eta}', id='and-a-greek-name-the-rule-beating-the-letter'),
    ],
)
def test_a_given_quantity_is_upright(name: str, expected: str):
    r"""Upright is what the data supplies, and it admits no exception — not for
    a single letter, and not for a Greek name, where an italic `\eta` that
    might be either is worse than an upright `\mathrm{eta}` that is one."""
    assert _default_name_symbol(name, frozenset({'p', 'soc'}), LATEX, upright=True) == expected


@EVERY_FORMAT
def test_a_name_that_is_a_greek_letter_prints_as_the_letter(name: FormatName, fmt: Format):
    """A variable called `theta` set as the italic word *theta* is the one
    derived symbol no paper would accept."""
    model = varied(DISPATCH_MODEL, **{'variables.theta': {'dims': ['snapshot']}})
    assert fmt.greek('theta') in typeset(model, name)


@EVERY_FORMAT
def test_a_parameter_is_upright_and_a_variable_is_italic(name: FormatName, fmt: Format):
    """The one distinction a reader of a linear model cannot afford to guess."""
    text = typeset(DISPATCH_MODEL, name, legend=False)
    assert fmt.subscript(fmt.upright('load'), ['t']) in text
    assert fmt.subscript(fmt.italic('load'), ['t']) not in text, 'a parameter never prints italic'
    assert fmt.subscript('p', ['g', 't']) in text, 'a variable is chosen, so it stays italic'


def test_nothing_the_model_is_given_prints_italic():
    """The convention as a property of the whole document, not of a fragment: a
    rendering path added later reaches the page through its own call."""
    spec = to_spec(golden.MODEL)
    computed = set(spec.variables) | chosen_expressions(spec.program)
    italic = {m.replace(r'\_', '_') for m in re.findall(r'\\mathit\{([^}]*)\}', to_latex(golden.MODEL))}
    assert italic <= computed, (
        f'{sorted(italic - computed)} print italic and are neither chosen by the solver nor read off its '
        f'solution — upright is what the model is given, italic what it computes'
    )

    symbols = resolve(spec.program, LATEX, SymbolTable('latex'))
    given = {name: symbols.name[name] for name in spec.parameters}
    assert all(symbol.startswith(r'\mathrm{') for symbol in given.values()), (
        f'derived upright for every parameter, but got {sorted(s for s in given.values() if "mathrm" not in s)}'
    )


@EVERY_FORMAT
def test_a_dimension_is_not_a_head_a_qualifier_hangs_off(name: FormatName, fmt: Format):
    """`zone_cap` is a capacity *indexed by* zone, not a zone qualified by cap.

    Reading the axis as the head also made a parameter's symbol depend on
    whether some unrelated dimension happened to share its prefix: declare a
    dimension named `tech` and `tech_cap` silently re-rendered.
    """
    model = varied(
        DISPATCH_MODEL,
        **{'dimensions.zone': {'dtype': 'str'}, 'parameters.zone_cap': {'dims': ['zone']}},
    )
    text = typeset(model, name)
    assert fmt.upright('zone_cap') in text
    assert fmt.superscript(fmt.upright('zone'), fmt.upright('cap')) not in text, (
        'a dimension is not a head a qualifier hangs off'
    )


# ---------------------------------------------------------------------------
# the objective's summations — what the file wrote, and no more
# ---------------------------------------------------------------------------


#: An objective whose two terms carry different dims — dispatch over (t, g)
#: and a capital cost over (g) alone. No constraints, so every summation in the
#: rendered document is one the objective asked for.
MIXED = {
    'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}, 'generator': {'dtype': 'str', 'ordered': True}},
    'parameters': {'cost': {'dims': ['generator']}, 'capex': {'dims': ['generator']}},
    'variables': {
        'p': {'dims': ['snapshot', 'generator'], 'bounds': {'lower': 0}},
        'p_nom': {'dims': ['generator'], 'bounds': {'lower': 0}},
    },
    'objective': {'sense': 'minimize', 'expression': 'sum(p * cost) + sum(p_nom * capex)'},
}


def summations(text: str, fmt: Format) -> int:
    """How many summations *text* opens, derived from the format's own spelling."""
    return text.count(fmt.summation('DOMAIN', 'BODY').split('DOMAIN')[0])


def over_generators(fmt: Format) -> str:
    """``sum over g in G``, opened but not filled — what the capital term is under."""
    return fmt.summation(f'g {fmt.operators["in"]} {fmt.script("G")}', '').rstrip()


@EVERY_FORMAT
def test_the_objective_shows_the_summations_the_file_wrote(name: FormatName, fmt: Format):
    """One summation per ``sum`` in the expression, over the dims it took.

    The objective is scalar, so nothing is implied and nothing is grouped: the
    capital term below is summed over generators alone because that is what its
    own bracket closes over.
    """
    text = typeset(MIXED, name, legend=False)
    assert summations(text, fmt) == 2, 'each written sum is one summation'
    assert over_generators(fmt) in text, 'the capital term is summed over generators alone'


@EVERY_FORMAT
def test_two_sums_of_the_same_dims_stay_two_summations(name: FormatName, fmt: Format):
    """The file's structure survives to the page, even where it repeats itself."""
    text = typeset(varied(MIXED, **{'objective.expression': 'sum(p * cost) + sum(p * cost)'}), name, legend=False)
    assert summations(text, fmt) == 2, 'two written sums are two summations'


@EVERY_FORMAT
def test_a_subtracted_summation_keeps_the_sign_outside_it(name: FormatName, fmt: Format):
    """The sign is applied to the whole reduction, and the bracket says so."""
    text = typeset(varied(MIXED, **{'objective.expression': 'sum(p * cost) - sum(p_nom * capex)'}), name, legend=False)
    opener = fmt.parenthesise('BODY').split('BODY')[0] + over_generators(fmt)
    assert f'{fmt.operators["minus"]} {opener}' in text


@pytest.mark.parametrize('path', OPERATOR_PROBES, ids=lambda p: p.stem)
@EVERY_FORMAT
def test_every_operator_probe_renders(path, name: FormatName, fmt: Format):
    """The walk consumes the same AST the language produces, so anything
    `to_spec` accepts it must print — a node it forgot is an exception, not
    a blank."""
    assert typeset(path, name).strip(), f'{path.name} rendered empty as {name}'


# ---------------------------------------------------------------------------
# a grouped sum's domain — every column the direction fixes, and no column it does not
# ---------------------------------------------------------------------------


#: Two dimension tables a call can leave a column unread. A sum between the two
#: members of `zoning` reads no mapping at all, and a sum that consumes one
#: of the two mappings of `generator` leaves the other one.
UNREAD = {
    'dimensions': {
        'snapshot': {'dtype': 'int', 'ordered': True},
        'generator': {'dtype': 'str', 'ordered': True},
        'zone': {'dtype': 'str'},
        'bus': {'dtype': 'str'},
        'technology': {'dtype': 'str'},
        'zoning': {'over': ['generator', 'snapshot'], 'missing': 'refused'},
    },
    'mappings': {
        'zoning': {'zone': {'dim': 'zone'}},
        'generator': {'bus': {'dim': 'bus'}, 'technology': {'dim': 'technology'}},
    },
    'parameters': {'cap': {'dims': []}},
    'variables': {
        'p': {'dims': ['snapshot', 'generator']},
        'f': {'dims': ['generator', 'bus']},
        # indexed by the key column the sum consumes alone, so the column it lands on is one it brings
        'u': {'dims': ['generator']},
    },
}


def _grouped(dims: list[str], expression: str) -> str:
    """The constraint `c` over *dims*, as the one line of LaTeX it prints."""
    model = varied(UNREAD, **{'constraints.c': {'dims': dims, 'expression': expression}})
    return next(line for line in to_latex(model, legend=False).splitlines() if line.startswith(r'\text{c}'))


def test_a_sum_that_reads_no_value_column_asks_only_that_the_key_has_a_row():
    """`sum(u, over=generator, by=zoning[snapshot])` died with `KeyError: 'zone'`.

    The domain was written as a whole row of the dimension table, which needs an index
    for every column, and this sum goes between the two key columns: it reads
    no value column, so there is no index to write in `zone`'s place. What the
    sum asks of the dimension table is that the key it reads between has a row at all.
    """
    row = _grouped(['snapshot'], 'sum(u, over=generator, by=zoning[snapshot]) <= cap')
    assert r'\sum_{g \in \mathcal{G} \,:\, \left( g,\ t \right) \in \mathcal{O}}' in row, (
        'the condition is that the dimension lists the pair, and the unread mapping is written nowhere'
    )


def test_a_value_column_the_call_consumes_is_a_condition_like_a_produced_one():
    """`sum(f, over=[generator, bus], by=generator[technology])` bound `b` and then
    said nothing about it, so the sum ran over every bus rather than over the
    one the dimension table puts each generator on.

    The conditions were written per *produced* column. A call fixes a value
    column by consuming it too, and either way the column is one lookup at the
    key.
    """
    row = _grouped(['technology'], 'sum(f, over=[generator, bus], by=generator[technology]) <= cap')
    assert (
        r'\sum_{g \in \mathcal{G},\ b \in \mathcal{B} \,:\, '
        r'\mathrm{bus}(g) = b \wedge \mathrm{technology}(g) = e}'
    ) in row, 'both columns the call touches are read, the key column first'


# ---------------------------------------------------------------------------
# an entry narrowed by a dimension with members ranges over its tuples
# ---------------------------------------------------------------------------


#: Entries over the members of `connection`, narrowed by naming its members.
CONNECTED = {
    'dimensions': {
        'unit': {},
        'port': {},
        't': {},
        'connection': {'over': ['unit', 'port'], 'missing': 'absent'},
        'link': {'over': ['port', 't'], 'missing': 'absent'},
        'bus': {},
    },
    'mappings': {'connection': {'bus': {'dim': 'bus', 'missing': 'absent'}}},
    'parameters': {'capacity': {'dims': ['unit']}},
    'variables': {'flow': {'dims': ['unit', 'port', 't'], 'where': 'connection[port, unit]', 'bounds': {'lower': 0}}},
    'objective': {'sense': 'minimize', 'expression': 'sum(flow)'},
}


def _connected(fmt: Format) -> str:
    """``(p, u) ∈ C, t ∈ T``: each member index bound once, by the tuple the dimension lists."""
    tuple_ = f'{fmt.parenthesise(fmt.joined(["p", "u"], ""))} {fmt.operators["in"]} {fmt.script("C")}'
    return fmt.joined([tuple_, f't {fmt.operators["in"]} {fmt.script("T")}'], '')


@pytest.mark.parametrize(
    ('where', 'quantifier'),
    [
        pytest.param(
            'connection[port, unit]', lambda fmt: f'{fmt.operators["forall"]} {_connected(fmt)}', id='the-members-named'
        ),
        pytest.param(
            'connection[port, unit] AND capacity > 0',
            lambda fmt: f'{fmt.operators["forall"]} {_connected(fmt)} {fmt.operators["such_that"]} ',
            id='further-condition-after-the-colon',
        ),
        pytest.param(
            'connection[port, unit] AND link[port, t]',
            lambda fmt: (
                f'{fmt.operators["forall"]} {_connected(fmt)} {fmt.operators["such_that"]} '
                f'{fmt.parenthesise(fmt.joined(["p", "t"], ""))} {fmt.operators["in"]} {fmt.script("L")}'
            ),
            id='second-dimension-sharing-a-member-is-a-condition',
        ),
        pytest.param(
            'connection[bus]',
            lambda fmt: (
                f'{fmt.operators["forall"]} '
                f'{fmt.joined([f"{i} {fmt.operators['in']} {fmt.script(i.upper())}" for i in "ptu"], "")} '
                f'{fmt.operators["such_that"]} '
            ),
            id='a-mapping-defined-is-a-condition',
        ),
        pytest.param(
            'connection[port, unit] OR capacity > 0',
            lambda fmt: (
                f'{fmt.operators["forall"]} '
                f'{fmt.joined([f"{i} {fmt.operators['in']} {fmt.script(i.upper())}" for i in "ptu"], "")} '
                f'{fmt.operators["such_that"]} {fmt.parenthesise(fmt.joined(["p", "u"], ""))}'
            ),
            id='under-or-a-condition',
        ),
    ],
)
@EVERY_FORMAT
def test_a_dimension_with_members_ranges_over_its_tuples(name: FormatName, fmt: Format, where: str, quantifier):
    """`where: connection[port, unit]` over `unit`, `port` and `t` printed `∀ p ∈ P, t ∈ T, u ∈ U : (p, u) ∈ C`.

    The entry exists only at the tuples `connection` lists, as GAMS and AMPL
    write it: `∀ (p, u) ∈ C, t ∈ T`. Under `OR` the dimension is no range.
    """
    model = varied(
        CONNECTED,
        **{'constraints.limit': {'dims': ['unit', 'port', 't'], 'where': where, 'expression': 'flow <= capacity'}},
    )
    assert quantifier(fmt) in typeset_line(model, 'limit', name), f'the quantifier of `where: {where}`'


@EVERY_FORMAT
def test_a_variable_narrowed_by_a_dimension_with_members_is_over_it(name: FormatName, fmt: Format):
    """`flow` was listed and summed over the product of its members, though it exists only where `(p, u) ∈ C`."""
    text = typeset(CONNECTED, name)
    product = fmt.joined([fmt.script('C'), fmt.script('T')], fmt.operators['times'])
    assert f'{fmt.operators["forall"]} {_connected(fmt)}' in typeset_line(CONNECTED, 'flow', name)
    assert fmt.summation(_connected(fmt), '').rstrip() in text, 'the sum of the variable ranges over its tuples'
    assert f'over {fmt.math(product)}' in text, 'the legend lists the variable over the dimension, not its members'


@EVERY_FORMAT
def test_a_sum_over_one_member_keeps_its_own_range(name: FormatName, fmt: Format):
    """Summing `flow` over `port` alone leaves `u` bound outside the sum, so `connection` binds no index of it."""
    model = varied(CONNECTED, **{'objective.expression': 'sum(sum(flow, over=port))'})
    assert fmt.summation(f'p {fmt.operators["in"]} {fmt.script("P")}', '').rstrip() in typeset(model, name)


# ---------------------------------------------------------------------------
# scope and brackets — where a rendering can read as different math
# ---------------------------------------------------------------------------


#: Two frames over generators, a mapping onto buses and a boolean mask — what the
#: scope and bracketing cases are written against.
BUSES = {
    'dimensions': {
        'snapshot': {'dtype': 'int', 'ordered': True},
        'generator': {'dtype': 'str', 'ordered': True},
        'bus': {'dtype': 'str'},
    },
    'mappings': {'generator': {'bus_of': {'dim': 'bus'}}},
    'parameters': {'load': {'dims': ['snapshot']}, 'k': {'dims': []}, 'flag': {'dims': ['snapshot'], 'dtype': 'bool'}},
    'variables': {'p': {'dims': ['snapshot', 'generator']}, 'q': {'dims': ['snapshot', 'generator']}},
}


def _row(expression: str, where: str | None = None, **patch: object) -> str:
    model = varied(
        BUSES,
        **{'constraints.k': {'dims': ['snapshot', 'generator'], 'expression': expression, 'where': where}},
        **patch,
    )
    return next(line for line in to_latex(model, legend=False).splitlines() if line.startswith(r'\text{k}'))


@pytest.mark.parametrize(
    ('expression', 'expected'),
    [
        pytest.param(
            'p == at(sum(q, over=generator, by=generator[bus_of]), by=generator[bus_of])',
            r"\sum_{g' \in \mathcal{G} \,:\, \mathrm{bus\_of}(g') = \mathrm{bus\_of}(g)} q_{g',t}",
            id='grouped-by-a-mapping',
        ),
        pytest.param('p == q - sum(q, over=generator)', r"\sum_{g' \in \mathcal{G}} q_{g',t}", id='over-the-whole-dim'),
    ],
)
def test_a_reduction_under_its_own_dimension_takes_a_fresh_dummy(expression: str, expected: str):
    """Reusing `g` makes `bus_of(g) = bus_of(g)` a tautology — the sum of everything."""
    assert expected in _row(expression), "the reduction's dummy is primed, so it is not the row's own g"


@pytest.mark.parametrize(
    ('where', 'expected', 'forbidden'),
    [
        pytest.param(
            'not (load >= 3)',
            r'\neg \left( \mathrm{load}_{t} \ge 3 \right)',
            r'\neg \mathrm{load}',
            id='a-negated-comparison-is-bracketed',
        ),
        pytest.param(
            'flag or flag or flag',
            r'\mathrm{flag}_{t} \vee \mathrm{flag}_{t} \vee \mathrm{flag}_{t}',
            r'\left(',
            id='a-chain-of-ors-is-flat',
        ),
        pytest.param(
            'flag and (flag or load > 0)',
            r'\mathrm{flag}_{t} \wedge \left( \mathrm{flag}_{t} \vee \mathrm{load}_{t} > 0 \right)',
            r'\wedge \mathrm{flag}',
            id='an-or-under-an-and-keeps-its-brackets',
        ),
    ],
)
def test_a_condition_is_bracketed_exactly_where_it_could_read_otherwise(where: str, expected: str, forbidden: str):
    tex = _row('p <= q', where=where)
    assert expected in tex, 'the condition is bracketed where its scope could read otherwise'
    assert forbidden not in tex, 'a bracket a reader needs is missing, or one is there for nothing'


@pytest.mark.parametrize(
    ('expression', 'expected', 'forbidden'),
    [
        pytest.param('p == q - -(q + k)', r'q_{g,t} + q_{g,t} + \mathrm{k}', '- -', id='minus-minus-folds-to-plus'),
        pytest.param(
            'p == q - -2 * k', r'q_{g,t} + 2 \cdot \mathrm{k}', '- -', id='a-sign-on-the-first-factor-folds-too'
        ),
        pytest.param('p == q + -k / 2', r'q_{g,t} - \frac{\mathrm{k}}{2}', '+ -', id='a-sign-on-a-dividend-folds-too'),
        pytest.param(
            'p == q * -(q + k)',
            r'q_{g,t} \cdot \left( -\left( q_{g,t} + \mathrm{k} \right) \right)',
            r'\cdot -',
            id='a-negation-as-a-factor',
        ),
        pytest.param(
            'p == 2 * +(q + k)',
            r'2 \cdot \left( q_{g,t} + \mathrm{k} \right)',
            r'\left( \left(',
            id='a-unary-plus-says-nothing',
        ),
        pytest.param('p == -q * 2', r'-q_{g,t} \cdot 2', r'\left(', id='a-negated-first-factor'),
    ],
)
def test_a_sign_beside_an_operator_is_bracketed_or_folded(expression, expected, forbidden):
    tex = _row(expression)
    assert expected in tex, 'the sign folds into the operator or is bracketed beside it'
    assert forbidden not in tex, 'a sign beside an operator is what a reader misparses'


@pytest.mark.parametrize(
    ('literal', 'expected'),
    [
        pytest.param('1e-5', r'10^{-5} \cdot q_{g,t}', id='a-power-of-ten'),
        pytest.param('2.5e-7', r'2.5 \times 10^{-7} \cdot q_{g,t}', id='a-mantissa'),
        pytest.param('1e6', r'1000000 \cdot q_{g,t}', id='a-whole-number-prints-whole'),
        pytest.param('0.5', r'0.5 \cdot q_{g,t}', id='a-plain-decimal'),
    ],
)
def test_a_float_prints_as_a_number_not_as_python(literal, expected):
    assert expected in _row(f'p == {literal} * q')


@EVERY_FORMAT
def test_a_string_value_in_a_where_prints_as_a_quoted_label(name: FormatName, fmt: Format):
    """`fuel == 'gas_ccgt'` rendered the label in text mode, where MathJax
    prints the underscore's escape as a literal backslash — and an
    operator-valued label such as `'>='` read as `= >=`, an equals against a
    bare glyph. Quoted, and set as each format spells a given name, both read
    as the file spells them."""
    model = {
        'dimensions': {'plant': {'dtype': 'str'}},
        'parameters': {'fuel': {'dims': ['plant'], 'dtype': 'str'}, 'cost': {'dims': ['plant']}},
        'variables': {'p': {'dims': ['plant'], 'where': "fuel == 'gas_ccgt'"}},
        'objective': {'expression': 'sum(p * cost)'},
    }
    text = typeset(model, name, legend=False)
    assert fmt.quoted('gas_ccgt') in text
    unquoted = text.replace(fmt.quoted('gas_ccgt'), '')
    assert fmt.prose('gas_ccgt') not in unquoted, 'a string value is data, never words inside math'


@EVERY_FORMAT
def test_a_comparison_of_expressions_prints_as_the_arithmetic_it_is(name: FormatName, fmt: Format):
    """`cost <= p_max / 2` on a quantifier renders each side as an expression, around the relation."""
    model = varied(DISPATCH_MODEL, **{'variables.p.where': 'cost <= p_max / 2'})
    text = typeset(model, name, legend=False)
    p_max = fmt.subscript(fmt.superscript(fmt.upright('p'), fmt.upright('max')), ['g'])
    cost = fmt.subscript(fmt.upright('cost'), ['g'])
    assert f'{cost} {fmt.operators["le"]} {fmt.fraction(p_max, "2")}' in text


@EVERY_FORMAT
def test_a_count_prints_as_the_size_of_the_set_the_condition_admits(name: FormatName, fmt: Format):
    """A count is a cardinality over a set by comprehension, which is how a paper writes one."""
    model = varied(DISPATCH_MODEL, **{'constraints.balance.where': 'count(p_max > 0, over=generator) >= 2'})
    text = typeset(model, name, legend=False)
    p_max = fmt.subscript(fmt.superscript(fmt.upright('p'), fmt.upright('max')), ['g'])
    counted = fmt.set_of(
        f'g {fmt.operators["in"]} {"\\mathcal{G}" if name == "latex" or name == "markdown" else "cal(G)"}',
        f'{p_max} {fmt.operators["gt"]} 0',
    )
    assert f'{fmt.cardinality(counted)} {fmt.operators["ge"]} 2' in text


@EVERY_FORMAT
def test_a_translated_condition_prints_at_the_index_it_reads(name: FormatName, fmt: Format):
    """The translation shows at the leaf, as it does for arithmetic — it emits no operator of its own."""
    model = varied(
        DISPATCH_MODEL,
        **{
            'parameters.load.missing': 'absent',
            'constraints.balance.where': 'load AND NOT shift(load, along=snapshot, offset=1)',
        },
    )
    text = typeset(model, name, legend=False)
    assert f'{fmt.subscript(fmt.upright("load"), ["t"])} {fmt.prose(" is defined")}' in text
    moved = fmt.subscript(fmt.upright('load'), [f't {fmt.operators["minus"]} 1'])
    assert f'{moved} {fmt.prose(" is defined")}' in text, 'the translated half reads one coordinate back'


def test_a_count_along_a_dim_the_frame_carries_takes_a_primed_dummy():
    """The set's index would otherwise shadow the frame's, and the two stand for different coordinates."""
    model = varied(
        DISPATCH_MODEL,
        **{
            'constraints.balance': {
                'dims': ['snapshot', 'generator'],
                'where': 'count(p_max > 0, over=generator) >= 2',
                'expression': 'p <= p_max',
            }
        },
    )
    line = typeset_line(model, 'balance', 'latex')
    assert r"g' \in \mathcal{G}" in line, 'the counted dimension is quantified already, so the set takes a fresh index'


@EVERY_FORMAT
def test_an_assumption_prints_under_its_own_heading(name: FormatName, fmt: Format):
    """What the data is held to prints with the math, because a reader checking it reads the same document."""
    model = varied(DISPATCH_MODEL, assumptions={'costs_are_positive': 'cost > 0'})
    text = typeset(model, name, legend=False)
    section = text[text.index('Assumptions') :]
    assert fmt.subscript(fmt.upright('cost'), ['g']) in section
    assert f'{fmt.operators["gt"]} 0' in section, 'the line aligns on the relation, which leads the right side'
    assert 'Assumptions' not in typeset(DISPATCH_MODEL, name, legend=False), (
        'a model that assumes nothing of its data prints no heading for it'
    )


@EVERY_FORMAT
def test_a_curve_prints_what_its_method_assumes_of_the_breakpoints(name: FormatName, fmt: Format):
    """The conditions a method implies are the data's too, so they print where the written ones do.

    They are conditions rather than prose: the x-axis increases between
    neighbours, and ``convex`` — exact for a curve that bends once either
    way — counts the bends going each way and asks that one direction has
    none, which is what "convex or concave" says of a whole axis.
    """
    text = typeset(EXAMPLES / 'piecewise.yaml', name, legend=False)
    section = text[text.index('Assumptions') :]
    assert 'cost_curve_increasing' in section.replace(r'\_', '_'), (
        'a condition is named after the entry whose method implies it'
    )
    assert fmt.operators['lt'] in section, 'the x-axis is strictly increasing between neighbours'
    assert fmt.operators['or'] in section, 'the either-way bend is two counts joined by or, one per direction'


def test_an_assumption_is_an_entry_a_line_may_be_asked_for():
    """`typeset_line` prints one line for a name; an assumption is now one of the names it takes."""
    model = varied(DISPATCH_MODEL, assumptions={'costs_are_positive': 'cost > 0'})
    assert typeset_line(model, 'costs_are_positive', 'latex') == (
        r'\mathrm{cost}_{g} > 0 \qquad \forall\, g \in \mathcal{G}'
    )


def test_a_condition_a_method_states_is_a_line_that_may_be_asked_for_before_it_is_written_out():
    """The document prints a curve's conditions from an unexpanded model, so the reader may ask for one by name.

    They are looked up where the document reads them. Looking in the file's
    own ``assumptions:`` instead finds nothing until ``expand()`` writes them
    there, and the page shows a line no caller can reach.
    """
    curve = to_spec(EXAMPLES / 'piecewise_lp.yaml')
    line = typeset_line(curve, 'cost_curve_increasing', 'latex')

    assert 'is defined' not in line, 'the increasing condition is a comparison, not a definedness test'
    assert line == typeset_line(curve.expand('piecewise'), 'cost_curve_increasing', 'latex'), (
        'and it prints the same line whether or not the curve has been written out'
    )


#: One curve, varied per case: two links pinned to it, over one breakpoint dim.
_CURVE = {
    'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}, 'bp': {'dtype': 'int', 'ordered': True}},
    'parameters': {
        'bp_x': {'dims': ['bp']},
        'bp_y': {'dims': ['bp']},
        'reaches': {'dims': ['bp'], 'dtype': 'bool'},
        'committable': {'dims': ['snapshot'], 'dtype': 'bool'},
    },
    'variables': {
        'p': {'dims': ['snapshot'], 'bounds': {'lower': 0, 'upper': 100}},
        'op_cost': {'dims': ['snapshot'], 'bounds': {'lower': 0}},
        'on': {'dims': ['snapshot'], 'domain': 'binary'},
        'warm': {'dims': ['snapshot'], 'domain': 'binary', 'where': 'committable'},
    },
    'piecewise': {
        'curve': {'along': 'bp', 'dims': ['snapshot'], 'links': {'p': ['p', 'bp_x'], 'op_cost': ['op_cost', 'bp_y']}}
    },
    'objective': {'sense': 'minimize', 'expression': 'sum(op_cost, over=snapshot)'},
}


@pytest.mark.parametrize(
    ('patch', 'expected'),
    [
        pytest.param(
            {},
            r'\left( p_{t},\ \mathit{op\_cost}_{t} \right) \in \mathrm{pwl}_{b \in \mathcal{B}}'
            r'(\mathrm{bp\_x}_{b},\ \mathrm{bp\_y}_{b})',
            id='the-links-are-a-point-on-the-curve',
        ),
        pytest.param(
            {'piecewise.curve.method': 'convex'},
            r'\in \mathrm{conv}_{b \in \mathcal{B}}',
            id='the-convex-method-relaxes-it-onto-the-hull',
        ),
        pytest.param(
            {
                'piecewise.curve.links': {'p': ['p', 'bp_x'], 'op_cost': ['op_cost', 'bp_y', '>=']},
                'piecewise.curve.method': 'lp',
            },
            r'\mathit{op\_cost}_{t} \ge \mathrm{pwl}_{b \in \mathcal{B}}'
            r'(\mathrm{bp\_x}_{b},\ \mathrm{bp\_y}_{b})(p_{t})',
            id='a-bounded-link-states-one-side-of-the-curve',
        ),
        pytest.param(
            {
                'piecewise.curve.links': {
                    'p': ['p', 'bp_x'],
                    'op_cost': ['op_cost', 'bp_y', '>='],
                    'twice': ['p * 2', 'bp_x', '<='],
                },
            },
            r'\left( p_{t},\ \mathit{op\_cost}_{t},\ p_{t} \cdot 2 \right) \in \mathrm{pwl}_{b \in \mathcal{B}}'
            r'(\mathrm{bp\_x}_{b},\ \mathrm{bp\_y}_{b},\ \mathrm{bp\_x}_{b}) + \{0\} \times \mathbb{R}_{\ge 0} '
            r'\times \mathbb{R}_{\le 0}',
            id='bounded-links-beside-more-than-one-other-add-the-cone-their-signs-span',
        ),
        pytest.param(
            {'piecewise.curve.where': 'reaches', 'parameters.bp_x.missing': 0, 'parameters.bp_y.missing': 0},
            r'\mathrm{pwl}_{b \in \mathcal{B} \,:\, \mathrm{reaches}_{b}}',
            id='a-ragged-where-narrows-the-breakpoints-to-the-ones-it-admits',
        ),
        pytest.param(
            {'piecewise.curve.activity': 'on'},
            r'\in \mathit{on}_{t} \cdot \mathrm{pwl}',
            id='a-gate-multiplies-the-curve',
        ),
    ],
)
def test_a_curve_prints_as_the_curve_it_states(patch: dict[str, Any], expected: str):
    """The entry, not the rows it stands for: `typeset(spec.expand())` prints those."""
    assert expected in typeset_line(varied(_CURVE, **patch), 'curve', 'latex')


def test_a_gate_that_does_not_exist_everywhere_prints_the_two_arms_the_expansion_writes_two_rows_for():
    """The one place the walk decides what the weights sum to, which the expansion decides again."""
    spec = to_spec(varied(_CURVE, **{'piecewise.curve.activity': 'warm'}))

    rows = [name for name in spec.expand('piecewise').constraints if name.startswith('curve_convexity')]
    assert rows == ['curve_convexity', 'curve_convexity_ungated'], (
        'one row where the gate exists and one where it does not, because a row with an absent variable is no row'
    )
    assert (
        r'\begin{cases} \mathit{warm}_{t} & \text{if } \mathrm{committable}_{t} \\ 1 '
        r'& \text{otherwise} \end{cases} \cdot \mathrm{pwl}'
    ) in typeset_line(spec, 'curve', 'latex'), 'and the factor on the curve carries the same two arms'


#: The curve stated incrementally, switched by how many of its modules run.
_MODULAR = varied(
    _CURVE,
    **{
        'variables.modules': {'dims': ['snapshot'], 'domain': 'integer', 'bounds': {'lower': 0}},
        'piecewise.curve.method': 'incremental',
        'piecewise.curve.activity': 'modules',
    },
)
#: Where the integer-gated curve starts in LaTeX, which Markdown sets its math in too.
_START = r'\left( \mathrm{bp\_x}_{\min \mathcal{B}},\ \mathrm{bp\_y}_{\min \mathcal{B}} \right)'


@pytest.mark.parametrize(
    ('name', 'expected'),
    [
        *(
            pytest.param(
                name,
                rf'\left( p_{{t}},\ \mathit{{op\_cost}}_{{t}} \right) \in \mathit{{modules}}_{{t}} \cdot {_START} + '
                rf'\min(\mathit{{modules}}_{{t}},\ 1) \cdot \left( \mathrm{{pwl}}_{{b \in \mathcal{{B}}}}'
                rf'(\mathrm{{bp\_x}}_{{b}},\ \mathrm{{bp\_y}}_{{b}}) - {_START} \right) \qquad \forall\, t \in '
                r'\mathcal{T}',
                id=name,
            )
            for name in ('latex', 'markdown')
        ),
        pytest.param(
            'typst',
            '(p_(t), italic("op_cost")_(t)) in italic("modules")_(t) dot (upright("bp_x")_(min cal(B)), '
            'upright("bp_y")_(min cal(B))) + min(italic("modules")_(t), 1) dot (upright("pwl")_(b in cal(B))'
            '(upright("bp_x")_(b), upright("bp_y")_(b)) - (upright("bp_x")_(min cal(B)), '
            'upright("bp_y")_(min cal(B)))) quad forall t in cal(T)',
            id='typst',
        ),
    ],
)
def test_an_integer_gate_prints_the_curve_it_moves_off_its_first_breakpoint(name: FormatName, expected: str):
    """The gate printed as a factor on the curve, which is exact only for a binary.

    The incremental rows start each link at its first breakpoint times the
    gate, and bound every fill by the gate. So 0 turns the curve off, and each
    unit above 1 moves the curve by its point at the first breakpoint.
    """
    assert typeset_line(_MODULAR, 'curve', name) == expected


@pytest.mark.parametrize(
    ('patch', 'expected'),
    [
        pytest.param(
            {'piecewise.curve.where': 'reaches', 'parameters.bp_x.missing': 0, 'parameters.bp_y.missing': 0},
            r'\mathrm{bp\_x}_{\min \{ b \in \mathcal{B} \,:\, \mathrm{reaches}_{b} \}}',
            id='a-ragged-curve-starts-at-the-first-breakpoint-it-runs-through',
        ),
        pytest.param(
            {'piecewise.curve.links': {'p': ['p', 'bp_x'], 'op_cost': ['op_cost', 'bp_y', '>=']}},
            r'\mathit{op\_cost}_{t} \ge \left( \mathit{modules}_{t} \cdot ' + _START,
            id='a-bounded-link-reads-the-whole-moved-curve-as-a-function',
        ),
        pytest.param(
            {
                'piecewise.curve.links': {
                    'p': ['p', 'bp_x'],
                    'op_cost': ['op_cost', 'bp_y', '>='],
                    'twice': ['p * 2', 'bp_x', '<='],
                },
            },
            r' \right) + \{0\} \times \mathbb{R}_{\ge 0} \times \mathbb{R}_{\le 0}',
            id='bounded-links-add-their-cone-to-the-moved-curve',
        ),
        pytest.param(
            {
                'parameters.committable': {'dims': ['snapshot'], 'dtype': 'bool'},
                'variables.modules.where': 'committable',
            },
            r'\min(\begin{cases} \mathit{modules}_{t} & \text{if } \mathrm{committable}_{t} \\ 1 '
            r'& \text{otherwise} \end{cases},\ 1)',
            id='a-masked-gate-is-1-where-it-does-not-exist',
        ),
    ],
)
def test_an_integer_gate_moves_the_curve_in_every_form_a_curve_prints_in(patch: dict[str, Any], expected: str):
    """A ragged curve, a bounded link, a cone and a gate that leaves some curves ungated each print the moved curve."""
    assert expected in typeset_line(varied(_MODULAR, **patch), 'curve', 'latex')


def test_a_curve_prints_over_the_frame_its_expansion_builds_one_per_coordinate_of():
    """The quantifier is the block's `dims:`, as the rows the expansion emits are."""
    model = varied(
        _CURVE,
        **{
            'dimensions.generator': {'dtype': 'str'},
            'piecewise.curve.dims': ['snapshot', 'generator'],
            'parameters.bp_x.dims': ['generator', 'bp'],
            'parameters.bp_y.dims': ['generator', 'bp'],
            'variables.p.dims': ['snapshot', 'generator'],
            'variables.op_cost.dims': ['snapshot', 'generator'],
            'objective.expression': 'sum(op_cost)',
        },
    )
    spec = to_spec(model)
    emitted = spec.expand('piecewise').constraints['curve_p'].dims

    printed = typeset_line(spec, 'curve', 'latex')
    assert printed.endswith(r'\forall\, g \in \mathcal{G},\ t \in \mathcal{T}')
    assert emitted == ('generator', 'snapshot'), 'the quantifier above is that frame, sorted by name'


def test_a_walked_link_prints_as_the_family_of_rows_that_read_one_curve():
    """Printed off the union of the links' dims, every flow sat on every converter's curve and no mapping showed."""
    printed = typeset_line(to_spec(EXAMPLES / 'piecewise_coupling.yaml'), 'operating_point', 'latex')

    family = r'_{f \in \mathcal{F} \,:\, \mathrm{converter}(f) = o}'
    assert printed.startswith(rf'\left( \mathit{{rate}}_{{f,t}} \right){family} \in'), 'a converter ties its own flows'
    assert rf'(\left( \mathrm{{bp\_rate}}_{{b,f}} \right){family})' in printed, 'each flow reads its own breakpoints'
    assert printed.endswith(r'\forall\, o \in \mathcal{O},\ t \in \mathcal{T} \,:\, \mathrm{has\_curve}_{o}'), (
        'one curve per converter that has one, not per flow'
    )


def test_the_expansion_prints_the_rows_the_entry_states():
    """Which is the whole reason the entry prints as one line: the two readings are one call apart."""
    spec = to_spec(_CURVE)

    assert 'curve_lam' not in to_markdown(spec), 'nothing a curve emits is named where the curve itself prints'
    assert 'curve_convexity' in to_markdown(spec.expand()), 'and every row of it is named where the expansion prints'


@EVERY_FORMAT
def test_a_set_is_labelled_by_the_entry_that_declares_it(name: FormatName, fmt: Format):
    """The line was labelled ``<variable> sos``, a name the file never wrote, while every other line carries its key."""
    picked = varied(
        DISPATCH_MODEL,
        **{
            'variables.p.bounds': {'lower': 0, 'upper': 10},
            'sos': {'pick': {'variable': 'p', 'along': 'generator', 'type': 1}},
        },
    )
    text = typeset(picked, name)

    assert 'pick' in text, 'the set carries the key it was declared under'
    assert 'p sos' not in text


@pytest.mark.parametrize('fmt', sorted(FORMATS))
@pytest.mark.parametrize('path', SPECS, ids=lambda path: str(path.relative_to(EXAMPLES)))
def test_the_order_a_file_lists_its_entries_in_prints_nowhere(path, fmt):
    """The document printed each section's entries, and the legend its dimensions, in the order the file listed
    them, so two files that state one model printed two documents."""
    spec = to_spec(path)
    assert typeset(to_spec(entries_reversed(spec.to_dict())), fmt) == typeset(spec, fmt), (
        'every section prints its entries sorted by name, whatever order the file lists them in'
    )


@pytest.mark.parametrize('fmt', sorted(FORMATS))
@pytest.mark.parametrize('path', SPECS, ids=lambda path: str(path.relative_to(EXAMPLES)))
def test_the_order_a_dims_list_is_written_in_prints_nowhere(path, fmt):
    """An entry printed its indices in the order its `dims:` wrote them, so two files that state one model
    printed two documents."""
    spec = to_spec(path)
    assert typeset(to_spec(sets_reversed(spec.to_dict())), fmt) == typeset(spec, fmt), (
        'every index prints sorted by name, whatever order a dims: list is written in'
    )

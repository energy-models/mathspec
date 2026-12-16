# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The normal form: one text for every file that means the same thing.

A reviewer diffs two specs in an editor, and a text diff reports key order,
spacing and the order of terms in a sum — none of which is a difference in the
spec. What is left after this form is applied is what the two files mean
differently, which is the question `to_yaml(canonical=True)` exists to answer.
"""

from __future__ import annotations

import itertools
import random
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

import mathspec as ms
from mathspec.__main__ import main
from mathspec._canonical import _factors, _signed_terms, canonical_condition, canonical_text, laid_out, normalised
from mathspec._grammar import parse
from mathspec._syntax import (
    AndNode,
    BinaryOperatorNode,
    BooleanNode,
    ComparisonNode,
    FunctionCallNode,
    NameNode,
    NotNode,
    NumberNode,
    OrNode,
    UnaryOperatorNode,
    operand,
)
from tests.fixtures import DISPATCH_MODEL, EXAMPLES, SMALL_MODEL, SPECS, raw_of, sets_reversed, varied

if TYPE_CHECKING:
    from mathspec._syntax import ParsedNode

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'every_program_node.yaml'
GOLDEN_MODEL = Path(__file__).resolve().parent / 'typesetting' / 'golden' / 'model.yaml'


def _dumped(**patch: object) -> str:
    return ms.to_spec(varied(DISPATCH_MODEL, **patch)).to_yaml(canonical=True)


def test_two_files_that_mean_the_same_thing_write_the_same_text():
    """The claim the form makes, over the three ambiguities a file carries: the
    order two entries are written in, the order of the terms of a sum, and
    the order of the factors of a product."""
    one = ms.to_spec(
        {
            'dimensions': {'h': {'dtype': 'int'}, 'u': {'dtype': 'str'}},
            'parameters': {'cost': {'dims': ['u']}, 'cap': {'dims': ['u']}},
            'variables': {'p': {'dims': ['h', 'u'], 'bounds': {'lower': 0}}},
            'constraints': {'k': {'dims': ['h', 'u'], 'expression': 'p * cost + p - cap <= 10'}},
            'objective': {'sense': 'minimize', 'expression': 'sum(p * cost)'},
        }
    )
    other = ms.to_spec(
        {
            'parameters': {'cap': {'dims': ['u']}, 'cost': {'dims': ['u']}},
            'dimensions': {'u': {'dtype': 'str'}, 'h': {'dtype': 'int'}},
            'variables': {'p': {'dims': ['h', 'u'], 'bounds': {'lower': 0}}},
            'constraints': {'k': {'dims': ['h', 'u'], 'expression': '-cap + p + cost * p <= 10'}},
            'objective': {'sense': 'minimize', 'expression': 'sum(cost * p)'},
        }
    )
    assert one.to_yaml(canonical=True) == other.to_yaml(canonical=True), 'the two files state one spec'
    assert one.to_yaml() != other.to_yaml(), 'and the dump that keeps the file as written still tells them apart'


@pytest.mark.parametrize('path', [*SPECS, FIXTURE], ids=lambda path: path.stem)
def test_the_form_loads_and_is_already_in_the_form(path):
    """Every spec in the tree, dumped, re-read and dumped again.

    Idempotence is the property that makes the text a *normal* form rather than
    a rewriting: a second pass that moved anything would mean two files in the
    form could still differ. It is also what catches a print the grammar reads
    back as a different tree, which a leading negative term did.
    """
    text = ms.to_spec(path).to_yaml(canonical=True)
    assert ms.to_spec(text).to_yaml(canonical=True) == text, 'the form is a fixed point of itself'


@pytest.mark.parametrize(
    ('written', 'canonical'),
    [
        pytest.param('a + c + b', 'a\n+ b\n+ c', id='the-terms-of-a-sum-are-sorted'),
        pytest.param('c * a * b', '(a * b) * c', id='and-the-factors-of-a-product'),
        pytest.param('b - a', '-a\n+ b', id='a-term-carries-its-sign-as-it-moves'),
        pytest.param('a + -b', 'a\n- b', id='and-a-sign-written-twice-is-folded-once'),
        pytest.param('a - (b - c)', 'a\n- (b - c)', id='a-bracketed-group-stays-one-term'),
        pytest.param('b - a - c', '-a\n+ b\n- c', id='terms-sort-under-the-signs-they-keep'),
        pytest.param('2 * 3 * a', '(2 * 3) * a', id='a-constant-is-never-folded-into-another'),
        pytest.param('b / a', 'b / a', id='a-division-is-not-reordered'),
        pytest.param('b ** a', 'b ** a', id='nor-is-an-exponent'),
        pytest.param('shift(p, edge=0, along=t)', 'shift(p, along=t, edge=0)', id='a-calls-kwargs-are-sorted'),
        pytest.param('at(q, by=r) - p', 'at(q, by=r)\n- p', id='a-call-sorts-as-the-text-it-prints'),
        pytest.param("at(q, missing='absent', by=r)", 'at(q, by=r)', id='at-says-absent-by-leaving-missing-out'),
        pytest.param('at(q, missing=0, by=r)', 'at(q, by=r, missing=0)', id='and-keeps-any-other-missing'),
        pytest.param("look(q, missing='absent')", "look(q, missing='absent')", id='and-any-other-call-keeps-it'),
    ],
)
def test_an_expression_is_written_one_way(written, canonical):
    assert canonical_text(written) == canonical, 'the normal form of the expression, whole'


def test_a_positional_argument_keeps_the_place_the_file_gave_it():
    """`sum(a, b)` is not `sum(b, a)` for any operator that takes two operands,
    so position is meaning and only keywords are sorted."""
    assert canonical_text('max(b, a)') == 'max(b, a)', 'the arguments stand where they were written'


def test_an_expression_of_one_term_stays_on_one_line():
    dumped = _dumped(**{'constraints.balance.expression': 'sum(p, over=generator) == load'})
    assert 'expression: sum(p, over=generator) == load' in dumped, 'nothing to break across lines'


def test_a_sum_is_broken_one_term_to_a_line():
    """What a term-per-line layout buys: a changed term is one line of a diff
    rather than a rewritten expression."""
    dumped = _dumped(**{'constraints.balance.expression': 'sum(p, over=generator) - load + 1 == 0'})
    assert '\n      1\n      - load\n      + sum(p, over=generator)\n      == 0\n' in dumped, (
        'the block scalar holds one term per line, each under its own sign, and the comparison closes it'
    )


def test_the_entries_of_a_section_are_sorted_by_name():
    dumped = ms.to_spec(
        varied(DISPATCH_MODEL, **{'constraints.a_cap.dims': [], 'constraints.a_cap.expression': 'sum(p) >= 0'})
    ).to_yaml(canonical=True)
    assert dumped.index('a_cap:') < dumped.index('balance:'), 'a section reads in name order, not file order'


#: The order the form writes the sections in, whatever order the file wrote
#: them in. It is the order of the fields on `Spec`, pinned here so that a
#: reordered field is a failing test rather than a quiet change to every diff.
SECTIONS = [
    'version',
    'description',
    'given',
    'dimensions',
    'mappings',
    'parameters',
    'conditions',
    'variables',
    'expressions',
    'objective',
    'constraints',
    'sos',
    'piecewise',
    'assumptions',
    'macros',
]


def _written_backwards(raw: object, depth: int = 3) -> object:
    """*raw* with every mapping down to *depth* levels written in reverse order.

    Three levels reach the sections, the entries of each section and the
    keys of each entry. They stop above `cases:`, whose regions
    `test_the_order_of_the_regions_under_cases_is_no_difference` reverses.
    """
    if depth == 0 or not isinstance(raw, dict):
        return raw
    return {key: _written_backwards(value, depth - 1) for key, value in reversed(raw.items())}


@pytest.mark.parametrize('path', SPECS, ids=lambda path: path.stem)
def test_a_file_written_backwards_writes_the_same_text(path):
    """The section order, the file order in each section, the key order in
    each entry and the order of each `dims:` list are spelling. A file that
    writes all four in reverse is the same spec, so it writes the same text."""
    raw = raw_of(path)
    backwards = ms.to_spec(sets_reversed(_written_backwards(raw))).to_yaml(canonical=True)
    assert backwards == ms.to_spec(raw).to_yaml(canonical=True), 'four orders reversed, one text'


@pytest.mark.parametrize('path', SPECS, ids=lambda path: path.stem)
def test_the_sections_come_in_one_order(path):
    written = list(yaml.safe_load(ms.to_spec(path).to_yaml(canonical=True)))
    assert written == [section for section in SECTIONS if section in written], (
        f'the sections of {path.name} follow SECTIONS, not the file'
    )


@pytest.mark.parametrize('path', SPECS, ids=lambda path: path.stem)
def test_every_section_is_sorted_by_name(path):
    data = yaml.safe_load(ms.to_spec(path).to_yaml(canonical=True))
    for section, entries in data.items():
        if isinstance(entries, dict) and section != 'objective':
            assert list(entries) == sorted(entries), f'{path.name}: `{section}` reads in name order'


def _commitment_with_its_cases_reversed() -> dict[str, object]:
    raw = raw_of(EXAMPLES / 'commitment.yaml')
    cases = raw['expressions']['previous_status']['cases']
    return varied(raw, **{'expressions.previous_status.cases': dict(reversed(cases.items()))})


def test_the_order_of_the_regions_under_cases_is_no_difference():
    """The regions are proved apart rather than tried in turn, so their order means nothing. A spec held them
    as the file wrote them, so two files that state one spec wrote two texts and printed two documents."""
    written, reordered = (
        ms.to_spec(raw_of(EXAMPLES / 'commitment.yaml')),
        ms.to_spec(_commitment_with_its_cases_reversed()),
    )
    assert reordered.to_yaml(canonical=True) == written.to_yaml(canonical=True), 'one canonical text'
    assert reordered.to_yaml() == written.to_yaml(), 'the spec writes the regions back sorted by name'
    assert ms.to_latex(reordered) == ms.to_latex(written), 'the rows print sorted by name, otherwise last'


def test_a_macro_passed_missing_absent_keeps_it_in_the_form():
    """The form dropped `missing='absent'` from every call, so a macro that takes `missing` lost the keyword it
    requires and the canonical text was refused."""
    spec = ms.to_spec(
        varied(
            SMALL_MODEL,
            **{
                'parameters.d': {'dims': ['h']},
                'macros.look': {'args': ['x'], 'kwargs': ['missing'], 'template': 'at(x, by=g[h], missing=missing)'},
                'constraints.cap': {'dims': ['g'], 'expression': "p <= look(d, missing='absent')"},
            },
        )
    )
    text = spec.to_yaml(canonical=True)
    assert ms.to_spec(text).to_yaml(canonical=True) == text, 'the form loads and is a fixed point of itself'


def test_the_order_a_macro_lists_its_keywords_in_is_no_difference():
    """A call passes a keyword formal by name, so the order of `kwargs:` means nothing. A spec held it as
    the file wrote it, so two files that state one spec were unequal and wrote two texts."""
    macro = {'args': ['x'], 'template': 'x * z + b'}
    written, reordered = (
        ms.to_spec(varied(DISPATCH_MODEL, **{'macros.f': {**macro, 'kwargs': kwargs}}))
        for kwargs in (['z', 'b'], ['b', 'z'])
    )
    assert reordered == written, 'one spec'
    assert reordered.to_yaml() == written.to_yaml(), 'the spec writes the keywords back sorted by name'
    assert reordered.to_yaml(canonical=True) == written.to_yaml(canonical=True), 'one canonical text'


@pytest.mark.parametrize(
    ('source', 'key', 'written', 'respelled'),
    [
        pytest.param(
            raw_of(EXAMPLES / 'operators' / 'sum_list.yaml'),
            'constraints.carrier_total.expression',
            'sum(p, over=[snapshot, generator]) <= limit',
            'sum(p, over=[generator, snapshot]) <= limit',
            id='the-names-in-over',
        ),
        pytest.param(
            raw_of(EXAMPLES / 'operators' / 'sum_by_column_lists.yaml'),
            'constraints.slot_cap.expression',
            'sum(p, over=[generator, period], by=slot_of[bus, technology]) <= cap',
            'sum(p, over=[generator, period], by=slot_of[technology, bus]) <= cap',
            id='the-columns-of-a-mapping',
        ),
        pytest.param(
            DISPATCH_MODEL,
            'variables.p.where',
            'p_max > 0 and cost > 0',
            'cost > 0 AND p_max > 0',
            id='the-operands-of-and-and-the-case-of-the-keyword',
        ),
        pytest.param(
            DISPATCH_MODEL,
            'constraints.balance.where',
            'load > 1 OR load < 0',
            '(load < 0) or load>1',
            id='the-operands-of-or-the-brackets-and-the-spacing',
        ),
        pytest.param(
            DISPATCH_MODEL,
            'variables.p.where',
            'p_max + cost > 0',
            'cost + p_max > 0',
            id='the-terms-on-a-side-of-a-comparison',
        ),
        pytest.param(
            DISPATCH_MODEL,
            'conditions.cheap',
            'cost < 1 AND NOT p_max > 0',
            'not p_max > 0 and cost < 1',
            id='a-condition-entry-written-as-a-string',
        ),
        pytest.param(
            DISPATCH_MODEL,
            'assumptions.a_fraction',
            {'holds': 'p_max >= 0 AND p_max <= 1', 'where': 'p_max > 0 AND cost > 0'},
            {'holds': 'p_max <= 1 and p_max >= 0', 'where': 'cost > 0 and p_max > 0'},
            id='an-assumption-and-its-where',
        ),
        pytest.param(
            DISPATCH_MODEL,
            'parameters.cost.where',
            'p_max > 0 and p_max < 9',
            '(p_max<9) AND p_max > 0',
            id='the-where-of-a-parameter',
        ),
        pytest.param(
            raw_of(EXAMPLES / 'commitment.yaml'),
            'expressions.previous_status.cases.boundary.when',
            'committable and position(snapshot) == 0',
            'position(snapshot) == 0 AND committable',
            id='the-when-of-a-case',
        ),
        pytest.param(DISPATCH_MODEL, 'parameters.cost.missing', 1, 1.0, id='a-missing-value-of-a-float-parameter'),
        pytest.param(
            raw_of(GOLDEN_MODEL),
            'parameters.load.missing',
            {'by': 'bus[zone]', 'fill': {'south': 'absent', 'north': 0}, 'otherwise': 2},
            {'by': 'bus[zone]', 'fill': {'north': 0.0, 'south': 'absent'}, 'otherwise': 2.0},
            id='a-reading-per-label-of-a-float-parameter',
        ),
        pytest.param(
            DISPATCH_MODEL,
            'variables.p',
            {'dims': ['snapshot', 'generator'], 'where': 'p_max > 0', 'missing': 0},
            {'dims': ['snapshot', 'generator'], 'where': 'p_max > 0', 'missing': 0.0},
            id='a-missing-value-of-a-continuous-variable',
        ),
        pytest.param(
            DISPATCH_MODEL,
            'variables.p',
            {'dims': ['snapshot', 'generator'], 'where': 'p_max > 0', 'domain': 'integer', 'missing': 1},
            {'dims': ['snapshot', 'generator'], 'where': 'p_max > 0', 'domain': 'integer', 'missing': 1.0},
            id='a-missing-value-of-an-integer-variable',
        ),
    ],
)
def test_two_spellings_of_one_spec_write_one_canonical_text(source, key, written, respelled):
    """A list of names and the columns of a mapping in a call name a set, and the program reads them sorted. A
    condition is read by its own grammar. The form printed each as the file wrote it, so two files whose lists
    differ in order, or whose conditions differ in the order of AND or OR, the case of a keyword, a bracket or a
    space, stated one spec and wrote two texts. A ``missing:`` number written as ``1`` stayed an int where ``1.0``
    was a float, so the two loaded to equal specs and wrote two texts."""
    texts = {ms.to_spec(varied(source, **{key: text})).to_yaml(canonical=True) for text in (written, respelled)}
    assert len(texts) == 1, 'one canonical text for both spellings'


@pytest.mark.parametrize(
    ('written', 'canonical'),
    [
        pytest.param('b and a', 'a AND b', id='and-is-sorted-and-upper-case'),
        pytest.param('c or (b or a)', 'a OR b OR c', id='a-chain-of-or-is-flattened'),
        pytest.param('(b or a) and c', '(a OR b) AND c', id='an-or-under-an-and-keeps-its-brackets'),
        pytest.param('c or b and a', 'a AND b OR c', id='an-and-under-an-or-needs-none'),
        pytest.param('not (b and a)', 'NOT (a AND b)', id='not-brackets-a-connective'),
        pytest.param('not a > 0', 'NOT (a > 0)', id='not-brackets-a-comparison'),
        pytest.param('not (not a)', 'NOT (NOT a)', id='and-another-not'),
        pytest.param('true or a', 'True OR a', id='a-literal'),
        pytest.param("tag == 'it\\'s'", "tag == 'it\\'s'", id='a-quoted-label-keeps-its-escape'),
        pytest.param('lk[h] == h', 'lk[h] == h', id='a-column-of-a-mapping'),
        pytest.param('count(b or a, over=t) >= 2', 'count(a OR b, over=t) >= 2', id='a-count'),
        pytest.param('count(a, over=t, by=g) >= 1', 'count(a, by=g, over=t) >= 1', id='a-calls-kwargs-are-sorted'),
    ],
)
def test_a_condition_is_printed_one_way(written, canonical):
    assert canonical_condition(written) == canonical, 'the normal form of the condition, whole'


def _piecewise_with_its_links_reversed() -> dict[str, object]:
    raw = raw_of(EXAMPLES / 'piecewise.yaml')
    links = raw['piecewise']['cost_curve']['links']
    return varied(raw, **{'piecewise.cost_curve.links': dict(reversed(links.items()))})


@pytest.mark.parametrize(
    ('written', 'reordered'),
    [
        pytest.param(
            raw_of(EXAMPLES / 'piecewise.yaml'),
            _piecewise_with_its_links_reversed(),
            id='the-links-of-a-piecewise-entry',
        ),
        pytest.param(
            varied(DISPATCH_MODEL, **{'variables.p.where': 'p_max > 0'}),
            varied(DISPATCH_MODEL, **{'variables.p.where': '0 < p_max'}),
            id='the-sides-of-a-comparison-in-a-condition',
        ),
    ],
)
def test_an_order_the_form_keeps_is_a_difference_in_the_text(written, reordered):
    """The orders the form does not sort, each reversed alone. A change here
    changes what a reviewer sees as a difference, so it is a decision."""
    assert ms.to_spec(written).to_yaml(canonical=True) != ms.to_spec(reordered).to_yaml(canonical=True), (
        'the form keeps this order as the file wrote it'
    )


def test_the_dump_that_keeps_the_file_as_written_is_unchanged():
    """The default is the round trip `reading.md` documents, and the form is an
    argument away rather than a change to it."""
    spec = ms.to_spec(DISPATCH_MODEL)
    assert ms.to_spec(spec.to_yaml()) == spec, 'the file as written still reproduces the spec it came from'


def test_the_shell_writes_the_form_a_reviewer_diffs(tmp_path, capsys):
    """The command is the whole point of the form: a reviewer works in a shell and
    a version control diff, not in Python."""
    model = tmp_path / 'spec.yaml'
    model.write_text(ms.to_spec(DISPATCH_MODEL).to_yaml())
    assert main(['canonical', str(model)]) == 0, 'a spec the language accepts exits 0'
    assert capsys.readouterr().out == ms.to_spec(model).to_yaml(canonical=True), 'stdout is the form, whole'


def test_the_shell_refuses_a_spec_the_language_refuses(tmp_path, capsys):
    model = tmp_path / 'broken.yaml'
    model.write_text('constraints: {k: {dims: [], expression: "p >= "}}\n')
    assert main(['canonical', str(model)]) == 1, 'a refused file is exit status 1'
    assert capsys.readouterr().err, 'and its message on stderr'


def test_diff_is_silent_for_two_files_that_state_one_spec(tmp_path, capsys):
    """The same spec with its declarations in reverse order and its sum written the other way round."""
    before, after = tmp_path / 'before.yaml', tmp_path / 'after.yaml'
    before.write_text(ms.to_spec(DISPATCH_MODEL).to_yaml())
    after.write_text(
        ms.to_spec(_written_backwards(varied(DISPATCH_MODEL, **{'objective.expression': 'sum(cost * p)'}))).to_yaml()
    )
    assert main(['diff', str(before), str(after)]) == 0, 'two files that state one spec exit 0, as diff does'
    assert capsys.readouterr() == ('', ''), 'and print nothing on either stream'


def test_diff_prints_the_changed_line_and_exits_1(tmp_path, capsys):
    before, after = tmp_path / 'before.yaml', tmp_path / 'after.yaml'
    before.write_text(ms.to_spec(DISPATCH_MODEL).to_yaml())
    after.write_text(ms.to_spec(varied(DISPATCH_MODEL, **{'objective.expression': 'sum(2 * p * cost)'})).to_yaml())
    assert main(['diff', str(before), str(after)]) == 1, 'two specs that differ exit 1, as diff does'
    out = capsys.readouterr().out
    assert out.startswith(f'--- {before}\n+++ {after}\n'), 'a unified diff, headed by the two paths'
    changed = [line for line in out.splitlines() if line.startswith(('-', '+')) and not line.startswith(('---', '+++'))]
    assert changed == ['-  expression: sum(cost * p)', '+  expression: sum((2 * cost) * p)'], (
        'the one line that changed, in the canonical form, and nothing else'
    )


@pytest.mark.parametrize('broken', ['before', 'after'])
def test_diff_exits_2_when_either_file_is_refused(tmp_path, capsys, broken):
    paths = {'before': tmp_path / 'before.yaml', 'after': tmp_path / 'after.yaml'}
    for name, path in paths.items():
        path.write_text(
            'constraints: {k: {dims: [], expression: "p >= "}}\n'
            if name == broken
            else ms.to_spec(DISPATCH_MODEL).to_yaml()
        )
    assert main(['diff', str(paths['before']), str(paths['after'])]) == 2, 'a refused file exits 2, as diff does'
    captured = capsys.readouterr()
    assert captured.err, 'with the message on stderr'
    assert captured.out == '', 'and no diff on stdout'


# ---------------------------------------------------------------------------
# What the form promises, over trees nobody wrote by hand
# ---------------------------------------------------------------------------

#: The leaves a generated tree draws from. Two names that share a prefix and one
#: that sorts last make an ordering mistake visible.
LEAVES = ['a', 'b', 'c', 'd', 'long_name']


def _tree(rng: random.Random, depth: int = 0) -> ParsedNode:
    """One random expression tree, every node kind an expression can carry."""
    if depth >= 4 or rng.random() < 0.28:
        return rng.choice([NameNode(rng.choice(LEAVES)), NumberNode(float(rng.randint(1, 5)))])
    roll = rng.random()
    if roll < 0.12:
        return UnaryOperatorNode(rng.choice(['-', '+']), _tree(rng, depth + 1))
    if roll < 0.24:
        args = tuple(_tree(rng, depth + 2) for _ in range(rng.randint(1, 2)))
        keywords = rng.sample(['over', 'by', 'along', 'within'], rng.randint(0, 3))
        return FunctionCallNode(
            rng.choice(['sum', 'at', 'shift']), args, {key: NameNode(rng.choice(LEAVES)) for key in keywords}
        )
    return BinaryOperatorNode(rng.choice(['+', '-', '*', '/', '**']), _tree(rng, depth + 1), _tree(rng, depth + 1))


def _top(rng: random.Random) -> ParsedNode:
    node = _tree(rng)
    return ComparisonNode(rng.choice(['<=', '>=', '==']), node, _tree(rng, 2)) if rng.random() < 0.3 else node


def _value(node: ParsedNode, env: dict[str, float]) -> float:
    """What the tree computes, for the one question a normal form must answer the same.

    A call is read as the sum of its arguments and its keywords are ignored,
    because what is under test is the arithmetic around it: the form normalises
    each argument in place and sorts the keywords, and both leave this reading
    alone.
    """
    if isinstance(node, NumberNode):
        return node.value
    if isinstance(node, NameNode):
        return env[node.name]
    if isinstance(node, UnaryOperatorNode):
        return -_value(node.operand, env) if node.op == '-' else _value(node.operand, env)
    if isinstance(node, FunctionCallNode):
        return sum(_value(argument, env) for argument in node.args)
    assert isinstance(node, BinaryOperatorNode), f'{node} is not a kind this evaluator was given'
    left, right = _value(node.left, env), _value(node.right, env)
    return {'+': left + right, '-': left - right, '*': left * right, '/': left / right, '**': left**right}[node.op]


@pytest.mark.parametrize(
    ('written', 'terms'),
    [
        pytest.param('a + (b + c)', ['+ a', '+ b', '+ c'], id='a-sum-under-a-plus-is-spliced'),
        pytest.param('a + (b - c)', ['+ a', '+ b', '- c'], id='signs-and-all'),
        pytest.param('(a + b) + c', ['+ a', '+ b', '+ c'], id='on-the-left-as-well-as-the-right'),
        pytest.param('a - (b - c)', ['+ a', '- (b - c)'], id='and-one-under-a-minus-is-left-whole'),
        pytest.param('- -(a + b)', ['+ a', '+ b'], id='a-sign-written-twice-cancels-and-splices'),
    ],
)
def test_a_sum_flattens_into_the_terms_its_text_shows(written, terms):
    """What the flatten owes the layout: the terms it yields are the lines that
    get printed, so a group it leaves whole must be one the text brackets. A
    group under a plus is not, which is why it is spliced."""
    found = [f'{sign} {operand(node)}' for sign, node in _signed_terms(parse(written))]
    assert found == terms, 'every term of the sum, in the order the spine holds them, and no group left flat'


@pytest.mark.parametrize(
    ('written', 'factors'),
    [
        pytest.param('a * (b * c)', ['a', 'b', 'c'], id='a-product-on-the-right-is-spliced'),
        pytest.param('(a * b) * c', ['a', 'b', 'c'], id='and-on-the-left'),
        pytest.param('a * (b / c)', ['a', 'b / c'], id='a-division-stays-one-factor'),
    ],
)
def test_a_product_flattens_from_either_side(written, factors):
    """Both sides, for the sum's reason: `(a * b) * c` and `a * (b * c)` print
    the same flat text, so a group left whole here would not survive it."""
    assert [str(node) for node in _factors(parse(written))] == factors, (
        'every factor of the product, and no group left flat'
    )


def test_the_form_is_a_fixed_point_on_any_tree_at_all():
    """2000 generated trees, where the specs in the tree carry a few hundred
    shapes between them. Three bugs were found here and nowhere else, all of one
    kind: text that the grammar reads back as a *different* tree, because a
    group the form kept as one term prints into flat text that is several."""
    for seed in range(2000):
        node = _top(random.Random(seed))
        printed = laid_out(normalised(node))
        assert normalised(parse(printed)) == normalised(node), (
            f'seed {seed}: `{node}` printed as `{printed}`, which reads back as another tree'
        )


def test_the_form_computes_what_the_expression_it_came_from_computes():
    """The property under every other one. Sorting terms, folding signs and
    splicing groups are all rewrites, and a rewrite that changed a value would
    be a wrong answer rather than an untidy file."""
    for seed in range(500):
        node = _tree(random.Random(seed))
        rewritten = parse(laid_out(normalised(node)))
        env = {name: 1.5 + index for index, name in enumerate(LEAVES)}
        try:
            before, after = _value(node, env), _value(rewritten, env)
        except (ZeroDivisionError, OverflowError):
            continue
        assert abs(before - after) <= 1e-9 * max(1.0, abs(before)), (
            f'seed {seed}: `{node}` is {before} and `{rewritten}` is {after}'
        )


def test_every_spelling_of_one_sum_writes_one_text():
    """Written in any order, with any term negated, one sum writes one text —
    which is the whole claim the form makes, over every permutation rather than
    the one a test author would have picked."""
    for seed in range(150):
        rng = random.Random(seed)
        terms = [str(_tree(rng, 2)) for _ in range(rng.randint(3, 4))]
        signs = [rng.choice(['+', '-']) for _ in terms]
        written = set()
        for order in itertools.permutations(range(len(terms))):
            head, *rest = order
            text = f'-({terms[head]})' if signs[head] == '-' else f'({terms[head]})'
            text += ''.join(f' {signs[i]} ({terms[i]})' for i in rest)
            written.add(canonical_text(text))
        assert len(written) == 1, f'seed {seed}: one sum wrote {len(written)} texts: {sorted(written)}'


@pytest.mark.parametrize('path', SPECS, ids=lambda path: path.stem)
def test_the_form_declares_the_same_spec(path):
    """The form is not only stable, it is the same spec: every entry is
    there, under its own name, on its own frame. What the form is allowed to
    change is the text of an expression and the order two entries sit in.

    A frame is compared in its order. The form sorts `dimensions:`, and a
    frame the loader derives is sorted by name, so that sort changes no
    frame.
    """
    original, rewritten = (
        ms.to_spec(source).expand('piecewise').program for source in (path, ms.to_spec(path).to_yaml(canonical=True))
    )
    groups = (
        'parameters',
        'variables',
        'constraints',
        'expressions',
        'piecewise',
        'sos',
        'dimensions',
        'dimension_tables',
        'assumptions',
    )
    for group in groups:
        assert sorted(getattr(original, group)) == sorted(getattr(rewritten, group)), (
            f'{group}: the form declares a different set of names'
        )
    assert [(name, entry.dims, entry.sense) for name, entry in sorted(rewritten.constraints.items())] == [
        (name, entry.dims, entry.sense) for name, entry in sorted(original.constraints.items())
    ], 'every constraint keeps its frame and its sense'
    assert [(name, entry.dims, entry.domain) for name, entry in sorted(rewritten.variables.items())] == [
        (name, entry.dims, entry.domain) for name, entry in sorted(original.variables.items())
    ], 'and every variable its frame and its domain'
    assert (rewritten.objective is None) == (original.objective is None), 'an objective is kept, or its absence is'
    if original.objective is not None and rewritten.objective is not None:
        assert rewritten.objective.sense == original.objective.sense, 'and its sense with it'


def test_a_named_expression_written_on_one_line_is_normalised_too():
    """`name: a + b` serialises back as a bare string, which the form passed through as written."""
    frame = {
        'dimensions': {'t': {'dtype': 'int', 'ordered': True}},
        'variables': {'a': {'dims': ['t']}, 'b': {'dims': ['t']}},
    }
    one, other = ({**frame, 'expressions': {'total': text}} for text in ('a + b', 'b + a'))
    assert ms.to_spec(one).to_yaml(canonical=True) == ms.to_spec(other).to_yaml(canonical=True)


def test_the_names_a_file_reads_are_sorted_like_the_names_it_declares():
    """`given:` nests its kinds one level below a section, so sorting the sections alone left them in file order."""
    frame = {
        'dimensions': {'t': {'dtype': 'int', 'ordered': True}},
        'constraints': {'c': {'dims': ['t'], 'expression': 'a + b >= 0'}},
    }
    one, other = (
        {**frame, 'given': {'variables': dict(entries)}}
        for entries in (
            [('a', {'dims': ['t']}), ('b', {'dims': ['t']})],
            [('b', {'dims': ['t']}), ('a', {'dims': ['t']})],
        )
    )
    assert ms.to_spec(one).to_yaml(canonical=True) == ms.to_spec(other).to_yaml(canonical=True)


#: The names a generated condition draws from, each read as true or false.
FLAGS = ['a', 'b', 'c', 'long_flag']


def _condition_tree(rng: random.Random, depth: int = 0) -> str:
    """One random condition over the flags, written with any case and any brackets a file could use."""
    if depth >= 4 or rng.random() < 0.3:
        return rng.choice([*FLAGS, 'true', 'False'])
    roll = rng.random()
    if roll < 0.2:
        return f'{rng.choice(["not", "NOT"])} ({_condition_tree(rng, depth + 1)})'
    word = rng.choice(['and', 'AND', 'or', 'OR'])
    return f'({_condition_tree(rng, depth + 1)}) {word} ({_condition_tree(rng, depth + 1)})'


def _truth(node: object, env: dict[str, bool]) -> bool:
    if isinstance(node, NameNode):
        return env[node.name]
    if isinstance(node, BooleanNode):
        return node.value
    if isinstance(node, NotNode):
        return not _truth(node.operand, env)
    if isinstance(node, AndNode):
        return _truth(node.left, env) and _truth(node.right, env)
    assert isinstance(node, OrNode), f'{node} is not a kind this evaluator was given'
    return _truth(node.left, env) or _truth(node.right, env)


def test_a_condition_in_the_form_holds_where_the_one_it_came_from_holds():
    """Sorting operands and dropping brackets are rewrites, and a bracket dropped in the wrong place turns
    `(a OR b) AND c` into `a OR b AND c`, which holds where the condition does not. 500 generated conditions,
    each checked on every assignment of its flags."""
    for seed in range(500):
        written = _condition_tree(random.Random(seed))
        printed = canonical_condition(written)
        before, after = parse(written), parse(printed)
        for values in itertools.product([False, True], repeat=len(FLAGS)):
            env = dict(zip(FLAGS, values, strict=True))
            assert _truth(before, env) == _truth(after, env), f'seed {seed}: `{written}` printed as `{printed}`'
        assert canonical_condition(printed) == printed, f'seed {seed}: `{printed}` is not a fixed point'

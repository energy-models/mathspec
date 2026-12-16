# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""A program written back as spec data loads to an equal program, and its canonical text does not move."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from mathspec._canonical import canonical_dict
from mathspec._validation import to_spec
from tests.fixtures import EXAMPLES, SMALL_MODEL, SPECS, varied

_GOLDEN = Path(__file__).parent / 'typesetting' / 'golden' / 'model.yaml'
_FILES = pytest.mark.parametrize('path', [*SPECS, _GOLDEN], ids=lambda p: p.relative_to(EXAMPLES.parent).as_posix())


@_FILES
def test_a_program_written_back_loads_to_itself(path):
    program = to_spec(path).program
    assert to_spec(program.to_dict()).program == program


@_FILES
def test_the_canonical_text_of_a_written_program_is_a_fixed_point(path):
    written = to_spec(to_spec(path).program.to_dict())
    again = to_spec(written.program.to_dict())
    assert again.to_yaml(canonical=True) == written.to_yaml(canonical=True)


#: The keys whose value is language text, which a written program spells from its tree rather than as the file did.
_TEXT_KEYS = frozenset({'expression', 'otherwise', 'where', 'when', 'condition', 'holds', 'lower', 'upper'})


def _shape(data: object, key: str | None = None) -> object:
    """*data* with every value of language text replaced by a placeholder, so two spellings of one tree compare equal.

    A ``where: true`` is left out: a mask that is only the constant true is no mask.
    """
    if isinstance(data, dict):
        return {k: _shape(v, k) for k, v in data.items() if not (k == 'where' and str(v).lower() == 'true')}
    if isinstance(data, list):
        return [_shape(v) for v in data]
    return '<text>' if key in _TEXT_KEYS and isinstance(data, str) else data


@_FILES
def test_a_program_written_back_says_what_the_file_says(path):
    """Every key, name, number and description of the file comes back; only the spelling of the text may differ."""
    spec = to_spec(path)
    written = to_spec(spec.program.to_dict())
    assert _shape(_bodies(canonical_dict(written))) == _shape(_bodies(canonical_dict(spec)))


def _bodies(data: dict[str, object]) -> dict[str, object]:
    """*data* without the ``dims:`` of a named expression with no ``cases:``, which repeats the dims of its body.

    A named expression written in its one-line form is read as the mapping it stands for.
    """
    expressions = data.get('expressions', {})
    assert isinstance(expressions, dict)
    plain = {
        name: entry if 'cases' in entry else {k: v for k, v in entry.items() if k != 'dims'}
        for name, entry in ((name, {'expression': e} if isinstance(e, str) else e) for name, e in expressions.items())
    }
    return {**data, 'expressions': plain} if expressions else data


#: Affine terms over `g` in the small model, each a different operator.
_TERMS = (
    'p',
    'sum(q, over=h)',
    'at(r, by=g[h])',
    'shift(p, along=g, offset=1)',
    'sum_back(p, along=g, window=2)',
)
_FACTORS = ('c', 'k', '2', '0.5', '(c + k)', '-3')
_ATOMS = (
    'flag',
    'c > 1',
    "tag == 'x'",
    "g == 'g1'",
    "g[h] == 'h1'",
    'position(g) == 0',
    'shift(flag, along=g, offset=-1)',
    'at(on, by=g[h])',
    'count(flag, over=g) >= 2',
)


def _expressions() -> st.SearchStrategy[str]:
    return st.recursive(
        st.sampled_from(_TERMS),
        lambda inner: st.one_of(
            st.builds('{} * ({})'.format, st.sampled_from(_FACTORS), inner),
            st.builds('{} + {}'.format, inner, inner),
            st.builds('{} - ({})'.format, inner, inner),
            st.builds('-({})'.format, inner),
            st.builds('({}) / 2'.format, inner),
        ),
        max_leaves=6,
    )


def _conditions() -> st.SearchStrategy[str]:
    return st.recursive(
        st.sampled_from(_ATOMS),
        lambda inner: st.one_of(
            st.builds('NOT ({})'.format, inner),
            st.builds('({}) AND ({})'.format, inner, inner),
            st.builds('({}) OR ({})'.format, inner, inner),
        ),
        max_leaves=4,
    )


@settings(max_examples=200, deadline=None)
@given(left=_expressions(), right=_expressions(), sense=st.sampled_from(('<=', '>=', '==')), where=_conditions())
def test_a_generated_constraint_written_back_loads_to_itself(left: str, right: str, sense: str, where: str):
    model = varied(
        SMALL_MODEL,
        **{
            'parameters.on': {'dims': ['h'], 'dtype': 'bool'},
            'constraints.row': {'dims': ['g'], 'expression': f'{left} {sense} {right}', 'where': where},
        },
    )
    program = to_spec(model).program
    assert to_spec(program.to_dict()).program == program, program.to_dict()['constraints']


def test_a_cases_value_prints_as_the_entry_that_declares_it():
    """A `Cases` has no text in the expression grammar, so it prints as the entry body that loads to it."""
    entry = {'dims': ['g'], 'cases': {'running': {'when': 'flag', 'expression': 'p'}}, 'otherwise': 'c'}
    program = to_spec(varied(SMALL_MODEL, **{'expressions.e': entry})).program
    text = str(program.expressions['e'].expression)
    assert text == '{dims: [g], cases: {running: {when: flag, expression: p}}, otherwise: c}'
    again = to_spec(varied(SMALL_MODEL, **{'expressions.e': yaml.safe_load(text)})).program
    assert again.expressions['e'] == program.expressions['e'], text


def test_a_macro_call_is_written_back_as_its_expansion():
    """The program holds no macro call, so the written spec has no `macros:` and the call site holds the expansion."""
    macro = {'args': ['x'], 'kwargs': ['over'], 'template': 'sum(c * x, over=over)'}
    model = varied(SMALL_MODEL, **{'macros.weighted': macro, 'expressions.e': 'weighted(p, over=g) + 1'})
    program = to_spec(model).program
    written = program.to_dict()
    assert 'macros' not in written, 'a program holds no macro'
    assert written['expressions'] == {'e': {'expression': 'sum(c * p, over=[g]) + 1'}}, (
        'the call site holds the expansion'
    )
    assert to_spec(written).program == program


def test_a_written_program_states_its_language_version():
    """A spec written without `version:` loads as version 0, so a later version would be read under version 0's rules."""
    program = to_spec(SMALL_MODEL).program
    assert program.to_dict()['version'] == program.version == 0

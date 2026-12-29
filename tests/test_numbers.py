# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Which spellings are a number, in every place a file writes one.

A number has one spelling rule, whether the YAML loader or the expression
grammar reads it. A spelling is a row of `NUMBERS` or of `NOT_NUMBERS`, and
each row is read in each of `PLACES`.
"""

from __future__ import annotations

import pytest

from mathspec import to_spec
from mathspec._grammar import A_NUMBER, parse
from mathspec._syntax import NumberNode
from mathspec._yaml import dump_yaml, parse_yaml
from mathspec.errors import SchemaError

NUMBERS = [
    pytest.param('0', 0, id='zero'),
    pytest.param('5', 5, id='an-integer'),
    pytest.param('10', 10, id='a-zero-after-a-digit'),
    pytest.param('0.5', 0.5, id='a-point'),
    pytest.param('2.50', 2.5, id='a-zero-at-the-end'),
    pytest.param('1e5', 1e5, id='an-exponent'),
    pytest.param('1e-5', 1e-5, id='a-negative-exponent'),
    pytest.param('1.5e6', 1.5e6, id='a-point-and-an-exponent'),
    pytest.param('1e-05', 1e-5, id='a-small-float-as-python-prints-it'),
    pytest.param('1e+16', 1e16, id='a-large-float-as-python-prints-it'),
]

NOT_NUMBERS = [
    pytest.param('.5', id='no-digit-before-the-point'),
    pytest.param('5.', id='no-digit-after-the-point'),
    pytest.param('1.e3', id='no-digit-between-the-point-and-the-exponent'),
    pytest.param('010', id='a-leading-zero'),
    pytest.param('08', id='a-leading-zero-that-is-not-octal'),
    pytest.param('00.5', id='a-leading-zero-and-a-point'),
    pytest.param('1E5', id='an-upper-case-exponent'),
    pytest.param('1d5', id='a-fortran-exponent'),
    pytest.param('1e', id='an-exponent-with-no-digit'),
    pytest.param('1e5.5', id='an-exponent-with-a-point'),
    pytest.param('0x1F', id='hexadecimal'),
    pytest.param('0o17', id='octal'),
    pytest.param('0b11', id='binary'),
    pytest.param('1_000', id='an-underscore'),
    pytest.param('1_000.5', id='an-underscore-and-a-point'),
    pytest.param('1,000', id='a-comma-between-thousands'),
    pytest.param('1 000', id='a-space-between-thousands'),
    pytest.param('1,5', id='a-decimal-comma'),
    pytest.param('1.2.3', id='two-points'),
    pytest.param('12:30', id='base-60'),
    pytest.param('12:30.5', id='base-60-and-a-point'),
    pytest.param('50%', id='a-percentage'),
    pytest.param('5L', id='a-suffix'),
    pytest.param('.', id='a-point-alone'),
    pytest.param('\u0663', id='a-digit-of-another-script'),
    pytest.param('\u00bd', id='a-fraction-character'),
]

NOT_FINITE = [
    pytest.param('.inf', id='infinity'),
    pytest.param('.nan', id='not-a-number'),
    pytest.param('1e999', id='past-the-largest-float'),
]

PLACES = [
    'a_missing_row',
    'a_missing_variable',
    'a_bound',
    'an_expression',
    'a_one_line_expression',
    'a_term',
    'a_where',
]

FILE = """
dimensions:
  g: {{dtype: str}}
parameters:
  inf: {{dims: []}}
  nan: {{dims: []}}
  c:
    dims: [g]
    missing: {a_missing_row}
variables:
  x:
    dims: [g]
    where: c > {a_where}
    missing: {a_missing_variable}
    bounds:
      upper: {a_bound}
expressions:
  whole:
    expression: {an_expression}
  short: {a_one_line_expression}
  term: {a_term} * c
"""
"""A spec with a number in each place. It declares `inf` and `nan`, which an infinity turned into text would name."""


def _file(**written: str) -> str:
    return FILE.format(**(dict.fromkeys(PLACES, '1') | written))


@pytest.mark.parametrize('sign', [pytest.param('', id='positive'), pytest.param('-', id='negative')])
@pytest.mark.parametrize(('written', 'value'), NUMBERS)
def test_a_number_has_one_value_in_every_place(written, value, sign):
    """``lower: 1e-5`` was refused as text, and ``010`` was 8 as a bound and 10 in an expression (#1161)."""
    text, signed = sign + written, -value if sign else value
    spec = to_spec(_file(**dict.fromkeys(PLACES, text)))

    x = spec.variables['x']
    assert (spec.parameters['c'].missing, x.missing, x.bounds.upper) == (signed, signed, signed)
    assert parse(written) == NumberNode(value)
    assert parse(spec.expressions['whole'].expression) == parse(str(signed))
    assert parse(spec.expressions['short'].expression) == parse(str(signed))
    assert to_spec(spec.to_yaml()) == spec, 'the file written back out is the same spec'


@pytest.mark.parametrize(('written', 'value'), NUMBERS)
def test_an_integer_stays_an_integer(written, value):
    read = parse_yaml(f'a: {written}\n')['a']
    assert (type(read), read) == (type(value), value)


@pytest.mark.parametrize('place', PLACES)
@pytest.mark.parametrize('written', [*NOT_NUMBERS, *NOT_FINITE])
def test_any_other_spelling_is_refused_in_every_place(written, place):
    with pytest.raises(SchemaError):
        to_spec(_file(**{place: written}))


@pytest.mark.parametrize('written', NOT_NUMBERS)
def test_any_other_spelling_is_text(written):
    """So a label is what the file spells, where YAML 1.1 read ``010`` as 8 and ``12:30`` as 750."""
    assert parse_yaml(f'a: {written}\n') == {'a': written}


@pytest.mark.parametrize('place', ['a_missing_row', 'a_missing_variable', 'a_bound'])
def test_a_plus_sign_is_an_operator_and_no_part_of_a_number(place):
    assert to_spec(_file(a_term='+5')).expressions['term'].expression == '+5 * c'
    with pytest.raises(SchemaError):
        to_spec(_file(**{place: '+5'}))


@pytest.mark.parametrize('place', PLACES)
@pytest.mark.parametrize('written', ['010', '1_000', '1E5', '2.5E-3', '.5', '5.', '0x1F'])
def test_the_refusal_quotes_the_spelling_and_shows_one_that_loads(written, place):
    """``1_000`` was told to write a space or an operator between ``1`` and ``_000``."""
    with pytest.raises(SchemaError) as caught:
        to_spec(_file(**{place: written}))
    assert written in str(caught.value)
    assert A_NUMBER in str(caught.value)


@pytest.mark.parametrize('written', [case.values[0] for case in [*NUMBERS, *NOT_NUMBERS, *NOT_FINITE]])
def test_text_is_written_so_that_it_is_read_back_as_text(written):
    assert parse_yaml(dump_yaml({'a': written})) == {'a': written}

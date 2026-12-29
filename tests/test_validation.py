# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""What `to_spec` refuses with no data attached, and how it says so."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

import pytest
from pydantic import ValidationError

from mathspec._exclusivity import CELL_BUDGET
from mathspec._resolution import Namespace
from mathspec._typesetting import FORMATS, to_markdown, typeset, typeset_line
from mathspec._validation import to_spec
from mathspec._yaml import parse_yaml, read_yaml
from mathspec.errors import DimensionError, LanguageError, SchemaError
from mathspec.program import DimensionPosition, Join, MissingBy, walk
from mathspec.spec import DimensionSpec
from tests.fixtures import DISPATCH_MODEL, EXAMPLES, OPERATOR_PROBES, SMALL_MODEL, spec_of, varied, where_of

if TYPE_CHECKING:
    from mathspec._typesetting import FormatName
    from mathspec.spec import Spec


def _spec(**patch) -> Spec:
    return to_spec(varied(SMALL_MODEL, **patch))


def _refusal(model: dict[str, Any] = SMALL_MODEL, **patch: Any) -> str:
    """The message `to_spec` refuses *model* patched with — and it has to refuse."""
    with pytest.raises(LanguageError) as caught:
        to_spec(varied(model, **patch))
    return str(caught.value)


_NONLINEAR_ENTRY = {'expressions': {'bad': 'c / sum(p)'}}

#: Two dimensions with members that share `region`, and one whose member `unit` an entry may list beside it.
_TUPLES = {
    'dimensions.region': {},
    'dimensions.plant': {},
    'dimensions.site': {},
    'dimensions.supply': {'over': ['region', 'plant'], 'missing': 'absent'},
    'dimensions.demand': {'over': ['region', 'site'], 'missing': 'absent'},
    'dimensions.unit': {},
    'dimensions.port': {},
    'dimensions.connection': {'over': ['unit', 'port'], 'missing': 'absent'},
}

_PAIRED_REGION = (
    'A dimension with members is opaque, so the {} would pair every demand with every supply, whatever their region.'
)
_OWN_REGION = (
    'If every pair is meant, let supply list its own alias of the shared member: supply_region: {alias: region} and '
    'supply: {over: [plant, supply_region], missing: absent}.'
)
_SHARED_REGION = (
    f"Variable 'x' lists 'demand' and 'supply' in dims:, which share 'region'. {_PAIRED_REGION.format('entry')} Write "
    'the entry over the members, dims: [plant, region, site], with where: demand[region, site] AND '
    'supply[plant, region]. '
    f'{_OWN_REGION}'
)


class TestValidateExpressions:
    @pytest.mark.parametrize(
        ('patch', 'fragments'),
        [
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'nope <= c'}}},
                ("'nope' not found", "Constraint 'cap'", 'c'),
                id='an-unknown-name-in-a-constraint',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'p + c'}}},
                ('the constraint has no comparison operator',),
                id='a-constraint-without-a-comparison',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(p, over=g) <= 5'}},
                ('the expression holds a comparison operator', 'Remove the comparison.'),
                id='an-objective-with-a-comparison',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'c <= 1'}}},
                ('decides nothing', "Constraint 'cap'", "'c <= 1'"),
                id='a-comparison-with-no-variable-in-it',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'p * p * p <= c'}}},
                ("Constraint 'cap'", 'this product is degree 3'),
                id='a-cubic-constraint',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(p ** 2, over=g)'}},
                ('The objective', '`**` has a variable in its base or exponent'),
                id='a-variable-under-a-power',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'where': 'c >', 'expression': 'p <= c'}}},
                ("Cannot parse 'c >'",),
                id='a-malformed-where-string',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'where': 'not_a_param > 0', 'expression': 'p <= c'}}},
                ("'not_a_param' not found",),
                id='an-unknown-name-in-a-where-used-to-evaluate-to-false',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'where': 'lkk', 'expression': 'p <= c'}}},
                ("'lkk' not found", "Dimensions: ['g', 'h']"),
                id='a-mistyped-name-in-a-where-lists-the-dimensions',
            ),
        ],
    )
    def test_a_bad_entry_is_refused_at_load(self, patch, fragments):
        with pytest.raises(LanguageError) as exc:
            _spec(**patch)
        for fragment in fragments:
            assert fragment in str(exc.value)

    def test_the_objective_and_a_constraint_take_degree_two(self):
        _spec(
            constraints={'floor': {'dims': ['g'], 'expression': 'p * p >= 1'}},
            objective={'expression': 'sum(p * p * c, over=g)'},
        )

    def test_multiple_errors_collected(self):
        message = _refusal(
            constraints={
                'a': {'dims': ['g'], 'expression': 'nope <= 1'},
                'b': {'dims': ['g'], 'expression': 'p + 1'},
            },
        )
        assert "'nope' not found" in message
        assert 'the constraint has no comparison operator' in message, (
            'the second fault is reported beside the first, not behind it'
        )

    @pytest.mark.parametrize(
        'patch',
        [
            pytest.param({'macros': {'m': {'args': ['x'], 'template': 'x + nope'}}}, id='a-macro'),
            pytest.param({'expressions': {'e': 'nope'}}, id='a-named-expression'),
        ],
    )
    def test_a_fault_in_a_macro_or_an_entry_hides_no_other_fault(self, patch):
        """Validation raised after the macros and the `expressions:` entries, so a constraint's fault waited for the next load."""
        message = _refusal(**patch, constraints={'c': {'dims': ['g'], 'expression': 'p <= also_nope'}})
        assert "'nope' not found" in message
        assert "Constraint 'c': 'also_nope' not found" in message, 'every entry is read, whatever an entry did'

    def test_a_refused_call_is_not_read_by_the_call_around_it(self):
        """`sum(sum(p, over=g[g]))`: the inner call writes a selection in `over=`, and the outer bare sum then said its operand was already a scalar, because the refused call was still built."""
        message = _refusal(objective={'expression': 'sum(sum(p, over=g[g]))'})
        assert 'over= takes bare names. Write over=g' in message
        assert 'already a scalar' not in message, 'a refused call builds nothing for the call around it to read'

    @pytest.mark.parametrize(
        ('patch', 'fragments'),
        [
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'p <= bad'}}},
                ("Constraint 'cap'", 'the divisor contains variables, which is not affine'),
                id='constraint',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(bad)'}},
                ('The objective', 'the divisor contains variables, which is not affine'),
                id='objective',
            ),
        ],
    )
    def test_a_nonlinear_entry_is_refused_where_the_math_reads_it(self, patch, fragments):
        """The refusal a nonlinear body once earned at its own entry now fires where the math reads it.

        `bad` (a variable divisor) loads on its own — nothing reads it, so it
        is a reported quantity. The constraint and the objective
        read it and hit the divisor ban at their own ceiling, which is the whole
        point of grading rather than banning where it is written. The piecewise-link
        position is `test_a_link_reading_a_nonlinear_entry_is_refused`; a bound
        and a where, which reference no expression at all, are
        `test_a_bound_or_where_cannot_name_an_expression`.
        """
        with pytest.raises(LanguageError) as exc:
            _spec(**_NONLINEAR_ENTRY, **patch)
        for fragment in fragments:
            assert fragment in str(exc.value)

    @pytest.mark.parametrize(
        ('patch', 'fragment'),
        [
            pytest.param(
                {'variables.p.bounds': {'lower': 'bad'}},
                "'bad' is not a declared parameter",
                id='bound',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'where': 'bad > 0', 'expression': 'p <= c'}}},
                'a condition compares expressions, and one side names a variable',
                id='where',
            ),
        ],
    )
    def test_a_bound_or_where_cannot_name_an_expression(self, patch, fragment):
        """A bound names a parameter and nothing else; a where reads the entry as arithmetic, and a body carrying a variable is refused there."""
        with pytest.raises(LanguageError) as exc:
            _spec(**_NONLINEAR_ENTRY, **patch)
        assert fragment in str(exc.value)

    def test_an_unreferenced_nonlinear_entry_loads_and_is_reported(self):
        """A nonlinear entry nothing reads is accepted, printed, and not in the math — the deliberate cost of checking degree where the math reads.

        This is the silent-typo case made visible instead of denied: a body
        the math would refuse (here a variable divisor) is legal on its own
        because it is arithmetic over solved numbers, so a typo that leaves it
        unread is not caught by the loader. The language pays that cost openly —
        the entry loads, says the math does not read it, and prints as a
        definition like any other — rather than degree-checking an entry
        nothing consumes.
        """
        model = varied(SMALL_MODEL, expressions={'lcoe': 'c / sum(p)'})
        assert to_spec(model).program.expressions['lcoe'].in_math is False, (
            'the unread nonlinear body loads rather than being refused, and nothing in the math reads it'
        )
        assert 'lcoe' in to_markdown(model), 'and the page prints it, under its own name'


def _kwarg_model(expression: str, dims: list[str] | None = None) -> dict[str, Any]:
    """A model over (snapshot, generator), with `zone` a mapping into `bus`.

    `zone` deliberately targets a dim `p` does *not* carry: grouping into
    one it already has needs that dim twice, which is its own error.
    An explicit ``dims=[]`` is a scalar constraint; ``None`` is the
    default frame over `snapshot`.
    """
    return {
        'dimensions': {
            'snapshot': {'dtype': 'int', 'ordered': True},
            'bus': {'dtype': 'str'},
            'generator': {'dtype': 'str'},
        },
        'mappings': {'generator': {'bus': {'dim': 'bus'}}},
        'parameters': {'load': {'dims': ['snapshot']}},
        'variables': {'p': {'dims': ['snapshot', 'generator']}},
        'constraints': {'c': {'dims': ['snapshot'] if dims is None else dims, 'expression': expression}},
    }


class TestDual:
    """`dual(c)`: a primitive legal only in an entry the math never reads, its argument a constraint name resolved against constraints alone."""

    BASE = varied(SMALL_MODEL, **{'constraints.lim': {'dims': ['g'], 'expression': 'p <= c'}})

    @pytest.mark.parametrize(
        ('patch', 'fragments'),
        [
            pytest.param(
                {'expressions': {'price': 'dual(nope)'}},
                ("dual(nope): 'nope' is not a declared constraint", 'Constraints:', 'lim'),
                id='an-unknown-constraint',
            ),
            pytest.param(
                {'expressions': {'price': 'dual(p)'}},
                ("dual(p): 'p' is not a declared constraint",),
                id='a-variable-name-is-not-a-constraint',
            ),
            pytest.param(
                {'expressions': {'price': 'dual(1 + 1)'}},
                ('dual() takes the name of a declared constraint', 'dual(<constraint>)'),
                id='a-non-name-argument-is-not-a-constraint-reference',
            ),
            pytest.param(
                {'expressions': {'price': 'dual(c)'}},
                ("dual(c): 'c' is not a declared constraint",),
                id='a-parameter-name-is-not-a-constraint',
            ),
            pytest.param(
                {'macros': {'shadow': {'args': ['x'], 'template': 'dual(nope) + x'}}},
                ("dual(nope): 'nope' is not a declared constraint", 'or a formal argument of this macro'),
                id='an-uncalled-macro-template-names-an-unknown-constraint',
            ),
            pytest.param(
                {'constraints': {'lim': {'dims': ['g'], 'expression': 'dual(lim) <= c'}}},
                ('a dual exists only after a solve', 'so it cannot stand here'),
                id='a-dual-written-inside-a-constraint',
            ),
            pytest.param(
                {'objective': {'sense': 'minimize', 'expression': 'sum(p) + dual(lim)'}},
                ('a dual exists only after a solve', 'so it cannot stand here'),
                id='a-dual-written-inside-the-objective',
            ),
            pytest.param(
                {
                    'macros': {'shadow': {'args': ['x'], 'template': 'dual(x)'}},
                    'constraints': {'lim': {'dims': ['g'], 'expression': 'shadow(lim) <= c'}},
                },
                ('a dual exists only after a solve', 'so it cannot stand here'),
                id='a-dual-smuggled-through-a-macro-into-a-constraint',
            ),
            pytest.param(
                {
                    'expressions': {'price': 'dual(lim)'},
                    'constraints': {'lim': {'dims': ['g'], 'expression': 'price <= c'}},
                },
                ('a dual exists only after a solve', 'Keep the entry that reads it out of constraints'),
                id='a-dual-smuggled-through-an-entry-into-a-constraint',
            ),
        ],
    )
    def test_a_dual_out_of_place_is_refused(self, patch, fragments):
        with pytest.raises(LanguageError) as exc:
            to_spec(varied(self.BASE, **patch))
        for fragment in fragments:
            assert fragment in str(exc.value)

    def test_a_dual_loads_in_an_expressions_entry(self):
        """The one place it is legal: an ``expressions:`` entry naming a declared constraint, which nothing in the math reads."""
        assert to_spec(varied(self.BASE, expressions={'price': 'dual(lim)'})).expressions['price']


_NO_INEQUALITY_REWRITE = 'Compare it with == or !=, or precompute the comparison as a boolean parameter.'


class TestDimensionKwargs:
    """A dim kwarg that names nothing is a silent no-op, not an error — `sum(p, over=snapshto)` used to load."""

    @pytest.mark.parametrize(
        ('expression', 'fragments'),
        [
            pytest.param(
                'sum(p, over=snapshto) == load', ('correct the spelling', 'sum(over=snapshto)'), id='sum-over-typo'
            ),
            pytest.param(
                'sum(p, over=[generator, snapshto]) == 1',
                ('correct the spelling', 'sum(over=snapshto)'),
                id='sum-over-a-list-with-a-typo',
            ),
            pytest.param(
                'sum(p, over=generator, by=bus) == load',
                ("'bus' is a dimension with no members and no mappings", "Columns over 'bus': ['generator[bus]']"),
                id='by-names-a-dimension',
            ),
            pytest.param(
                'sum(p, over=generator, by=generatr[bus]) == load',
                ('does not name a dimension', "Did you mean 'generator'?"),
                id='by-dimension-typo',
            ),
            pytest.param(
                'shift(p, along=snapshto, offset=1) == load',
                ('does not name a declared dimension',),
                id='shift-over-typo',
            ),
        ],
    )
    def test_a_dim_kwarg_typo_is_rejected(self, expression, fragments):
        message = _refusal(_kwarg_model(expression))
        for fragment in fragments:
            assert fragment in message

    @pytest.mark.parametrize(
        ('expression', 'dims'),
        [
            pytest.param('sum(p, over=generator) == load', ['snapshot'], id='a-sum'),
            pytest.param('sum(p, over=generator, by=generator[bus]) == load', ['snapshot', 'bus'], id='a-grouped-sum'),
            pytest.param(
                "shift(p, along=snapshot, offset=1, edge='wrap') == load",
                ['snapshot', 'generator'],
                id='a-wrapping-shift',
            ),
            pytest.param('shift(p, along=snapshot, offset=1) == load', ['snapshot', 'generator'], id='a-bare-shift'),
        ],
    )
    def test_declared_dimensions_still_pass(self, expression, dims):
        to_spec(_kwarg_model(expression, dims))

    @pytest.mark.parametrize(
        ('expression', 'fragment'),
        [
            pytest.param(
                'sum(p, over=1)',
                'sum(over=...) is not a name. Write a declared dimension, or a list of them',
                id='a-number-as-a-dimension',
            ),
            pytest.param(
                'shift(p, along=[snapshot, generator], offset=1)',
                'shift(along=...) is not a name. Write the name of a declared dimension',
                id='a-list-where-one-dimension-steps',
            ),
            pytest.param(
                'sum(p, over=[generator, snapshot, generator])',
                "sum(over=[generator, snapshot, generator]) names 'generator' twice",
                id='a-dimension-named-twice',
            ),
            pytest.param(
                "sum(p, over=g, by='g[h]')", 'sum(by=...) takes columns of one dimension', id='a-quoted-mapping'
            ),
        ],
    )
    def test_a_kwarg_that_names_nothing_is_refused(self, expression, fragment):
        """A kwarg that takes a name and gets a number or a label is refused by the kind the operator declares for it."""
        assert fragment in _refusal(objective={'expression': expression})

    def test_macro_formals_are_not_mistaken_for_dimensions(self):
        """A formal in a dim position is legal inside the template body."""
        _spec(
            macros={
                'ws': {
                    'args': ['array', 'weights'],
                    'kwargs': ['over'],
                    'template': 'sum(array * weights, over=over)',
                }
            },
            objective={'sense': 'minimize', 'expression': 'ws(p, c, over=g)'},
        )

    @pytest.mark.parametrize(
        ('dtype', 'where', 'match'),
        [
            ('datetime', 'g > 0', 'compares against 1970-01-01'),
            ('str', 'g == 3', 'matches no label'),
            ('int', "g > 'x'", 'matches nothing'),
            ('datetime', "g > 'not-a-date'", 'is not an ISO date'),
        ],
    )
    def test_a_where_comparison_must_match_the_declared_dtype(self, dtype, where, match):
        """The same guard one construct over (#460): polars reads `snapshot > 0` on a
        datetime as "after the epoch" and silently drops every earlier coordinate."""
        with pytest.raises(LanguageError, match=match):
            _spec(**{'dimensions.g': {'dtype': dtype}, 'variables.p.where': where})

    @pytest.mark.parametrize(
        ('text', 'hint'),
        [
            pytest.param('3', 'Drop the quotes if it is a number.', id='an-ascii-number'),
            pytest.param('-2.5', 'Drop the quotes if it is a number.', id='an-ascii-decimal'),
            pytest.param('\u0663', 'A number is written with the digits 0 to 9, without quotes.', id='arabic-indic'),
            pytest.param('x', '', id='a-word'),
        ],
    )
    def test_a_quoted_number_on_an_int_dimension_is_hinted_only_if_dropping_the_quotes_works(self, text, hint):
        """`t == '\u0663'` was told to drop the quotes, and `t == \u0663` does not parse."""
        message = _refusal(**{'dimensions.g': {'dtype': 'int'}, 'variables.p.where': f"g == '{text}'"})
        assert message.endswith(f'matches nothing. {hint}'.rstrip()), 'the hint is what the file can write'

    @pytest.mark.parametrize(
        ('patch', 'fragments'),
        [
            pytest.param(
                {'variables.p.where': "g < 'b'"},
                [
                    "'g' has dtype 'str', on which < is not defined",
                    'Select members by their place with position(g) < n',
                ],
                id='an-ordered-dimension',
            ),
            pytest.param(
                {'dimensions.g': {'dtype': 'str'}, 'variables.p.where': "g > 'b'"},
                ["'g' has dtype 'str', on which > is not defined", _NO_INEQUALITY_REWRITE],
                id='an-unordered-dimension',
            ),
            pytest.param(
                {'variables.p.where': "tag >= 'b'"},
                ["'tag' has dtype 'str', on which >= is not defined", _NO_INEQUALITY_REWRITE],
                id='parameter',
            ),
            pytest.param(
                {'variables.p.where': "g[h] > 'b'"},
                ["'g[h]' has dtype 'str', on which > is not defined", _NO_INEQUALITY_REWRITE],
                id='mapping-column',
            ),
            pytest.param(
                {'conditions.late': "g <= 'b'", 'variables.p.where': 'late'},
                ["'g' has dtype 'str', on which <= is not defined", 'position(g) <= n'],
                id='named-condition',
            ),
            pytest.param(
                {'mappings.g.lk2': {'dim': 'h'}, 'variables.p.where': 'g[h] < g[lk2]'},
                [
                    "compares two columns over 'h', of dtype 'str', on which < is not defined",
                    'Compare them with == or !=, or precompute the comparison as a boolean parameter.',
                ],
                id='two-mapping-columns',
            ),
            pytest.param(
                {'variables.p.where': 'flag > 0'},
                ["'flag' has dtype 'bool', on which > is not defined", "'flag' or 'not flag'"],
                id='bool-parameter',
            ),
        ],
    )
    def test_an_inequality_on_a_str_or_a_bool_is_refused(self, patch, fragments):
        """`<` on a str compared the labels bytewise, so `'b10' < 'b9'` held whatever the dimension's order.

        Only an ordered dimension has a place to select by, so only its message names ``position()``.
        """
        message = _refusal(SMALL_MODEL, **patch)
        for fragment in fragments:
            assert fragment in message, message


_ONE_OF = {'dimensions.h': {'one_of': ['north', 'south']}}


class TestADimensionWithOneOf:
    """A dimension that lists its labels under ``one_of`` refuses a condition naming another (#519).

    Before, ``carrier == 'gnrtr'`` loaded and compared equal to nothing, so a
    misspelt label emptied the mask without a word.
    """

    @pytest.mark.parametrize(
        'patch',
        [
            pytest.param({'variables.r.where': "h == 'west'"}, id='a-dimension-equal-to-a-label'),
            pytest.param({'variables.r.where': "h != 'west'"}, id='a-dimension-not-equal-to-a-label'),
            pytest.param({'variables.r.where': 'h == west'}, id='an-unquoted-label'),
            pytest.param({'variables.p.where': "g[h] == 'west'"}, id='a-mapping-column-over-the-dimension'),
            pytest.param({'variables.p.where': "g[h] != 'west'"}, id='a-named-mapping-column'),
            pytest.param({'conditions.west': "h == 'west'"}, id='a-named-condition'),
            pytest.param({'assumptions.west': {'holds': "g[h] != 'west'"}}, id='an-assumption'),
        ],
    )
    def test_a_label_not_in_one_of_is_refused(self, patch):
        message = _refusal(**_ONE_OF, **patch)
        assert "'west' is not a label of 'h', which allows only ['north', 'south']" in message, message
        assert "add 'west' to the one_of of 'h'" in message, message

    def test_a_label_not_in_one_of_through_an_alias_names_the_dimension_that_lists_them(self):
        """The refusal told the file to add the label to the one_of of the alias, which an alias may not carry."""
        alias = {'dimensions.from_h': {'alias': 'h'}, 'variables.r': {'dims': ['from_h'], 'where': "from_h == 'west'"}}
        message = _refusal(**_ONE_OF, **alias)
        assert "'west' is not a label of 'from_h', an alias of 'h', which allows only" in message, message
        assert "add 'west' to the one_of of 'h'." in message, message

    @pytest.mark.parametrize(
        'patch',
        [
            pytest.param({'variables.r.where': "h == 'north'"}, id='a-dimension'),
            pytest.param({'variables.p.where': 'g[h] != south'}, id='a-mapping-column'),
        ],
    )
    def test_a_label_in_one_of_is_admitted(self, patch):
        _spec(**_ONE_OF, **patch)

    @pytest.mark.parametrize(
        ('entry', 'refusal'),
        [
            pytest.param(
                {'one_of': []},
                'dimensions.h.one_of: lists no label. List at least one, or leave one_of out.',
                id='no-label',
            ),
            pytest.param(
                {'one_of': ['north', 'north']},
                "dimensions.h.one_of: lists 'north' twice. List each label once.",
                id='a-duplicate',
            ),
            pytest.param(
                {'one_of': [2030, 'north']},
                "dimensions.h.one_of: takes only strings, and 2030 is not one. Quote it: '2030'.",
                id='a-number',
            ),
            pytest.param(
                {'dtype': 'int', 'one_of': ['north']},
                'dimensions.h.one_of: is on a dimension of dtype int, and one_of takes only str labels. '
                'Write dtype: str, or leave one_of out.',
                id='a-dtype-other-than-str',
            ),
            pytest.param(
                {'dtype': 'int', 'one_of': [2030, 2040]},
                'dimensions.h.one_of: is on a dimension of dtype int, and one_of takes only str labels. '
                'Write dtype: str, or leave one_of out.',
                id='int-labels-on-an-int-dimension',
            ),
        ],
    )
    def test_a_mistake_in_one_of_is_refused(self, entry, refusal):
        assert _refusal(**{'dimensions.h': entry}) == refusal

    @pytest.mark.parametrize(
        ('labels', 'refusal'),
        [
            pytest.param(('north', 'north'), "lists 'north' twice", id='a-duplicate'),
            pytest.param((), 'lists no label', id='no-label'),
        ],
    )
    def test_a_one_of_built_in_python_is_held_to_the_same_rules(self, labels, refusal):
        """A tuple passed to ``DimensionSpec`` skipped the checks that a YAML list gets, so a duplicate loaded."""
        with pytest.raises(ValidationError, match=refusal):
            DimensionSpec(one_of=labels)

    def test_the_program_carries_one_of_sorted_and_the_dtype_str(self):
        dimension = _spec(**{'dimensions.h': {'one_of': ['south', 'north']}}).program.dimensions['h']
        assert (dimension.dtype, dimension.one_of) == ('str', ('north', 'south')), (
            'the labels sorted by name, and str wherever a dtype is read'
        )

    @pytest.mark.parametrize(
        ('where', 'refusal'),
        [
            pytest.param('h == 3', 'matches no label', id='a-number'),
            pytest.param("h > 'north'", 'on which > is not defined', id='an-inequality'),
        ],
    )
    def test_a_dimension_with_one_of_keeps_every_str_rule(self, where, refusal):
        assert refusal in _refusal(**_ONE_OF, **{'variables.r.where': where})

    @pytest.mark.parametrize(
        'entry',
        [
            pytest.param({'one_of': ['north', 'south']}, id='a-one-of'),
            pytest.param({'dtype': 'str'}, id='no-one-of'),
        ],
    )
    def test_the_spec_written_back_out_reads_as_itself(self, entry):
        spec = _spec(**{'dimensions.h': entry})
        assert to_spec(parse_yaml(spec.to_yaml())) == spec
        assert ('one_of' in spec.to_yaml()) == ('one_of' in entry), 'one_of is written only where the file lists one'


class TestAnUndeclaredKeywordIsRefusedOnce:
    """A keyword an operator does not declare is refused by its signature, once (#441).

    The second refusal this used to add was decided by the keyword's *value* — a
    dimension, a list, an expression — and not by the mistake, and it named a
    rewrite (precompute a parameter) for a keyword the operator has no such thing.
    """

    SIGNATURE = (
        'The objective: shift() expects '
        "shift(<expr>, along=<dim>, offset=<n>[, edge='wrap'|<number>][, within=<dimension>[<column>]])"
    )

    @pytest.mark.parametrize(
        'value',
        [
            pytest.param('g', id='a-dimension-name'),
            pytest.param('[g, h]', id='a-list'),
            pytest.param('2 * c', id='an-expression'),
            pytest.param('3', id='a-number'),
            pytest.param('k', id='a-parameter-name'),
        ],
    )
    def test_the_refusal_is_the_signature_whatever_the_value(self, value):
        message = _refusal(objective={'expression': f'sum(shift(p, along=g, offset=1, foo={value}))'})
        assert message == self.SIGNATURE, (
            'an undeclared keyword is refused once, by the signature, whatever its value looks like'
        )

    def test_a_typo_of_a_real_keyword_is_the_signature_not_advice_about_its_value(self):
        """`egde=` for `edge=` used to be told to precompute a parameter for the value it carried."""
        message = _refusal(objective={'expression': "sum(shift(p, along=g, offset=1, egde='wrap'))"})
        assert message == self.SIGNATURE, (
            'a misspelt keyword is the signature, not advice about the value it happens to carry'
        )

    TEMPLATE_SIGNATURE = (
        "Macro 'm': shift() expects "
        "shift(<expr>, along=<dim>, offset=<n>[, edge='wrap'|<number>][, within=<dimension>[<column>]])"
    )

    @pytest.mark.parametrize(
        'value',
        [
            pytest.param('g', id='a-dimension-name'),
            pytest.param('[g, h]', id='a-list'),
            pytest.param('2 * c', id='an-expression'),
            pytest.param('3', id='a-number'),
            pytest.param('k', id='a-parameter-name'),
        ],
    )
    def test_an_uncalled_macro_template_is_refused_by_the_signature_whatever_the_value(self, value):
        """A macro nothing calls is checked too: #441's refusal reaches the template, by the same signature.

        The template checker used to send an undeclared keyword's value down the
        value path — so a number loaded and a name earned a second message about
        the value, not the mistake.
        """
        message = _refusal(macros={'m': {'args': ['x'], 'template': f'shift(x, along=g, offset=1, foo={value})'}})
        assert message == self.TEMPLATE_SIGNATURE, (
            'an undeclared keyword in an uncalled macro template is refused once, by the signature, whatever its value'
        )


class TestArithmeticDtype:
    """A name in a value position has to be a number, which its `dtype` says.

    The dtype rules reached the `where` and `offset=` positions and not an
    ordinary value, so a label stood as a coefficient and the file declared a
    model no consumer could build.
    """

    @staticmethod
    def _spec_with_typed_a(dtype: str, expression: str) -> Spec:
        """`SMALL_MODEL` plus a parameter `a` of *dtype*, standing in the constraint *expression*."""
        return _spec(
            **{
                'parameters.a': {'dims': ['g'], 'dtype': dtype},
                'constraints': {'cap': {'dims': ['g'], 'expression': expression}},
            }
        )

    @pytest.mark.parametrize('dtype', ['str', 'bool'])
    @pytest.mark.parametrize(
        'expression',
        [
            pytest.param('a * p <= c', id='a-coefficient'),
            pytest.param('p / a <= c', id='a-divisor'),
            pytest.param('p + a <= c', id='a-term'),
            pytest.param('-a * p <= c', id='a-negated-factor'),
            pytest.param('sum(a * p, over=g) <= 1', id='under-an-operator'),
        ],
    )
    def test_a_label_or_a_flag_is_not_a_value(self, dtype, expression):
        with pytest.raises(LanguageError, match=f'declared dtype: {dtype}'):
            self._spec_with_typed_a(dtype, expression)

    @pytest.mark.parametrize('dtype', ['float', 'int'])
    def test_a_number_is(self, dtype):
        self._spec_with_typed_a(dtype, 'a * p <= c')

    @pytest.mark.parametrize(
        ('dtype', 'where'),
        [
            ('str', "a == 'wind'"),
            ('bool', 'a'),
            ('bool', 'NOT a'),
        ],
    )
    def test_the_position_it_is_declared_for_still_takes_it(self, dtype, where):
        """The refusal is about arithmetic, not the dtype: selecting with a label and masking with a flag stay."""
        _spec(**{'parameters.a': {'dims': ['g'], 'dtype': dtype}, 'variables.p.where': where})

    def test_a_named_amount_keeps_its_own_sentence(self):
        """`offset=` has a stricter rule of its own — a count of positions is integral — and that sentence arrives."""
        with pytest.raises(SchemaError, match="counts positions, but 'lag' is declared dtype: str"):
            _spec(
                **{
                    'parameters.lag': {'dims': [], 'dtype': 'str'},
                    'objective': {'expression': "sum(shift(p, along=g, offset=lag, edge='wrap'))"},
                }
            )

    def test_a_negated_named_amount_is_first_held_to_its_dtype(self):
        """`offset=-lag` with `lag` a str parameter said only that the offset was negated, and nothing about the dtype."""
        message = _refusal(
            **{
                'parameters.lag': {'dims': [], 'dtype': 'str'},
                'objective': {'expression': "sum(shift(p, along=g, offset=-lag, edge='wrap'))"},
            }
        )
        assert "'lag' is declared dtype: str" in message
        assert 'negates a named offset' not in message, 'the sign is read once the name is a count'


class TestVersion:
    """`version:` is refused when unknown, and does nothing else (#67)."""

    @pytest.mark.parametrize('top', [pytest.param({}, id='absent'), pytest.param({'version': 0}, id='zero')])
    def test_absent_and_zero_are_the_unstable_surface(self, top):
        assert _spec(**top).version == 0

    def test_an_unknown_version_is_refused_not_interpreted(self):
        message = _refusal(version=1)
        assert 'declares version 1' in message
        assert 'understands [0]' in message, 'the error has to say what this reader can read'
        assert 'Upgrade mathspec' in message, 'and what to do about it'

    def test_the_version_gates_no_behaviour(self):
        """Two files differing only in a declared supported version build the same model."""
        assert _spec().model_dump(exclude={'version'}) == _spec(version=0).model_dump(exclude={'version'})


#: `position(dim)` needs a mapping over *that* dimension, so one over it and one into it.
POSITION_SPEC = to_spec(
    {
        'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}, 'period': {'dtype': 'int'}},
        'mappings': {'snapshot': {'period': {'dim': 'period'}}, 'period': {'snapshot': {'dim': 'snapshot'}}},
        'parameters': {'load': {'dims': ['snapshot']}},
        'variables': {'p': {'dims': ['snapshot']}},
    }
)


class TestPositionResolves:
    """`position(dim)` — the conversion #32 put on the left-hand side.

    A `by=` has to be a mapping over *that* dimension, and that is the whole
    test: a mapping over anything else carries no row for a position to be a
    position in.
    """

    @pytest.mark.parametrize(
        ('mask', 'position', 'by'),
        [
            ('position(snapshot) == 0', 0, None),
            ('position(snapshot, within=snapshot[period]) == 0', 0, 'snapshot'),
        ],
        ids=['first', 'first of each period'],
    )
    def test_it_resolves(self, mask: str, position: int, by: str | None):
        resolved = where_of(mask, Namespace(POSITION_SPEC), 'the mask')
        assert resolved is not None
        node = resolved.root
        assert isinstance(node, DimensionPosition)
        assert node.name == 'snapshot'
        assert node.position == position
        assert (node.partition.name if node.partition is not None else None) == by

    @pytest.mark.parametrize(
        ('mask', 'fragments'),
        [
            ('position(load) == 0', ["counts along a dimension's coordinates", "'load' is a parameter"]),
            ('position(nope) == 0', ["'nope' is not declared"]),
            (
                'position(snapshot, within=load[snapshot]) == 0',
                ['position(within=load[...]) does not name a dimension', "Declare the mapping under 'mappings:'"],
            ),
            (
                'position(snapshot, within=period[snapshot]) == 0',
                ["no key column over 'snapshot'", "Its key is ['period']"],
            ),
        ],
        ids=['a parameter', 'undeclared', 'within= is not a mapping', 'within= is over another dim'],
    )
    def test_it_refuses(self, mask: str, fragments: list[str]):
        with pytest.raises(LanguageError) as excinfo:
            where_of(mask, Namespace(POSITION_SPEC), 'the mask')
        for fragment in fragments:
            assert fragment in str(excinfo.value)


class TestAWhereSideIsReadInResolution:
    """The grammar hands a comparison's sides over as arithmetic, and the language decides here what a side may be.

    A ``position()`` call is held to its shape, a literal is the expression grammar's, and
    everything else on a side is a comparison of expressions, decided with no data attached.
    """

    @pytest.mark.parametrize(
        ('where', 'fragments'),
        [
            pytest.param(
                'position(g) == 1.5',
                ('compared against a value that is not a literal integer', 'position(g) == <integer>'),
                id='a-position-against-a-fraction',
            ),
            pytest.param(
                'position(g) == c',
                ('compared against a value that is not a literal integer',),
                id='a-position-against-a-name',
            ),
            pytest.param(
                'position(g, h) == 0',
                ('this position() call is not of the form position(<dim>[, within=<dimension>[<column>]])',),
                id='a-position-with-two-dimensions',
            ),
            pytest.param(
                'position(g, edge=1) == 0',
                ('this position() call is not of the form position(<dim>[, within=<dimension>[<column>]])',),
                id='a-position-with-a-kwarg-it-lacks',
            ),
            pytest.param(
                'position(g, by=[lk, lk2]) == 0',
                ('this position() call is not of the form position(<dim>[, within=<dimension>[<column>]])',),
                id='a-position-by-a-list',
            ),
        ],
    )
    def test_a_side_the_language_does_not_admit_is_refused(self, where, fragments):
        message = _refusal(**{'variables.p.where': where})
        for fragment in fragments:
            assert fragment in message

    def test_a_signed_literal_is_a_number_on_a_side(self):
        """`-1` is the expression grammar's literal, so a where reads it as it reads any number."""
        spec = _spec(**{'variables.p.where': 'c > -1 AND c < 10'})
        assert spec.variables['p'].where == 'c > -1 AND c < 10'

    @pytest.mark.parametrize(
        ('patch', 'where'),
        [
            pytest.param({}, 'c <= 0.5 * k', id='arithmetic-on-a-side'),
            pytest.param({}, 'c / (k + 1) > 0', id='a-divisor-that-adds'),
            pytest.param({}, '(1 + k) ** c > 1', id='a-base-that-adds'),
            pytest.param({}, 'c > k', id='two-parameters'),
            pytest.param({}, '2 < c', id='a-literal-on-the-left'),
            pytest.param({'macros.half': {'args': ['x'], 'template': 'x / 2'}}, 'c <= half(k)', id='a-macro'),
            pytest.param({'expressions.e': 'c * 2'}, 'e > 0', id='a-named-expression-on-the-left'),
            pytest.param({'expressions.e': 'c * 2'}, 'k < e', id='a-named-expression-on-the-right'),
            pytest.param(
                {'parameters.d': {'dims': ['h']}},
                'c <= at(d, by=g[h])',
                id='a-lookup-through-a-mapping',
            ),
            pytest.param(
                {}, 'c - shift(c, along=g, offset=1, edge=0) <= k AND position(g) > 0', id='a-translation-with-its-edge'
            ),
        ],
    )
    def test_a_where_comparing_expressions_loads(self, patch, where):
        spec = _spec(**patch, **{'variables.p.where': where})
        assert spec.variables['p'].where == where

    def test_a_reduction_on_a_side_leaves_the_frame_it_reduced(self):
        spec = _spec(
            constraints={'t': {'dims': [], 'where': 'sum(c, over=g) >= k', 'expression': 'sum(p, over=g) <= k'}}
        )
        assert list(spec.constraints) == ['t'], 'a scalar constraint whose where reduces the frame it lacks loads'

    @pytest.mark.parametrize(
        ('patch', 'fragments'),
        [
            pytest.param(
                {'variables.p.where': 'c > 2 * q'},
                ('one side names a variable', 'Test only parameters and dimension coordinates'),
                id='a-variable-inside-arithmetic',
            ),
            pytest.param(
                {'constraints': {'x': {'dims': ['g'], 'expression': 'p <= c'}}, 'variables.p.where': 'dual(x) * 2 > 0'},
                ('one side reads a dual', 'Test only parameters and dimension coordinates'),
                id='a-dual-inside-arithmetic',
            ),
            pytest.param(
                {'variables.p.where': 'tag * 2 > 0'},
                ("'tag' is declared dtype: str, and an expression reads only float and int",),
                id='a-label-inside-arithmetic',
            ),
            pytest.param(
                {'variables.p.where': 'c > flag'},
                ("'flag' is declared dtype: bool, and an expression reads only float and int",),
                id='a-flag-against-a-parameter',
            ),
            pytest.param(
                {'variables.p.where': 'shift(c, along=g, offset=1) <= k'},
                ('shift() over an expression with no variable leaves the vacated positions with no value',),
                id='a-translation-with-no-edge',
            ),
            pytest.param(
                {'variables.p.where': 'c * nope > 0'},
                ("'nope' not found",),
                id='an-unknown-name-inside-arithmetic',
            ),
            pytest.param(
                {'parameters.d': {'dims': ['h']}, 'variables.p.where': 'c > d * 2'},
                ("a comparison of expressions reads dims ['h'] outside the declared dims ['g']",),
                id='a-side-outside-the-frame',
            ),
            pytest.param(
                {'variables.p.where': 'g[h] > 2 * k'},
                ("'g[h]' is a dimension table column in arithmetic", 'Compare it alone against a literal or a column'),
                id='a-mapping-column-inside-arithmetic',
            ),
            pytest.param(
                {'variables.p.where': "2 * k == 'x'"},
                ("'x' is a quoted label, which is compared against one name",),
                id='a-label-against-arithmetic',
            ),
            pytest.param(
                {'variables.p.where': 'position(g) + 1 == 0'},
                ("Unknown operator 'position'",),
                id='a-position-inside-arithmetic',
            ),
            pytest.param(
                {'variables.p.where': '2 < 1 AND c > 0'},
                ("'2 < 1' compares two numbers", 'remove the comparison'),
                id='two-numbers',
            ),
            pytest.param(
                {'variables.p.where': '-(1 + 1) * 3 >= 0'},
                ('compares two numbers',),
                id='arithmetic-over-numbers-alone',
            ),
        ],
    )
    def test_a_bad_comparison_of_expressions_is_refused_at_load(self, patch, fragments):
        message = _refusal(**patch)
        for fragment in fragments:
            assert fragment in message

    @pytest.mark.parametrize(
        'where',
        [
            pytest.param('e > 0', id='on-the-left'),
            pytest.param('c > e', id='on-the-right'),
            pytest.param('c > 2 * e', id='inside-arithmetic'),
        ],
    )
    def test_a_given_expression_in_a_where_is_named_as_one(self, where):
        """The refusal called a given expression a variable (#803).

        A given expression is read as a column, so the resolver files it with
        the variables, and the message named the wrong kind of thing.
        """
        message = _refusal(**{'given.expressions.e': {'dims': ['g']}, 'variables.p.where': where})
        assert "given expression 'e'" in message, 'the refusal names the kind the file declares'
        assert "variable 'e'" not in message and 'names a variable' not in message, 'and no other kind'
        assert 'may hold a variable' in message, 'it says why a given expression cannot mask'

    def test_a_case_comparing_expressions_is_refused_as_undecidable(self):
        """Two cases split by arithmetic cannot be proved apart without the numbers, and the rewrite is named."""
        message = _refusal(
            expressions={
                'e': {
                    'dims': ['g'],
                    'cases': {
                        'wide': {'when': 'c > 2 * k', 'expression': 'c'},
                        'narrow': {'when': 'c <= 2 * k', 'expression': 'k'},
                    },
                    'otherwise': 0,
                }
            }
        )
        assert 'cannot be told apart before the data arrives: it compares expressions' in message
        assert 'precompute the test as a boolean parameter' in message

    @pytest.mark.parametrize('fmt', sorted(FORMATS))
    def test_a_lone_case_comparing_expressions_loads(self, fmt: FormatName):
        """A `cases:` with one case that compared expressions was refused as if it
        could overlap its `otherwise`. The `otherwise` is built as the complement
        of the cases, so one case overlaps nothing, and the same comparison
        loaded inside `shift(..., offset=0)` (#794)."""
        spec = to_spec(
            varied(
                SMALL_MODEL,
                expressions={
                    'e': {'dims': ['g'], 'cases': {'wide': {'when': 'c > 2 * k', 'expression': 'c'}}, 'otherwise': 0}
                },
            )
        )
        assert to_spec(spec.to_yaml()).program == spec.program, 'the when string reads back to the same mask'
        printed = typeset_line(spec, 'e', fmt).replace('\\_', '_')
        assert '> 2' in printed and 'otherwise' in printed, f'{fmt} prints the comparison and its otherwise'


class TestATermIsHeldToItsPlaceInResolution:
    """The grammar reads a term wherever a term may stand, and what a place does not take is refused here.

    So the refusal names the entry and the rewrite, where a grammar that
    decided it could only point at a character.
    """

    @pytest.mark.parametrize(
        ('expression', 'fragments'),
        [
            pytest.param('p < c', ("Constraint 'cap': '<' is not a constraint sense. Write '<=' instead.",), id='less'),
            pytest.param('p > 0', ("'>' is not a constraint sense. Write '>=' instead.",), id='greater'),
            pytest.param('p != 0', ("'!=' is not a constraint sense", 'move the != test to where:'), id='not-equal'),
            pytest.param('p + [g] <= c', ('[g] is a list of names', 'only as an operator argument'), id='a-list'),
            pytest.param('sum([p], over=g) <= k', ('[p] is a list of names',), id='a-list-as-the-operand'),
            pytest.param("p + 'x' <= c", ("'x' is a quoted keyword",), id='a-label'),
            pytest.param(
                'p + g[h] <= c', ('g[h] names columns of a dimension', 'A column is not a value'), id='a-column'
            ),
            pytest.param(
                '(p <= 1) + 1 <= c',
                ("'p <= 1' is a condition, which is true or false, and not a number", 'Move it to a where:'),
                id='a-comparison-under-an-operator',
            ),
            pytest.param('sum(p <= 1, over=g) <= k', ("'p <= 1' is a condition",), id='a-comparison-as-the-operand'),
            pytest.param(
                'p <= c and q <= k',
                (
                    'the constraint joins conditions with AND, OR or NOT',
                    'Write each comparison as a constraint of its own',
                ),
                id='two-comparisons-joined',
            ),
            pytest.param(
                'not p <= c', ('the constraint joins conditions with AND, OR or NOT',), id='a-comparison-negated'
            ),
            pytest.param(
                'p <= true', ("'True' is one of AND, OR, NOT, True and False", 'and not a number'), id='a-literal'
            ),
        ],
    )
    def test_a_constraint_refuses_a_term_that_is_no_number(self, expression, fragments):
        message = _refusal(constraints={'cap': {'dims': ['g'], 'expression': expression}})
        for fragment in fragments:
            assert fragment in message

    @pytest.mark.parametrize(
        ('where', 'fragments'),
        [
            pytest.param(
                'c + 1', ("'c + 1' is a number, and a condition is true or false", '"c + 1 > 0"'), id='arithmetic'
            ),
            pytest.param('flag AND (c + 1)', ("'c + 1' is a number",), id='arithmetic-under-a-connective'),
            pytest.param('NOT 3', ("'3' is a number",), id='a-number-under-not'),
            pytest.param("'north'", ("'north' is a quoted label", "as in tech == 'north'"), id='a-label'),
            pytest.param(
                'g[h]', ("'g[h]' is true at every coordinate", 'declare the mapping missing: absent'), id='a-column'
            ),
            pytest.param('[g, h]', ('[g, h] is a list of names',), id='a-list'),
            pytest.param(
                '(True) > 0',
                ("'True' is one of AND, OR, NOT, True and False", 'and not a number', 'Write a number or a parameter'),
                id='a-literal-compared',
            ),
            pytest.param('c + True > 0', ("'True' is one of AND, OR, NOT, True and False",), id='a-literal-added'),
            pytest.param(
                '(flag AND flag) > 0',
                ("'flag AND flag' is a condition, which is true or false, and not a number",),
                id='a-condition-compared',
            ),
            pytest.param(
                "g[g, h] == 'x'",
                ("'g[g, h]' names 2 columns", 'Compare each column on its own: g[g] == … AND g[h] == ….'),
                id='two-columns-compared',
            ),
            pytest.param('g[h] + 1 > 0', ('g[h] names columns of a dimension',), id='a-column-in-arithmetic'),
            pytest.param(
                'tag == c[x]', ("'c[x]' reads a column of 'c', which is a parameter",), id='a-column-of-a-parameter'
            ),
            pytest.param(
                'shift(flag, flag, along=g, offset=1)',
                ('shift() over a condition reads one condition, and this call passes 2',),
                id='a-translation-of-two-conditions',
            ),
            pytest.param(
                'shift(along=g, offset=1)',
                (
                    'reads one condition, and this call passes 0',
                    'shift(<condition>, along=<dimension>, offset=<integer>)',
                ),
                id='a-translation-of-none',
            ),
            pytest.param(
                'count(flag, flag, over=g) > 1',
                ('count() over a condition reads one condition, and this call passes 2',),
                id='a-count-of-two-conditions',
            ),
        ],
    )
    def test_a_where_refuses_a_term_that_is_no_condition(self, where, fragments):
        with pytest.raises(LanguageError) as caught:
            where_of(where, Namespace(_spec()), 'probe')
        for fragment in fragments:
            assert fragment in str(caught.value)

    def test_a_column_of_an_undeclared_mapping_is_no_label(self):
        """`tag == nope[x]` loaded, as a comparison of `tag` with the label ``nope[x]``.

        A side was carried as its spelling, and a spelling the file declared
        nowhere was taken for a label, as the bare word in `tag == wind` is.
        """
        with pytest.raises(LanguageError, match="'nope' not found"):
            where_of('tag == nope[x]', Namespace(_spec()), 'probe')

    @pytest.mark.parametrize(
        ('where', 'plain'),
        [
            pytest.param("tag == ('north')", "tag == 'north'", id='parentheses-around-a-label'),
            pytest.param("(g[h]) == 'north'", "g[h] == 'north'", id='parentheses-around-a-column'),
            pytest.param(
                'shift(along=g, offset=1, flag)', 'shift(flag, along=g, offset=1)', id='a-keyword-before-the-condition'
            ),
        ],
    )
    def test_a_spelling_the_grammar_reads_is_the_condition_it_spells(self, where, plain):
        ns = Namespace(_spec())
        assert where_of(where, ns, 'probe') == where_of(plain, ns, 'probe'), 'the same mask as the plain spelling'


class TestAConditionIsAnOperand:
    """``count``, ``shift`` and ``at`` over a condition — the three calls that read one rather than arithmetic.

    Everything else in the language takes arithmetic, so the grammar reads
    these shapes itself and resolution decides what each name is.
    """

    @pytest.mark.parametrize(
        'where',
        [
            pytest.param('count(flag, over=g) >= 2', id='a-bare-mask'),
            pytest.param('count(c > 0, over=g) == 0', id='a-comparison'),
            pytest.param('count(flag AND NOT shift(flag, along=g, offset=1), over=g) == 1', id='a-run-start'),
            pytest.param('count(c > 0, over=g) == 0 OR count(c < 0, over=g) == 0', id='two-counts-under-or'),
            pytest.param('shift(flag, along=g, offset=1)', id='a-translated-mask'),
            pytest.param('shift(flag, along=g, offset=-1)', id='a-translation-forwards'),
            pytest.param('count(shift(flag, along=g, offset=1), over=g) >= 1', id='a-translation-under-a-count'),
            pytest.param('at(r, by=g[h])', id='a-mask-read-through-a-mapping'),
            pytest.param("flag AND NOT at(h == 'north', by=g[h])", id='a-read-under-connectives'),
            pytest.param('count(at(r, by=g[h]), over=g) >= 1', id='a-read-under-a-count'),
            pytest.param('count(q, over=[g, h]) >= 1', id='a-count-over-a-list'),
        ],
    )
    def test_a_shape_the_language_admits(self, where):
        mask = where_of(where, Namespace(_spec()), 'probe')
        assert mask is not None, 'the condition decides some rows, so it is a mask rather than nothing'

    @pytest.mark.parametrize(
        ('where', 'dims', 'reads', 'shown'),
        [
            pytest.param(
                'at(has_curve, by=cost_of[curve])',
                ['cost_of'],
                {'has_curve', 'cost_of'},
                {'has_curve', 'curve'},
                id='the-key-that-arrives-is-a-dimension-with-members',
            ),
            pytest.param(
                'at(has_cost, by=curve[flow, effect])',
                ['curve'],
                {'has_cost', 'curve'},
                {'has_cost', 'flow', 'effect'},
                id='the-read-names-several-columns',
            ),
        ],
    )
    def test_a_read_names_several_columns_as_an_expression_does(self, where, dims, reads, shown):
        """A where string reads several columns of one dimension table, as an expression does (#781).

        A piecewise entry whose mask is read through a walk into `[flow, effect]`
        writes this `where:`, and the load failed on its own assertion.
        """
        spec = to_spec(
            {
                'dimensions': {name: {'dtype': 'str'} for name in ('curve', 'effect', 'flow')}
                | {'cost_of': {'over': ['flow', 'effect'], 'missing': 'refused'}},
                'mappings': {
                    'cost_of': {'curve': {'dim': 'curve'}},
                    'curve': {'flow': {'dim': 'flow'}, 'effect': {'dim': 'effect'}},
                },
                'parameters': {
                    'has_curve': {'dims': ['curve'], 'dtype': 'bool'},
                    'has_cost': {'dims': ['flow', 'effect'], 'dtype': 'bool'},
                },
                'variables': {'x': {'dims': dims}},
                'constraints': {'k': {'dims': dims, 'where': where, 'expression': 'x >= 0'}},
                'objective': {'sense': 'minimize', 'expression': 'sum(x)'},
            }
        )
        mask = spec.program.constraints['k'].where
        assert mask is not None
        assert sorted(mask.dims) == dims, 'the read lands on the columns the other end names'
        assert mask.names_read == reads, 'a tool attaches the dimension table as well as the operand'
        assert to_spec(spec.to_yaml()).program == spec.program, 'the where string reads back to the same mask'
        for fmt in ('markdown', 'latex', 'typst'):
            printed = typeset_line(spec, 'k', fmt).replace('\\_', '_')
            assert all(name in printed for name in shown), (
                f'{fmt} prints the operand and the mapping it is read through'
            )

    @pytest.mark.parametrize(
        ('where', 'fragments'),
        [
            pytest.param(
                'count(flag, by=g[h]) >= 2',
                ("count(<condition>) needs 'over='",),
                id='a-count-with-no-over',
            ),
            pytest.param(
                'count(flag, over=g, by=g[h]) >= 2',
                ("does not take 'by='", "It takes only 'over='."),
                id='a-count-with-a-keyword-it-lacks',
            ),
            pytest.param(
                'count(flag, over=g, over=h) >= 2',
                ('count(over=) is given twice',),
                id='a-count-with-a-keyword-given-twice',
            ),
            pytest.param(
                'count(flag, over=g)',
                ('count() answers a number', 'count(<condition>, over=<dimension>) <op> <integer>'),
                id='a-count-standing-as-a-condition',
            ),
            pytest.param(
                '2 <= count(flag, over=g)',
                ('count() is not alone on the left of its comparison',),
                id='a-count-on-the-right',
            ),
            pytest.param(
                'count(flag, over=g) + 1 >= 2',
                ('count() is not alone on the left of its comparison',),
                id='a-count-inside-arithmetic',
            ),
            pytest.param(
                'count(flag, over=g) >= g[h]',
                ('a count is compared against a value that is not a literal whole number',),
                id='a-count-against-a-column',
            ),
            pytest.param(
                'count(flag, over=c) >= 2',
                ('count(<condition>, over=) is not a declared dimension',),
                id='a-count-over-a-parameter',
            ),
            pytest.param(
                'count(flag, over=h) >= 2',
                (
                    "count(<condition>, over=h) counts along 'h', which the condition does not read",
                    "Count along one of 'g'",
                ),
                id='a-count-over-a-dim-the-condition-lacks',
            ),
            pytest.param(
                'count(q, over=[g, c]) >= 1',
                ('count(<condition>, over=) is not a declared dimension', 'or a list of them'),
                id='a-count-over-a-list-with-a-parameter',
            ),
            pytest.param(
                'count(q, over=[g, g]) >= 1',
                ('count(…, over=[g, g]) names a dimension twice', 'Name each once: over=g'),
                id='a-count-over-a-dimension-twice',
            ),
            pytest.param(
                'count(flag, over=[g, h]) >= 1',
                (
                    "count(<condition>, over=[g, h]) counts along 'h', which the condition does not read",
                    'Write over=g.',
                ),
                id='a-count-over-a-list-with-a-dim-the-condition-lacks',
            ),
            pytest.param(
                'count(flag, over=g) >= 2.5',
                ('a count is compared against a value that is not a literal whole number',),
                id='a-count-against-a-fraction',
            ),
            pytest.param(
                'count(flag, over=g) >= k',
                ('a count is compared against a value that is not a literal whole number',),
                id='a-count-against-a-parameter',
            ),
            pytest.param(
                'count(flag, over=g) >= -1',
                ('a count is never negative',),
                id='a-count-against-a-negative-number',
            ),
            pytest.param(
                'count(flag, over=g) >= 0',
                ('holds at every coordinate', 'a count is never negative'),
                id='a-count-at-least-zero',
            ),
            pytest.param(
                'count(flag, over=g) < 0',
                ('holds at no coordinate', 'a count is never negative'),
                id='a-count-below-zero',
            ),
            pytest.param(
                'shift(flag, along=g, offset=1, edge=0)',
                ("does not take 'edge='", "It takes only 'along=' and 'offset='"),
                id='a-translated-condition-with-an-edge',
            ),
            pytest.param(
                'shift(flag, along=g, offset=1, offset=2)',
                ('shift(offset=) is given twice',),
                id='a-translation-with-a-keyword-given-twice',
            ),
            pytest.param(
                'shift(flag, along=g)',
                ("shift(<condition>) needs 'offset='",),
                id='a-translation-with-no-offset',
            ),
            pytest.param(
                'shift(flag, along=h, offset=1)',
                ('steps along a dimension the condition does not read',),
                id='a-translation-along-a-dim-the-condition-lacks',
            ),
            pytest.param(
                'shift(flag, along=g, offset=0.5)',
                ('shift(<condition>, offset=) is not a literal whole number',),
                id='a-translation-by-a-fraction',
            ),
            pytest.param(
                'shift(flag, along=g, offset=k)',
                ('shift(<condition>, offset=) is not a literal whole number',),
                id='a-translation-by-a-parameter',
            ),
            pytest.param(
                'at(r, by=g)',
                ('at(by=g) names the dimension and none of its columns',),
                id='a-read-naming-no-columns',
            ),
            pytest.param(
                'at(r, by=g[h], edge=0)',
                ("does not take 'edge='", "It takes only 'by='."),
                id='a-read-with-a-keyword-it-lacks',
            ),
            pytest.param(
                'at(flag, by=g[h])',
                ("at(by=g[h]) joins on ['h'], which the condition does not carry",),
                id='a-read-through-a-dim-the-condition-lacks',
            ),
            pytest.param(
                'at(flag, by=g[g])',
                ("at(by=g[g]) names ['g'], a key column of 'g'. A lookup reads the other columns at the key",),
                id='a-read-of-a-key-column',
            ),
            pytest.param(
                'at(r, by=nope[h])',
                ('at(by=nope[...]) does not name a dimension',),
                id='a-read-through-no-mapping',
            ),
            pytest.param(
                'sum_back(flag, along=g, window=2)',
                ("'sum_back()' does not read a condition", 'only shift(), at() and count() do'),
                id='an-operator-that-reads-arithmetic',
            ),
        ],
    )
    def test_a_shape_the_language_refuses(self, where, fragments):
        with pytest.raises(LanguageError) as caught:
            where_of(where, Namespace(_spec()), 'probe')
        for fragment in fragments:
            assert fragment in str(caught.value)

    @pytest.mark.parametrize(
        ('where', 'name'),
        [
            pytest.param('COUNT(flag, over=g) >= 2', 'COUNT', id='count-in-capitals'),
            pytest.param('Count(flag, over=g) >= 2', 'Count', id='count-capitalised'),
            pytest.param('SUM(c, over=g) >= 2', 'SUM', id='sum-in-capitals'),
            pytest.param('POSITION(g) == 0', 'POSITION', id='position-in-capitals'),
        ],
    )
    def test_an_operator_is_spelled_in_lower_case(self, where, name):
        """`COUNT(flag, over=g) >= 2` is refused as `SUM(...)` and `POSITION(...)` are (#1055).

        The where grammar read `count` in any case, so `COUNT` loaded as a count
        while every other operator in capitals was refused as unknown.
        """
        with pytest.raises(LanguageError) as caught:
            where_of(where, Namespace(_spec()), 'probe')
        assert f"Unknown operator '{name}'" in str(caught.value), 'an operator name is matched exactly'

    @pytest.mark.parametrize(
        'where',
        [
            pytest.param('count(nope, over=g) >= 2', id='under-a-count'),
            pytest.param('shift(nope, along=g, offset=1)', id='under-a-translation'),
            pytest.param('at(nope, by=g[h])', id='under-a-read'),
        ],
    )
    def test_a_name_the_operand_does_not_declare_is_reported_rather_than_walked(self, where):
        """The operand is asked for its dims, and a walk over an unresolved node asserts rather than refusing (#590).

        Resolution collects problems instead of raising, so a failed operand
        comes back unresolved and the count had walked it anyway.
        """
        with pytest.raises(LanguageError) as caught:
            where_of(where, Namespace(_spec()), 'probe')
        assert "'nope' not found" in str(caught.value)

    def test_a_count_is_undecidable_in_a_case_when(self):
        """Two cases are proved apart with no data, and how many coordinates a mask admits is the data's to say."""
        message = _refusal(
            expressions={
                'pick': {
                    'dims': ['g'],
                    'cases': {
                        'many': {'when': 'count(flag, over=g) >= 2', 'expression': '1'},
                        'some': {'when': 'c > 0', 'expression': '2'},
                    },
                    'otherwise': '0',
                }
            },
            constraints={'cap': {'dims': ['g'], 'expression': 'p <= pick'}},
        )
        assert 'it counts the coordinates a condition admits, which only the data decides' in message

    def test_an_inequality_between_two_columns_is_undecidable_in_a_case_when(self):
        """The analysis does not decide an inequality between two columns, whatever their dtype.

        Before, the refusal said that two columns have no order, which is false for two int columns.
        """
        message = _refusal(
            **{'dimensions.h': {'dtype': 'int'}, 'mappings.g.lk2': {'dim': 'h'}},
            expressions={
                'pick': {
                    'dims': ['g'],
                    'cases': {
                        'below': {'when': 'g[h] < g[lk2]', 'expression': '1'},
                        'some': {'when': 'c > 0', 'expression': '2'},
                    },
                    'otherwise': '0',
                }
            },
            constraints={'cap': {'dims': ['g'], 'expression': 'p <= pick'}},
        )
        assert 'this analysis does not decide an inequality between two columns' in message, message
        assert 'no order' not in message, message

    @pytest.mark.parametrize(
        ('first', 'second', 'witness'),
        [
            pytest.param('g[a] > 3', 'g[b] <= 3', 'g[a] is 4.0, g[b] is 2.0', id='inequalities'),
            pytest.param('g[a] == 3', 'g[b] == 4', 'g[a] is 3.0, g[b] is 4.0', id='equalities'),
        ],
    )
    def test_two_columns_of_one_mapping_are_not_proved_apart_in_a_case_when(self, first, second, witness):
        """One row holds a value in each column, so a test on one column does not exclude a test on the other.

        Before, both columns were read as one value, and two cases that a row can satisfy together loaded.
        """
        message = _refusal(
            **{'dimensions.n': {'dtype': 'int'}, 'mappings.g.a': {'dim': 'n'}, 'mappings.g.b': {'dim': 'n'}},
            expressions={
                'pick': {
                    'dims': ['g'],
                    'cases': {'one': {'when': first, 'expression': '1'}, 'other': {'when': second, 'expression': '2'}},
                    'otherwise': '0',
                }
            },
            constraints={'cap': {'dims': ['g'], 'expression': 'p <= pick'}},
        )
        assert f'both claim the value where {witness}' in message, message

    @staticmethod
    def _read_beside(other: str) -> dict[str, Any]:
        """A case on `at(r, by=g[h])` beside a case on *other*, over `g`."""
        return {
            'expressions': {
                'pick': {
                    'dims': ['g'],
                    'cases': {
                        'mapped': {'when': 'at(r, by=g[h])', 'expression': '1'},
                        'other': {'when': other, 'expression': '2'},
                    },
                    'otherwise': '0',
                }
            },
            'constraints': {'cap': {'dims': ['g'], 'expression': 'p <= pick'}},
        }

    def test_a_read_through_a_mapping_and_its_negation_load_in_a_case_when(self):
        """A coordinate reads one row of the mapping, so a case split by the read is decided at load.

        Before, every read through a mapping was refused as undecidable, and this pair did not load.
        """
        assert _spec(**self._read_beside('not at(r, by=g[h])')).expressions['pick'].cases, 'the two cases load'

    def test_a_read_beside_a_free_parameter_is_refused_with_a_witness(self):
        """`c` does not depend on the read, so one coordinate satisfies both cases.

        Before, the pair was refused as undecidable, with no witness.
        """
        message = _refusal(**self._read_beside('c > 0'))
        assert 'both claim the value where r through g[h] is true, c is 1.0' in message, message

    def test_a_read_landing_outside_the_frame_names_the_mapping(self):
        """The read adds the dims it lands on, so a mask over the coarse side cannot carry the fine one."""
        message = _refusal(constraints={'cap': {'dims': ['h'], 'where': 'at(r, by=g[h])', 'expression': 'r <= 1'}})
        assert "a condition read through 'g' reads dims ['g'] outside the declared dims ['h']" in message

    def test_a_read_given_an_edge_is_not_told_about_translations(self):
        """The edge sentence explains a shift; under a read it would explain an operator the file did not write."""
        with pytest.raises(LanguageError) as caught:
            where_of('at(r, by=g[h], edge=0)', Namespace(_spec()), 'probe')
        assert 'translation' not in str(caught.value)

    def test_a_read_lands_on_the_dims_it_produces_and_reads_the_table(self):
        """The mask is over the subject of the mapping, and a tool attaches the dimension table as well as the operand."""
        mask = where_of("at(h == 'north', by=g[h])", Namespace(_spec()), 'probe')
        assert mask is not None
        assert sorted(mask.dims) == ['g'], "'h' is read at g[h](g), so g is all the mask is over"
        assert mask.names_read == frozenset({'g'}), 'the dimension table is data a tool attaches, the label is not'

    def test_a_count_over_a_list_reduces_every_dim_in_it_away(self):
        """Over a list, the count is of the combinations of their labels, one number per remaining coordinate."""
        mask = where_of('count(q, over=[h, g]) >= 1', Namespace(_spec()), 'probe')
        assert mask is not None
        assert mask.dims == (), "'q' is read over g and h, and both are counted away"
        assert mask.root.over == ('g', 'h'), 'the dims of the count are sorted, whatever the order written'

    def test_a_count_reduces_the_dim_it_counts_along_away(self):
        """The count is one number per remaining coordinate, so a claim about each group needs no word for the group."""
        mask = where_of('count(q, over=h) >= 2', Namespace(_spec()), 'probe')
        assert mask is not None
        assert sorted(mask.dims) == ['g'], "'q' is read over g and h, and h is counted away"
        assert mask.names_read == frozenset({'q'}), 'a consumer attaches what the counted condition reads'


class TestRulesDecidedWithoutData:
    """Every refusal the schema or the resolver makes with no data attached, one row each."""

    @pytest.mark.parametrize(
        ('patch', 'fragments'),
        [
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'nope <= c'}}},
                ("'nope' not found", "Constraint 'cap'", 'c'),
                id='an-unknown-name-in-a-constraint',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'p + c'}}},
                ('the constraint has no comparison operator',),
                id='a-constraint-without-a-comparison',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(p, over=g) <= 5'}},
                ('the expression holds a comparison operator', 'Remove the comparison.'),
                id='an-objective-with-a-comparison',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'c <= 1'}}},
                ('decides nothing', "Constraint 'cap'", "'c <= 1'"),
                id='a-comparison-with-no-variable-in-it',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'p * p * p <= c'}}},
                ("Constraint 'cap'", 'this product is degree 3'),
                id='a-cubic-constraint',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(p ** 2, over=g)'}},
                ('The objective', '`**` has a variable in its base or exponent'),
                id='a-variable-under-a-power',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'where': 'c >', 'expression': 'p <= c'}}},
                ("Cannot parse 'c >'",),
                id='a-malformed-where-string',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'where': 'not_a_param > 0', 'expression': 'p <= c'}}},
                ("'not_a_param' not found",),
                id='an-unknown-name-in-a-where',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'p', 'along': 'z', 'type': 1}}},
                ("undeclared dimension 'z'",),
                id='sos-along-undeclared',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'c', 'along': 'g', 'type': 1}}},
                ("'c' is not a declared variable",),
                id='sos-over-a-parameter',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'p', 'along': 'h', 'type': 1}}},
                ("along 'h' is not a dim of variable 'p'",),
                id='sos-along-a-dim-the-variable-lacks',
            ),
            pytest.param(
                {
                    'sos': {
                        's': {'variable': 'p', 'along': 'g', 'type': 1},
                        't': {'variable': 'p', 'along': 'g', 'type': 2},
                    }
                },
                ("already carries the set declared by 's'",),
                id='two-sets-on-one-variable',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'p', 'along': 'g', 'type': 3}}},
                ('sos type is 3. Write type: 1 or 2.',),
                id='sos-of-order-three',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'p', 'along': 'g', 'type': 1}}, 'variables.p.bounds': {'lower': 0}},
                ("variable 'p' has no upper bound", 'Declare bounds.upper'),
                id='sos-over-a-member-with-no-coefficient',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'p', 'along': 'g', 'type': 1}}, 'variables.p.bounds': {'upper': 10}},
                ("variable 'p' has no lower bound", 'Declare bounds.lower'),
                id='sos-over-a-member-with-no-floor',
            ),
            pytest.param(
                {
                    'sos': {'s': {'variable': 'p', 'along': 'g', 'type': 1}},
                    'variables.p.bounds': {'lower': 0, 'upper': 10},
                    'variables.s_segment': {'dims': ['g'], 'domain': 'binary'},
                },
                ("its expansion writes variable 's_segment'",),
                id='sos-whose-expansion-collides-with-an-entry',
            ),
            pytest.param(
                {'mappings.g.x': {'dim': 'h', 'dtype': 'str'}},
                ("unknown key 'dtype' in a mapping entry. Valid keys: description, dim, missing.",),
                id='mapping-with-a-dtype-of-its-own',
            ),
            pytest.param(
                {'relations': {'lk': {'key': 'g', 'values': 'h'}}},
                ("unknown key 'relations' in the top level of the file",),
                id='a-relations-section',
            ),
            pytest.param(
                {'mappings.z.h': {'dim': 'h'}},
                ("mappings: 'z' is no declared dimension", 'Dimensions: g, h.'),
                id='mapping-under-a-subject-that-is-no-dimension',
            ),
            pytest.param(
                {'mappings.c.h': {'dim': 'h'}},
                ("mappings: 'c' is no declared dimension",),
                id='mapping-under-a-parameter',
            ),
            pytest.param(
                {'dimensions.from_g': {'alias': 'g'}, 'mappings.from_g.h': {'dim': 'h'}},
                (
                    "mappings: 'from_g' is an alias of 'g'",
                    'Declare them on the dimension it is an alias of: mappings: g:.',
                ),
                id='mapping-under-an-alias',
            ),
            pytest.param(
                {'mappings.g.g': {'dim': 'h'}},
                ("Mapping 'g[g]' has the name of its subject", 'g: {<name>: {dim: h}}'),
                id='mapping-named-after-its-subject',
            ),
            pytest.param(
                {'dimensions.pair': {'over': ['g', 'h'], 'missing': 'absent'}, 'mappings.pair.g': {'dim': 'h'}},
                ("Mapping 'pair[g]' has the name of a member of 'pair'", 'Rename the mapping after what it holds.'),
                id='mapping-named-after-a-member-of-its-subject',
            ),
            pytest.param(
                {'mappings.g.x': {'dim': 'h', 'missing': 0}},
                ('missing: 0 on a mapping, which takes refused or absent',),
                id='mapping-with-a-reading-for-a-missing-label',
            ),
            pytest.param(
                {'mappings.g.to bus': {'dim': 'h'}},
                ("Mapping 'g[to bus]': 'to bus' is not a name",),
                id='mapping-with-a-name-no-expression-could-write',
            ),
            pytest.param(
                {'mappings.g.x': {'dim': 'z'}},
                ("Mapping 'g[x]' references undeclared dimension 'z'",),
                id='mapping-onto-undeclared',
            ),
            pytest.param(
                {'mappings.g.x': 'h'},
                ("mapping 'g[x]' is written as the bare name 'h'", 'Write x: {dim: h}.'),
                id='mapping-written-as-a-bare-dimension-name',
            ),
            pytest.param(
                {'dimensions.z': {}, 'mappings.g.z': {'dim': 'h'}},
                ("Mapping 'g[z]' is named after dimension 'z', but its dim: is 'h'",),
                id='mapping-named-after-a-dimension-it-is-not-onto',
            ),
            pytest.param(
                {
                    'dimensions.z': {},
                    'dimensions.lk': {'over': ['g', 'z'], 'missing': 'refused'},
                    'mappings.lk.h': {'dim': 'h'},
                    'variables.q.dims': ['g', 'h', 'z'],
                    'objective': {'expression': 'sum(sum(q, over=g, by=g[h]))'},
                },
                ("sum(by=g[h]) groups by ['h'], which the expression already carries",),
                id='grouping-by-a-dim-the-operand-carries',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(sum(p, over=g, by=g[z]))'}},
                ("sum(by=g[z]) names ['z'], which is no column of 'g'. Name one of its columns, ['g', 'h']",),
                id='a-column-the-mapping-lacks',
            ),
            pytest.param(
                {
                    'dimensions.z': {},
                    'dimensions.rel': {'over': ['g', 'z'], 'missing': 'absent'},
                    'objective': {'expression': 'sum(sum(r, over=h, by=rel[z]))'},
                },
                (
                    "over=h names no column of 'rel', so the sum reads nothing through 'rel'",
                    "its columns are ['g', 'z']",
                ),
                id='a-sum-reading-nothing-through-its-table',
            ),
            pytest.param(
                {
                    'dimensions.z': {},
                    'mappings.g.z': {'dim': 'z'},
                    'objective': {'expression': 'sum(sum(p, over=g[g], by=g[h]))'},
                },
                ('sum(over=g[g]) names columns in brackets, and over= takes bare names. Write over=g',),
                id='a-selection-in-over-beside-by',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(sum(p, over=h, by=g[h]))'}},
                ("over= and by= both name ['h']",),
                id='over-and-by-the-same-column',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(sum(p, over=nope, by=g[h]))'}},
                ("over=nope names no column of 'g', whose columns are ['g', 'h'], and no dimension",),
                id='a-name-neither-a-column-nor-a-dimension',
            ),
            pytest.param(
                {
                    'dimensions.z': {},
                    'mappings.g.lz_h': {'dim': 'h'},
                    'mappings.g.z': {'dim': 'z'},
                    'objective': {'expression': 'sum(sum(p, over=g, by=g[lz_h, lz_h]))'},
                },
                ('sum(by=g[lz_h, lz_h]) names a column twice',),
                id='a-to-list-naming-a-column-twice',
            ),
            pytest.param(
                {
                    'mappings.g.h0': {'dim': 'h'},
                    'mappings.g.h1': {'dim': 'h'},
                    'objective': {'expression': 'sum(sum(p, over=[h0, h1], by=g[g]))'},
                },
                ("['h0', 'h1'] are columns over one dimension, ['h'], and the operand carries each dimension once",),
                id='a-from-list-naming-two-columns-over-one-dimension',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(shift(p, along=g, offset=1, edge=0, within=g[h], over=g))'}},
                (
                    "shift() expects shift(<expr>, along=<dim>, offset=<n>[, edge='wrap'|<number>]"
                    '[, within=<dimension>[<column>]])',
                ),
                id='a-partition-takes-no-from',
            ),
            pytest.param(
                {
                    'dimensions.z': {},
                    'mappings.g.lz_h': {'dim': 'h'},
                    'mappings.g.z': {'dim': 'z'},
                    'objective': {'expression': 'sum(shift(p, along=g, offset=1, edge=0, within=g[g]))'},
                },
                ("within= names ['g'], a key column of 'g'. Name one of its other columns",),
                id='a-partition-grouped-within-a-key-column',
            ),
            pytest.param(
                {'variables.q.where': 'position(g, within=g[z]) == 0'},
                ("position(within=g[z]) names ['z'], which is no column of 'g'. Name one of its columns, ['g', 'h']",),
                id='position-within-a-column-the-mapping-lacks',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(sum(p, over=g[g]))'}},
                ('sum(over=g[g]) names columns in brackets, and over= takes bare names. Write over=g',),
                id='a-selection-in-over-without-by',
            ),
            pytest.param(
                {
                    'dimensions.rel': {'over': ['g', 'h'], 'missing': 'refused'},
                    'objective': {'expression': 'sum(sum(p, by=rel[h]))'},
                },
                ('sum() through a mapping does not name over=', 'names in over= the columns it sums away'),
                id='a-sum-through-a-mapping-names-what-leaves',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(shift(p, along=g, offset=1, edge=0, within=g))'}},
                ('shift(within=g) names the dimension and none of its columns. Write within=g[<column>]',),
                id='a-partition-names-the-columns-it-groups-by',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(sum_back(p, along=g, window=2, within=g))'}},
                ('sum_back(within=g) names the dimension and none of its columns',),
                id='a-window-names-the-columns-it-groups-by',
            ),
            pytest.param(
                {'variables.q.where': 'position(g, within=g) == 0'},
                (
                    'position(within=g) names the dimension and none of its columns',
                    'within=g[<column>]',
                    "with a column of 'g': ['h']",
                ),
                id='a-position-names-the-columns-it-counts-within',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(sum(q, over=h, by=g[g]))'}},
                (
                    "the columns this sum groups by, ['g'], hold the whole key ['g']",
                    'so every group is one row and the sum adds nothing',
                    'at(q, by=g[h])',
                ),
                id='a-sum-grouped-by-the-whole-key-is-a-lookup',
            ),
            pytest.param(
                {
                    'dimensions.rel': {'over': ['g', 'h'], 'missing': 'refused'},
                    'objective': {'expression': 'sum(shift(p, along=g, offset=1, edge=0, within=rel[h]))'},
                },
                (
                    "'rel' has no mapping, so it makes no groups",
                    'Declare the mapping to group by under mappings: rel:.',
                ),
                id='a-partition-through-a-dimension-with-no-mapping',
            ),
            pytest.param(
                {'dimensions.rel': {'over': ['g', 'h'], 'missing': 'refused'}, 'variables.q.where': "rel == 'x'"},
                ("'rel' compares a label of 'rel', and 'rel' lists its members, so it has no label to compare",),
                id='where-compares-a-dimension-with-members',
            ),
            pytest.param(
                {'dimensions.rel': {'over': ['g', 'h'], 'missing': 'absent'}, 'variables.q.where': "rel[g] == 'x'"},
                (
                    "'g' is a key column of 'rel' here, where the entry is over the members",
                    "Compare the coordinate itself, g == <label>, or compare a mapping of 'rel'.",
                ),
                id='where-compares-a-key-column',
            ),
            pytest.param({'variables.p.missing': 0}, ('missing: 0 needs a `where:`',), id='zero-without-a-mask'),
            pytest.param(
                {'variables.p.bounds.upper': 'c * 2'},
                ('not an expression', 'Precompute it as a parameter'),
                id='a-bound-that-is-an-expression',
            ),
            pytest.param(
                {'parameters.ch': {'dims': ['h']}, 'variables.p.bounds.upper': 'at(2 * ch, by=g[h])'},
                ('at(parameter, by=dimension[column])', "got 'at(2 * ch, by=g[h])'", 'Precompute it as a parameter'),
                id='a-bound-that-looks-up-an-expression',
            ),
            pytest.param(
                {'variables.p.bounds.upper': 'sum(c)'},
                ('not an expression', 'Precompute it as a parameter'),
                id='a-bound-that-calls-another-operator',
            ),
            pytest.param(
                {'variables.p.bounds.upper': 'at(r, by=g[h])'},
                ("bounds.upper: 'r' is not a declared parameter",),
                id='a-bound-that-looks-up-a-variable',
            ),
            pytest.param(
                {'parameters.ch': {'dims': ['h']}, 'variables.p.bounds.upper': 'at(ch, by=nope[h])'},
                ("Variable 'p' bounds.upper: at(by=nope[...]) does not name a dimension",),
                id='a-bound-that-looks-up-through-no-mapping',
            ),
            pytest.param(
                {
                    'parameters.ch': {'dims': ['h']},
                    'variables.p.domain': 'binary',
                    'variables.p.bounds.upper': 'at(ch, by=nope[h])',
                },
                ("Variable 'p' bounds.upper: at(by=nope[...]) does not name a dimension",),
                id='a-binary-bound-that-looks-up-through-no-mapping',
            ),
            pytest.param(
                {'parameters.ch': {'dims': ['h']}, 'variables.p.bounds.upper': 'at(ch, by=g[h]'},
                ("Variable 'p' bounds.upper: Cannot parse 'at(ch, by=g[h]'",),
                id='a-bound-that-does-not-parse',
            ),
            pytest.param(
                {'parameters.ch': {'dims': ['h']}, 'variables.r.bounds.upper': 'at(ch, by=g[h])'},
                (
                    "Variable 'r': bounds.upper 'at(ch, by=g[h])' has dims ['g'] outside the variable's dims ['h']",
                    "Look 'ch' up through a mapping of a dimension of the variable",
                ),
                id='a-looked-up-bound-over-a-mapping-key-the-variable-lacks',
            ),
            pytest.param(
                {
                    'dimensions.t': {},
                    'parameters.cht': {'dims': ['h', 't']},
                    'variables.p.bounds.upper': 'at(cht, by=g[h])',
                },
                (
                    "Variable 'p': bounds.upper 'at(cht, by=g[h])' has dims ['t'] outside the variable's dims ['g']",
                    "Declare 'cht' without ['t']",
                ),
                id='a-looked-up-bound-over-a-parameter-dim-the-variable-lacks',
            ),
            pytest.param(
                {
                    'dimensions.t': {},
                    'parameters.cht': {'dims': ['h', 't']},
                    'variables.r.bounds.upper': 'at(cht, by=g[h])',
                },
                (
                    "has dims ['g', 't'] outside the variable's dims ['h']. Declare 'cht' without ['t'], and look "
                    "'cht' up through a mapping of a dimension of the variable.",
                ),
                id='a-looked-up-bound-over-a-parameter-dim-and-a-mapping-key-the-variable-lacks',
            ),
            pytest.param(
                {'parameters.chg': {'dims': ['g', 'h']}, 'variables.r.bounds.upper': 'at(chg, by=g[h])'},
                (
                    "has dims ['g'] outside the variable's dims ['h']. Declare 'chg' without ['g'], and look 'chg' "
                    'up through a mapping of a dimension of the variable.',
                ),
                id='a-looked-up-bound-over-a-dim-both-the-parameter-and-the-mapping-key-carry',
            ),
            pytest.param(
                {'variables.p.bounds.upper': 'nope'},
                ("'nope' is not a declared parameter",),
                id='a-bound-naming-nothing',
            ),
            pytest.param(
                {'variables.p.bounds.upper': 'flag'},
                ("bounds.upper: 'flag' is a bool parameter. Declare it dtype: float or int",),
                id='a-bound-naming-a-flag',
            ),
            pytest.param({'variables.p.bounds.lower': float('nan')}, ('bounds.lower is nan',), id='a-nan-bound'),
            pytest.param({'variables.p.bounds.lower': True}, ('bounds.lower is a boolean',), id='a-boolean-bound'),
            pytest.param(
                {'variables.p.bounds': {'lower': 5, 'upper': 1}},
                ('bounds.lower 5.0 is above bounds.upper 1.0, so no value satisfies them',),
                id='literal-bounds-that-cross',
            ),
            pytest.param(
                {'variables.p.dims': ['g', 'g']},
                ("Variable 'p' names dimension 'g' twice",),
                id='dims-repeats-a-dim',
            ),
            pytest.param(
                {'parameters.c.dims': ['g', 'g']}, ("Parameter 'c' names dimension 'g' twice",), id='dims-repeat-a-dim'
            ),
            pytest.param(
                {'dimensions.g.values': ['a', 'b']},
                ("unknown key 'values' in a dimension entry", 'Valid keys'),
                id='a-dimension-declaring-its-members',
            ),
            pytest.param(
                {'variables.p.where': 'p'},
                ('circular `where:` reference: p -> p. Remove one reference.',),
                id='a-mask-naming-its-own-variable',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'p', 'along': 'g', 'type': [1]}}},
                ('sos type is [1]. Write type: 1 or 2.',),
                id='sos-type-a-list',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'p', 'along': 'g', 'type': True}}},
                ('sos type is True. Write type: 1 or 2.',),
                id='sos-type-a-boolean',
            ),
            pytest.param(
                {'sos': {'s': {'variable': 'p', 'along': 'g', 'type': 1.0}}},
                ('sos type is 1.0. Write type: 1 or 2.',),
                id='sos-type-a-float',
            ),
            pytest.param(
                {'variables.p.boundz': {'lower': 0}},
                ("unknown key 'boundz'", 'bounds'),
                id='a-misspelt-key-names-the-near-miss',
            ),
            pytest.param(
                {'variables.p.dims': ['g', 'z']}, ("references undeclared dimension 'z'",), id='dims-undeclared'
            ),
            pytest.param({'parameters.c.dims': ['z']}, ("references undeclared dimension 'z'",), id='dims-undeclared'),
            pytest.param(
                {'parameters.p': {'dims': ['g']}},
                ("Variable 'p' collides with the parameter",),
                id='one-name-two-kinds',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(g + p, over=g)'}},
                ("'g' is a dimension, and a dimension is not a value",),
                id='a-dimension-as-a-value',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(g[h] + p, over=g)'}},
                ('g[h] names columns of a dimension, which is allowed only as an operator argument',),
                id='a-mapping-as-a-value',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(shift(p, along=g, offset=1, edge=wrap), over=g)'}},
                ("shift(edge=wrap) has no quotes. Write edge='wrap'",),
                id='a-bare-edge-keyword',
            ),
            pytest.param(
                {'objective': {'expression': "sum(shift(p, along=g, offset=1, edge='foo'), over=g)"}},
                ("edge='foo') is not an edge value",),
                id='an-edge-policy-that-is-not-one',
            ),
            pytest.param(
                {
                    'parameters.off': {'dims': [], 'dtype': 'int'},
                    'objective': {'expression': 'sum(shift(p, along=g, offset=off + 0), over=g)'},
                },
                ('shift(offset=) takes a number or the name of an integer parameter', 'Precompute it as a parameter'),
                id='an-amount-that-is-an-expression',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(sum_back(p, along=g, window=2 * 1), over=g)'}},
                ('sum_back(window=) takes a number or the name of an integer parameter',),
                id='a-width-that-is-an-expression',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(shift(p, along=g, offset=1, edge=1 + 1), over=g)'}},
                ('shift(edge=) holds an expression, and edge= takes the keyword',),
                id='an-edge-that-is-an-expression',
            ),
            pytest.param(
                {
                    'mappings.g.z': {'dim': 'z'},
                    'dimensions.z': {},
                    'objective': {'expression': 'sum(sum(p, over=g, by=[h, z]))'},
                },
                ('sum(by=...) takes columns of one dimension. Write dimension[column]',),
                id='several-columns-in-one-by-without-their-dimension',
            ),
            pytest.param(
                {'objective': {'expression': 'sum(at(c, by=g[h]))'}},
                ("at(by=g[h]) joins on ['h'], which the expression does not carry (dims ['g'])",),
                id='a-lookup-whose-operand-lacks-the-column-it-joins-on',
            ),
            pytest.param(
                {
                    'dimensions.z': {},
                    'dimensions.lz': {'over': ['g', 'z'], 'missing': 'refused'},
                    'mappings.lz.other': {'dim': 'h'},
                    'variables.q.where': 'g[h] != lz[other]',
                },
                ('compares columns of dimension tables keyed over different dimensions',),
                id='where-two-tables-with-different-keys',
            ),
            pytest.param(
                {'variables.p.where': 'c > q'},
                ('compares against variable', 'Test only parameters and dimension coordinates'),
                id='where-against-a-variable',
            ),
            pytest.param(
                {'variables.p.where': 'c > g[h]'},
                ('against the column', 'Compare against a literal'),
                id='where-against-a-mapping',
            ),
            pytest.param(
                {'variables.p.where': 'c > h'},
                ("compares against dimension 'h'", 'two dimensions cannot be compared'),
                id='where-against-a-dimension',
            ),
            pytest.param(
                {'variables.p.where': 'g'},
                ('a bare dimension name is true at every coordinate',),
                id='where-a-bare-dimension',
            ),
            pytest.param(
                {'parameters.n': {'dims': ['g'], 'dtype': 'int'}, 'variables.p.where': 'n'},
                (
                    "'n' is declared dtype: int, and missing: refuses every missing row",
                    'Declare `missing: absent` or a value, or compare the value',
                ),
                id='where-a-bare-int-parameter-under-refused',
            ),
            pytest.param(
                {'variables.p.where': 'c'},
                (
                    "'c' is declared dtype: float, and missing: refuses every missing row",
                    'Declare `missing: absent` or a value, or compare the value: where: "c > 0"',
                ),
                id='where-a-bare-float-parameter-under-refused',
            ),
            pytest.param(
                {'variables.p.where': 'tag'},
                (
                    "'tag' is declared dtype: str, and missing: refuses every missing row",
                    'Declare `missing: absent`, or compare the label',
                ),
                id='where-a-bare-str-parameter-under-refused',
            ),
            pytest.param(
                {'parameters.ch': {'dims': ['h']}, 'variables.p.where': 'at(ch, by=g[h])'},
                ("'ch' is declared dtype: float, and missing: refuses every missing row",),
                id='where-a-bare-parameter-through-a-total-mapping',
            ),
            pytest.param(
                {'parameters.n': {'dims': ['g'], 'dtype': 'int'}, 'variables.p.where': 'count(n, over=g) >= 1'},
                ("'n' is declared dtype: int, and missing: refuses every missing row",),
                id='where-a-bare-parameter-counted',
            ),
            pytest.param(
                {'parameters.n': {'dims': ['g'], 'dtype': 'int'}, 'variables.p.where': 'shift(n, along=g, offset=1)'},
                ("'n' is declared dtype: int, and missing: refuses every missing row",),
                id='where-a-bare-parameter-shifted',
            ),
            pytest.param(
                {'parameters.n': {'dims': ['g'], 'dtype': 'int'}, 'conditions.held': 'NOT n'},
                ("'n' is declared dtype: int, and missing: refuses every missing row",),
                id='a-mask-reading-a-bare-int-parameter-under-refused',
            ),
            pytest.param(
                {
                    'macros.scaled': {'args': ['x'], 'kwargs': ['n'], 'template': 'x * n'},
                    'constraints': {'cap': {'dims': ['g'], 'expression': "scaled(p, n='wrap') <= c"}},
                },
                ("'wrap' is a quoted keyword", 'Write names and numbers without quotes'),
                id='a-quoted-keyword-as-an-operand',
            ),
            pytest.param(
                {
                    'macros.scaled': {'args': ['x'], 'kwargs': ['n'], 'template': 'x * n'},
                    'constraints': {'cap': {'dims': ['g'], 'expression': 'scaled(p, n=[c, k]) <= c'}},
                },
                ('[c, k] is a list of names', 'Write the terms out and add them'),
                id='a-name-list-as-an-operand',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'shift(p, along=g, offset=p) <= c'}}},
                ('shift(offset=...) must be a whole number, or the name of an integer parameter',),
                id='a-shift-offset-naming-a-variable',
            ),
            pytest.param(
                {'constraints': {'cap': {'dims': ['g'], 'expression': 'shift(p, along=g, offset=1, edge=clip) <= c'}}},
                ('shift(edge=clip) is not an edge value', "Write edge='wrap'"),
                id='an-edge-that-is-a-bare-name-other-than-wrap',
            ),
            pytest.param(
                {'variables.p.where': 'shift(flag, along=c, offset=1)'},
                ('shift(<condition>, along=) is not a declared dimension', 'Name a declared dimension'),
                id='where-a-shifted-condition-along-a-parameter',
            ),
            pytest.param(
                {'macros.half': {'args': ['x'], 'template': 'x / 2'}, 'variables.p.where': 'c > half(k, k)'},
                ("Variable 'p': macro 'half' expects 1 positional argument(s), and the call passes 2",),
                id='where-a-side-whose-macro-call-does-not-expand',
            ),
            pytest.param(
                {'variables.p.where': "c[h] == 'x'"},
                (
                    "'c[h]' reads a column of 'c', which is a parameter",
                    'Only a dimension with members or mappings has columns',
                ),
                id='where-a-column-of-a-parameter',
            ),
            pytest.param(
                {'variables.p.where': 'r > 0'},
                ("where references variable 'r'", 'Test only parameters and dimension coordinates'),
                id='where-a-variable-on-the-left',
            ),
            pytest.param(
                {'variables.p.where': "g[zz] == 'x'"},
                ("'zz' is not a column of 'g', whose columns are ['g', 'h']",),
                id='where-a-column-the-mapping-lacks',
            ),
            pytest.param(
                {'dimensions.z': {}, 'mappings.g.z': {'dim': 'z'}, 'variables.p.where': 'g[h] == g[z]'},
                (
                    "compares 'g[h]' (a column over 'h') with 'g[z]' (a column over 'z')",
                    'Compare two columns over the same dimension',
                ),
                id='where-two-columns-over-different-dimensions',
            ),
            pytest.param(
                {**_TUPLES, 'variables.x': {'dims': ['supply', 'demand']}},
                (_SHARED_REGION,),
                id='dims-two-dimensions-that-share-a-member',
            ),
            pytest.param(
                {**_TUPLES, 'variables.x': {'dims': ['supply', 'demand'], 'where': 'supply[region] == demand[region]'}},
                (_SHARED_REGION,),
                id='dims-two-dimensions-that-share-a-member-whatever-the-where',
            ),
            pytest.param(
                {**_TUPLES, 'constraints.c': {'dims': ['supply', 'demand'], 'expression': '0 <= 1'}},
                (
                    "Constraint 'c' lists 'demand' and 'supply' in dims:, which share 'region'. "
                    f'{_PAIRED_REGION.format("entry")} Write the entry over the members, dims: [plant, region, site], '
                    'and spread each operand onto them: at(<operand>, by=demand[region, site]) and at(<operand>, '
                    f'by=supply[plant, region]). {_OWN_REGION}',
                ),
                id='dims-of-a-constraint-two-dimensions-that-share-a-member',
            ),
            pytest.param(
                {**_TUPLES, 'variables.x': {'dims': ['connection', 'unit']}},
                (
                    "Variable 'x' lists 'connection' and its member 'unit' in dims:, so the entry would pair every "
                    "connection with every unit. Drop 'unit' from dims:, and read it at each connection as "
                    'connection[unit], as in at(<operand>, by=connection[unit]).',
                ),
                id='dims-a-dimension-beside-its-own-member',
            ),
            pytest.param(
                {
                    **_TUPLES,
                    'dimensions.depot': {'over': ['region', 'unit'], 'missing': 'absent'},
                    'variables.x': {'dims': ['supply', 'demand', 'depot']},
                },
                (
                    "Variable 'x' lists 'demand', 'depot' and 'supply' in dims:, which share 'region'. A dimension "
                    'with members is opaque, so the entry would pair every demand with every depot and every supply, '
                    'whatever their region. Write the entry over the members, dims: [plant, region, site, unit], '
                    'with where: demand[region, site] AND depot[region, unit] AND supply[plant, region]. If every '
                    'pair is meant, let depot and supply list '
                    'their own alias of the shared member: depot_region: {alias: region}, depot: {over: [depot_region, unit], missing: absent}, supply_region: '
                    '{alias: region} and supply: {over: [plant, supply_region], missing: absent}.',
                ),
                id='dims-three-dimensions-that-share-a-member',
            ),
            pytest.param(
                {
                    **_TUPLES,
                    'dimensions.supply_region': {'alias': 'region'},
                    'dimensions.supply': {'over': ['supply_region', 'plant'], 'missing': 'absent'},
                    'dimensions.demand': {'over': ['supply_region', 'site'], 'missing': 'absent'},
                    'variables.x': {'dims': ['supply', 'demand']},
                },
                (
                    "Variable 'x' lists 'demand' and 'supply' in dims:, which share 'supply_region'. A dimension with "
                    'members is opaque, so the entry would pair every demand with every supply, whatever their '
                    'supply_region. Write the entry over the members, dims: [plant, site, supply_region], with where: '
                    'demand[site, supply_region] AND supply[plant, supply_region]. If every pair '
                    'is meant, let supply list its own alias of the shared member: supply_supply_region: '
                    '{alias: region} and supply: {over: [plant, supply_supply_region], missing: absent}.',
                ),
                id='dims-two-dimensions-that-share-an-alias',
            ),
            pytest.param(
                {
                    **_TUPLES,
                    'variables.s': {'dims': ['supply']},
                    'variables.d': {'dims': ['demand']},
                    'objective': {'sense': 'minimize', 'expression': 'sum(s * d)'},
                },
                (
                    f"The objective: s * d is over 'demand' and 'supply', which share 'region'. "
                    f'{_PAIRED_REGION.format("expression")} Spread each operand onto its members: '
                    f'at(d, by=demand[region, site]) and at(s, by=supply[plant, region]). {_OWN_REGION}',
                ),
                id='an-expression-over-two-dimensions-that-share-a-member',
            ),
            pytest.param(
                {
                    **_TUPLES,
                    'mappings.site.unit': {'dim': 'unit'},
                    'variables.f': {'dims': ['connection', 'site']},
                    'expressions.e': 'sum(f, over=site, by=site[unit])',
                },
                (
                    "Named expression 'e': sum(by=site[unit]) is over 'connection' and its member 'unit', so the "
                    "expression would pair every connection with every unit. Sum 'connection' out of the operand "
                    'first, or group by a column over another dimension.',
                ),
                id='a-join-that-adds-a-member-beside-its-dimension',
            ),
            pytest.param(
                {**_TUPLES, 'dimensions.c2': {'alias': 'connection'}},
                (
                    "Dimension 'c2': alias: 'connection' is a dimension with members. Declare 'c2' with the same "
                    'members instead: c2: {over: [port, unit], missing: absent}.',
                ),
                id='an-alias-of-a-dimension-with-members',
            ),
            pytest.param(
                {**_TUPLES, 'dimensions.pair': {'over': {'unit': 'unit', 'port': 'port'}}},
                (
                    'dimensions.pair.over: takes a list of dimensions, not a mapping. List the dimensions: over: [unit, port].',
                ),
                id='a-mapping-under-over-that-repeats-no-dimension',
            ),
        ],
    )
    def test_a_rule_decided_without_data(self, patch, fragments):
        message = _refusal(**patch)
        for fragment in fragments:
            assert fragment in message

    @pytest.mark.parametrize(
        ('operand', 'call', 'patch'),
        [
            pytest.param('q', 'sum(q, over=h, by=g[g])', {}, id='over-names-only-columns'),
            pytest.param(
                'qt',
                'sum(qt, over=[h, t], by=g[g])',
                {'dimensions.t': {}, 'variables.qt': {'dims': ['g', 'h', 't']}},
                id='over-names-a-dimension-beside-the-columns',
            ),
        ],
    )
    def test_the_rewrite_a_sum_grouped_by_the_whole_key_names_is_one_the_language_takes(self, operand, call, patch):
        """A refusal that names a call is holding out a rewrite, so the rewrite has to load.

        Was: the message swapped the join's ends, answering a sum refused
        for grouping by the whole key with `at(..., over=<into>, into=<over>)` —
        which `at` refuses in turn, for grouping in a way that leaves several
        rows per group. Later, the message held out the bare
        `at(..., by=g[h])` where `over=` also named a dimension with no
        column, and that `at` left the dimension in the frame. The rewrite
        moves the columns in `over=` into `at`'s `by=`, and sums each
        dimension in `over=` that has no column around the `at`.

        Reading the call out of the message rather than restating it is the
        point: a fragment can agree with a message that names a call nothing
        accepts.
        """
        message = _refusal(**{'constraints.k': {'dims': ['g'], 'expression': f'{call} >= 0'}}, **patch)
        named = re.search(r'Write (.*?), or group', message)
        assert named is not None, f'the refusal holds out no call to write instead: {message}'
        rewrite = named.group(1).replace('...', operand)
        _spec(**{'constraints.k': {'dims': ['g'], 'expression': f'{rewrite} >= 0'}}, **patch)

    @pytest.mark.parametrize(
        'dims',
        [
            pytest.param(['pair'], id='an-entry-over-the-dimension'),
            pytest.param(['g', 'h'], id='an-entry-over-the-members'),
        ],
    )
    def test_the_member_a_bare_comparison_is_told_to_read_is_one_the_language_takes(self, dims):
        """A refusal that names a member is holding out a rewrite, so the rewrite has to load.

        A dimension with members has no label of its own to compare. An entry
        over it reads a member as `pair[g]`, and an entry over the members
        reads the coordinate `g`, so the refusal names the one that loads.
        """
        patch = {'dimensions.pair': {'over': ['g', 'h'], 'missing': 'absent'}}
        message = _refusal(**patch, **{'variables.x': {'dims': dims, 'where': "pair == 'x'"}})
        named = re.search(r'Compare a member: (.+)\.$', message)
        assert named is not None, f'the refusal holds out no comparison to write instead: {message}'
        _spec(**patch, **{'variables.x': {'dims': dims, 'where': named.group(1)}})


class TestAssumptions:
    """What an ``assumptions:`` entry may state, and what the load refuses.

    Everything here is about the data, so nothing in it is decided at load but
    the shape of the condition: the entry is refused where the connectives
    already settle it, and where it names a variable, which is what the solver
    decides rather than what the caller attaches.
    """

    @pytest.mark.parametrize(
        ('entry', 'fragments'),
        [
            pytest.param(
                'c > 0 OR true',
                ('folds to true', 'assumes nothing of the data'),
                id='a-condition-that-is-always-true',
            ),
            pytest.param(
                'false AND c > 0',
                ('folds to false', 'holds on no data at all'),
                id='a-condition-that-is-always-false',
            ),
            pytest.param(
                'p',
                ("variable 'p' appears in 'holds:'",),
                id='a-variable-in-the-condition',
            ),
            pytest.param(
                {'holds': 'c > 0', 'where': 'p'},
                ("variable 'p' appears in 'where:'",),
                id='a-variable-in-the-where',
            ),
            pytest.param(
                {'holds': 'c > 0', 'where': 'false'},
                ('folds to false', 'checked on no row'),
                id='a-where-that-is-always-false',
            ),
            pytest.param(
                {'holds': 'c > 0', 'where': 'p AND false'},
                ('folds to false', 'checked on no row'),
                id='a-where-that-hides-a-variable-behind-a-fold',
            ),
            pytest.param(
                {'holds': 'c > 0', 'where': 'flag OR true'},
                ('folds to true', 'narrows nothing'),
                id='a-where-that-is-always-true',
            ),
            pytest.param(
                'c > tag',
                ("'tag' is declared dtype: str, and an expression reads only float and int",),
                id='a-label-parameter-on-a-side',
            ),
            pytest.param('nope > 0', ("'nope' not found",), id='an-unknown-name'),
        ],
    )
    def test_an_entry_the_language_refuses(self, entry, fragments):
        message = _refusal(assumptions={'sound': entry})
        assert "Assumption 'sound'" in message
        for fragment in fragments:
            assert fragment in message

    @pytest.mark.parametrize(
        'entry',
        [
            pytest.param('c <= k', id='two-parameters'),
            pytest.param('c <= 0.5 * k', id='arithmetic-on-a-side'),
            pytest.param('sum(c, over=g) >= k', id='a-reduction-on-a-side'),
            pytest.param("g[h] == 'north' AND c > 0", id='a-mapping-and-a-connective'),
            pytest.param({'holds': 'c > 0', 'where': 'flag'}, id='a-where-of-its-own'),
            pytest.param({'holds': 'c > 0', 'description': 'costs are positive'}, id='a-description'),
        ],
    )
    def test_an_entry_the_language_admits(self, entry):
        spec = _spec(assumptions={'sound': entry})
        assert set(spec.assumptions) == {'sound'}, 'the entry loads under the name the file wrote'

    def test_an_entry_round_trips_as_the_form_it_was_written_in(self):
        """A bare string stays one, and a mapping keeps only the keys it carried."""
        spec = _spec(assumptions={'plain': 'c > 0', 'masked': {'holds': 'c > 0', 'where': 'flag'}})
        assert spec.to_dict()['assumptions'] == {'plain': 'c > 0', 'masked': {'holds': 'c > 0', 'where': 'flag'}}, (
            'neither form gains a key the file did not write'
        )

    def test_a_variable_free_comparison_is_pointed_at_assumptions_rather_than_at_data_prep(self):
        """The refusal named nowhere to put the fact until this section existed."""
        message = _refusal(constraints={'cap': {'dims': ['g'], 'expression': 'c <= 1'}})
        assert '`assumptions:`' in message, 'the refusal names the section that now holds such a fact'


class TestTheFrontDoor:
    def test_a_list_of_models_is_not_a_model(self):
        """Composition is Python's, not the file's (#30) — and the refusal is the package's own, so the CLI's one except catches it."""
        with pytest.raises(SchemaError, match='to_spec takes one file, one dict or one Spec, not a list'):
            to_spec([DISPATCH_MODEL, DISPATCH_MODEL])

    def test_a_loaded_model_passes_through_as_itself(self):
        model = to_spec(DISPATCH_MODEL)
        assert to_spec(model) is model

    @pytest.mark.parametrize('name', ['m.yaml', 'dispatch', 'model.yaml.j2'], ids=str)
    def test_a_string_without_a_newline_is_read_as_a_file_whatever_it_is_called(self, tmp_path, name):
        path = tmp_path / name
        path.write_text(to_spec(DISPATCH_MODEL).to_yaml())
        assert to_spec(str(path)).to_dict() == to_spec(path).to_dict()

    def test_a_string_with_a_newline_is_read_as_the_yaml_itself(self):
        model = to_spec(DISPATCH_MODEL)
        assert to_spec(model.to_yaml()) == model

    def test_a_text_whose_last_line_ends_like_a_file_name_is_still_text(self):
        model = to_spec(DISPATCH_MODEL)
        assert to_spec(model.to_yaml().rstrip('\n') + '\ndescription: see notes.yaml') != model

    def test_a_one_line_text_is_told_to_end_with_a_newline(self):
        """A str with no newline is a path, so a one-line flow mapping is a file that does not exist — and the message says why."""
        with pytest.raises(FileNotFoundError, match='End YAML text with a newline'):
            to_spec('{dimensions: {t: {dtype: int}}}')

    def test_a_text_that_is_not_a_model_says_how_a_string_was_read(self):
        with pytest.raises(SchemaError, match=r'YAML text: the file holds a .*, not a mapping of sections'):
            to_spec('- dimensions\n- variables\n')

    @pytest.mark.parametrize('probe', OPERATOR_PROBES, ids=[p.stem for p in OPERATOR_PROBES])
    def test_to_dict_reproduces_the_model(self, probe):
        model = to_spec(probe)
        assert to_spec(model.to_dict()) == model

    def test_to_yaml_reproduces_the_model(self):
        model = to_spec(DISPATCH_MODEL)
        assert to_spec(parse_yaml(model.to_yaml())) == model

    def test_an_empty_list_survives_the_round_trip(self):
        """`dims: []` is a scalar entry, not an absence — stripping it would put the variable on every dim it names."""
        model = _spec(**{'variables.p.dims': []})
        assert model.to_dict()['variables']['p']['dims'] == [], 'the empty frame is written out, not dropped'
        assert to_spec(model.to_dict()).variables['p'].dims == (), 'and reads back as the scalar it declares'

    def test_an_empty_section_is_not_written(self):
        written = to_spec(DISPATCH_MODEL).to_yaml()
        assert 'sos' not in written and 'macros' not in written, 'a section declaring nothing says nothing'

    def test_an_empty_kind_under_given_is_not_written(self):
        """`given: {parameters: {}}` was written back, though an empty section says nothing."""
        written = to_spec(varied(DISPATCH_MODEL, **{'given.parameters': {}})).to_dict()
        assert 'given' not in written, 'a kind of given entry that declares nothing is not written'

    def test_an_entry_whose_only_field_is_null_still_declares_it(self):
        """`g: {description: null}` wrote back as nothing, so the written file named a dimension it did not declare."""
        spec = to_spec({'dimensions': {'g': {'description': None}}, 'parameters': {'p': {'dims': ['g']}}})
        assert spec.to_dict()['dimensions'] == {'g': {}}, 'the null goes and the entry stays'
        assert to_spec(spec.to_dict()) == spec

    def test_a_spec_writes_the_fields_its_file_wrote_and_its_version(self):
        """A spec wrote back some defaults its file left out, such as `domain: continuous`, and dropped
        others its file wrote, such as `ordered: false`."""
        parameters = {'c': {'dims': ['g'], 'missing': 'refused'}, 'w': {'dims': ['g'], 'where': 'c > 0'}}
        written = to_spec(
            {
                'dimensions': {'g': {}, 't': {'dtype': 'int', 'ordered': False}},
                'parameters': parameters,
                'variables': {
                    'p': {'dims': ['g'], 'domain': 'continuous', 'missing': 'absent'},
                    'q': {'dims': ['g'], 'where': None},
                },
            }
        ).to_dict()
        assert written == {
            'version': 0,
            'dimensions': {'g': {}, 't': {'dtype': 'int', 'ordered': False}},
            'parameters': parameters,
            'variables': {'p': {'dims': ['g'], 'domain': 'continuous', 'missing': 'absent'}, 'q': {'dims': ['g']}},
        }, 'every field the file wrote, a default included, no field it left out, no null, and the version'


#: A model with room for a cased expression: two dimensions, so an arm can be
#: narrower than the frame, and a variable, so an arm can reach one.
CASED_BASE = {
    'dimensions': {'snapshot': {'dtype': 'int', 'ordered': True}, 'generator': {}},
    'parameters': {'p_max': {'dims': ['generator']}, 'load': {'dims': ['snapshot']}},
    'variables': {'p': {'dims': ['snapshot', 'generator']}},
}

#: The one region of a quantity whose `otherwise` carries everything else.
OPENING = {'opening': {'when': 'position(snapshot) == 0', 'expression': 'p_max'}}


def _headroom(entry: dict[str, Any]) -> dict[str, Any]:
    """`CASED_BASE` with *entry* as its one named expression, `headroom`."""
    return {**copy.deepcopy(CASED_BASE), 'expressions': {'headroom': entry}}


def _cased(cases: dict[str, Any] | None = None, **entry: Any) -> dict[str, Any]:
    """`_headroom` over a cased entry: `OPENING` or *cases*, an `otherwise:` of 0, and *entry* on top."""
    return _headroom(
        {
            'dims': ['snapshot', 'generator'],
            'cases': OPENING if cases is None else cases,
            'otherwise': 0,
            **entry,
        }
    )


#: Every kind of thing a spec holds: an entry, a field two levels down, a list,
#: a section, the given sections, the cases of an expression, and a mapping
#: under its subject.
_PROBED = {
    **DISPATCH_MODEL,
    'mappings': {'generator': {'backup': {'dim': 'generator'}}},
    'expressions': {
        'price': {
            'dims': ['generator'],
            'cases': {'cheap': {'when': 'cost < 1', 'expression': 'cost'}},
            'otherwise': '2 * cost',
        }
    },
}


@pytest.mark.parametrize(
    'write',
    [
        pytest.param(lambda s: setattr(s, 'description', 'edited'), id='a-top-level-field'),
        pytest.param(lambda s: setattr(s.variables['p'], 'where', 'p_max > 1'), id='a-field-of-an-entry'),
        pytest.param(lambda s: setattr(s.variables['p'].bounds, 'upper', 1), id='a-field-two-levels-down'),
        pytest.param(lambda s: s.variables['p'].dims.append('extra'), id='a-name-appended-to-a-list'),
        pytest.param(lambda s: s.parameters.__setitem__('extra', s.parameters['cost']), id='an-entry-added'),
        pytest.param(lambda s: s.parameters.pop('cost'), id='an-entry-removed'),
        pytest.param(lambda s: s.given.parameters.__setitem__('extra', None), id='a-given-entry-added'),
        pytest.param(lambda s: s.expressions['price'].cases.pop('cheap'), id='a-case-removed'),
        pytest.param(lambda s: s.mappings['generator'].pop('backup'), id='a-mapping-removed'),
    ],
)
def test_a_loaded_spec_cannot_be_written_to(write):
    """A spec edited after load would write out a file its program was never lowered from.

    The program is lowered once, as the spec loads, so an edit in place left
    `to_yaml()` writing what `program` did not hold, and the file need not
    load. `override` is the edit: it lays a patch over the spec and loads the
    result.
    """
    spec = to_spec(_PROBED)
    before = spec.to_yaml()
    with pytest.raises((ValidationError, TypeError, AttributeError)):
        write(spec)
    assert spec.to_yaml() == before, 'the spec still reads as it loaded'


class TestExpressionCases:
    """`cases:` on a named expression — the entry, and the shape it must have."""

    def test_a_cased_expression_loads(self):
        entry = to_spec(_cased()).expressions['headroom']
        assert list(entry.cases) == ['opening'], 'the one case, under the name the file gave it'
        assert entry.otherwise == '0'

    @pytest.mark.parametrize(
        ('when', 'fragment'),
        [
            pytest.param(
                'position(snapshot) == 0 OR True',
                'no other arm can hold anywhere',
                id='folds-to-every-row',
            ),
            pytest.param('False', 'this arm never applies', id='admits-no-row'),
        ],
    )
    def test_an_arm_the_data_cannot_decide_is_refused(self, when: str, fragment: str):
        """A mask that folds to a literal is not a case, and the refusal names the rewrite."""
        model = _cased(cases={'opening': {'when': when, 'expression': 'p_max'}})
        with pytest.raises(SchemaError, match=fragment):
            to_spec(model)

    def test_it_round_trips(self):
        """The mapping form goes back out as it came in, `otherwise:` and all."""
        spec = to_spec(_cased(description='what is spare'))
        assert to_spec(spec.to_dict()).to_yaml() == spec.to_yaml()

    def test_the_fallback_is_written_as_the_bare_value(self):
        """`otherwise:` carries nothing but its value, so a mapping around it would be ceremony."""
        written = to_spec(_cased()).to_dict()['expressions']['headroom']
        assert written['cases'] == {'opening': {'when': 'position(snapshot) == 0', 'expression': 'p_max'}}, (
            'a case goes back out as the mapping it came in as'
        )
        assert written['otherwise'] == '0'

    @pytest.mark.parametrize(
        ('entry', 'fragment'),
        [
            pytest.param(
                {'expression': 'load', 'dims': ['snapshot'], 'cases': OPENING, 'otherwise': 0},
                'has both `expression:` and `cases:`',
                id='both',
            ),
            pytest.param({'description': 'nothing at all'}, 'has neither `expression:` nor `cases:`', id='neither'),
            pytest.param({'cases': OPENING, 'otherwise': 0}, '`cases:` needs a `dims:`', id='no-dims'),
            pytest.param(
                {'dims': ['snapshot', 'generator'], 'cases': OPENING},
                '`cases:` needs an `otherwise:`',
                id='no-otherwise',
            ),
            pytest.param(
                {'expression': 'load', 'otherwise': 0},
                '`otherwise:` needs `cases:`',
                id='otherwise-alone',
            ),
        ],
    )
    def test_the_two_forms_do_not_mix(self, entry: dict[str, Any], fragment: str):
        with pytest.raises(SchemaError, match=re.escape(fragment)):
            to_spec(_headroom(entry))

    @pytest.mark.parametrize(
        ('cases', 'message'),
        [
            pytest.param(
                {'opening': {'expression': 'p_max'}},
                'expressions.headroom.cases.opening.when: Field required',
                id='case-without-when',
            ),
            pytest.param(
                {},
                'expressions.headroom.cases: Dictionary should have at least 1 item after validation, not 0',
                id='no-cases',
            ),
        ],
    )
    def test_the_schema_itself_states_the_shape_of_a_case(self, cases: dict[str, Any], message: str):
        """Every case says where it applies, and a block carries one — both the closed schema's own error."""
        with pytest.raises(SchemaError, match=re.escape(message)):
            to_spec(_cased(cases))

    def test_two_cases_may_not_claim_one_coordinate(self):
        """Proved before any data is attached, so the arms are read apart rather than in order."""
        cases = {
            'gas': {'when': "generator == 'gas'", 'expression': 'p_max'},
            'opening': {'when': 'position(snapshot) == 0', 'expression': 'p_max * 2'},
        }
        with pytest.raises(SchemaError, match="cases 'gas' and 'opening' both claim the value where"):
            to_spec(_cased(cases))

    def test_cases_spelled_apart_load(self):
        """The same three regions, with the second narrowed by the negation of the first."""
        cases = {
            'gas': {'when': "generator == 'gas'", 'expression': 'p_max'},
            'opening': {'when': "generator != 'gas' and position(snapshot) == 0", 'expression': 'p_max * 2'},
        }
        assert list(to_spec(_cased(cases)).expressions['headroom'].cases) == ['gas', 'opening'], (
            'both cases load, in the order the file wrote them'
        )

    def test_a_pair_that_cannot_be_decided_is_refused_as_an_overlap_is(self):
        """`snapshot` declares no `values:`, so 0 and -1 are one row on a one-member axis."""
        cases = {
            'opening': {'when': 'position(snapshot) == 0', 'expression': 'p_max'},
            'closing': {'when': 'position(snapshot) == -1', 'expression': 'p_max * 2'},
        }
        with pytest.raises(SchemaError, match='cannot be told apart before the data arrives'):
            to_spec(_cased(cases))

    def test_the_frame_must_name_declared_dimensions(self):
        with pytest.raises(SchemaError, match="references undeclared dimension 'region'"):
            to_spec(_cased(dims=['snapshot', 'region']))

    def test_a_case_may_not_widen_the_frame(self):
        """A case is a value within the frame, and `load` carries a dim it lacks."""
        cases = {'gas': {'when': "generator == 'gas'", 'expression': 'p_max'}}
        with pytest.raises(DimensionError, match="otherwise: the value carries dims \\['snapshot'\\]"):
            to_spec(_cased(cases, dims=['generator'], otherwise='load'))

    def test_a_when_may_not_test_a_dim_outside_the_frame(self):
        """The same rule a variable's or a constraint's mask is held to."""
        with pytest.raises(
            DimensionError, match=r"where-dimension 'snapshot' reads dims \['snapshot'\] outside the declared dims"
        ):
            to_spec(_cased(dims=['generator']))

    def test_an_unknown_name_in_a_case_is_a_load_error(self):
        with pytest.raises(SchemaError, match="case 'opening'"):
            to_spec(_cased({'opening': {'when': 'position(snapshot) == 0', 'expression': 'nonexistent'}}))

    def test_a_case_may_not_compare(self):
        cases = {'opening': {'when': 'position(snapshot) == 0', 'expression': 'p_max >= 0'}}
        with pytest.raises(SchemaError, match='the expression holds a comparison operator'):
            to_spec(_cased(cases))

    def test_a_constraint_naming_it_carries_the_declared_frame(self):
        """Not the union of the cases: one narrower than the frame broadcasts."""
        model = _cased()
        model['constraints'] = {'spare': {'dims': ['snapshot', 'generator'], 'expression': 'p <= headroom'}}
        to_spec(model)

        model['constraints'] = {'spare': {'dims': ['generator'], 'expression': 'p <= headroom'}}
        with pytest.raises(DimensionError, match='snapshot'):
            to_spec(model)

    def test_a_fault_in_an_arm_names_the_entry_and_is_reported_once(self):
        """The entry is resolved once, and the fault is in one place.

        Naming the use site would report a case on a constraint that has none,
        and one sentence per constraint reading the expression is the same
        fault as many.
        """
        model = _cased({'opening': {'when': 'position(snapshot) == 0', 'expression': 'nope'}})
        model['constraints'] = {
            name: {'dims': ['snapshot', 'generator'], 'expression': f'p <= headroom + {n}'}
            for n, name in enumerate(('cap', 'floor'))
        }
        message = _refusal(model)
        assert message.count("'nope' not found") == 1, 'two constraints read it; the fault is reported once'
        assert "Named expression 'headroom', case 'opening'" in message
        for name in ('cap', 'floor'):
            assert f"Constraint '{name}': named expression 'headroom' does not load" in message, (
                'a use site names the entry it could not read, and does not repeat its fault'
            )

    def test_the_fallback_is_not_named_as_a_case(self):
        """`otherwise:` is what is left, not a region like the cases are.

        Reached through a constraint, which is where the arms are walked a
        second time and where the label was read off the arm.
        """
        model = _cased(otherwise='nope')
        model['constraints'] = {'cap': {'dims': ['snapshot', 'generator'], 'expression': 'p <= headroom'}}
        message = _refusal(model)
        assert "Named expression 'headroom', otherwise: 'nope' not found" in message
        assert "case 'otherwise'" not in message, 'the fallback is not one of the cases'

    def test_a_case_may_name_another_expression(self):
        model = _cased({'opening': {'when': 'position(snapshot) == 0', 'expression': 'spare'}})
        model['expressions']['spare'] = 'p_max * 2'
        model['constraints'] = {'cap': {'dims': ['snapshot', 'generator'], 'expression': 'p <= headroom'}}
        to_spec(model)

    def test_a_macro_may_name_one(self):
        model = _cased()
        model['macros'] = {'twice': {'args': ['x'], 'template': 'x * 2'}}
        model['constraints'] = {'cap': {'dims': ['snapshot', 'generator'], 'expression': 'p <= twice(headroom)'}}
        to_spec(model)


class TestANumberIsAnExpression:
    """`expression: 0` is a constant, and YAML reads it as an int rather than a string."""

    def test_a_number_is_read_as_the_expression_it_writes(self):
        assert _spec(**{'expressions.always': {'expression': 1}}).expressions['always'].expression == '1'

    def test_it_survives_the_round_trip_as_the_string_it_became(self):
        model = _spec(**{'expressions.always': {'expression': 1.5}})
        assert to_spec(model.to_dict()).expressions['always'].expression == '1.5'

    @pytest.mark.parametrize(
        ('entry', 'expression'),
        [
            pytest.param('1e6', '1000000.0', id='an-exponent-on-one-line'),
            pytest.param('5', '5', id='an-integer-on-one-line'),
            pytest.param('{expression: 1e-5}', '1e-05', id='an-exponent-under-its-key'),
        ],
    )
    def test_a_file_writes_one_as_a_number(self, entry, expression):
        """``big_m: 1e6`` loaded because YAML gave the text, and ``big_m: 5`` was refused (#1161)."""
        spec = to_spec(f'expressions:\n  big_m: {entry}\n')
        assert spec.expressions['big_m'].expression == expression
        assert to_spec(spec.to_yaml()) == spec, 'the file written back out is the same spec'

    @pytest.mark.parametrize('number', ['1e999', '-1e999', '.inf', '.nan'])
    def test_one_that_is_not_finite_is_refused(self, number):
        """As text it would be the name ``inf``, which a parameter may have (#1161)."""
        with pytest.raises(SchemaError, match='an expression takes only finite numbers'):
            to_spec(
                f'parameters: {{inf: {{dims: []}}, nan: {{dims: []}}}}\nexpressions:\n  e: {{expression: {number}}}\n'
            )

    def test_a_boolean_is_still_not_an_expression(self):
        """`true` is not arithmetic, and an error naming the type reads better than one naming `'True'`."""
        with pytest.raises(SchemaError, match='valid string'):
            _spec(**{'expressions.always': {'expression': True}})


class TestAnEntryIsNamed:
    """An entry's key must be a name the expression grammar could write.

    Nothing checked it, so `parameters: {'': {...}}` loaded, and a piecewise
    entry naming it as its mask had the mask silently dropped —
    `if mask:` in the expansion read a declared parameter as "this entry
    masks nothing", and the weights came out unmasked. Every unwritable name
    has the same shape: an entry no expression can reach, in a language
    whose promise is that the file decides.
    """

    SECTIONS = (
        'dimensions',
        'parameters',
        'variables',
        'expressions',
        'macros',
        'constraints',
        'piecewise',
        'sos',
    )

    ENTRIES: ClassVar[dict[str, Any]] = {
        'dimensions': {'dtype': 'str'},
        'parameters': {'dims': ['g']},
        'variables': {'dims': ['g']},
        'expressions': {'expression': 'c'},
        'macros': {'args': ['x'], 'template': 'x * 2'},
        'constraints': {'dims': ['g'], 'expression': 'p <= c'},
        'piecewise': {'along': 'g', 'dims': [], 'links': {'p': ['p', 'c'], 'q': ['q', 'c']}, 'method': 'convex'},
        'sos': {'variable': 'p', 'along': 'g', 'type': 1},
    }

    def _named(self, section: str, name: str) -> dict[str, Any]:
        model = copy.deepcopy(SMALL_MODEL)
        model.setdefault(section, {})[name] = self.ENTRIES[section]
        return model

    @pytest.mark.parametrize(
        'name',
        [
            pytest.param('', id='empty'),
            pytest.param(' ', id='a-space'),
            pytest.param('a b', id='two-words'),
            pytest.param('1x', id='leading-digit'),
            pytest.param('a-b', id='a-hyphen'),
            pytest.param('a.b', id='a-dot'),
            pytest.param(' x', id='a-leading-space'),
            pytest.param('(x)', id='a-name-in-brackets'),
        ],
    )
    @pytest.mark.parametrize('section', SECTIONS)
    def test_a_name_no_expression_could_write_is_refused(self, section: str, name: str):
        with pytest.raises(LanguageError, match='is not a name'):
            to_spec(self._named(section, name))

    def test_the_rule_for_a_name_says_the_digits_0_to_9(self):
        """The refusal said "letters, digits or underscores", yet an Arabic-Indic digit is one and is refused."""
        message = _refusal(self._named('parameters', 'cost\u0663'))
        assert 'then use only those letters, the digits 0 to 9 or underscores' in message, 'the rule is exact'

    def test_a_name_with_the_digits_0_to_9_loads(self):
        assert 'cost3x' in to_spec(self._named('parameters', 'cost3x')).parameters

    @pytest.mark.parametrize('name', ['and', 'OR', 'Not', 'true', 'False'])
    @pytest.mark.parametrize('section', SECTIONS)
    def test_a_word_of_the_language_is_no_name(self, section: str, name: str):
        """An entry named `true` or `false` loaded, and a read of it was the literal (#1054).

        With a `bool` parameter `true`, `where: NOT true` left its variable
        with no row. An entry named `and`, `or` or `not` loaded and no where
        string could read it.
        """
        message = _refusal(self._named(section, name))
        assert f'{section}: {name!r} is not a name.' in message, 'the section and the name the file wrote'
        assert 'It may not be one of AND, OR, NOT, True and False' in message, 'and the rule the name breaks'

    @pytest.mark.parametrize(
        ('patch', 'refused'),
        [
            pytest.param({'macros': {'m': {'args': ['not'], 'template': 'not * 2'}}}, "formal 'not'", id='a-formal'),
            pytest.param(
                {'macros': {'m': {'args': ['x'], 'kwargs': ['true'], 'template': 'x * true'}}},
                "formal 'true'",
                id='a-keyword-formal',
            ),
            pytest.param(
                {'macros': {'m': {'args': ['x-y'], 'template': 'x-y'}}}, "formal 'x-y'", id='a-formal-of-two-names'
            ),
            pytest.param({'mappings': {'g': {'true': {'dim': 'h'}}}}, "Mapping 'g[true]': 'true'", id='a-mapping'),
            pytest.param(
                {'mappings': {'g': {'to bus': {'dim': 'h'}}}},
                "Mapping 'g[to bus]': 'to bus'",
                id='a-mapping-of-two-words',
            ),
        ],
    )
    def test_a_formal_and_a_mapping_are_names_too(self, patch, refused):
        """A macro's formal and a mapping are written into an expression as an entry's name is.

        Neither was held to anything, so a formal `x-y` loaded and no call
        could bind it, since its template reads `x - y`.
        """
        message = _refusal(**patch)
        assert f'{refused} is not a name.' in message, 'what was named, and how the file wrote it'
        assert 'Start it with a letter (a to z, either case) or an underscore' in message, 'and what to write instead'

    @pytest.mark.parametrize('name', ['android', 'not_before', 'x_or_y', 'true_flag', 'inflow', 'Inf', 'falsetto'])
    def test_a_name_that_only_contains_a_word_loads(self, name: str):
        assert name in to_spec(self._named('parameters', name)).parameters

    def test_the_message_names_the_rewrite(self):
        model = copy.deepcopy(SMALL_MODEL)
        model['parameters']['a b'] = {'dims': ['g']}
        message = _refusal(model)
        assert "'a b'" in message, 'the offending name is quoted'
        assert 'or an underscore' in message, 'the message says what a name may be, not only that this is not one'

    def test_an_ordinary_name_still_loads(self):
        assert 'headroom_2' in _spec(**{'parameters.headroom_2': {'dims': ['g']}}).parameters


@pytest.mark.parametrize(
    'patch',
    [
        pytest.param({'constraints.balance.expression': ' + '.join(['p'] * 400) + ' >= load'}, id='a-constraint'),
        pytest.param({'objective.expression': ' + '.join(['sum(p)'] * 400)}, id='the-objective'),
        pytest.param({'variables.p.where': ' AND '.join(['p_max > 0'] * 400)}, id='a-where-string'),
    ],
)
def test_an_expression_too_deep_to_walk_fails_as_a_language_error(patch):
    """`to_spec` documents `Raises: LanguageError`, and these raised `RecursionError` — the interpreter's stack, not the language's refusal.

    A 400-term sum is a model a generator writes, not a pathological input, so
    what a reader got for it was a traceback through `expansion._descend` with
    nothing naming the file, the entry, or what to write instead.
    """
    with pytest.raises(LanguageError, match='past the 100 levels'):
        to_spec(varied(DISPATCH_MODEL, **patch))


def _chain(n: int, *, deepest_first: bool) -> dict[str, str]:
    """*n* named expressions, each reading the one before; the body of `e{n-1}` resolves `2n - 1` deep with every entry written in."""
    entries = {'e0': 'load'} | {f'e{i}': f'e{i - 1} + 1' for i in range(1, n)}
    return dict(reversed(list(entries.items()))) if deepest_first else entries


@pytest.mark.parametrize('deepest_first', [True, False], ids=['declared-deepest-first', 'declared-deepest-last'])
def test_a_chain_of_named_expressions_is_held_to_the_resolved_depth_and_costs_no_stack(deepest_first):
    """A chain of entries recursed once per entry, so a long one raised `RecursionError`, or the parser's refusal about a tree that was not deep.

    Where the interpreter's stack ran out decided the message: a chain of 120
    declared deepest first was a `RecursionError` out of `to_spec`, and one
    whose parse was the deepest frame was refused as nesting past the 100
    levels a text may, which the text did not. The entries are now resolved
    in an order that reads each one's dependencies first, from a worklist,
    and the resolved tree is held to one depth however it was written.
    """
    chain = _chain(150, deepest_first=deepest_first)
    constraint = {'dims': ['snapshot'], 'expression': 'sum(p, over=generator) <= e149'}
    spec = to_spec(varied(DISPATCH_MODEL, expressions=chain, **{'constraints.c': constraint}))
    to_markdown(spec.program and spec)

    with pytest.raises(LanguageError, match='nests 301 levels deep, with its named expressions written in') as caught:
        to_spec(varied(DISPATCH_MODEL, expressions=_chain(151, deepest_first=deepest_first)))
    assert 'the limit is 300' in str(caught.value)
    assert "Named expression 'e150'" in str(caught.value), 'refused at the first entry past the depth, by name'

    with pytest.raises(LanguageError, match='the limit is 300'):
        to_spec(varied(DISPATCH_MODEL, expressions=_chain(400, deepest_first=deepest_first)))


def test_a_name_may_open_with_an_underscore():
    """`expressions.md` said a name opens with a letter while the schema and the grammar both admitted `_`, so the page refused what the language accepts."""
    spec = to_spec(
        varied(DISPATCH_MODEL, **{'parameters._reserve': {'dims': ['generator']}, 'variables.p.where': '_reserve > 0'})
    )

    assert '_reserve' in spec.parameters, 'a leading underscore is a name, as NAME and the schema both say'


def test_each_entry_is_resolved_once_however_many_readers(monkeypatch):
    """Loading, lowering and typesetting a model resolve each expression and where string once.

    Every reader after validation — the dim rules, the typesetter — used to
    parse, expand and resolve the entry's text again, so one constraint
    was resolved four times per load and the trees the readers walked were
    built apart from the one the language checked (#401). They read the
    program lowering built now. A curve's links were resolved again for its
    rules at load and again when printed.
    """
    from mathspec import _lowering as lowering
    from mathspec import _resolution as resolution

    seen: list[tuple[str, str]] = []

    def recorded(door):
        def record(*args, **kwargs):
            seen.append((door.__name__, args[2]))
            return door(*args, **kwargs)

        return record

    doors = (resolution.resolve_expression, resolution.resolve_constraint_text, resolution.resolve_condition_text)
    for module in (lowering, resolution):
        for door in doors:
            monkeypatch.setattr(module, door.__name__, recorded(door))

    spec = to_spec(
        varied(
            DISPATCH_MODEL,
            **{
                'variables.p.where': 'p_max > 0',
                'expressions.headroom': {
                    'dims': ['snapshot', 'generator'],
                    'cases': {'opening': {'when': 'position(snapshot) == 0', 'expression': 'p_max'}},
                    'otherwise': 'p_max - p',
                },
                'constraints.spare': {'dims': ['snapshot', 'generator'], 'expression': 'p <= headroom'},
                'dimensions.bp': {'dtype': 'int', 'ordered': True},
                'parameters.bp_x': {'dims': ['generator', 'bp'], 'missing': 'absent'},
                'parameters.bp_y': {'dims': ['generator', 'bp'], 'missing': 'absent'},
                'variables.op_cost': {'dims': ['snapshot', 'generator'], 'bounds': {'lower': 0}},
                'piecewise.curve': {
                    'along': 'bp',
                    'dims': ['snapshot', 'generator'],
                    'links': {'p': ['p', 'bp_x'], 'op_cost': ['op_cost', 'bp_y']},
                },
            },
        )
    )
    _ = spec.program
    to_markdown(spec)

    assert sorted(seen) == [
        ('resolve_condition_text', "Assumption 'curve_complete'"),
        ('resolve_condition_text', "Assumption 'curve_complete', where"),
        ('resolve_condition_text', "Constraint 'balance'"),
        ('resolve_condition_text', "Constraint 'spare'"),
        ('resolve_condition_text', "Named expression 'headroom', case 'opening'"),
        ('resolve_condition_text', "Variable 'op_cost'"),
        ('resolve_condition_text', "Variable 'p'"),
        ('resolve_condition_text', "piecewise 'curve' where"),
        ('resolve_constraint_text', "Constraint 'balance'"),
        ('resolve_constraint_text', "Constraint 'spare'"),
        ('resolve_expression', "Named expression 'headroom', case 'opening'"),
        ('resolve_expression', "Named expression 'headroom', otherwise"),
        ('resolve_expression', 'The objective'),
        ('resolve_expression', "Variable 'p' bounds.upper"),
        ('resolve_expression', "piecewise 'curve' link 'op_cost'"),
        ('resolve_expression', "piecewise 'curve' link 'p'"),
    ], 'every expression and condition position once, under the context validation reads it in, and nothing after'


@pytest.mark.parametrize(
    'constraints',
    [
        pytest.param({}, id='an-entry-nothing-reads'),
        pytest.param({'c': {'dims': ['g'], 'expression': 'p <= bad'}}, id='an-entry-a-constraint-reads'),
    ],
)
def test_a_plain_entry_that_breaks_a_dim_rule_is_refused_at_load_under_its_own_name(constraints):
    """An entry nothing read loaded and failed only when printed, and one a constraint read was
    refused under the constraint's name. Resolution checks each node as it builds the entry's
    body, so the fault is the entry's, wherever it is read."""
    model = varied(SMALL_MODEL, expressions={'bad': {'expression': 'sum(k, over=g)'}}, constraints=constraints)
    with pytest.raises(DimensionError, match=r"(?m)^Named expression 'bad': sum\(over=g\)"):
        to_spec(model)


@pytest.mark.parametrize(
    'upper',
    [
        pytest.param({}, id='omitted'),
        pytest.param({'upper': None}, id='null'),
    ],
)
def test_an_open_bound_is_null_in_the_file_and_in_the_program(upper):
    """`upper: null` was refused, though every other field a file may leave open takes `null`."""
    spec = to_spec(varied(DISPATCH_MODEL, **{'variables.p.bounds': {'lower': 0, **upper}}))
    assert spec.variables['p'].bounds.upper is None
    assert spec.program.variables['p'].upper is None, 'the program says the side is open rather than infinite'
    assert spec.to_dict()['variables']['p']['bounds'] == {'lower': 0}, 'an open bound is not written back out'


@pytest.mark.parametrize(
    ('written', 'node', 'dims'),
    [
        pytest.param(4, 'Constant', (), id='a-number'),
        pytest.param('c', 'ParameterReference', ('g',), id='a-parameter'),
        pytest.param('at(ch, by=g[h])', 'Join', ('g',), id='a-parameter-looked-up-through-a-mapping'),
        pytest.param('at(cht, by=g[h])', 'Join', ('g', 't'), id='a-lookup-that-keeps-a-dimension-of-the-variable'),
    ],
)
def test_a_bound_is_a_number_a_parameter_or_a_lookup_of_one(written, node, dims):
    """`upper: "at(ch, by=g[h])"` was refused as an expression, so a bound per member had to be precomputed per unit."""
    model = varied(
        SMALL_MODEL,
        **{
            'dimensions.t': {},
            'parameters.ch': {'dims': ['h']},
            'parameters.cht': {'dims': ['h', 't']},
            'variables.p': {'dims': ['g', 't'], 'bounds': {'lower': 0, 'upper': written}},
        },
    )
    upper = to_spec(model).program.variables['p'].upper
    assert type(upper).__name__ == node
    assert upper.dims == dims, 'a bound spans the variable dims it is read over, and no other'


def test_a_bound_and_a_missing_value_take_an_exponent_with_no_dot():
    """``lower: 1e-5`` was refused as an expression, since YAML 1.1 reads it as text (#1161)."""
    spec = to_spec(
        'dimensions: {g: {}}\n'
        'parameters: {c: {dims: [g], missing: 1e6}}\n'
        'variables: {x: {dims: [g], where: "c > 0", bounds: {lower: 1e-5, upper: 1.5E6}, missing: 1e-3}}\n'
    )
    x = spec.variables['x']
    assert (x.bounds.lower, x.bounds.upper, x.missing) == (1e-5, 1.5e6, 1e-3)
    assert spec.parameters['c'].missing == 1e6
    assert to_spec(spec.to_yaml()) == spec, 'the file written back out is the same spec'


@pytest.mark.parametrize(
    ('side', 'value'),
    [
        pytest.param('upper', float('inf'), id='the-infinity-that-opens-the-upper-side'),
        pytest.param('lower', float('-inf'), id='the-infinity-that-opens-the-lower-side'),
        pytest.param('lower', float('inf'), id='a-lower-bound-no-value-meets'),
        pytest.param('upper', float('-inf'), id='an-upper-bound-no-value-meets'),
    ],
)
def test_an_infinite_bound_is_refused_with_the_null_that_opens_a_side(side, value):
    """An infinity is either the open side, which is `null`, or a bound no value meets.

    A lone `lower: .inf` loaded: only two literal bounds that cross were refused.
    """
    message = _refusal(DISPATCH_MODEL, **{f'variables.p.bounds.{side}': value})
    assert f'bounds.{side} is {value}.' in message
    assert f'{side}: null' in message, 'the refusal names the spelling of an open side'


@pytest.mark.parametrize(
    ('dtype', 'written', 'read'),
    [
        pytest.param('float', None, 'refused', id='left-out-is-refused'),
        pytest.param('float', 'absent', 'absent', id='absent'),
        pytest.param('str', 'absent', 'absent', id='absent-on-a-label'),
        pytest.param('float', 1, 1, id='a-number'),
        pytest.param('int', 2, 2, id='an-integer'),
        pytest.param('bool', True, True, id='a-flag'),
    ],
)
def test_a_parameter_says_what_a_missing_row_means(dtype, written, read):
    declared = {'dims': ['g'], 'dtype': dtype} | ({} if written is None else {'missing': written})
    spec = to_spec(varied(SMALL_MODEL, **{'parameters.c': declared}))
    assert spec.program.parameters['c'].missing == read


@pytest.mark.parametrize(
    ('spelling', 'fragment'),
    [
        pytest.param('.inf', 'missing is inf, and a parameter has no infinite value. Write absent', id='dot-inf'),
        pytest.param('-.inf', 'missing is -inf, and a parameter has no infinite value', id='minus-dot-inf'),
        pytest.param('1.0e+999', 'missing is inf, and a parameter has no infinite value', id='past-the-largest-float'),
        pytest.param('inf', 'missing is inf, and a parameter has no infinite value. Write absent', id='the-string'),
        pytest.param('{by: "g[h]", fill: {north: .inf}}', 'fill.north: missing is inf', id='in-a-fill'),
    ],
)
def test_an_infinite_missing_is_refused_with_absent(spelling, fragment):
    """A spec has no infinity, so a missing row with no limit is `absent` (#863)."""
    text = f'dimensions: {{g: {{}}, h: {{one_of: [north]}}}}\nmappings: {{g: {{h: {{dim: h}}}}}}\nparameters: {{c: {{dims: [g], missing: {spelling}}}}}'
    with pytest.raises(LanguageError) as caught:
        to_spec(parse_yaml(text))
    assert fragment in str(caught.value)


@pytest.mark.parametrize(
    ('patch', 'fragment'),
    [
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'expression': 'p <= inf'}},
            'The language has no infinite value, so a side with no limit has no row',
            id='in-an-expression',
        ),
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'expression': 'p <= c', 'where': 'c < inf'}},
            'The language has no infinite value, so a side with no limit has no row',
            id='in-a-where',
        ),
        pytest.param(
            {'variables.p.bounds': {'upper': 'inf'}},
            'bounds.upper: inf is no number, and no parameter is named inf. The language has no infinite value. '
            'For an open side, write upper: null',
            id='an-upper-bound',
        ),
        pytest.param(
            {'variables.p.bounds': {'lower': '-inf'}},
            'For an open side, write lower: null',
            id='a-lower-bound',
        ),
    ],
)
def test_an_undeclared_inf_is_refused_with_the_rewrite(patch, fragment):
    """`inf` is a name now, and an undeclared one was refused as a typo, or as no number in a bound (#863)."""
    assert fragment in _refusal(**patch)


def test_a_parameter_named_inf_is_a_bound():
    """`inf` is an ordinary name, so a declared parameter `inf` bounds a variable (#863)."""
    spec = to_spec(varied(SMALL_MODEL, **{'parameters.inf': {'dims': ['g']}, 'variables.p.bounds': {'upper': 'inf'}}))
    assert spec.program.variables['p'].upper is not None, 'the bound reads the parameter'


@pytest.mark.parametrize(
    ('dtype', 'written', 'fragment'),
    [
        pytest.param('float', None, 'missing: null on a parameter says nothing', id='null'),
        pytest.param(
            'float', 'zero', "missing is the string 'zero'. It takes refused, absent, or a value", id='a-word'
        ),
        pytest.param('float', '1', "missing is the string '1'", id='a-quoted-number'),
        pytest.param('float', float('nan'), 'missing is nan', id='nan'),
        pytest.param(
            'float', True, 'missing: true on a float parameter, which takes a number', id='a-flag-on-a-number'
        ),
        pytest.param('int', 1.5, 'missing: 1.5 on an int parameter, which takes an integer', id='a-fraction-on-an-int'),
        pytest.param(
            'int', float('inf'), 'missing is inf, and a parameter has no infinite value', id='an-infinity-on-an-int'
        ),
        pytest.param('bool', 1, 'missing: 1 on a bool parameter, which takes true or false', id='a-number-on-a-flag'),
        pytest.param('str', 1, 'A label has no value to fill', id='a-number-on-a-label'),
    ],
)
def test_a_parameter_missing_that_reads_nothing_is_refused(dtype, written, fragment):
    message = _refusal(**{'parameters.c': {'dims': ['g'], 'dtype': dtype, 'missing': written}})
    assert fragment in message


#: A curve under the ragged `where: x_bp`, both values tables declared `missing: 0`.
CURVE_UNDER_WHERE = Path(__file__).parent / 'expand' / 'curve-lp-points' / 'before.yaml'


@pytest.mark.parametrize(
    ('parameter', 'fragments'),
    [
        pytest.param(
            'x_bp',
            ("'x_bp' is declared dtype: float, and missing: refuses every missing row", 'Declare `missing: absent`'),
            id='the-mask',
        ),
        pytest.param(
            'y_bp',
            (
                "'y_bp' is refused where a row is missing, and it is a values parameter of",
                'Declare missing: absent, or a value of its dtype',
            ),
            id='a-table-the-mask-reads-beside',
        ),
    ],
)
@pytest.mark.parametrize(
    'declared',
    [
        pytest.param({'dims': ['bp']}, id='left-out'),
        pytest.param({'dims': ['bp'], 'missing': 'refused'}, id='refused-written'),
    ],
)
def test_a_values_table_under_a_ragged_where_is_not_refused(parameter, fragments, declared):
    """`where: x_bp` with `x_bp` declared `refused` loaded, and named a mask every breakpoint is in.

    `refused` says the table has a row at every breakpoint, so the curve never ran short of the dimension, and the
    refusal of a curve parameter read outside the curve suggested that reading. The mask itself is a bare name that
    is true at every breakpoint, so it is refused as a bare name before the curve is read.
    """
    message = _refusal(read_yaml(CURVE_UNDER_WHERE), **{f'parameters.{parameter}': declared})
    for fragment in fragments:
        assert fragment in message


@pytest.mark.parametrize(
    'patch',
    [
        pytest.param({'parameters.n': {'dims': ['g'], 'missing': 'absent'}}, id='a-float-under-absent'),
        pytest.param({'parameters.n': {'dims': ['g'], 'dtype': 'bool'}}, id='a-flag-reads-its-value'),
        pytest.param({'parameters.n': {'dims': ['g'], 'dtype': 'int', 'missing': 0}}, id='an-int-under-a-value'),
        pytest.param({'parameters.n': {'dims': ['g'], 'dtype': 'str', 'missing': 'absent'}}, id='a-label-under-absent'),
        pytest.param({'given.parameters.n': {'dims': ['g'], 'dtype': 'int'}}, id='a-given-int'),
        pytest.param({'parameters.n': {'dims': ['g'], 'dtype': 'int', 'where': 'flag'}}, id='a-masked-int'),
        pytest.param(
            {'parameters.n': {'dims': ['g'], 'dtype': 'int', 'missing': {'by': 'g[h]', 'fill': {'north': 0}}}},
            id='an-int-under-a-value-at-one-label',
        ),
    ],
)
def test_a_bare_parameter_whose_answer_needs_the_data_loads(patch):
    """The declaring file owns a given parameter's `missing:`, so this file cannot decide its rows."""
    spec = to_spec(varied(SMALL_MODEL, **patch, **_LABELS, **{'variables.p.where': 'n'}))
    assert spec.program.variables['p'].where is not None, 'the bare name stays a mask'


@pytest.mark.parametrize('dtype', ['int', 'float', 'str'])
def test_a_bare_parameter_refused_at_every_label_is_refused(dtype: str):
    """A `missing: {by: ...}` that reads `refused` at every label has a row at every coordinate, as `refused` does.

    The check compared `missing` with `refused`, which a mapping never equals, so the bare name loaded as a mask
    that drops nothing.
    """
    declared = {'dims': ['g'], 'dtype': dtype, 'missing': {'by': 'g[h]', 'fill': {'north': 'refused'}}}
    message = _refusal(**_LABELS, **{'parameters.n': declared, 'variables.p.where': 'n'})
    assert f"'n' is declared dtype: {dtype}, and missing: refuses every missing row" in message


#: A parameter over the pairs of `g` and `h` that a dimension with members lists, with a fill.
_MASKED = {
    'dimensions.pair': {'over': ['g', 'h'], 'missing': 'absent'},
    'parameters.w': {'dims': ['g', 'h'], 'where': 'pair[g, h]', 'missing': 1},
}


def test_a_parameter_mask_is_part_of_the_program():
    """A tool reads where a parameter has coordinates off the program, and the file writes the mask back."""
    spec = _spec(**_MASKED)
    assert spec.program.parameters['w'].where is not None, 'the mask reaches the program'
    assert spec.program.parameters['w'].where.names_read == {'pair'}, 'the mask reads the mapping and nothing else'
    assert spec.program.parameters['c'].where is None, 'a parameter with no `where:` has every coordinate'
    assert to_spec(spec.to_yaml()).program == spec.program, 'the mask survives a round trip through YAML'


@pytest.mark.parametrize(
    ('patch', 'fragment'),
    [
        pytest.param(
            {'parameters.c.where': 'p'},
            "Parameter 'c': its `where:` contains variable 'p', and a tool evaluates the `where:` of a parameter from the data alone",
            id='a-mask-that-reads-a-variable',
        ),
        pytest.param(
            {'parameters.c.where': 'on', 'conditions.on': 'p'},
            "Parameter 'c': its `where:` contains variable 'p'",
            id='a-mask-that-reads-a-variable-through-a-named-condition',
        ),
        pytest.param(
            {'parameters.c.where': 'c > 0'},
            "Parameter 'c': its `where:` contains 'c' itself",
            id='a-mask-that-reads-its-own-parameter',
        ),
        pytest.param(
            {'parameters.c.where': 'big', 'conditions.big': 'c > 0'},
            "Parameter 'c': its `where:` contains 'c' itself",
            id='a-mask-that-reads-its-own-parameter-through-a-named-condition',
        ),
        pytest.param(
            {'parameters.c.where': 'flag', 'parameters.flag.where': "g[h] == 'x'"},
            "Parameter 'c': its `where:` contains 'flag', which has a `where:` of its own. Test the condition in "
            "the `where:` of 'flag', or a mapping.",
            id='a-mask-that-reads-a-masked-parameter',
        ),
        pytest.param(
            {'parameters.c.where': 'flag', 'parameters.flag.where': 'c > 0'},
            "Parameter 'c': its `where:` contains 'flag', which has a `where:` of its own",
            id='two-masks-that-read-each-other',
        ),
        pytest.param(
            {'parameters.k.where': 'flag'},
            "Parameter 'k': where-parameter 'flag' reads dims ['g'] outside the declared dims []",
            id='a-mask-over-a-dimension-the-parameter-lacks',
        ),
    ],
)
def test_a_parameter_mask_that_nothing_can_evaluate_is_refused(patch, fragment):
    assert fragment in _refusal(**patch)


def test_a_masked_parameter_is_not_read_as_its_fill_outside_the_mask():
    """Outside its mask a parameter is absent, so a comparison on it is false there, whatever `missing:` says.

    The case check read every missing row as the value `missing:` names. At
    such a row `cost` reads 0, so neither `when:` holds and the two cases look
    apart. Outside the mask both comparisons are false, both negations true,
    and both cases claim the coordinate.
    """
    cases = {
        'low': {'when': 'NOT cost > -1', 'expression': 1},
        'high': {'when': 'NOT cost < 1', 'expression': 2},
    }
    patch = {
        'parameters.cost': {'dims': ['g', 'h'], 'missing': 0},
        'expressions.level': {'dims': ['g', 'h'], 'cases': cases, 'otherwise': 0},
    }
    assert _spec(**patch).program.expressions['level'] is not None, 'unmasked, a missing row reads 0 and no case holds'
    masked = {**patch, **_MASKED, 'parameters.cost': {**patch['parameters.cost'], 'where': 'pair[g, h]'}}
    assert "cases 'high' and 'low' both claim the value where cost has no row" in _refusal(**masked)


@pytest.mark.parametrize('fmt', FORMATS)
def test_the_legend_says_where_a_parameter_has_coordinates(fmt: FormatName):
    """The mask decides which rows of the data count, so a reader of the legend sees it beside the dims."""
    spec = _spec(**_MASKED, **{'variables.q.bounds': {'upper': 'w'}})
    row = next(line for line in typeset(spec, fmt).splitlines() if 'only where' in line)
    assert 'cal(A)' in row or 'mathcal{A}' in row, 'the legend row names the set of pairs the mask reads'
    assert row.index('only where') < row.index('where the data has no row'), 'the mask comes before the fill'


#: `c` reads a missing row by the label the mapping `h` gives its `g`.
_BY = {'by': 'g[h]', 'fill': {'north': 0, 'south': -1}, 'otherwise': 1}

#: The labels of `h`, which a `fill:` is checked against.
_LABELS = {'dimensions.h.one_of': ['north', 'south']}


@pytest.mark.parametrize(
    ('written', 'read'),
    [
        pytest.param(_BY, MissingBy('g', 'h', {'north': 0, 'south': -1}, 1), id='a-value-per-label'),
        pytest.param(
            {'by': 'g[h]', 'fill': {'north': 'absent'}},
            MissingBy('g', 'h', {'north': 'absent'}),
            id='otherwise-refused',
        ),
    ],
)
def test_a_parameter_reads_a_missing_row_by_a_mapping(written, read):
    spec = _spec(**_LABELS, **{'parameters.c.missing': written})
    assert spec.program.parameters['c'].missing == read
    assert to_spec(spec.to_yaml()) == spec, 'the mapping form writes back the file it read'


def test_a_parameter_reads_a_missing_row_by_one_of_several_mappings():
    """The column names which label a coordinate reads, so the dimension may have other mappings beside it."""
    spec = _spec(
        **{
            'dimensions.technology': {'dtype': 'str', 'one_of': ['solar', 'wind']},
            'mappings.g.technology': {'dim': 'technology'},
            'parameters.c.missing': {'by': 'g[technology]', 'fill': {'wind': 0}},
        }
    )
    assert spec.program.parameters['c'].missing == MissingBy('g', 'technology', {'wind': 0})
    assert to_spec(spec.to_yaml()) == spec, 'the column survives a round trip through YAML'


@pytest.mark.parametrize(
    ('patch', 'read'),
    [
        pytest.param(
            {
                'dimensions.b': {'one_of': ['x', 'y']},
                'dimensions.pair': {'over': ['g', 'b'], 'missing': 'absent'},
                'parameters.w': {'dims': ['pair'], 'missing': {'by': 'pair[b]', 'fill': {'x': 0}, 'otherwise': 1}},
            },
            MissingBy('pair', 'b', {'x': 0}, 1),
            id='a-member-of-a-dimension',
        ),
        pytest.param(
            {
                **_LABELS,
                'dimensions.h2': {'alias': 'h'},
                'parameters.w': {'dims': ['h2'], 'missing': {'by': 'h2[h]', 'fill': {'north': 0}, 'otherwise': 1}},
            },
            MissingBy('h2', 'h', {'north': 0}, 1),
            id='the-dimension-an-alias-names',
        ),
    ],
)
def test_a_parameter_reads_a_missing_row_by_a_member_or_an_aliased_dimension(patch, read):
    """`by:` takes the columns `at(..., by=)` takes, so a member and the dimension an alias names are two.

    `by:` looked up mappings alone and refused `pair[b]` as no column.
    """
    spec = _spec(**patch)
    assert spec.program.parameters['w'].missing == read
    for fmt in FORMATS:
        assert f'{read.by}[{read.column}]' in typeset(spec, fmt), f'the {fmt} legend names the column read'


def test_a_fill_label_is_checked_against_the_labels_an_alias_reads():
    """A value column over an alias holds labels of the dimension the alias names."""
    patch = {
        'dimensions.h.one_of': ['north', 'south'],
        'dimensions.zone': {'alias': 'h'},
        'mappings.g.zone': {'dim': 'zone'},
        'parameters.c.missing': {'by': 'g[zone]', 'fill': {'nort': 0}},
    }
    assert "fill: names 'nort', which is not a label of g[zone]. Did you mean 'north'?" in _refusal(**patch)


@pytest.mark.parametrize(
    ('patch', 'fragment'),
    [
        pytest.param(
            {'parameters.c.missing.by': 'g'},
            "Parameter 'c': missing: by: g names the dimension and none of its columns. Write by: g[<column>], "
            "with a column of 'g': ['h'].",
            id='a-bare-dimension',
        ),
        pytest.param(
            {'parameters.c.missing.by': 'g[hh]'},
            "Parameter 'c': missing: by: g[hh] names 'hh', which is no column of 'g'. Did you mean 'h'?",
            id='an-unknown-column',
        ),
        pytest.param(
            {'parameters.c.missing.by': 'g[g]'},
            "Parameter 'c': missing: by: g[g] names 'g', a key column of 'g': it holds the coordinate, not a label "
            "of it. Write by: g[<column>], with a column of 'g': ['h'].",
            id='a-key-column',
        ),
        pytest.param(
            {'parameters.c.missing.by': 'g[g, h]'},
            "Parameter 'c': missing: by: g[g, h] names 2 columns, and a missing row reads one label. Write by: "
            "g[<column>], with a column of 'g': ['h'].",
            id='several-columns',
        ),
        pytest.param(
            {'parameters.c.missing.by': 'g[h](h)'},
            "Parameter 'c': missing: by: 'g[h](h)' is not a dimension with its column in brackets. Write by: "
            '<dimension>[<column>].',
            id='not-a-column',
        ),
        pytest.param(
            {'dimensions.pair': {'over': ['g', 'h'], 'missing': 'refused'}, 'parameters.c.missing.by': 'pair[h]'},
            "names 'pair', which has no mapping, so it gives a coordinate no label. Declare one under mappings: pair:.",
            id='a-dimension-with-members-and-no-mapping',
        ),
        pytest.param(
            {'parameters.c.missing.by': 'kl[h]'},
            "names 'kl', which is no dimension with a column to read. Dimensions with members or mappings: g.",
            id='no-dimension',
        ),
        pytest.param(
            {'parameters.c.dims': ['h']},
            "names 'g', which is keyed by ['g'], and the parameter is not over them",
            id='key-off-the-frame',
        ),
        pytest.param(
            {'dimensions.h.one_of': ['north', 'sout']},
            "fill: names 'south', which is not a label of g[h]. Did you mean 'sout'?",
            id='label-off-one-of',
        ),
        pytest.param(
            {'dimensions.h.one_of': None},
            "Parameter 'c': missing: by: g[h] reads dimension 'h', which lists no labels, so fill: cannot be "
            "checked. Declare one_of on 'h'.",
            id='a-dimension-with-no-labels',
        ),
        pytest.param(
            {
                'dimensions.h.one_of': None,
                'dimensions.zone': {'alias': 'h'},
                'mappings.g.zone': {'dim': 'zone'},
                'parameters.c.missing.by': 'g[zone]',
            },
            "Parameter 'c': missing: by: g[zone] reads dimension 'zone', an alias of 'h', which lists no labels, so "
            "fill: cannot be checked. Declare one_of on 'h'.",
            id='an-alias-of-a-dimension-with-no-labels',
        ),
        pytest.param(
            {'dimensions.h': {'dtype': 'int'}},
            "Parameter 'c': missing: by: g[h] reads dimension 'h', of dtype int, and one_of takes only str labels, "
            'so fill: cannot be checked. Name a column over a str dimension that declares one_of.',
            id='a-dimension-of-dtype-int',
        ),
        pytest.param(
            {
                'dimensions.yr': {'dtype': 'int'},
                'dimensions.h': {'alias': 'yr'},
            },
            "Parameter 'c': missing: by: g[h] reads dimension 'h', an alias of 'yr', of dtype int, and one_of "
            'takes only str labels, so fill: cannot be checked. Name a column over a str dimension that declares one_of.',
            id='an-alias-of-a-dimension-of-dtype-int',
        ),
        pytest.param(
            {
                'dimensions.b': {'one_of': ['north', 'south']},
                'dimensions.pair': {'over': ['h', 'b'], 'missing': 'absent'},
                'mappings.g.pair': {'dim': 'pair'},
                'parameters.c.missing.by': 'g[pair]',
            },
            "Parameter 'c': missing: by: g[pair] reads dimension 'pair', whose label is a tuple of its members, "
            'and a tuple takes no one_of, so fill: cannot be checked. Name a column over a str dimension that '
            'declares one_of.',
            id='a-dimension-with-members',
        ),
        pytest.param({'parameters.c.missing.fill': {}}, 'fill: lists no label', id='empty-fill'),
        pytest.param({'parameters.c.missing.cases': {}}, "unknown key 'cases'", id='cases-is-not-fill'),
        pytest.param(
            {'parameters.c.missing.fill.north': True},
            'parameters.c: missing: true under fill: north on a float parameter, which takes a number. Write 1 or 0.',
            id='a-flag-on-a-number',
        ),
        pytest.param(
            {'parameters.c.dtype': 'int', 'parameters.c.missing.otherwise': 1.5},
            'parameters.c: missing: 1.5 under otherwise: on an int parameter, which takes an integer. Write one, or '
            'declare dtype: float.',
            id='a-fraction-otherwise-on-an-integer',
        ),
        pytest.param(
            {'parameters.c.dtype': 'str'},
            'parameters.c: missing: 0 under fill: north on a str parameter, which takes refused or absent. A label '
            'has no value to fill.',
            id='a-value-at-a-label-on-a-label',
        ),
        pytest.param({'parameters.c.missing.otherwise': 'zero'}, "missing is the string 'zero'", id='a-word'),
        pytest.param(
            {'parameters.c.missing.fill.north': None},
            'parameters.c.missing.fill.north: fill: null at a label says nothing. Write absent for a row that is not '
            'there, refused for a row the data must have, or delete the label to take the reading of otherwise:.',
            id='null-at-a-label',
        ),
        pytest.param(
            {'parameters.c.missing.otherwise': None},
            'parameters.c.missing.otherwise: missing: null on a parameter says nothing. Write absent for a row that '
            'is not there, or leave the key out for refused.',
            id='null-otherwise',
        ),
    ],
)
def test_a_missing_by_that_gives_no_reading_is_refused(patch, fragment):
    message = _refusal(**{**_LABELS, 'parameters.c.missing': copy.deepcopy(_BY), **patch})
    assert fragment in message


@pytest.mark.parametrize(
    ('missing', 'source', 'which'),
    [
        pytest.param(_BY, 'fill: north', 'the reading', id='a-label'),
        pytest.param(
            {'by': 'g[h]', 'fill': {'north': 0, 'south': 0}, 'otherwise': 1},
            'fill: north and fill: south',
            'each reading',
            id='two-labels',
        ),
        pytest.param({'by': 'g[h]', 'fill': {'north': 1}, 'otherwise': 0}, 'otherwise:', 'the reading', id='otherwise'),
        pytest.param(
            {'by': 'g[h]', 'fill': {'north': 0}, 'otherwise': 0},
            'fill: north and otherwise:',
            'each reading',
            id='a-label-and-otherwise',
        ),
    ],
)
def test_a_divisor_that_a_fill_reads_as_zero_is_refused(missing, source, which):
    """A label filled with 0 makes the divisor 0 at a missing row of that label, as `missing: 0` does.

    The message said `c` is declared `missing: 0` and suggested another plain `missing:`, though the 0 came from
    one reading among several.
    """
    patch = {'constraints.cap': {'dims': ['g'], 'expression': 'p / c <= 1'}}
    message = _refusal(**{**_LABELS, 'parameters.c.missing': missing, **patch})
    assert (
        f"Constraint 'cap': the divisor contains 'c', whose missing: reads 0 under {source}, so a missing row of 'c' "
        f'there makes the divisor 0. Change {which} to refused, absent, or a value other than 0, or guard the '
        f'quotient with a where such as "c > 0".'
    ) in message


@pytest.mark.parametrize(
    ('missing', 'keys', 'which'),
    [
        pytest.param({'by': 'bp[kind]', 'fill': {'end': 0}}, 'otherwise:', 'that key', id='otherwise-left-out'),
        pytest.param(
            {'by': 'bp[kind]', 'fill': {'end': 'refused'}, 'otherwise': 'refused'},
            'fill: end and otherwise:',
            'each of them',
            id='a-label-and-otherwise',
        ),
    ],
)
def test_a_values_table_refused_at_some_label_under_a_ragged_where_is_refused(missing, keys, which):
    """`otherwise:` left out reads `refused`, which a ragged `where:` contradicts at that label as a plain `refused` does.

    The message suggested `missing: absent` or a value, a plain `missing:` that drops the reading per label, and named
    no key that reads `refused`.
    """
    patch = {
        'dimensions.kind': {'one_of': ['end']},
        'mappings.bp.kind': {'dim': 'kind'},
        'parameters.y_bp.missing': missing,
    }
    assert (
        f"parameter 'y_bp' reads a missing row as refused under {keys}, and it is a values parameter of piecewise "
        f"'curve' under where: 'x_bp', which sets where each curve ends. Write absent, or a value of its dtype, under "
        f'{which}.'
    ) in _refusal(read_yaml(CURVE_UNDER_WHERE), **patch)


_NOT_ABOVE_NOR_BELOW = {
    'expressions.level': {
        'dims': ['g'],
        'cases': {'low': {'when': 'NOT c > -1', 'expression': 1}, 'high': {'when': 'NOT c < 1', 'expression': 2}},
        'otherwise': 0,
    }
}


@pytest.mark.parametrize(
    'missing',
    [
        pytest.param(_BY, id='a-value-per-label'),
        pytest.param({'by': 'g[h]', 'fill': {'north': 2}, 'otherwise': 1}, id='a-value-at-a-label-and-otherwise'),
        pytest.param({'by': 'g[h]', 'fill': {'north': 2}}, id='refused-otherwise'),
    ],
)
def test_cases_apart_under_every_reading_of_a_missing_row_load(missing):
    """A missing row of a `missing: {by: ...}` parameter reads as each of its readings, not as no row.

    The case check read the row as no value, which satisfies both `NOT` cases, so it refused cases that no
    reading lets both claim.
    """
    _spec(**_LABELS, **_NOT_ABOVE_NOR_BELOW, **{'parameters.c.missing': missing})


_UP = {
    'dimensions': {'kind': {'one_of': ['x', 'y']}, 'tech': {}},
    'mappings': {'tech': {'kind': {'dim': 'kind'}, 'parent': {'dim': 'tech'}}},
    'variables': {'p': {'dims': ['tech']}},
    'constraints': {'c': {'dims': ['tech'], 'expression': 'p >= e'}},
}


def _up(fill: dict[str, Any], otherwise: Any, a: str, b: str) -> dict[str, Any]:
    """`_UP` with `cap` read per label of `tech[kind]`, and cases `a` and `b` over `tech`."""
    cases = {'a': {'when': a, 'expression': 1}, 'b': {'when': b, 'expression': 2}}
    return varied(
        _UP,
        **{
            'parameters.cap': {
                'dims': ['tech'],
                'missing': {'by': 'tech[kind]', 'fill': fill, 'otherwise': otherwise},
            },
            'expressions.e': {'dims': ['tech'], 'cases': cases, 'otherwise': 0},
        },
    )


@pytest.mark.parametrize(
    ('fill', 'otherwise', 'a', 'b', 'witness'),
    [
        pytest.param(
            {'x': 0},
            1,
            'not cap and cap == 0',
            'at(not cap and cap == 1, by=tech[parent])',
            'cap has no row and reads 0.0, cap through tech[parent] has no row and reads 1.0',
            id='two-values',
        ),
        pytest.param(
            {'x': 0},
            'absent',
            'not cap and not cap == 0 and not cap > 0 and not cap < 0',
            'at(not cap and cap == 0, by=tech[parent])',
            'cap has no row, cap through tech[parent] has no row and reads 0.0',
            id='absent-and-a-value',
        ),
        pytest.param(
            {'x': 'refused'},
            'absent',
            'not cap and not cap > 0 and not cap < 0',
            'at(not cap and not cap > 0 and not cap < 0, by=tech[parent])',
            'cap has no row, cap through tech[parent] has no row',
            id='refused-and-absent',
        ),
        pytest.param(
            {'x': 0},
            1,
            'at(not cap and cap == 0, by=tech[parent])',
            'at(at(not cap and cap == 1, by=tech[parent]), by=tech[parent])',
            'cap through tech[parent] has no row and reads 0.0, cap through tech[parent] through tech[parent] has no row '
            'and reads 1.0',
            id='a-parent-and-its-parent',
        ),
    ],
)
def test_cases_that_a_reading_at_another_coordinate_lets_both_claim_are_refused(fill, otherwise, a, b, witness):
    """`at(..., by=tech[parent])` reads `cap` at the parent, whose label may give another reading than this row's.

    The case check chose one reading per parameter for every read of it, so it never read this row under the reading
    of one label and its parent under that of the other, and both cases loaded though both claim such a `tech`. Its
    witness named no reading.
    """
    with pytest.raises(LanguageError) as caught:
        to_spec(_up(fill, otherwise, a, b))
    assert f"cases 'a' and 'b' both claim the value where {witness}." in str(caught.value)


@pytest.mark.parametrize(
    ('a', 'b'),
    [
        pytest.param(
            'at(not cap and cap == 0, by=tech[parent])', 'at(not cap and cap == 1, by=tech[parent])', id='one-parent'
        ),
        pytest.param(
            'at(not cap, by=tech[parent]) and at(cap == 0, by=tech[parent])',
            'at(not cap, by=tech[parent]) and at(cap == 1, by=tech[parent])',
            id='one-parent-read-twice',
        ),
    ],
)
def test_cases_apart_at_one_other_coordinate_load(a, b):
    """Two reads through the same rows reach one coordinate, which has one label and so one reading."""
    to_spec(_up({'x': 0}, 1, a, b))


def test_cases_apart_under_readings_of_several_parameters_load():
    """A missing row of each parameter reads as each of its readings, which adds to the regions and does not multiply.

    The budget counted every region once for each combination of the readings of `p_nom_max`, `p_nom_min` and
    `cost`, 9216 in all, and refused the pair, which the readings cannot make overlap.
    """
    by = 'gen[carrier]'
    parameters = {
        'p_nom_max': {'by': by, 'fill': {'solar': 100, 'wind': 200, 'gas': 'absent'}, 'otherwise': 0},
        'p_nom_min': {'by': by, 'fill': {'solar': 0, 'wind': 0}, 'otherwise': 'absent'},
        'cost': {'by': by, 'fill': {'solar': 0, 'wind': 0, 'gas': 50}},
    }
    cases = {
        'a': {'when': 'p_nom_max > 0 and p_nom_max < 1000 and p_nom_min > 0 and cost < 10', 'expression': 1},
        'b': {'when': 'p_nom_max > 0 and p_nom_min > 0 and p_nom_min < 5 and cost >= 10', 'expression': 2},
    }
    to_spec(
        {
            'dimensions': {'carrier': {'one_of': ['solar', 'wind', 'gas', 'hydro']}, 'gen': {}},
            'mappings': {'gen': {'carrier': {'dim': 'carrier'}}},
            'parameters': {name: {'dims': ['gen'], 'missing': missing} for name, missing in parameters.items()},
            'expressions': {'e': {'dims': ['gen'], 'cases': cases, 'otherwise': 0}},
        }
    )


def test_a_reading_on_a_literal_and_a_reading_past_it_are_told_apart():
    """A reading equal to a literal compares unlike one past it, so the two readings need a cell each.

    With 0 and 0.5 in one cell, the check read the row as 0 only, where `cap > 0` fails, and missed 0.5, where both
    cases hold.
    """
    with pytest.raises(LanguageError) as caught:
        to_spec(_up({'x': 0}, 0.5, 'not cap and cap > 0', 'not cap and cap < 1'))
    assert "cases 'a' and 'b' both claim the value where cap has no row and reads 0.5." in str(caught.value)


@pytest.mark.parametrize(
    ('fill', 'otherwise'),
    [pytest.param({'x': 0}, 1, id='per-label'), pytest.param(None, 0, id='plain')],
)
def test_cases_over_the_budget_without_the_readings_get_the_plain_message(fill, otherwise):
    """Where the pair is over the budget with one cell per missing row, the readings are not why, and go unnamed."""
    names = ['q0', 'q1', 'q2', 'q3']
    when = ' and '.join(f'{n} != {v}' for n in names for v in range(5))
    cases = {
        'a': {'when': f'{when} and cap > 0.5', 'expression': 1},
        'b': {'when': f'{when} and cap < 0.5', 'expression': 2},
    }
    missing = otherwise if fill is None else {'by': 'tech[kind]', 'fill': fill, 'otherwise': otherwise}
    message = _refusal(
        _UP,
        **{
            'parameters': {**{n: {'dims': ['tech']} for n in names}, 'cap': {'dims': ['tech'], 'missing': missing}},
            'expressions.e': {'dims': ['tech'], 'cases': cases, 'otherwise': 0},
        },
    )
    assert f'exceeds the budget of {CELL_BUDGET}. Split this into fewer, wider cases' in message, 'the plain message'


def test_cases_with_more_regions_than_the_budget_under_the_readings_are_refused():
    """The readings of a missing row alone put the pair over the budget, so the message names the parameters.

    The budget counted the regions once, and the check then ran through them once per combination of readings, so a
    pair over the budget loaded after a long check, and three parameters with 30 labels each ran for minutes.
    """
    labels = [f'l{i}' for i in range(7)]
    names = ['p1', 'p2', 'p3']
    cases = {
        'a': {'when': ' and '.join(f'{n} > 0.5 and {n} < 1.5 and {n} != 4.5' for n in names), 'expression': 1},
        'b': {
            'when': ' and '.join(f'{n} > 2.5 and {n} < 3.5 and {n} != 5.5 and {n} != 7.5' for n in names),
            'expression': 2,
        },
    }
    missing = {'by': 'tech[kind]', 'fill': {label: i for i, label in enumerate(labels[:-1])}, 'otherwise': 6}
    message = _refusal(
        _UP,
        **{
            'dimensions.kind.one_of': labels,
            'parameters': {n: {'dims': ['tech'], 'missing': missing} for n in names},
            'expressions.e': {'dims': ['tech'], 'cases': cases, 'otherwise': 0},
        },
    )
    assert (
        f"10648 regions to check exceeds the budget of {CELL_BUDGET}, because a missing row of 'p1', 'p2' and 'p3' "
        f'reads as one of several values. Give fewer distinct values under fill: and otherwise:, or split the cases '
        f'by the label that sets the value.'
    ) in message


def test_a_budget_message_names_a_parameter_read_at_two_coordinates_once():
    """The message named `cap` and `cap through tech[parent]`, a parameter twice and in the form of a path."""
    labels = [f'l{i}' for i in range(8)]
    unequal = ' and '.join(f'cap != {i}.5' for i in range(12))
    a = f'at({unequal}, by=tech[parent]) and {unequal} and q > 0'
    b = f'at({unequal} and cap > 100, by=tech[parent]) and {unequal} and cap > 100 and q < 0'
    spec = varied(
        _up({label: i for i, label in enumerate(labels[:-1])}, 7, a, b),
        **{'dimensions.kind.one_of': labels, 'parameters.q': {'dims': ['tech']}},
    )
    message = _refusal(spec)
    assert "because a missing row of 'cap' reads as one of several values" in message


def test_cases_that_an_absent_reading_lets_both_claim_are_refused():
    """A label read as `absent` leaves the row with no value, which satisfies both `NOT` cases."""
    missing = {'by': 'g[h]', 'fill': {'north': 0, 'south': 'absent'}, 'otherwise': 1}
    message = _refusal(**_LABELS, **_NOT_ABOVE_NOR_BELOW, **{'parameters.c.missing': missing})
    assert "cases 'high' and 'low' both claim the value where c has no row" in message


@pytest.mark.parametrize('fmt', FORMATS)
def test_the_legend_lists_the_reading_of_each_label(fmt: FormatName):
    row = next(
        line
        for line in typeset(_spec(**_LABELS, **{'parameters.c.missing': _BY}), fmt).splitlines()
        if 'otherwise' in line
    )
    assert row.index('north') < row.index('south') < row.index('otherwise'), 'labels by name, otherwise last'


def test_a_given_parameter_has_no_missing():
    """The file that declares the parameter owns what a missing row means, as it owns a variable's bounds."""
    message = _refusal(**{'given.parameters.d': {'dims': ['g'], 'missing': 'absent'}})
    assert "unknown key 'missing' in a given parameter entry" in message


@pytest.mark.parametrize(
    ('declared', 'read'),
    [
        pytest.param({'dim': 'h'}, 'refused', id='left-out-is-refused'),
        pytest.param({'dim': 'h', 'missing': 'refused'}, 'refused', id='refused'),
        pytest.param({'dim': 'h', 'missing': 'absent'}, 'absent', id='absent'),
    ],
)
def test_a_mapping_says_whether_every_label_of_its_subject_needs_a_label(declared, read):
    """Each mapping carries its own `missing:`, so one mapping of a dimension may give no label where another must."""
    table = to_spec(varied(SMALL_MODEL, **{'mappings.g.second': declared})).program.dimension_tables['g']
    assert table.missing_at(['second']) == read
    assert table.missing_at(['h']) == 'refused', 'the reading of one mapping leaves the other as declared'
    assert table.partial == (('second',) if read == 'absent' else ()), (
        'the dimension table lists the mappings that may give none'
    )


@pytest.mark.parametrize(
    ('declared', 'read'),
    [
        pytest.param({'over': ['g', 'h']}, 'refused', id='left-out-is-refused'),
        pytest.param({'over': ['g', 'h'], 'missing': 'absent'}, 'absent', id='absent'),
        pytest.param({'over': ['g', 'h'], 'missing': 'refused'}, 'refused', id='refused'),
    ],
)
def test_a_dimension_with_members_says_whether_every_combination_is_listed(declared, read):
    """The view keyed by the members carries the `missing:` of the dimension, and the view keyed by it has every row."""
    table = to_spec(varied(SMALL_MODEL, **{'dimensions.pair': declared})).program.dimension_tables['pair']
    assert table.flat is not None and table.flat.missing == read
    assert table.missing == 'refused', 'a label of the dimension is a row of its own table'


@pytest.mark.parametrize(
    ('written', 'fragment'),
    [
        pytest.param(0, 'missing: 0 on a mapping, which takes refused or absent', id='a-number-as-a-value'),
        pytest.param('h1', 'missing: h1 on a mapping', id='a-label-as-a-value'),
        pytest.param(True, 'missing: true on a mapping', id='a-flag-as-a-value'),
        pytest.param(None, 'missing: null on a mapping says nothing', id='null'),
    ],
)
def test_a_mapping_missing_that_reads_nothing_is_refused(written, fragment):
    assert fragment in _refusal(**{'mappings.g.second': {'dim': 'h', 'missing': written}})


@pytest.mark.parametrize(
    ('written', 'fragment'),
    [
        pytest.param('refused', 'missing: refused on a variable, which takes absent or a finite number', id='refused'),
        pytest.param(False, 'missing: false on a variable, which takes absent or a finite number', id='a-flag'),
        pytest.param(
            float('inf'), 'missing: inf on a variable, which takes absent or a finite number', id='an-infinity'
        ),
        pytest.param(None, 'missing: null on a variable says nothing', id='null'),
    ],
)
def test_a_variable_missing_that_reads_data_is_refused(written, fragment):
    assert fragment in _refusal(**{'variables.p': {'dims': ['g'], 'where': 'c > 0', 'missing': written}})


@pytest.mark.parametrize(
    ('declared', 'fragment'),
    [
        pytest.param(
            {'domain': 'binary', 'missing': 2}, 'missing: 2 on a binary variable, which takes 0 or 1', id='binary'
        ),
        pytest.param(
            {'domain': 'integer', 'missing': 1.5},
            'missing: 1.5 on an integer variable, which takes an integer',
            id='integer',
        ),
    ],
)
def test_a_variable_missing_outside_what_the_variable_takes_is_refused(declared, fragment):
    """The number stands for the variable where the mask leaves it out, so the file contradicted itself."""
    assert fragment in _refusal(**{'variables.p': {'dims': ['g'], 'where': 'c > 0', **declared}})


def test_a_variable_missing_is_not_blamed_for_a_where_that_failed_to_load():
    """A `where:` that fails to load is absent from what `missing:` is checked against, not null."""
    message = _refusal(**{'variables.p': {'dims': ['g'], 'where': 3, 'missing': 0}})
    assert 'needs a `where:`' not in message, f'only the where: is refused: {message}'


@pytest.mark.parametrize(
    'declared',
    [
        pytest.param({'bounds': {'lower': 1, 'upper': 4}, 'missing': 0}, id='below-a-literal-lower-bound'),
        pytest.param({'bounds': {'lower': -10, 'upper': -1}, 'missing': 0}, id='above-a-literal-upper-bound'),
        pytest.param({'domain': 'integer', 'bounds': {'lower': 1}, 'missing': 0}, id='an-integer-with-a-minimum'),
    ],
)
def test_a_variable_number_outside_its_bounds_loads(declared):
    """`missing: 0` on a variable with `lower: 1` was refused, though the bounds hold only inside the mask.

    A unit of one to four modules where it is a candidate has no modules elsewhere, so the number outside the mask
    lies outside the bounds by design. A parameter bound already loaded the same file.
    """
    spec = to_spec(varied(SMALL_MODEL, **{'variables.p': {'dims': ['g'], 'where': 'c > 0', **declared}}))
    assert spec.program.variables['p'].missing == 0


@pytest.mark.parametrize(
    'declared',
    [
        pytest.param({'missing': 3}, id='a-number-on-a-continuous-variable'),
        pytest.param({'domain': 'binary', 'missing': 1}, id='one-on-a-binary-variable'),
        pytest.param({'domain': 'integer', 'missing': 2.0}, id='a-whole-float-on-an-integer-variable'),
        pytest.param({'bounds': {'lower': 0, 'upper': 10}, 'missing': 10}, id='on-a-literal-bound'),
        pytest.param({'bounds': {'upper': 'c'}, 'missing': 1e6}, id='a-parameter-bound-is-data'),
    ],
)
def test_a_variable_missing_inside_what_the_variable_takes_loads(declared):
    spec = to_spec(varied(SMALL_MODEL, **{'variables.p': {'dims': ['g'], 'where': 'c > 0', **declared}}))
    assert spec.program.variables['p'].missing == declared['missing']


@pytest.mark.parametrize(
    'section',
    [
        pytest.param({'constraints.cap': {'dims': ['g'], 'expression': 'p / c <= 1'}}, id='a-constraint'),
        pytest.param({'expressions.share': 'p / c'}, id='a-named-expression'),
        pytest.param({'constraints.cap': {'dims': ['g'], 'expression': 'p / (-c) <= 1'}}, id='negated'),
        pytest.param({'constraints.cap': {'dims': ['g'], 'expression': 'p / (2 * c) <= 1'}}, id='a-factor'),
        pytest.param({'constraints.cap': {'dims': ['g'], 'expression': 'p / (c / 2) <= 1'}}, id='a-numerator'),
        pytest.param({'constraints.cap': {'dims': ['g'], 'expression': 'p / (c ** 2) <= 1'}}, id='a-base'),
        pytest.param({'constraints.cap': {'dims': ['g'], 'expression': 'p / (c + c) <= 1'}}, id='every-addend'),
        pytest.param({'constraints.cap': {'dims': ['g'], 'expression': 'p / sum(c, over=g) <= 1'}}, id='summed'),
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'expression': "p / shift(c, along=g, offset=1, edge='wrap') <= 1"}},
            id='shifted',
        ),
        pytest.param(
            {'expressions.e': 'c', 'constraints.cap': {'dims': ['g'], 'expression': 'p / e <= 1'}},
            id='through-a-named-expression',
        ),
        pytest.param(
            {
                'expressions.e': {
                    'dims': ['g'],
                    'cases': {'on': {'when': 'flag', 'expression': 'c'}},
                    'otherwise': '1',
                },
                'constraints.cap': {'dims': ['g'], 'expression': 'p / e <= 1'},
            },
            id='in-a-case',
        ),
        pytest.param(
            {
                'parameters.d': {'dims': ['h'], 'missing': 0},
                'expressions.e': 'c + at(d, by=g[h])',
                'constraints.cap': {'dims': ['g'], 'expression': 'p / e <= 1'},
            },
            id='looked-up-in-every-addend',
        ),
    ],
)
def test_a_divisor_that_reads_a_missing_row_as_zero_is_refused(section):
    """`missing: 0` on a divisor loaded, so every missing row divided by zero once the data arrived.

    The refusal looked only at a bare parameter, so `p / (-c)`, `p / (2 * c)` and a named expression standing for
    `c` loaded and divided by zero all the same.
    """
    message = _refusal(**{'parameters.c.missing': 0, **section})
    assert "contains 'c', which is declared missing: 0, so a missing row of 'c' makes the divisor 0" in message
    assert 'Declare missing: refused, absent, or a value other than 0' in message, 'the refusal names the rewrite'


@pytest.mark.parametrize(
    'patch',
    [
        pytest.param(
            {'parameters.c.missing': 1, 'constraints.cap': {'dims': ['g'], 'expression': 'p / c <= 1'}},
            id='a-divisor-under-another-value',
        ),
        pytest.param(
            {'parameters.c.missing': 0, 'constraints.cap': {'dims': ['g'], 'expression': 'p * c <= 1'}},
            id='a-factor-under-zero',
        ),
        pytest.param(
            {'parameters.c.missing': 0, 'constraints.cap': {'dims': ['g'], 'expression': 'p / (c + 1) <= 1'}},
            id='zero-inside-a-divisor',
        ),
    ],
)
def test_a_parameter_read_as_zero_loads_where_it_divides_nothing(patch):
    assert to_spec(varied(SMALL_MODEL, **patch)).program.constraints['cap'] is not None


@pytest.mark.parametrize(
    'section',
    [
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'where': 'c > 0', 'expression': 'p / c <= 1'}}, id='above-zero'
        ),
        pytest.param({'constraints.cap': {'dims': ['g'], 'where': 'c', 'expression': 'p / c <= 1'}}, id='has-a-row'),
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'where': 'c != 0', 'expression': 'p / c <= 1'}}, id='not-zero'
        ),
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'where': 'flag AND c < -1', 'expression': 'p / c <= 1'}},
            id='in-a-conjunction',
        ),
        pytest.param(
            {
                'conditions.priced': 'c > 0',
                'constraints.cap': {'dims': ['g'], 'where': 'priced', 'expression': 'p / c <= 1'},
            },
            id='a-named-condition',
        ),
        pytest.param(
            {
                'expressions.e': {
                    'dims': ['g'],
                    'cases': {'on': {'when': 'c > 0', 'expression': '1 / c'}},
                    'otherwise': '0',
                }
            },
            id='a-case',
        ),
        pytest.param(
            {
                'expressions.e': {
                    'dims': ['g'],
                    'cases': {'on': {'when': 'c > 0', 'expression': 'c'}},
                    'otherwise': '1',
                },
                'constraints.cap': {'dims': ['g'], 'expression': 'p / e <= 1'},
            },
            id='a-case-in-the-divisor',
        ),
        pytest.param(
            {
                'variables.y': {'dims': ['g'], 'where': 'c > 0'},
                'constraints.cap': {'dims': [], 'expression': 'sum(y / c, over=g) <= 1'},
            },
            id='a-masked-numerator',
        ),
        pytest.param(
            {
                'variables.y': {'dims': ['g'], 'where': 'c > 0'},
                'constraints.cap': {'dims': [], 'expression': 'sum(k / c * y, over=g) <= 1'},
            },
            id='a-masked-factor',
        ),
    ],
)
def test_a_divisor_guarded_against_a_missing_row_loads(section):
    """A missing row of a `missing: 0` divisor was refused even where a `where:`, a case or a mask left it out.

    A `where: c > 0` is false at a missing row, so no row divides there, yet the file was refused.
    """
    assert to_spec(varied(SMALL_MODEL, **{'parameters.c.missing': 0, **section})) is not None


@pytest.mark.parametrize(
    'section',
    [
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'where': 'c >= 0', 'expression': 'p / c <= 1'}},
            id='a-guard-that-admits-zero',
        ),
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'where': 'flag OR c > 0', 'expression': 'p / c <= 1'}},
            id='a-guard-under-an-or',
        ),
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'where': 'NOT (c > 0)', 'expression': 'p / c <= 1'}},
            id='a-negated-guard',
        ),
        pytest.param(
            {
                'constraints.cap': {
                    'dims': ['g'],
                    'where': 'c > 0',
                    'expression': "p / shift(c, along=g, offset=1, edge='wrap') <= 1",
                }
            },
            id='a-guard-at-another-coordinate',
        ),
        pytest.param(
            {
                'constraints.cap': {
                    'dims': ['g'],
                    'where': 'c > 0',
                    'expression': "shift(p / c, along=g, offset=1, edge='wrap') <= 1",
                }
            },
            id='a-guard-outside-a-shift',
        ),
        pytest.param(
            {'constraints.cap': {'dims': ['g'], 'where': 'k / c > 1', 'expression': 'p <= 1'}},
            id='a-quotient-in-a-where',
        ),
        pytest.param(
            {'constraints.cap': {'dims': [], 'where': 'k > 0', 'expression': 'sum(p / c, over=g) <= 1'}},
            id='a-guard-on-another-parameter',
        ),
        pytest.param(
            {
                'variables.y': {'dims': ['g'], 'where': 'c > 0'},
                'constraints.cap': {
                    'dims': [],
                    'expression': "sum(shift(y, along=g, offset=1, edge='wrap') / c, over=g) <= 1",
                },
            },
            id='a-mask-at-another-coordinate',
        ),
        pytest.param(
            {
                'variables.y': {'dims': ['g'], 'where': 'c > 0'},
                'constraints.cap': {'dims': [], 'expression': 'sum(y + p / c, over=g) <= 1'},
            },
            id='a-mask-on-another-term',
        ),
        pytest.param(
            {
                'variables.y': {'dims': ['g'], 'where': 'c > 0', 'missing': 1},
                'constraints.cap': {'dims': [], 'expression': 'sum(y / c, over=g) <= 1'},
            },
            id='a-mask-of-a-variable-that-reads-a-number-outside-it',
        ),
    ],
)
def test_a_guard_that_leaves_a_missing_row_in_does_not_spare_the_divisor(section):
    message = _refusal(**{'parameters.c.missing': 0, **section})
    assert "contains 'c', which is declared missing: 0, so a missing row of 'c' makes the divisor 0" in message


#: One dimension every construct below reads the order of, and a breakpoint
#: dimension for the two formulations; neither declares its order.
UNORDERED: dict[str, Any] = {
    'dimensions': {'t': {'dtype': 'int'}, 'bp': {'dtype': 'int'}},
    'parameters': {
        'on': {'dims': ['t'], 'dtype': 'bool'},
        'bp_x': {'dims': ['bp']},
        'bp_y': {'dims': ['bp']},
    },
    'variables': {
        'x': {'dims': ['t'], 'bounds': {'lower': 0, 'upper': 1}},
        'y': {'dims': ['t'], 'bounds': {'lower': 0, 'upper': 1}},
        'z': {'dims': ['bp'], 'bounds': {'lower': 0, 'upper': 1}},
    },
}

_READS_ORDER = [
    pytest.param(
        {'constraints.c': {'dims': ['t'], 'expression': 'x <= shift(x, along=t, offset=1, edge=0)'}},
        't',
        id='shift',
    ),
    pytest.param(
        {'constraints.c': {'dims': ['t'], 'expression': 'x <= sum_back(y, along=t, window=2)'}},
        't',
        id='sum_back',
    ),
    pytest.param(
        {'constraints.c': {'dims': ['t'], 'where': 'shift(on, along=t, offset=1)', 'expression': 'x <= 0'}},
        't',
        id='a-where-shift',
    ),
    pytest.param(
        {'constraints.c': {'dims': ['t'], 'where': 'position(t) == 0', 'expression': 'x <= 0'}},
        't',
        id='position',
    ),
    pytest.param({'conditions.first': 'position(t) == 0'}, 't', id='a-mask-condition'),
    pytest.param(
        {
            'conditions.lit': 'on',
            'constraints.c': {'dims': ['t'], 'where': 'shift(lit, along=t, offset=1)', 'expression': 'x <= 0'},
        },
        't',
        id='a-shifted-mask',
    ),
    pytest.param(
        {'piecewise.curve': {'along': 'bp', 'dims': ['t'], 'links': {'x': ['x', 'bp_x'], 'y': ['y', 'bp_y']}}},
        'bp',
        id='a-piecewise-curve',
    ),
    pytest.param({'sos.s': {'variable': 'z', 'along': 'bp', 'type': 2}}, 'bp', id='a-type-2-set'),
]


#: `t` and `bp` as aliases, so their order is that of the dimension each aliases.
_ALIASED_ORDER = {'t': 'time', 'bp': 'point'}


@pytest.mark.parametrize('aliased', [pytest.param(False, id='declared'), pytest.param(True, id='an-alias')])
@pytest.mark.parametrize(('patch', 'dimension'), _READS_ORDER)
def test_a_construct_that_reads_order_along_an_unordered_dimension_is_refused(patch, dimension, aliased):
    """The order an unordered dimension has is the data's row order, which is not part of the model.

    The refusal along an alias told the file to declare the alias ordered, which an alias may not carry.
    """
    aliases = {alias: {'alias': target} for alias, target in _ALIASED_ORDER.items()}
    targets = {target: {'dtype': 'int'} for target in _ALIASED_ORDER.values()}
    model = varied(UNORDERED, dimensions={**aliases, **targets}) if aliased else UNORDERED
    owner = _ALIASED_ORDER[dimension] if aliased else dimension
    named = f"'{dimension}', an alias of '{owner}'" if aliased else f"'{dimension}'"
    message = _refusal(model, **patch)
    assert f'reads the order of {named}, which is not declared ordered' in message, message
    assert f"'{owner}: {{ordered: true}}' under dimensions:" in message, 'the refusal names the rewrite'


@pytest.mark.parametrize(('patch', 'dimension'), _READS_ORDER)
def test_the_same_construct_along_an_ordered_dimension_loads(patch, dimension):
    ordered = varied(UNORDERED, **{f'dimensions.{dimension}.ordered': True})
    to_spec(varied(ordered, **patch))


def test_a_where_shift_along_a_dimension_its_condition_lacks_is_refused_for_that_first():
    """The order refusal came first, so a file that declared ``bp`` ordered met a second refusal after it."""
    where = {'constraints.c': {'dims': ['t'], 'where': 'shift(on, along=bp, offset=1)', 'expression': 'x <= 0'}}
    message = _refusal(UNORDERED, **where)
    assert 'steps along a dimension the condition does not read' in message
    assert 'not declared ordered' not in message, 'the condition cannot be read along bp, ordered or not'


def test_a_type_1_set_reads_no_order():
    """At most one member is nonzero, whichever it is, so the set says nothing about neighbours."""
    to_spec(varied(UNORDERED, **{'sos.s': {'variable': 'z', 'along': 'bp', 'type': 1}}))


@pytest.mark.parametrize(
    'declared',
    [
        pytest.param({'dtype': 'int'}, id='left-out'),
        pytest.param({'dtype': 'int', 'ordered': False}, id='written-false'),
        pytest.param({'dtype': 'int', 'ordered': True}, id='written-true'),
    ],
)
def test_a_dimension_writes_ordered_as_its_file_wrote_it(declared):
    """`ordered: false` was dropped on the way back out, so a file that wrote it did not round-trip unchanged."""
    spec = to_spec({'dimensions': {'t': declared}})
    assert spec.to_dict()['dimensions'] == {'t': declared}, 'the dimension writes the fields its file wrote'
    assert to_spec(spec.to_dict()) == spec


def test_the_canonical_form_writes_no_default():
    """Two files that differ only in a default they write out state one spec, so they write one canonical text."""
    spelled = {
        'dimensions': {'g': {'dtype': 'str', 'ordered': False}},
        'variables': {'p': {'dims': ['g'], 'domain': 'continuous'}},
    }
    left_out = {'dimensions': {'g': {}}, 'variables': {'p': {'dims': ['g']}}}
    assert to_spec(spelled).to_yaml(canonical=True) == to_spec(left_out).to_yaml(canonical=True), (
        'every default is left out of the canonical form'
    )
    assert (
        to_spec(left_out).to_yaml(canonical=True) == 'version: 0\ndimensions:\n  g: {}\nvariables:\n  p: {dims: [g]}\n'
    ), 'an entry that sets no field still declares it, and the version is written'


@pytest.mark.parametrize(
    'dump',
    [
        pytest.param({'exclude_defaults': True}, id='exclude_defaults'),
        pytest.param({'exclude_unset': True}, id='exclude_unset'),
        pytest.param({'exclude': {'dimensions': {'t': {'ordered'}}}}, id='exclude'),
    ],
)
def test_a_dump_that_leaves_ordered_out_still_writes_the_dimension(dump):
    """The serializer dropped `ordered` with `del`, so a dump that had already left it out raised a KeyError."""
    spec = to_spec({'dimensions': {'t': {'dtype': 'int'}}})
    assert spec.model_dump(**dump)['dimensions'] == {'t': {'dtype': 'int'}}


#: A row of ``examples/sos.yaml``, the spec every case below patches.
_ROW = {'dims': ['snapshot'], 'expression': 'sum(dispatch, over=generator) >= load'}


@pytest.mark.parametrize(
    'patch',
    [
        pytest.param({'constraints.dispatch': _ROW}, id='a-constraint-named-after-a-variable'),
        pytest.param({'assumptions.load': {'holds': 'load >= 0'}}, id='an-assumption-named-after-a-parameter'),
        pytest.param(
            {'sos.dispatch': {'variable': 'dispatch', 'along': 'generator', 'type': 1}},
            id='a-set-named-after-its-variable',
        ),
        pytest.param(
            {
                'piecewise.load': {
                    'along': 'bp',
                    'dims': ['snapshot', 'generator'],
                    'links': {'dispatch': ['dispatch', 'bp_x'], 'op_cost': ['op_cost', 'bp_y']},
                }
            },
            id='a-curve-named-after-a-parameter',
        ),
        pytest.param(
            {'constraints.cost_curve': _ROW, 'assumptions.cost_curve': {'holds': 'load >= 0'}},
            id='a-constraint-an-assumption-and-a-curve-of-one-name',
        ),
    ],
)
def test_a_row_a_set_a_curve_and_an_assumption_sit_outside_the_flat_namespace(patch):
    """What the language reference states under name resolution: none of these four is read by a bare name."""
    spec_of(EXAMPLES / 'sos.yaml', **patch)


#: The shift a divisor below is 0 at the edge of, wherever it stands in the divisor.
EDGE_ZERO = 'shift(c, along=g, offset=1, edge=0)'


@pytest.mark.parametrize(
    ('divisor', 'patch'),
    [
        pytest.param(EDGE_ZERO, {}, id='the-shift'),
        pytest.param('shift(c, along=g, offset=-1, edge=0)', {}, id='a-shift-ahead'),
        pytest.param(f'2 * {EDGE_ZERO}', {}, id='a-factor'),
        pytest.param(f'-{EDGE_ZERO}', {}, id='negated'),
        pytest.param(f'{EDGE_ZERO} / 2', {}, id='a-numerator'),
        pytest.param(f'{EDGE_ZERO} ** 2', {}, id='a-base'),
        pytest.param(f'sum({EDGE_ZERO}, over=g)', {}, id='summed'),
        pytest.param(f'shift({EDGE_ZERO}, along=g, offset=1, edge=1)', {}, id='shifted-again'),
        pytest.param(f'{EDGE_ZERO} + {EDGE_ZERO}', {}, id='every-addend'),
        pytest.param('e', {'expressions.e': EDGE_ZERO}, id='a-named-expression'),
        pytest.param(
            'e',
            {
                'expressions.e': {
                    'dims': ['g'],
                    'cases': {'on': {'when': 'flag', 'expression': EDGE_ZERO}},
                    'otherwise': '1',
                }
            },
            id='a-case',
        ),
        pytest.param(
            'at(shift(d, along=h, offset=1, edge=0), by=g[h])', {'parameters.d': {'dims': ['h']}}, id='a-lookup'
        ),
    ],
)
def test_a_divisor_a_shift_fills_with_zero_is_refused(divisor, patch):
    """`shift(c, edge=0)` loaded as a divisor, so the row at the edge divided by the 0 that `edge=0` stands for."""
    message = _refusal(**patch, **{'constraints.cap': {'dims': ['g'], 'expression': f'p / ({divisor}) <= 1'}})
    vacates = (
        'the divisor is 0 where shift(along=g, edge=0) vacates',
        'the divisor is 0 where shift(along=h, edge=0) vacates',
    )
    assert any(v in message for v in vacates), message
    assert "Write edge='wrap', or an edge= value other than 0" in message, 'the refusal names the rewrite'


@pytest.mark.parametrize(
    'divisor',
    [
        pytest.param('shift(c, along=g, offset=1, edge=1)', id='another-edge'),
        pytest.param("shift(c, along=g, offset=1, edge='wrap')", id='a-wrap'),
        pytest.param('shift(c, along=g, offset=1, edge=0) + 1', id='an-addend-the-edge-does-not-zero'),
    ],
)
def test_a_divisor_a_shift_fills_with_another_value_loads(divisor):
    spec = to_spec(varied(SMALL_MODEL, **{'constraints.cap': {'dims': ['g'], 'expression': f'p / ({divisor}) <= 1'}}))
    assert 'cap' in spec.program.constraints


def _cap(expression: str, **patch: Any) -> dict[str, Any]:
    """`SMALL_MODEL` with a parameter `d` over `h` and a constraint `cap` over `g` that states *expression*."""
    return {'parameters.d': {'dims': ['h']}, 'constraints.cap': {'dims': ['g'], 'expression': expression}, **patch}


@pytest.mark.parametrize(
    ('expression', 'fill'),
    [
        pytest.param('p <= at(d, by=g[h], missing=0)', 0.0, id='zero'),
        pytest.param('p <= at(d, by=g[h], missing=2.5)', 2.5, id='another-number-over-data'),
        pytest.param('p <= at(d, by=g[h], missing=-1)', -1.0, id='a-negative-number'),
        pytest.param('p + at(r, by=g[h], missing=0) <= 1', 0.0, id='zero-over-a-variable'),
        pytest.param("p <= at(d, by=g[h], missing='absent')", None, id='absent-says-what-leaving-it-out-says'),
        pytest.param('p <= at(d, by=g[h])', None, id='left-out'),
    ],
)
def test_a_lookup_states_what_stands_where_it_reads_nothing(expression, fill):
    """`at(x, by=…, missing=)` loads, and the lookup it builds carries the fill (#1093)."""
    program = to_spec(varied(SMALL_MODEL, **_cap(expression))).program
    (join,) = (n for n in walk(program.constraints['cap'].lhs, program.constraints['cap'].rhs) if isinstance(n, Join))
    assert join.fill == fill
    assert program.footprint.fills == (frozenset() if fill is None else {'g'}), (
        'the footprint names a filled dimension table'
    )


@pytest.mark.parametrize(
    ('expression', 'fragments'),
    [
        pytest.param(
            'p <= at(d, by=g[h], missing=absent)',
            ("at(missing=absent) has no quotes. Write missing='absent'.",),
            id='a-bare-absent',
        ),
        pytest.param(
            'p <= at(d, by=g[h], missing=k)',
            ("at(missing=) takes a number or the keyword 'absent'. Write a number, such as missing=0.",),
            id='a-parameter',
        ),
        pytest.param(
            "p <= at(d, by=g[h], missing='zero')",
            ("at(missing=) takes a number or the keyword 'absent'",),
            id='another-keyword',
        ),
        pytest.param(
            'p <= at(d, by=g[h], missing=1 + 1)',
            ("at(missing=) takes a number or the keyword 'absent'",),
            id='an-expression',
        ),
        pytest.param(
            'p + at(r, by=g[h], missing=2) <= 1',
            (
                'at(missing=2) reads a variable, and over a variable only missing=0 is allowed. Write missing=0, '
                'and add the constant to the expression.',
            ),
            id='a-number-other-than-zero-over-a-variable',
        ),
        pytest.param(
            'p <= sum(d, missing=0, over=h)',
            ('sum() expects sum(<expr>), sum(<expr>, over=<dim>)',),
            id='an-operator-other-than-at',
        ),
        pytest.param(
            'p / at(d, by=g[h], missing=0) <= 1',
            (
                "the divisor is 0 where the at(missing=0) through 'g' reads nothing. Leave missing= out, so the row "
                'drops there, or write a value other than 0.',
            ),
            id='a-divisor-filled-with-zero',
        ),
    ],
)
def test_a_lookup_that_states_what_stands_there_wrongly_is_refused(expression, fragments):
    message = _refusal(**_cap(expression))
    for fragment in fragments:
        assert fragment in message, message


_FILL_IN_A_CONDITION = (
    "at(missing=5) is in a condition, and a lookup in a condition does not take 'missing='. The comparison is "
    'false where the lookup reads nothing. Leave missing= out.'
)


@pytest.mark.parametrize(
    ('patch', 'fragment'),
    [
        pytest.param(
            {'constraints.cap.where': 'at(r, by=g[h], missing=0)'},
            "at(<condition>) does not take 'missing='. It takes only 'by='.",
            id='a-lookup-of-a-condition',
        ),
        pytest.param(
            {'constraints.cap.where': 'at(d, by=g[h], missing=5) > 0'},
            _FILL_IN_A_CONDITION,
            id='a-lookup-compared-in-a-constraint-where',
        ),
        pytest.param(
            {'variables.p.where': 'at(d, by=g[h], missing=5) > 0'},
            _FILL_IN_A_CONDITION,
            id='a-lookup-compared-in-a-variable-where',
        ),
        pytest.param(
            {'expressions': {'e': 'at(d, by=g[h], missing=5)'}, 'constraints.cap.where': 'e > 0'},
            _FILL_IN_A_CONDITION,
            id='a-lookup-compared-through-a-named-expression',
        ),
    ],
)
def test_a_lookup_in_a_condition_takes_no_fill(patch, fragment):
    """A condition is false where its lookup reads nothing, so `missing=` has nothing to say there.

    A lookup compared in a `where:` loaded with its fill, and `footprint.fills` did not name it.
    """
    message = _refusal(**_cap('p <= 1', **patch))
    assert fragment in message, message


def test_a_bound_looked_up_through_a_mapping_takes_a_fill():
    program = to_spec(
        varied(
            SMALL_MODEL, **{'parameters.ch': {'dims': ['h']}, 'variables.p.bounds.upper': 'at(ch, by=g[h], missing=0)'}
        )
    ).program
    upper = program.variables['p'].upper
    assert isinstance(upper, Join)
    assert upper.fill == 0
    assert program.footprint.fills == {'g'}, 'a bound counts in the footprint'


#: A unit with ports and periods, a set of each pair, a variable over each set, `z` over the whole frame, and a
#: price looked up at the region of each unit.
_TWO_SETS: dict[str, Any] = {
    'dimensions': {
        'unit': {},
        'port': {},
        'period': {},
        'region': {},
        'connection': {'over': ['unit', 'port'], 'missing': 'absent'},
        'assignment': {'over': ['unit', 'period'], 'missing': 'absent'},
    },
    'variables': {
        'sent': {'dims': ['connection']},
        'busy': {'dims': ['assignment']},
        'z': {'dims': ['unit', 'port', 'period']},
    },
    'mappings': {'unit': {'region': {'dim': 'region'}}},
    'parameters': {'price': {'dims': ['region']}, 'cost': {'dims': ['connection']}},
}
_SENT = 'at(sent, by=connection[port, unit])'
_BUSY = 'at(busy, by=assignment[period, unit])'


def _exclusive(where: str, expression: str) -> dict[str, Any]:
    return varied(
        _TWO_SETS,
        **{'constraints.exclusive': {'dims': ['unit', 'port', 'period'], 'where': where, 'expression': expression}},
    )


@pytest.mark.parametrize(
    ('where', 'expression', 'fragments'),
    [
        pytest.param(
            'connection[port, unit] OR assignment[period, unit]',
            f'{_SENT} + {_BUSY} <= 1',
            (
                "where: is an OR, and a branch of it does not test 'connection[port, unit]', where "
                'at(sent, by=connection[port, unit]) is absent and the row with it. That branch adds no row there. '
                'Keep those rows at 0 with at(sent, by=connection[port, unit], missing=0), or test '
                "'connection[port, unit]' in every branch.",
                "a branch of it does not test 'assignment[period, unit]'",
            ),
            id='each-branch-tests-one-set-the-other-spread-needs',
        ),
        pytest.param(
            'connection[port, unit] OR assignment[period, unit]',
            f'z + 2 * {_SENT} <= 1',
            ("a branch of it does not test 'connection[port, unit]'",),
            id='one-spread-under-a-product',
        ),
    ],
)
def test_an_or_whose_branch_an_unfilled_spread_cannot_reach_is_refused(where, expression, fragments):
    """`where: A OR B` with an `at` spread onto each set kept only the rows of A AND B, and nothing said so (#1092)."""
    with pytest.raises(LanguageError) as caught:
        to_spec(_exclusive(where, expression))
    for fragment in fragments:
        assert fragment in str(caught.value), str(caught.value)


@pytest.mark.parametrize(
    ('where', 'expression'),
    [
        pytest.param(
            'connection[port, unit] OR assignment[period, unit]',
            'at(sent, by=connection[port, unit], missing=0) + at(busy, by=assignment[period, unit], missing=0) <= 1',
            id='both-filled',
        ),
        pytest.param(
            'connection[port, unit] OR assignment[period, unit]',
            'sum(sent, over=connection, by=connection[port, unit]) '
            '+ sum(busy, over=assignment, by=assignment[period, unit]) <= 1',
            id='both-summed',
        ),
        pytest.param(
            "connection[port, unit] AND assignment[period, unit] OR connection[port, unit] AND unit == 'u1'",
            f'z + {_SENT} <= 1',
            id='every-branch-tests-the-set',
        ),
        pytest.param(
            'connection[port, unit] AND assignment[period, unit]',
            f'{_SENT} + {_BUSY} <= 1',
            id='no-or',
        ),
        pytest.param(
            'connection[port, unit] OR assignment[period, unit]',
            f'z + sum({_SENT}, over=port) <= 1',
            id='a-spread-under-a-sum',
        ),
        pytest.param("unit == 'u1'", f'z + {_SENT} <= 1', id='a-where-that-is-no-or'),
        pytest.param("connection[port, unit] OR unit == 'u1'", f'z + {_SENT} <= 1', id='a-branch-on-a-label'),
        pytest.param(
            "connection[port, unit] AND unit == 'u2' OR unit == 'u1'",
            f'z + {_SENT} <= 1',
            id='a-branch-on-a-label-beside-one-on-the-set',
        ),
        pytest.param(
            'at(cost, by=connection[port, unit]) > 0 OR assignment[period, unit] AND connection[port, unit]',
            f'z + {_SENT} <= 1',
            id='a-branch-on-data',
        ),
        pytest.param(
            'connection[port, unit] OR assignment[period, unit]',
            'z + at(price, by=unit[region]) <= 1',
            id='a-lookup-that-spreads-nothing',
        ),
    ],
)
def test_an_or_every_branch_of_which_has_a_row_loads(where, expression):
    """A branch on labels or data narrows as a plain `where:` does; it was refused as if it tested another set."""
    assert 'exclusive' in to_spec(_exclusive(where, expression)).program.constraints


def test_a_spread_in_a_divisor_is_told_to_test_its_set_not_to_fill():
    """The refusal suggested missing=0, which the divisor rule refuses: each message pointed at the other."""
    with pytest.raises(LanguageError) as caught:
        to_spec(
            _exclusive(
                'connection[port, unit] OR assignment[period, unit]', 'z / at(cost, by=connection[port, unit]) <= 1'
            )
        )
    message = str(caught.value)
    assert "Test 'connection[port, unit]' in every branch." in message, message
    assert 'missing=0' not in message, 'a divisor filled with 0 is refused'


def test_a_misspelled_dim_of_a_mapping_is_an_undeclared_dimension_and_nothing_else():
    """`dim: hh` on a mapping named `h` was refused for the name of the mapping too, as if the name were wrong."""
    message = _refusal(**{'mappings.g.h': {'dim': 'hh'}})
    assert message == (
        "Mapping 'g[h]' references undeclared dimension 'hh'. Did you mean 'h'? Declare it under 'dimensions:'."
    )


#: A dimension with members and a mapping, and entries over the dimension and over its members.
_PLACED: dict[str, Any] = {
    'dimensions': {
        'generator': {},
        'period': {},
        'zone': {},
        'bus': {},
        'placement': {'over': ['generator', 'period'], 'missing': 'absent'},
    },
    'mappings': {'placement': {'zone': {'dim': 'zone'}}},
    'parameters': {'price': {'dims': ['zone', 'period']}, 'limit': {'dims': ['zone']}, 'size': {'dims': ['generator']}},
    'variables': {
        'built': {'dims': ['placement']},
        'p': {'dims': ['generator', 'period'], 'where': 'placement[generator, period]'},
        'sold': {'dims': ['generator', 'period', 'zone']},
    },
}


@pytest.mark.parametrize(
    ('refused', 'said', 'rewrite'),
    [
        pytest.param(
            'at(sold, by=placement[zone, period])',
            "is over 'placement' and its member 'generator'",
            'at(sold, by=placement[period, zone, generator])',
            id='a-lookup-at-one-member-of-an-operand-over-both',
        ),
        pytest.param(
            'sum(size, over=generator, by=placement[zone])',
            "the operand is over 'generator' and not over 'period'",
            'sum(at(size, by=placement[generator]), over=placement, by=placement[zone])',
            id='a-sum-of-an-operand-over-one-member-only',
        ),
        pytest.param(
            'sum(price, over=zone, by=placement[generator])',
            "hold the whole key ['generator', 'period']",
            'at(price, by=placement[period, zone])',
            id='a-sum-grouped-by-the-whole-key-of-the-members',
        ),
        pytest.param(
            'sum(sold, over=zone, by=placement[generator, period])',
            "hold the whole key ['generator', 'period']",
            'at(sold, by=placement[generator, period, zone])',
            id='a-sum-grouped-by-every-member',
        ),
        pytest.param(
            'p + at(limit, by=placement[zone])',
            "p is over 'generator' and 'period', the members of 'placement', and at(limit, by=placement[zone]) is "
            "over 'placement'",
            'at(at(limit, by=placement[zone]), by=placement[generator, period])',
            id='a-lookup-that-lands-on-the-dimension-beside-the-members',
        ),
        pytest.param(
            'sum(p + 2 * p, over=placement)',
            "The operand is over 'generator' and 'period', the members of 'placement'",
            'sum(p + (2 * p), over=[generator, period])',
            id='a-sum-over-the-dimension-of-an-operand-over-the-members',
        ),
    ],
)
def test_a_refusal_through_a_dimension_with_members_names_a_rewrite_that_loads(refused, said, rewrite):
    """The rewrite was itself refused, or held `...` where the operand goes."""
    message = _refusal(_PLACED, **{'expressions.e': refused})
    assert said in message
    assert rewrite in message, 'the refusal prints the rewrite with the operand the file wrote'
    assert '...' not in message, 'a rewrite holds no placeholder for an operand'
    assert 'e' in to_spec(varied(_PLACED, **{'expressions.e': rewrite})).program.expressions


def test_a_mapping_compared_with_a_dimension_names_what_to_write():
    message = _refusal(**{'variables.q.where': 'g[h] == h'})
    assert "'g[h] == h' compares the column 'g[h]' against dimension 'h'" in message
    assert 'write at(<operand>, by=g[h])' in message
    assert 'write sum(<operand>, over=g, by=g[h])' in message


@pytest.mark.parametrize(
    'where',
    [
        pytest.param('at(ch, by=g[h])', id='a-lookup'),
        pytest.param('NOT at(ch, by=g[h])', id='its-negation'),
    ],
)
def test_a_lookup_through_an_absent_mapping_tests_where_the_mapping_has_a_label(where):
    """`at(ch, by=g[h])` was refused as true at every coordinate, though it is false where `g[h]` has no label (#1139)."""
    model = varied(
        SMALL_MODEL,
        **{'mappings.g.h.missing': 'absent', 'parameters.ch': {'dims': ['h']}, 'variables.p.where': where},
    )
    mask = to_spec(model).program.variables['p'].where
    assert mask is not None
    assert [type(atom).__name__ for atom in mask.atoms] == ['JoinedCondition'], 'the one atom reads ch through g[h]'

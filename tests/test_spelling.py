# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The text a refusal prints for an operand, and ``str()`` of a program node, resolves to the node."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from mathspec._spelling import spelled, spelled_condition
from mathspec._validation import to_spec
from mathspec.program import Cases
from tests.fixtures import EXAMPLES, SMALL_MODEL, SPECS, raw_of, varied

_GOLDEN = Path(__file__).parent / 'typesetting' / 'golden' / 'model.yaml'


@pytest.mark.parametrize('path', [*SPECS, _GOLDEN], ids=lambda p: p.relative_to(EXAMPLES.parent).as_posix())
def test_every_constraint_reads_back_from_its_spelling(path):
    raw = raw_of(path)
    program = to_spec(path).program
    respelled = copy.deepcopy(raw)
    written = []
    for name, entry in raw.get('constraints', {}).items():
        row = program.constraints[name]
        if 'expression' in entry and not isinstance(row.lhs, Cases) and not isinstance(row.rhs, Cases):
            respelled['constraints'][name]['expression'] = f'{spelled(row.lhs)} {row.sense} {spelled(row.rhs)}'
            written.append(name)
    again = to_spec(respelled).program
    for name in written:
        assert again.constraints[name] == program.constraints[name], respelled['constraints'][name]['expression']


#: Each section of a file whose entries carry a condition, and the keys that hold one.
_CONDITIONS = {
    'variables': ('where',),
    'parameters': ('where',),
    'constraints': ('where',),
    'conditions': ('condition',),
    'assumptions': ('holds', 'where'),
}


def _masks(program: Any, section: str, name: str, key: str) -> Any:
    """The resolved condition of *key* on one entry, as the program holds it."""
    entry = getattr(program, section)[name]
    return entry.condition if section == 'conditions' else getattr(entry, key)


@pytest.mark.parametrize('path', [*SPECS, _GOLDEN], ids=lambda p: p.relative_to(EXAMPLES.parent).as_posix())
def test_every_condition_reads_back_from_its_spelling(path):
    """A resolved condition printed as its repr, which embeds whole dimension tables, and had no text form (#1118)."""
    raw = raw_of(path)
    program = to_spec(path).program
    respelled = copy.deepcopy(raw)
    written = []
    for section, keys in _CONDITIONS.items():
        for name, entry in raw.get(section, {}).items():
            for key in keys:
                if not (
                    isinstance(entry, dict) and isinstance(entry.get(key), str) and name in getattr(program, section)
                ):
                    continue
                if (mask := _masks(program, section, name, key)) is not None:
                    respelled[section][name][key] = spelled_condition(mask)
                    written.append((section, name, key))
    again = to_spec(respelled).program
    for section, name, key in written:
        assert _masks(again, section, name, key) == _masks(program, section, name, key), respelled[section][name][key]


@pytest.mark.parametrize(
    ('where', 'text'),
    [
        pytest.param('at(on, by=g[h])', 'at(on, by=g[h])', id='a-lookup'),
        pytest.param("g[h] == 'h1' AND NOT flag", "g[h] == 'h1' AND NOT flag", id='a-negated-conjunct'),
        pytest.param('(flag OR c > 1) AND flag', '(flag OR c > 1) AND flag', id='a-disjunction-in-a-conjunction'),
        pytest.param('flag AND (c > 1 AND c < 3)', 'flag AND (c > 1 AND c < 3)', id='a-right-nested-conjunction'),
        pytest.param('NOT (flag AND c > 1)', 'NOT (flag AND c > 1)', id='a-negated-conjunction'),
        pytest.param("g == 'it\\'s'", "g == 'it\\'s'", id='a-quote-in-a-label'),
        pytest.param('p', 'p', id='a-variable'),
        pytest.param("tag == 'x'", "tag == 'x'", id='a-label-parameter'),
        pytest.param('c <= 2.5 * k', 'c <= 2.5 * k', id='two-expressions'),
        pytest.param('position(g, within=g[h]) == -1', 'position(g, within=g[h]) == -1', id='a-position-in-a-group'),
        pytest.param('count(flag, over=g) >= 2', 'count(flag, over=g) >= 2', id='a-count'),
        pytest.param('shift(flag, along=g, offset=-1)', 'shift(flag, along=g, offset=-1)', id='a-shifted-condition'),
    ],
)
def test_str_of_a_condition_is_the_text_a_where_writes(where: str, text: str):
    """`str()` of a resolved condition was the dataclass repr, so a tool quoting one quoted mathspec's internals (#1118)."""
    model: dict[str, Any] = varied(
        SMALL_MODEL,
        **{
            'parameters.on': {'dims': ['h'], 'dtype': 'bool'},
            'variables.q': {'dims': ['g', 'h'], 'where': where},
        },
    )
    assert str(to_spec(model).program.variables['q'].where) == text


@pytest.mark.parametrize('label', ['2030-01-01', '2030-01-01T06:00:00'])
def test_a_date_reads_back_from_its_spelling(label: str):
    model: dict[str, Any] = {
        'dimensions': {'t': {'dtype': 'datetime'}},
        'variables': {'x': {'dims': ['t'], 'where': f"t >= '{label}'"}},
    }
    where = to_spec(model).program.variables['x'].where
    again = to_spec(varied(model, **{'variables.x.where': str(where)})).program.variables['x'].where
    assert again == where, str(where)


def test_str_of_an_expression_node_is_its_spelling():
    model: dict[str, Any] = varied(SMALL_MODEL, **{'expressions.e': 'sum(p, over=g, by=g[h]) + 2'})
    node = to_spec(model).program.expressions['e'].expression
    assert str(node) == spelled(node) == 'sum(p, over=[g], by=g[h]) + 2'


@pytest.mark.parametrize(
    ('expression', 'text'),
    [
        pytest.param('p - c * p', 'p - (c * p)', id='a-difference'),
        pytest.param('-p / 2', '(-p) / 2', id='a-sign'),
        pytest.param('sum(p, over=g, by=g[h])', 'sum(p, over=[g], by=g[h])', id='a-sum-through-a-mapping'),
        pytest.param('at(r, by=g[h])', 'at(r, by=g[h])', id='a-lookup'),
        pytest.param('at(r, by=g[h], missing=0)', 'at(r, by=g[h], missing=0)', id='a-filled-lookup'),
        pytest.param(
            "shift(p, along=g, offset=1, edge='wrap', within=g[h])",
            "shift(p, along=g, offset=1, edge='wrap', within=g[h])",
            id='a-shift-within-a-group',
        ),
        pytest.param('shift(p, along=g, offset=2, edge=0)', 'shift(p, along=g, offset=2, edge=0)', id='a-filled-edge'),
        pytest.param('sum_back(p, along=g, window=3)', 'sum_back(p, along=g, window=3)', id='a-window'),
    ],
)
def test_an_operand_is_spelled_as_a_file_writes_it(expression: str, text: str):
    model: dict[str, Any] = varied(SMALL_MODEL, **{'expressions.e': expression})
    assert spelled(to_spec(model).program.expressions['e'].expression) == text

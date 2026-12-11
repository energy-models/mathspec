# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The text a refusal prints for an operand resolves to the operand."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from mathspec._spelling import spelled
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

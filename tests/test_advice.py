# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""One door for every note that is decidable without data.

The unboundedness pass argues for itself in ``test_boundedness.py``; what is
pinned here is the never-an-axis pass, and that both reach a consumer through
the one call.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import get_args

import pytest

from mathspec import advice, to_spec
from mathspec.program import AdviceKind
from tests.fixtures import SMALL_MODEL, raw_of, varied

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'

#: ``h`` is the target of ``lk`` and nothing else reaches it; ``g`` is an axis.
TARGET_ONLY = varied(
    SMALL_MODEL,
    variables={'p': {'dims': ['g']}},
    objective={'sense': 'minimize', 'expression': 'sum(p * c)'},
)

#: The same with the mapping gone, so nothing reaches ``h`` at all.
UNREACHED = varied(TARGET_ONLY, mappings={})

#: A curve on ``p``, so the program of the file as written carries a piecewise entry and
#: the program of its expansion carries the rows. The objective drives ``p``
#: down unopposed by anything but the curve.
CURVED = varied(
    UNREACHED,
    objective={'sense': 'minimize', 'expression': 'sum(p)'},
    dimensions={'g': {'dtype': 'str'}, 'h': {'dtype': 'str'}, 'bp': {'dtype': 'int', 'ordered': True}},
    parameters={'c': {'dims': ['g']}, 'bp_x': {'dims': ['bp']}, 'bp_y': {'dims': ['bp']}},
    variables={'p': {'dims': ['g']}, 'cost': {'dims': ['g']}},
    piecewise={'curve': {'along': 'bp', 'dims': ['g'], 'links': {'p': ['p', 'bp_x'], 'cost': ['cost', 'bp_y']}}},
)


def test_a_dimension_nothing_reaches_is_named():
    (note,) = advice(UNREACHED)
    assert (note.kind, note.subject) == ('never-an-axis', 'h')
    assert str(note) == (
        "dimension 'h' is never used: nothing is indexed by it, nothing sums into it, and no mapping is declared "
        'under it or names it as its dim:. Remove it, or keep it if the entries that use it are still to be written.'
    )


@pytest.mark.parametrize(
    'patch',
    [
        pytest.param({}, id='targeted-by-a-mapping'),
        pytest.param(
            {'constraints': {'cap': {'dims': ['h'], 'expression': 'sum(p, over=g, by=g[h]) <= k'}}},
            id='grouping-into-it',
        ),
        pytest.param({'variables.r': {'dims': ['h']}}, id='indexing-by-it'),
    ],
)
def test_a_dimension_something_reaches_is_in_use(patch):
    assert not advice(varied(TARGET_ONLY, **patch)), (
        'a dimension a mapping targets, an entry indexes or a grouping groups by is in use'
    )


#: ``link`` is a dimension with members, and only the sum through it reaches ``b``.
THROUGH_A_TUPLE = {
    'dimensions': {'g': {}, 'b': {}, 'link': {'over': ['g', 'b']}},
    'variables': {'p': {'dims': ['g'], 'bounds': {'lower': 0}}},
    'objective': {'sense': 'minimize', 'expression': 'sum(p)'},
}


@pytest.mark.parametrize(
    'entry',
    [
        pytest.param(
            {'constraints.reach': {'dims': ['b'], 'expression': 'sum(p, over=g, by=link[b]) <= 1'}}, id='a-row'
        ),
        pytest.param(
            {'expressions.reach': {'dims': ['b'], 'expression': 'sum(p, over=g, by=link[b])'}}, id='a-named-expression'
        ),
    ],
)
def test_a_sum_reaches_what_it_groups_by_wherever_it_stands(entry):
    """A named expression that sums through `link` into `b` drew advice that both were never used (#1111)."""
    assert not advice(varied(THROUGH_A_TUPLE, **entry)), (
        'the dimension a sum groups into, and the one it reads, are in use in a named expression as in a row'
    )


#: A model with one note of each kind: nothing reaches `h`, and `p` is driven
#: down by the objective with an open lower bound and no constraint on it.
BOTH_KINDS = varied(UNREACHED, **{'objective.expression': 'sum(p)', 'variables.p.bounds': {'lower': None}})


def test_both_kinds_of_note_come_through_the_one_door():
    notes = advice(BOTH_KINDS)
    assert [(n.kind, n.subject) for n in notes] == [('never-an-axis', 'h'), ('unbounded', 'p')], (
        'the never-an-axis advice comes first, then the unboundedness advice'
    )


#: A spec whose only note is the third kind: `flow` is a column this file
#: reads and whatever it is layered onto builds. `p` is bounded on both sides
#: and every dimension is indexed, so neither other pass has anything to say.
READS_A_COLUMN = {
    'dimensions': {'g': {'dtype': 'str'}},
    'given': {'variables': {'flow': {'dims': ['g']}}},
    'variables': {'p': {'dims': ['g'], 'bounds': {'lower': 0, 'upper': 1}}},
    'constraints': {'tie': {'dims': ['g'], 'expression': 'p == flow'}},
}


def test_a_column_read_and_not_built_is_advised():
    (note,) = advice(READS_A_COLUMN)
    assert (note.kind, note.subject) == ('given', 'flow')
    assert 'layered onto provides it' in str(note), 'the note says whose job the column is'
    assert 'merge()' in str(note), 'and names the verb that folds the reading away where a sibling builds it'


def test_every_kind_a_consumer_can_pin_against_is_produced_here():
    kinds = {note.kind for note in (*advice(BOTH_KINDS), *advice(READS_A_COLUMN))}
    assert kinds == set(get_args(AdviceKind)), 'every kind a consumer can pin against is one these fixtures produce'


def _written(model: dict, tmp_path: Path) -> Path:
    """The model as a file on disk — JSON is YAML."""
    path = tmp_path / 'model.yaml'
    path.write_text(json.dumps(model))
    return path


@pytest.mark.parametrize(
    'form',
    [
        pytest.param(_written, id='a-path'),
        pytest.param(lambda model, _: model, id='a-mapping'),
        pytest.param(lambda model, _: to_spec(model), id='a-spec'),
        pytest.param(lambda model, _: to_spec(model).program, id='a-program'),
    ],
)
def test_the_answer_does_not_turn_on_which_state_it_is_asked_of(form, tmp_path):
    """A `Program` was advised of one kind and every other input of two (#210), with no signal that a rule had been skipped."""
    assert [(n.kind, n.subject) for n in advice(form(BOTH_KINDS, tmp_path))] == [
        ('never-an-axis', 'h'),
        ('unbounded', 'p'),
    ], 'one model, one answer, whichever of the four the caller happens to hold'


@pytest.mark.parametrize(
    'arrive',
    [
        pytest.param(lambda model: model, id='a-mapping'),
        pytest.param(to_spec, id='a-spec'),
        pytest.param(lambda model: to_spec(model).program, id='a-program'),
    ],
)
def test_a_curve_is_read_as_the_rows_it_states_however_the_model_arrives(arrive):
    """Advice expanded a curve on the caller's behalf, then refused one left as written; a program with a
    piecewise entry was once let through and advised on the file's rows as if the curve stated none.

    A curve states its rows the way a set does: each link names the variables
    a link row would. Nothing is expanded, and the answer is the expansion's.
    """
    rows = [(n.kind, n.subject) for n in advice(to_spec(CURVED).expand('piecewise'))]
    assert rows == [('never-an-axis', 'h')], 'the link row holds p, so only the unreached dimension draws a note'
    assert [(n.kind, n.subject) for n in advice(arrive(CURVED))] == rows, 'the entry and its rows get one answer'


@pytest.mark.parametrize('example', ['piecewise', 'piecewise_lp', 'piecewise_ragged', 'sos'])
def test_every_shipped_formulation_gets_the_answer_its_expansion_gets(example):
    """The claim of the test above on every model the repository ships with a `piecewise:` or `sos:` entry.

    As shipped, each example's constraints hold its variables, so the answer
    was empty however the curve was read and the test passed with the curve
    ignored. With the constraints gone and the cost maximized, the curve is
    all that holds ``op_cost``.
    """
    raw = varied(raw_of(EXAMPLES / f'{example}.yaml'), constraints={}, **{'objective.sense': 'maximize'})
    assert [(n.kind, n.subject) for n in advice(varied(raw, piecewise={}))] == [('unbounded', 'op_cost')], (
        'without its curve nothing holds op_cost, so the answer below turns on reading the curve'
    )
    spec = to_spec(raw)
    as_written = [(n.kind, n.subject) for n in advice(spec)]
    assert as_written == [(n.kind, n.subject) for n in advice(spec.expand())] == [], (
        'one model, one answer, entry or rows'
    )

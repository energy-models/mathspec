# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Every node a `Program` can carry is one some file actually lowers to.

The lowering-side sibling of `test_the_golden_model_carries_every_node_kind_the_walk_renders`,
on a fixture of its own because rendering accepts what lowering refuses.

Without this, a node can join `Expression` with nothing producing it and
the suite stays green — `assert_never` fires only where some test happens to
lower a file that uses the construct. That is how `cases:` reached a release
candidate unlowerable.
"""

from __future__ import annotations

from pathlib import Path
from typing import get_args

import pytest

from mathspec import to_spec
from mathspec.program import (
    Add,
    And,
    Comparison,
    Constant,
    Count,
    Defined,
    DimensionTable,
    Divide,
    Dual,
    Expression,
    Join,
    JoinColumns,
    Label,
    Mask,
    Multiply,
    Negate,
    Not,
    Or,
    ParameterReference,
    Position,
    Power,
    Program,
    Region,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
    walk,
    walk_regions,
)

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'every_program_node.yaml'


def _expressions(program: Program) -> list[Expression]:
    """Every tree a program hangs on to, wherever it hangs it, a `where:` and a `when:` among them.

    Bounds and named expressions among them: a node reachable only from an
    entry the math never reads — `Dual` is the only such node — is still a
    node a consumer has to build.
    """
    trees = [side for c in program.constraints.values() for side in (c.lhs, c.rhs)]
    trees += [bound for v in program.variables.values() for bound in (v.lower, v.upper)]
    trees += [e.expression for e in program.expressions.values()]
    if program.objective is not None:
        trees.append(program.objective.expression)
    entries = (*program.constraints.values(), *program.variables.values(), *program.parameters.values())
    trees += [entry.where.root for entry in entries if entry.where is not None]
    trees += [named.condition for named in program.conditions.values()]
    trees += [mask.root for _, regions in walk_regions(*trees) for mask in regions]
    return trees


@pytest.fixture(scope='module')
def kinds() -> tuple[set[str], set[str]]:
    """The node classes the fixture lowers to, and the ones `Expression` declares."""
    program = to_spec(FIXTURE).program
    reached = {type(node).__name__ for node in walk(*_expressions(program))}
    declared = {node.__name__ for node in get_args(Expression)}
    return reached, declared


def test_every_program_node_is_one_some_file_lowers_to(kinds):
    """A node nothing produces is a node no consumer has been asked to build."""
    reached, declared = kinds
    assert declared <= reached, (
        f'{FIXTURE.name} lowers to none of {sorted(declared - reached)}. A node no file reaches is '
        f'one whose lowering nobody has run — add an entry using the construct it stands for.'
    )


def test_the_fixture_carries_nothing_the_program_has_no_node_for(kinds):
    """The other direction, so the fixture cannot drift into asserting nothing."""
    reached, declared = kinds
    assert reached <= declared, f'{FIXTURE.name} lowers to {sorted(reached - declared)}, which is not a program node'


COST = ParameterReference('cost', dims=('g',))
ON = ParameterReference('on', dims=('g',), dtype='bool')
BUILT = VariableReference('x', dims=('g',))
ZONES = JoinColumns('g', DimensionTable((('g', 'g'), ('zone', 'zone')), key=('g',)), ('zone',), ('g',))


@pytest.mark.parametrize(
    ('build', 'error', 'names'),
    [
        pytest.param(lambda: Not(COST), TypeError, 'Not', id='not-of-a-number'),
        pytest.param(lambda: And(COST, ON), TypeError, 'And', id='and-left-a-number'),
        pytest.param(lambda: And(ON, COST), TypeError, 'And', id='and-right-a-number'),
        pytest.param(lambda: Or(COST, ON), TypeError, 'Or', id='or-left-a-number'),
        pytest.param(lambda: Or(ON, COST), TypeError, 'Or', id='or-right-a-number'),
        pytest.param(lambda: Comparison(BUILT, '>', Constant(0.0)), ValueError, 'Comparison', id='a-variable-side'),
        pytest.param(
            lambda: Comparison(COST, '<', Sum(Multiply(COST, BUILT), ())),
            ValueError,
            'Comparison',
            id='a-variable-deep-in-a-side',
        ),
        pytest.param(
            lambda: Comparison(Label('g', dims=('g',)), '==', Constant(1.0)),
            TypeError,
            'Comparison',
            id='a-label-against-a-number',
        ),
        pytest.param(
            lambda: Comparison(COST, '==', Constant('a')), TypeError, 'Comparison', id='a-number-against-a-label'
        ),
        pytest.param(
            lambda: Comparison(Negate(Dual('c', dims=('g',))), '>', Constant(0.0)),
            ValueError,
            'Comparison',
            id='a-dual-deep-in-a-side',
        ),
        pytest.param(lambda: Defined(Add(COST, COST)), TypeError, 'Defined', id='defined-of-arithmetic'),  # pyrefly: ignore[bad-argument-type]: the refused shape
        pytest.param(lambda: Count(COST, ('g',)), TypeError, 'Count', id='a-count-of-a-number'),
        pytest.param(lambda: Mask(Constant(1)), TypeError, 'Mask', id='a-mask-of-a-number'),
        pytest.param(lambda: Mask(Add(COST, COST)), TypeError, 'Mask', id='a-mask-of-arithmetic'),
        pytest.param(lambda: Mask(COST), TypeError, 'Mask', id='a-mask-of-a-parameter-value'),
    ],
)
def test_a_hand_built_condition_the_resolver_never_builds_is_refused(build, error, names):
    """A node built by hand is held to what resolution decides at load, which the node classes no longer type."""
    with pytest.raises(error, match=names):
        build()


@pytest.mark.parametrize(
    ('build', 'names'),
    [
        pytest.param(lambda: Negate(ON), 'Negate', id='negate'),
        pytest.param(lambda: Add(Not(ON), Constant(1)), 'Add', id='add-left'),
        pytest.param(lambda: Add(Constant(1), Not(ON)), 'Add', id='add-right'),
        pytest.param(lambda: Multiply(COST, Constant(True)), 'Multiply', id='multiply'),
        pytest.param(lambda: Power(COST, ON), 'Power', id='power'),
        pytest.param(lambda: Divide(COST, ON), 'Divide', id='divide'),
        pytest.param(lambda: Sum(ON, ()), 'Sum', id='sum'),
        pytest.param(lambda: WindowSum(ON, 'g', 2, wrap=False), 'WindowSum', id='window-sum'),
        pytest.param(lambda: Region(Mask(ON), ON), 'Region', id='the-value-of-a-region'),
        pytest.param(lambda: Add(Label('g', dims=('g',), dtype='int'), COST), 'Add', id='a-label'),
        pytest.param(lambda: Add(Position('g'), COST), 'Add', id='a-position'),
        pytest.param(lambda: Add(Count(ON, ('g',)), COST), 'Add', id='a-count'),
        pytest.param(lambda: Translate(Constant('a'), 'g', 1, wrap=False), 'Translate', id='a-translated-label'),
        pytest.param(lambda: Join(Position('g'), ZONES), 'Join', id='a-joined-position'),
        pytest.param(lambda: Translate(ON, 'g', 1, wrap=False, fill=3.0), 'fill', id='a-translated-condition-filled'),
        pytest.param(lambda: Join(ON, ZONES, fill=0.0), 'fill', id='a-joined-condition-filled'),
    ],
)
def test_hand_built_arithmetic_the_resolver_never_builds_is_refused(build, names):
    """Arithmetic over a condition was built without a word, and no file loads to it."""
    with pytest.raises(TypeError, match=names):
        build()


@pytest.mark.parametrize(
    'build',
    [
        pytest.param(
            lambda: Comparison(Count(Defined(BUILT), ('g',)), '>=', Constant(1.0)), id='a-count-of-rows-built'
        ),
        pytest.param(lambda: Comparison(ON, '==', Constant(1.0)), id='a-bool-against-a-number'),
        pytest.param(lambda: Not(And(ON, Or(ON, Defined(BUILT)))), id='connectives-of-conditions'),
    ],
)
def test_a_condition_the_resolver_builds_is_admitted(build):
    """The guards refuse no shape a file loads to: a count reads where a variable is built, not its value."""
    build()

# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The condition grammar and the ``Unresolved*`` nodes it emits, package-private.

A condition is a boolean algebra over comparisons, and a comparison's
sides are the expression grammar's own arithmetic. What a side *is* — a
parameter, a dimension, a relation column, a ``position()`` — only the spec
knows, so the grammar hands both sides over bare and
[`mathspec._resolution`][] reads them. The resolved vocabulary lives in
[`mathspec.program`][].
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, cast, get_args

import pyparsing as pp

from mathspec._expression_parser import (
    ARITHMETIC,
    COLUMNS,
    NAME,
    ArithmeticNode,
    KeywordNode,
    NameNode,
    children,
    keywords,
    parse_text,
)
from mathspec._frozen import Frozen
from mathspec.program import (
    And,
    BooleanLiteral,
    ComparisonOperator,
    Condition,
    Connective,
    Not,
    Or,
    condition_children,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

# ---------------------------------------------------------------------------
# AST nodes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ColumnNode:
    """``relation[column]`` on a side of a comparison, which reads one column at the frame's coordinates."""

    relation: str
    column: str

    @property
    def shown(self) -> str:
        """The column as the file wrote it, for an error message."""
        return f'{self.relation}[{self.column}]'


@dataclass(frozen=True)
class UnresolvedConditionCallNode:
    """``<name>(<condition>[, <kwarg>…])`` — an operator reading a condition rather than arithmetic.

    The expression grammar cannot carry this shape: its call rule takes
    arithmetic arguments, and a condition is not arithmetic. So the where
    grammar reads it, and resolution decides which operator the name is and
    what the kwargs mean. ``kwargs`` is held and hashed as
    [`FunctionCallNode`][mathspec._expression_parser.FunctionCallNode] holds its own.
    """

    name: str
    operand: Condition | UnresolvedConditionNode
    kwargs: Mapping[str, ArithmeticNode] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, 'kwargs', Frozen(self.kwargs))


@dataclass(frozen=True)
class UnresolvedCountNode:
    """``count(<condition>, over=<dim>) <op> <number>`` — a count against a literal.

    Its own node rather than an [`UnresolvedComparisonNode`][] with a call
    on the left: every other comparison has arithmetic on both sides, and
    widening that one to carry a condition would widen every reader of a side
    with it. ``operand`` is ``None`` for ``count(over=<dim>)``, which counts
    every label.
    """

    operand: Condition | UnresolvedConditionNode | None
    kwargs: Mapping[str, ArithmeticNode] = field(hash=False)
    op: ComparisonOperator
    value: ArithmeticNode

    def __post_init__(self) -> None:
        object.__setattr__(self, 'kwargs', Frozen(self.kwargs))


@dataclass(frozen=True)
class UnresolvedComparisonNode:
    """``side <op> side`` before the sides are read; ``_condition_resolver.py`` decides what each is.

    A side is the expression grammar's arithmetic, so a name, a number and a
    ``position(...)`` call all arrive as the nodes an expression would carry
    them in, a quoted label as the [`KeywordNode`][] a quoted kwarg is, and a
    relation column in a node of its own.
    """

    left: ArithmeticNode | ColumnNode
    op: ComparisonOperator
    right: ArithmeticNode | ColumnNode | KeywordNode


UnresolvedConditionNode = NameNode | UnresolvedComparisonNode | UnresolvedConditionCallNode | UnresolvedCountNode

ParsedCondition = Condition | UnresolvedConditionNode | ArithmeticNode | ColumnNode | KeywordNode


# ---------------------------------------------------------------------------
# Grammar
# ---------------------------------------------------------------------------


def _condition_call(tokens: pp.ParseResults) -> UnresolvedConditionCallNode:
    """The call node, with a keyword given twice refused as the arithmetic grammar refuses it."""
    name, operand, *pairs = tokens
    return UnresolvedConditionCallNode(name, operand, keywords(name, pairs))


def _labels_count(tokens: pp.ParseResults) -> UnresolvedCountNode:
    """``count(over=<dim>) <op> <number>``, with a keyword given twice refused as a call refuses it."""
    name, *pairs, op, value = tokens
    return UnresolvedCountNode(None, keywords(name, pairs), op, value)


def _uncompared_labels(tokens: pp.ParseResults) -> UnresolvedConditionCallNode:
    """``count(over=<dim>)`` standing as a condition, as a call so that resolution refuses it as it refuses ``count(<condition>, over=<dim>)``."""
    name, *pairs = tokens
    return UnresolvedConditionCallNode(name, BooleanLiteral(True), keywords(name, pairs))


def _build_condition_grammar() -> pp.ParserElement:
    """Build the pyparsing grammar for conditions.

    Both quote characters are accepted because YAML already owns one of them.
    ``NOT`` binds tightest, then ``AND``, then ``OR``. A comparison is tried
    before a bare name, since its left side begins with one.
    """
    condition = pp.Forward()

    true_lit = pp.CaselessKeyword('True').set_parse_action(lambda: BooleanLiteral(True))
    false_lit = pp.CaselessKeyword('False').set_parse_action(lambda: BooleanLiteral(False))

    name = pp.Regex(NAME)
    # pyrefly: ignore[implicit-any-lambda]
    column = (name + pp.Suppress('[') + name + pp.Suppress(']')).set_parse_action(lambda t: ColumnNode(t[0], t[1]))
    quoted = (pp.QuotedString("'", esc_char='\\') | pp.QuotedString('"', esc_char='\\')).set_parse_action(
        # pyrefly: ignore[implicit-any-lambda]
        lambda t: KeywordNode(t[0])
    )
    comparator = pp.one_of(list(get_args(ComparisonOperator)))

    kwarg = (name + pp.Suppress('=') + (quoted | COLUMNS | ARITHMETIC)).set_parse_action(lambda t: (t[0], t[1]))

    def _call(head: pp.ParserElement) -> pp.ParserElement:
        """``<head>(<condition>[, <kwarg>…])`` — the one shape whose operand is a condition.

        ``count`` is spelled in the grammar rather than left to resolution, as
        ``position`` is, because only the grammar can decide to read its
        argument as a condition. Every other condition-taking call stands where
        arithmetic cannot, so the comparison above it has already been tried
        and the name is free.
        """
        return (
            head + pp.Suppress('(') + condition + pp.ZeroOrMore(pp.Suppress(',') + kwarg) + pp.Suppress(')')
        ).set_parse_action(_condition_call)

    count = pp.CaselessKeyword('count')
    count_call = _call(count)
    condition_call = _call(name.copy())
    labels_call = count + pp.Suppress('(') + kwarg + pp.ZeroOrMore(pp.Suppress(',') + kwarg) + pp.Suppress(')')

    count_comparison = (count_call + comparator + ARITHMETIC).set_parse_action(
        # pyrefly: ignore[implicit-any-lambda]
        lambda t: UnresolvedCountNode(t[0].operand, t[0].kwargs, t[1], t[2])
    ) | (labels_call + comparator + ARITHMETIC).set_parse_action(_labels_count)
    uncompared_labels = labels_call.copy().set_parse_action(_uncompared_labels)
    comparison = (
        (column | ARITHMETIC) + comparator + (quoted | column | ARITHMETIC)
        # pyrefly: ignore[implicit-any-lambda]
    ).set_parse_action(lambda t: UnresolvedComparisonNode(t[0], t[1], t[2]))
    # pyrefly: ignore[implicit-any-lambda]
    existence = name.copy().set_parse_action(lambda t: NameNode(t[0]))

    atom = (
        true_lit
        | false_lit
        | count_comparison
        | comparison
        | condition_call
        | uncompared_labels
        | existence
        | (pp.Suppress('(') + condition + pp.Suppress(')'))
    )

    NOT = pp.CaselessKeyword('NOT').suppress()
    # pyrefly: ignore[implicit-any-lambda]
    not_expr = (NOT + atom).set_parse_action(lambda t: Not(t[0])) | atom

    AND = pp.CaselessKeyword('AND').suppress()
    and_expr = not_expr + pp.ZeroOrMore(AND + not_expr)
    and_expr.set_parse_action(_folder(And))

    OR = pp.CaselessKeyword('OR').suppress()
    or_expr = and_expr + pp.ZeroOrMore(OR + and_expr)
    or_expr.set_parse_action(_folder(Or))

    condition <<= or_expr
    return condition


def _folder(node_type: type[And] | type[Or]) -> Callable[[pp.ParseResults], Condition | UnresolvedConditionNode]:
    """A parse action left-folding a flat operator chain into *node_type*."""

    def fold(tokens: pp.ParseResults) -> Condition | UnresolvedConditionNode:
        items: list[Condition | UnresolvedConditionNode] = list(tokens)
        result = items[0]
        for item in items[1:]:
            result = node_type(cast('Condition', result), cast('Condition', item))
        return result

    return fold


_CONDITION_GRAMMAR = _build_condition_grammar()


def _named_rewrite(text: str, loc: int) -> str | None:
    """The rewrite for a connective habit of pandas or C, or a comparison of several columns, or ``None``.

    ``!=``, ``<`` and ``>`` are legal here, so only the tokens no condition
    admits are diagnosed. The grammar gives up at the bracket of
    ``relation[a, b]``, since a comparison reads one column.
    """
    rest = text[loc:].lstrip()
    if rest.startswith('&'):
        return "'&' is not a condition operator. Write AND."
    if rest.startswith('|'):
        return "'|' is not a condition operator. Write OR."
    if rest.startswith(('~', '!')) and not rest.startswith('!='):
        return f"'{rest[0]}' is not a condition operator. Write NOT before the condition."
    if rest.startswith('=') and not rest.startswith('=='):
        return "'=' is not a comparison. Write ==."
    if (listed := re.match(rf'\[\s*({NAME}(?:\s*,\s*{NAME})+)\s*\]', rest)) and (
        before := re.search(rf'({NAME})\s*$', text[:loc])
    ):
        relation, columns = before.group(1), [c.strip() for c in listed.group(1).split(',')]
        each = ' AND '.join(f'{relation}[{column}] == …' for column in columns)
        return f"a comparison reads one column of '{relation}'. Compare each column on its own: {each}."
    return None


_DEEP_REWRITE = (
    'Declare a parameter or relation carrying part of the test and name that here, or split the '
    'entry into two, each masked by one half.'
)


def nested(node: ParsedCondition) -> tuple[ParsedCondition, ...]:
    """What a condition nests through: a connective's operands, a comparison's sides, and a call's condition."""
    if isinstance(node, UnresolvedCountNode):
        counted = () if node.operand is None else (node.operand,)
        return (*counted, *node.kwargs.values(), node.value)
    if isinstance(node, UnresolvedConditionCallNode):
        return (node.operand, *node.kwargs.values())
    if isinstance(node, UnresolvedComparisonNode):
        return (node.left, node.right)
    if isinstance(node, ArithmeticNode):
        return children(node)
    if isinstance(node, Connective):
        return condition_children(node)
    return ()


@lru_cache(maxsize=4096)
def parse_condition(text: str) -> Condition | UnresolvedConditionNode:
    """Parse a condition into an AST, its leaves still unresolved.

    The connectives and literals are the resolved vocabulary's own; the leaves
    naming entries are a bare [`NameNode`][] or an ``Unresolved*``
    node, which only [`resolve_condition`][mathspec._resolution.resolve_condition] takes.

    Raises:
        SchemaError: If *text* is not a condition of the language. A
            predictable mistake — ``&``/``|``/``~``/``!`` for a connective, a
            lone ``=`` — is named with its rewrite beside the grammar's own
            complaint. A side nesting past what an expression may is refused
            as an expression is.
    """
    return cast(
        'Condition | UnresolvedConditionNode',
        parse_text(_CONDITION_GRAMMAR, text, 'condition', _named_rewrite, nested, _DEEP_REWRITE),
    )

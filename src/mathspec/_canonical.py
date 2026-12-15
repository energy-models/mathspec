# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The normal form behind ``Spec.to_yaml(canonical=True)`` — one text for every file that means the same thing."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Literal, cast

from mathspec._grammar import parse
from mathspec._operators import MISSING_ABSENT
from mathspec._syntax import (
    AndNode,
    BinaryOperatorNode,
    ColumnsNode,
    ComparisonNode,
    FunctionCallNode,
    KeywordNode,
    NameListNode,
    OrNode,
    UnaryOperatorNode,
    operand,
    with_children,
)
from mathspec._yaml import dump_yaml

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from mathspec._syntax import ParsedNode
    from mathspec.spec import Spec

Sign = Literal['+', '-']

_EXPRESSION_KEYS = ('expression', 'otherwise', 'template')

_CONDITION_KEYS = ('where', 'when', 'condition', 'holds')


def _signed(sign: Sign, node: ParsedNode) -> tuple[Sign, ParsedNode]:
    """One term with a leading sign folded into the sign it is written under.

    ``+ -x`` is ``- x`` and ``- -x`` is ``+ x``, so a term sorts and prints
    under one spelling however the file wrote it. Folding is also what makes
    the walk the inverse of [`_sum`][mathspec._canonical._sum], which writes a leading minus term as
    the negation it is — without it a second pass would read that minus as part
    of the term and sort by it.
    """
    while isinstance(node, UnaryOperatorNode):
        if node.op == '-':
            sign = '-' if sign == '+' else '+'
        node = node.operand
    return sign, node


def _signed_terms(node: ParsedNode, sign: Sign = '+') -> Iterator[tuple[Sign, ParsedNode]]:
    """The sum *node* stands for under *sign*, as each term with the sign it carries.

    A sum under a plus is spliced into the sum around it, on either side. A
    group left whole here would be printed into flat text and read back as one
    term per line, which is a different tree from the one printed — the two
    bugs in #530 were both that.

    A sum under a minus keeps its brackets and stays one term, so
    ``a - (b - c)`` is not redistributed into ``a - b + c``. Splicing it would
    flip every sign inside, which rewrites what the file wrote rather than
    ordering it.
    """
    sign, node = _signed(sign, node)
    if sign == '+' and isinstance(node, BinaryOperatorNode) and node.op in ('+', '-'):
        yield from _signed_terms(node.left)
        yield from _signed_terms(node.right, node.op)
    else:
        yield sign, node


def _factors(node: ParsedNode) -> Iterator[ParsedNode]:
    """The product *node* is, as its factors, on either side.

    A division stays one factor, its own node. A product is spliced for the
    reason a sum is: ``(a * b) * c`` and ``a * (b * c)`` print the same flat
    text, so a group left whole here would not survive being read back.
    """
    if isinstance(node, BinaryOperatorNode) and node.op == '*':
        yield from _factors(node.left)
        yield from _factors(node.right)
    else:
        yield node


def _order(term: tuple[Sign, ParsedNode]) -> tuple[str, Sign]:
    """The key a term of a sum sorts under: the text it prints as, then the sign it is written under.

    The sign is the tie-breaker rather than part of the text, so ``a - b`` and
    ``b - a`` order their terms alike and differ only in which one is negative.
    """
    sign, node = term
    return str(node), sign


def _sum(terms: list[tuple[Sign, ParsedNode]]) -> ParsedNode:
    """The terms back into one left-leaning spine, a leading minus becoming the sign it was."""
    sign, first = terms[0]
    built: ParsedNode = first if sign == '+' else UnaryOperatorNode('-', first)
    for sign, term in terms[1:]:
        built = BinaryOperatorNode(sign, built, term)
    return built


def _default(call: str, key: str, value: ParsedNode) -> bool:
    """Whether ``key=value`` says what leaving it out says: ``missing='absent'`` of ``at``, and of no macro."""
    return call == 'at' and key == 'missing' and value == KeywordNode(MISSING_ABSENT)


def normalised(node: ParsedNode) -> ParsedNode:
    """*node* with every order the math and the logic do not fix put into one order.

    Sorting is by the text an operand prints as, which is a total order over
    trees: a printed tree parses back to the tree it came from, so two
    operands that print alike are one tree. Addition, multiplication, ``AND``
    and ``OR`` commute and are sorted. A list of names and the columns of a
    dimension table name a set, and are sorted too. Subtraction, division,
    exponentiation, the sides of a comparison and a call's positional
    arguments are not, and keep the order the file wrote.

    Each term and factor is flattened *after* it is normalised as well as
    before, because normalising reveals sums and products the written tree
    hid — a unary plus over a product is one factor until the plus is folded
    away. A group left whole here would print into flat text and read back as
    several terms, which is a different tree from the one printed.
    """
    if isinstance(node, FunctionCallNode):
        return FunctionCallNode(
            node.name,
            tuple(normalised(arg) for arg in node.args),
            {
                key: normalised(value)
                for key, value in sorted(node.kwargs.items())
                if not _default(node.name, key, value)
            },
        )
    if isinstance(node, NameListNode):
        return NameListNode(tuple(sorted(node.names)))
    if isinstance(node, ColumnsNode):
        return ColumnsNode(node.table, tuple(sorted(node.columns)))
    if isinstance(node, UnaryOperatorNode):
        sign, inner = _signed('+', node)
        under = normalised(inner)
        return under if sign == '+' else UnaryOperatorNode('-', under)
    if isinstance(node, BinaryOperatorNode) and node.op in ('+', '-'):
        terms: list[tuple[Sign, ParsedNode]] = []
        for sign, term in _signed_terms(node):
            terms.extend(_signed_terms(normalised(term), sign))
        return _sum(sorted(terms, key=_order))
    if isinstance(node, BinaryOperatorNode) and node.op == '*':
        factors: list[ParsedNode] = []
        for factor in _factors(node):
            factors.extend(_factors(normalised(factor)))
        factors.sort(key=str)
        product = factors[0]
        for factor in factors[1:]:
            product = BinaryOperatorNode('*', product, factor)
        return product
    if isinstance(node, (AndNode, OrNode)):
        items = sorted((normalised(item) for item in _chain(node)), key=partial(_chained, chain=node))
        chained = items[0]
        for item in items[1:]:
            chained = type(node)(chained, item)
        return chained
    return with_children(node, normalised)


def _chained(item: ParsedNode, chain: AndNode | OrNode) -> str:
    """One operand of a chain as it prints there: an ``OR`` under an ``AND``, which binds tighter, in brackets."""
    return f'({item})' if isinstance(chain, AndNode) and isinstance(item, OrNode) else str(item)


def _chain(node: AndNode | OrNode) -> Iterator[ParsedNode]:
    """The operands of a chain of one connective, on either side, as the grammar folds ``a AND b AND c``."""
    for item in (node.left, node.right):
        if type(item) is type(node):
            yield from _chain(item)
        else:
            yield item


def laid_out(node: ParsedNode) -> str:
    """*node* as text, one term of its leading sum per line.

    A term that changes is then one line of a diff rather than a rewritten
    expression. Every line after the first opens with its own sign, and a
    comparison's operator opens the last, which is text the grammar reads back
    as the same tree. An expression of one term stays on one line.

    Each term is bracketed the way any operand is, and the first through
    [`_sum`][mathspec._canonical._sum], because a line is read back as part of the whole: ``- b - c``
    under a leading ``a`` is ``a - b - c``, where the term written was
    ``(b - c)``. An expression of one term is one line, operator and all.
    """
    head = node.left if isinstance(node, ComparisonNode) else node
    terms = list(_signed_terms(head))
    if len(terms) < 2:
        return str(node)
    lines = [str(_sum(terms[:1]))]
    lines += [f'{sign} {operand(term)}' for sign, term in terms[1:]]
    if isinstance(node, ComparisonNode):
        lines.append(f'{node.op} {node.right}')
    return '\n'.join(lines)


def canonical_text(text: str) -> str:
    """One expression string in the normal form, parsed and printed rather than edited."""
    return laid_out(normalised(parse(text)))


def canonical_condition(text: str) -> str:
    """One condition string in the normal form, parsed and printed rather than edited.

    The keywords print in upper case, and a bracket only where the grammar
    needs one, and around a comparison under ``NOT``, which a reader would
    otherwise take for a negated name.
    """
    return str(normalised(parse(text)))


def _canonical_entry(entry: object) -> object:
    """One entry, with every expression under it normalised and everything else untouched."""
    if isinstance(entry, dict):
        return {key: _canonical_field(key, value) for key, value in entry.items()}
    if isinstance(entry, list):
        return [_canonical_entry(item) for item in entry]
    return entry


def _canonical_links(links: dict[str, object]) -> dict[str, object]:
    """A piecewise entry's links by name, in the order the file wrote them.

    A link in the list form carries its expression in the first position. A
    walk is written as a mapping, whose ``expression`` is already in the normal
    form.
    """
    return {
        name: [canonical_text(cast('str', link[0])), *link[1:]] if isinstance(link, list) else link
        for name, link in links.items()
    }


def _canonical_entries(section: dict[str, object], *, bare: Callable[[str], str] | None = None) -> dict[str, object]:
    """One section's entries, each with its expressions and conditions in the normal form.

    A named expression, a named condition and an assumption written on one
    line serialise back as a bare string, which is the expression or the
    condition itself, so *bare* normalises it too.
    """
    return {
        name: bare(entry) if bare is not None and isinstance(entry, str) else _canonical_entry(entry)
        for name, entry in section.items()
    }


def _canonical_field(key: str, value: object) -> object:
    """One field of an entry in the normal form, an expression or a condition being the ones it rewrites."""
    if key in _EXPRESSION_KEYS and isinstance(value, str):
        return canonical_text(value)
    if key in _CONDITION_KEYS and isinstance(value, str):
        return canonical_condition(value)
    return _canonical_entry(value)


_BARE: dict[str, Callable[[str], str]] = {
    'expressions': canonical_text,
    'conditions': canonical_condition,
    'assumptions': canonical_condition,
}


def canonical_dict(spec: Spec) -> dict[str, object]:
    """The spec as plain data, in the form two files that state the same spec share.

    Every expression and every condition is printed from its parsed tree, so
    what is left of a difference is a difference in the spec. The entries of
    each section, the ones under each kind of ``given:`` too, a ``dims:``
    list and each side of a dimension table, and the regions under ``cases:`` arrive
    sorted by name, as the spec holds them. The order of a piecewise entry's
    links is left as written.

    Args:
        spec: The loaded spec.

    Returns:
        Plain data, ready for [`canonical_yaml`][mathspec._canonical.canonical_yaml].
        Loading it gives the same spec back, and not a `Spec` equal to *spec*:
        an expression reprinted in the normal form is a different string.
    """
    data = spec.model_dump(exclude_defaults=True)
    built: dict[str, object] = {}
    for section, value in data.items():
        if section == 'given' and isinstance(value, dict):
            built[section] = {kind: _canonical_entries(entries) for kind, entries in sorted(value.items())}
        elif isinstance(value, dict) and section != 'objective':
            built[section] = _canonical_entries(value, bare=_BARE.get(section))
        else:
            built[section] = _canonical_entry(value)
    piecewise = built.get('piecewise')
    if isinstance(piecewise, dict):
        for entry in piecewise.values():
            entry['links'] = _canonical_links(entry['links'])
    return built


def canonical_yaml(spec: Spec) -> str:
    """The file a reviewer diffs — [`canonical_dict`][mathspec._canonical.canonical_dict] as YAML, each expression term on its own line."""
    return dump_yaml(canonical_dict(spec))

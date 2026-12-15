# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The one grammar of the language, its parser, and the closed set of built-in operators.

An expression and a condition are written in one grammar and parse to one
tree ([`mathspec._syntax`][]). The grammar reads what was written and decides
nothing about what it means: that a constraint holds one comparison, that
``AND`` joins truth values, that ``edge=`` takes a label, are rules of
[`mathspec._resolution`][], which has the spec to say them with.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import cache, lru_cache, reduce
from typing import TYPE_CHECKING, Literal, NamedTuple, cast, get_args

from lark import Lark, Token, Transformer, v_args
from lark.exceptions import UnexpectedCharacters, UnexpectedInput, UnexpectedToken

from mathspec._syntax import (
    MAX_DEPTH,
    AndNode,
    BinaryOperator,
    BinaryOperatorNode,
    BooleanNode,
    ColumnsNode,
    ComparisonNode,
    FunctionCallNode,
    KeywordNode,
    NameListNode,
    NameNode,
    NotNode,
    NumberNode,
    OrNode,
    ParsedNode,
    UnaryOperator,
    UnaryOperatorNode,
    children,
    depth,
)
from mathspec.errors import SchemaError
from mathspec.program import ComparisonOperator

if TYPE_CHECKING:
    from collections.abc import Iterable


NAME = r'[a-zA-Z_][a-zA-Z0-9_]*'

REAL = r'[0-9]+\.[0-9]*([eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+'

RESERVED = ('AND', 'OR', 'NOT', 'True', 'False')
"""The words of the language. A name spelled as one of them, in any case, is the word, wherever it stands."""

RESERVED_WORDS = f'one of {", ".join(RESERVED[:-1])} and {RESERVED[-1]}, which the language reserves in any case'
"""How a refusal says a word is reserved."""

NAME_RULE = (
    f'Start it with a letter or an underscore, then use only letters, digits or underscores. It may not be '
    f'{RESERVED_WORDS}.'
)
"""What a refusal of a name tells the file to write instead."""

NO_INFINITY = (
    'The language has no infinite value, so a side with no limit has no row. Delete the comparison, or leave '
    'the row out of the data and declare missing: absent on the parameter.'
)
"""What a refusal of a spelling of infinity in an expression tells the file to write instead."""

_GRAMMAR = rf"""
?start: disjunction
?disjunction: conjunction (_OR conjunction)*
?conjunction: negation (_AND negation)*
?negation: _NOT comparison -> negated
         | comparison
?comparison: sum (COMPARATOR sum)?
?sum: product (ADD product)*
?product: unary (MUL unary)*
?unary: ADD unary -> signed
      | power
?power: atom (_POW unary)?
?atom: NUMBER -> number
     | NAME -> name
     | STRING -> label
     | (TRUE | FALSE) -> boolean
     | NAME _LSQB names _RSQB -> columns
     | _LSQB names _RSQB -> name_list
     | NAME _LPAR (argument (_COMMA argument)*)? _RPAR -> call
     | _LPAR disjunction _RPAR
?argument: NAME _EQUAL disjunction -> keyword
         | disjunction
names: NAME (_COMMA NAME)*

NAME: /{NAME}/
NUMBER: /(?:{REAL}|[0-9]+)(?![A-Za-z_0-9.])/
STRING: /'(?:\\.|[^'\n\r\\])*'|"(?:\\.|[^"\n\r\\])*"/
COMPARATOR: /<=|>=|==|!=|<|>/
ADD: /[+-]/
MUL: /[*\/]/
_POW: "**"
_LPAR: "("
_RPAR: ")"
_LSQB: "["
_RSQB: "]"
_COMMA: ","
_EQUAL: "="
%declare _AND _OR _NOT TRUE FALSE
%ignore /[ \t\r\n]+/
"""

_RESERVED_UPPER = frozenset(word.upper() for word in RESERVED)

_WHITESPACE_ESCAPES = {'t': '\t', 'n': '\n', 'f': '\f', 'r': '\r'}

_SPOKEN = {
    'NAME': 'a name',
    'NUMBER': 'a number',
    'STRING': 'a quoted label',
    'ADD': "'+' or '-'",
    'MUL': "'*' or '/'",
    'COMPARATOR': 'a comparison',
    'TRUE': 'True',
    'FALSE': 'False',
    'POW': "'**'",
    'LPAR': "'('",
    'RPAR': "')'",
    'LSQB': "'['",
    'RSQB': "']'",
    'COMMA': "','",
    'EQUAL': "'='",
    '$END': 'the end of the text',
}

_HABITS = (
    (
        '=',
        "'=' is not a comparison. Write == for equality. A single '=' passes a keyword argument, as in sum(x, over=d).",
    ),
    ('^', "power is written '**', not '^'."),
    ('.inf', f"'.inf' is no number. {NO_INFINITY}"),
    ('&', "'&' is not an operator. Write AND."),
    ('|', "'|' is not an operator. Write OR."),
    ('~', "'~' is not an operator. Write NOT before the condition."),
    ('!', "'!' is not an operator. Write NOT before the condition."),
)


def _unquoted(token: Token) -> Token:
    r"""A quoted label as the text it stands for.

    ``\t``, ``\n``, ``\f`` and ``\r`` are the whitespace character, and a
    backslash before any other character is that character, so ``'it\'s'``
    is ``it's``.
    """
    return Token.new_borrow_pos('STRING', re.sub(r'\\(.)', _escaped, token[1:-1]), token)


def _escaped(escape: re.Match[str]) -> str:
    return _WHITESPACE_ESCAPES.get(escape[1], escape[1])


def _reserved(token: Token) -> Token:
    """A name spelled as a reserved word, in any case, as the word it is."""
    word = token.upper()
    if word not in _RESERVED_UPPER:
        return token
    return Token.new_borrow_pos(word if word in ('TRUE', 'FALSE') else f'_{word}', token, token)


@v_args(inline=True)
class _Tree(Transformer[Token, ParsedNode]):
    """The node each rule of the grammar builds, called as the parser reduces the rule.

    No tree stands between the text and the nodes, and nothing here recurses,
    so text nested however deep builds without touching the interpreter's
    stack. A rule holding one operand alone builds nothing: the operand is
    its node, which is how parentheses leave no trace in the tree.
    """

    def number(self, token: Token) -> NumberNode:
        """A number the file writes is finite, so one past the largest float is refused."""
        value = float(token)
        if math.isinf(value):
            msg = f'{token} is past the largest number a float holds. Write a smaller number.'
            raise SchemaError(msg)
        return NumberNode(value)

    def name(self, token: Token) -> NameNode:
        return NameNode(str(token))

    def label(self, token: Token) -> KeywordNode:
        return KeywordNode(str(token))

    def boolean(self, token: Token) -> BooleanNode:
        return BooleanNode(token.type == 'TRUE')

    def names(self, *names: Token) -> tuple[str, ...]:
        return tuple(str(name) for name in names)

    def columns(self, table: Token, columns: tuple[str, ...]) -> ColumnsNode:
        return ColumnsNode(str(table), columns)

    def name_list(self, names: tuple[str, ...]) -> NameListNode:
        return NameListNode(names)

    def keyword(self, key: Token, value: ParsedNode) -> tuple[str, ParsedNode]:
        return str(key), value

    def call(self, callee: Token, *arguments: ParsedNode | tuple[str, ParsedNode]) -> FunctionCallNode:
        """Positional and keyword arguments, each in the order written; a keyword given twice is refused."""
        name = str(callee)
        kwargs: dict[str, ParsedNode] = {}
        for key, value in (argument for argument in arguments if isinstance(argument, tuple)):
            if key in kwargs:
                msg = f'{name}({key}=) is given twice. Delete one of them.'
                raise SchemaError(msg)
            kwargs[key] = value
        return FunctionCallNode(name, tuple(a for a in arguments if not isinstance(a, tuple)), kwargs)

    def signed(self, sign: Token, operand: ParsedNode) -> UnaryOperatorNode:
        return UnaryOperatorNode(cast('UnaryOperator', str(sign)), operand)

    def power(self, base: ParsedNode, exponent: ParsedNode) -> BinaryOperatorNode:
        return BinaryOperatorNode('**', base, exponent)

    def sum(self, first: ParsedNode, *rest: Token | ParsedNode) -> ParsedNode:
        """``a op b op c`` as ``(a op b) op c``."""
        result = first
        for op, operand in zip(rest[::2], rest[1::2], strict=True):
            result = BinaryOperatorNode(cast('BinaryOperator', str(op)), result, cast('ParsedNode', operand))
        return result

    product = sum

    def comparison(self, left: ParsedNode, op: Token, right: ParsedNode) -> ComparisonNode:
        return ComparisonNode(cast('ComparisonOperator', str(op)), left, right)

    def negated(self, operand: ParsedNode) -> NotNode:
        return NotNode(operand)

    def conjunction(self, *operands: ParsedNode) -> ParsedNode:
        """``a AND b AND c`` as ``(a AND b) AND c``."""
        return reduce(AndNode, operands)

    def disjunction(self, *operands: ParsedNode) -> ParsedNode:
        return reduce(OrNode, operands)


@cache
def _parser() -> Lark:
    """The parser, built on first use: a load that parses nothing does not pay for the tables."""
    return Lark(
        _GRAMMAR,
        parser='lalr',
        lexer='basic',
        transformer=_Tree(),
        lexer_callbacks={'STRING': _unquoted, 'NAME': _reserved},
        maybe_placeholders=False,
    )


def is_lexical_name(text: str) -> bool:
    """Whether the parser reads *text* as one name, answered without the parser, so a load can check every key."""
    return re.fullmatch(NAME, text) is not None and text.upper() not in _RESERVED_UPPER


@lru_cache(maxsize=8192)
def parse(text: str) -> ParsedNode:
    """Parse an expression or a where string into its tree.

    Raises:
        SchemaError: If *text* is not written in the grammar, or nests past
            [`MAX_DEPTH`][mathspec._syntax.MAX_DEPTH]. A predictable mistake
            — a chained comparison, a lone ``=``, ``^`` for power, ``&``,
            ``|``, ``~`` or ``!`` for a connective, a reserved word as a
            name — is named with its rewrite before the grammar's own
            complaint.
    """
    try:
        node = cast('ParsedNode', _parser().parse(text))
    except UnexpectedInput as error:
        at = _position(error, text)
        hint = _hint(error, text, at)
        complaint = _complaint(text, at, _expected(error))
        msg = f'Cannot parse {text!r}.\n{f"{hint}\n" if hint is not None else ""}{complaint}'
        raise SchemaError(msg) from error
    if (found := depth(node, children)) > MAX_DEPTH:
        shown = text if len(text) <= 60 else f'{text[:60]}…'
        msg = (
            f'{shown!r} nests {found} deep, past the {MAX_DEPTH} levels the language admits.\n'
            f'Reduce over a dimension with sum() rather than writing the terms out, or name a part of it under '
            f'expressions: or conditions: and refer to it by name.'
        )
        raise SchemaError(msg)
    return node


def columns_of(text: str) -> ColumnsNode | None:
    """``dimension[column, ...]`` as the grammar reads it, or ``None`` where *text* is not that."""
    try:
        node = parse(text)
    except SchemaError:
        return None
    return node if isinstance(node, ColumnsNode) else None


def _position(error: UnexpectedInput, text: str) -> int:
    """Where the parser gave up, as an index into *text*; the end of the text where the text ran out."""
    if isinstance(error, UnexpectedToken) and error.token.type != '$END':
        return error.token.start_pos or 0
    if isinstance(error, UnexpectedCharacters):
        return error.pos_in_stream or 0
    return len(text)


def _expected(error: UnexpectedInput) -> Iterable[str]:
    """What the parser would have taken where it gave up, each in the words a file is written in."""
    if isinstance(error, UnexpectedCharacters):
        return ('a token of the language',)
    terminals = error.accepts or error.expected if isinstance(error, UnexpectedToken) else ()
    return (_SPOKEN.get(name.strip('_'), name.strip('_')) for name in terminals)


def _complaint(text: str, at: int, expected: Iterable[str]) -> str:
    """The grammar's own complaint: what it expected, what it found, and where."""
    found = repr(text[at : at + 10]) if at < len(text) else 'the end of the text'
    line = text.count('\n', 0, at) + 1
    column = at - (text.rfind('\n', 0, at) + 1) + 1
    return f'Expected {", ".join(sorted(set(expected)))}, found {found}  (at char {at}), (line:{line}, col:{column})'


def _hint(error: UnexpectedInput, text: str, at: int) -> str | None:
    """The rewrite for a predictable mistake at the token where the parser gave up, or ``None``.

    A comparator there is tested first, since ``==`` and ``!=`` begin with a
    character that is the habit of another language alone. It is a chained
    comparison where the parser stood after a whole one, which is where it
    would have taken no name. A number against a name is no token, so the
    parser stops at the number. A reserved word written as a name stops the
    parser at the word, or, for ``NOT``, ``True`` and ``False``, at what
    follows it.
    """
    rest = text[at:].lstrip()
    if (found := next((c for c in get_args(ComparisonOperator) if rest.startswith(c)), None)) is not None:
        if isinstance(error, UnexpectedToken) and 'NAME' not in error.expected:
            return (
                f"'{found}' follows a complete comparison. Split the chain into two comparisons: two constraints, "
                f'or two conditions joined by AND.'
            )
        return None
    for habit, rewrite in _HABITS:
        if rest.startswith(habit):
            return rewrite
    return _against_a_name(rest) or _reserved_word(text, at, rest)


def _against_a_name(rest: str) -> str | None:
    """The rewrite for a number with a name directly after it, which is no token."""
    if (number := re.match(rf'(?:{REAL}|[0-9]+)(?=[A-Za-z_])', rest)) is not None:
        return f"'{number[0]}' is written against the name after it. Write a space or an operator between them."
    return None


def _reserved_word(text: str, at: int, rest: str) -> str | None:
    here = re.match(NAME, rest)
    before = re.search(rf'({NAME})\s*$', text[:at])
    if here and here.group().upper() in _RESERVED_UPPER:
        word = here.group()
    elif before and before.group(1).upper() in ('NOT', 'TRUE', 'FALSE'):
        word = before.group(1)
    else:
        return None
    return f"'{word}' is {RESERVED_WORDS}, so it is the name of no entry. Write a name in its place, or delete it."


# ---------------------------------------------------------------------------
# the closed set of built-in operators and their call shapes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Builtin:
    """The call shape of one built-in operator.

    Keyword arguments come in five kinds, and the kind decides what resolution
    turns the value into: ``dimension_kwargs`` name a dimension or a list of
    them (``sum(x, over=generator)``); ``column_kwargs`` name columns of one
    dimension table, written ``dimension[column, …]`` (``sum(x, over=generator,
    by=gen_bus[bus])``), and beside one a ``dimension_kwargs`` name is a
    column of that dimension table where it has one; ``edge_kwargs`` take a closed
    keyword or a number; ``missing_kwargs`` take the quoted keyword
    ``'absent'`` or a number;
    ``required_value_kwargs`` are ordinary values that must be present — a
    number, never a name to resolve (``shift(..., offset=1)``).

    Every operator takes one positional argument, the expression; every
    dimension or column it names arrives in a kwarg *value*, which is what
    lets a macro pass one as a formal. ``usage`` is the wording every refusal
    quotes back.
    """

    usage: str
    dimension_kwargs: tuple[str, ...] = ()
    column_kwargs: tuple[str, ...] = ()
    edge_kwargs: tuple[str, ...] = ()
    missing_kwargs: tuple[str, ...] = ()
    required_value_kwargs: tuple[str, ...] = ()
    optional_kwargs: tuple[str, ...] = ()
    with_columns: tuple[str, ...] = ()

    @property
    def required(self) -> frozenset[str]:
        """Every keyword the call must carry."""
        return (
            frozenset(self.dimension_kwargs) | frozenset(self.column_kwargs) | frozenset(self.required_value_kwargs)
        ) - frozenset(self.optional_kwargs)

    def kind_of(self, kwarg: str) -> Literal['dimension', 'columns', 'edge', 'missing', 'value'] | None:
        """What resolution turns the value of *kwarg* into, or ``None`` where the operator does not declare it."""
        if kwarg in self.dimension_kwargs:
            return 'dimension'
        if kwarg in self.column_kwargs:
            return 'columns'
        if kwarg in self.edge_kwargs:
            return 'edge'
        if kwarg in self.missing_kwargs:
            return 'missing'
        if kwarg in self.required_value_kwargs:
            return 'value'
        return None


BUILTINS: dict[str, Builtin] = {
    'sum': Builtin(
        'sum(<expr>), sum(<expr>, over=<dim>) or sum(<expr>, over=<column>, by=<dimension>[<column>])',
        dimension_kwargs=('over',),
        column_kwargs=('by',),
        optional_kwargs=('over', 'by'),
        with_columns=('over',),
    ),
    'at': Builtin(
        "at(<expr>, by=<dimension>[<column>][, missing=<number>|'absent'])",
        column_kwargs=('by',),
        missing_kwargs=('missing',),
    ),
    'sum_back': Builtin(
        "sum_back(<expr>, along=<dim>, window=<n|parameter>[, edge='wrap'][, within=<dimension>[<column>]])",
        dimension_kwargs=('along',),
        column_kwargs=('within',),
        required_value_kwargs=('window',),
        edge_kwargs=('edge',),
        optional_kwargs=('within',),
    ),
    'shift': Builtin(
        "shift(<expr>, along=<dim>, offset=<n>[, edge='wrap'|<number>][, within=<dimension>[<column>]])",
        dimension_kwargs=('along',),
        column_kwargs=('within',),
        required_value_kwargs=('offset',),
        edge_kwargs=('edge',),
        optional_kwargs=('within',),
    ),
    'dual': Builtin('dual(<constraint>)'),
}

BUILTIN_NAMES = frozenset(BUILTINS)

CONDITION_CALLS: dict[str, tuple[tuple[str, ...], str]] = {
    'shift': (('along', 'offset'), 'shift(<condition>, along=<dimension>, offset=<integer>)'),
    'at': (('by',), 'at(<condition>, by=<dimension>[<column>])'),
    'count': (('over',), 'count(<condition>, over=<dimension>) <op> <integer>'),
}
"""The operators that read a condition in a where string, each with the keywords it takes there and how a refusal spells the call."""

OPERATOR_NAMES = BUILTIN_NAMES | frozenset(CONDITION_CALLS) | {'position'}
"""Every operator a string may call, which no entry of the flat namespace is named after. ``position`` reads a dimension, on the left of a where comparison."""


class Amount(NamedTuple):
    """What the errors of an operator that steps along an axis say about the amount it takes."""

    noun: str
    negated: str
    minimum: float
    form: str


AMOUNTS: dict[str, Amount] = {
    'shift': Amount(
        'offset',
        'Negate the values of the parameter instead.',
        -math.inf,
        'must be a whole number, or the name of an integer parameter.',
    ),
    'sum_back': Amount(
        'width',
        'A width has no sign. Remove the minus.',
        1,
        'must be a whole number of at least 1, or the name of an integer parameter.',
    ),
}

EDGE_WRAP = 'wrap'
MISSING_ABSENT = 'absent'


def edge_error(name: str, given: str) -> str:
    """Why an ``edge=`` value is not one the language has."""
    return (
        f'{name}(edge={given}) is not an edge value.\n'
        f"Write edge='{EDGE_WRAP}', a number for the vacated positions, or omit edge= to drop their rows."
    )


def call_shape_error(name: str, positional: int, kwargs: Iterable[str]) -> str | None:
    """Why a call to *name* does not fit its signature; ``None`` if it fits."""
    builtin = BUILTINS[name]
    keys = set(kwargs)
    optional = {*builtin.edge_kwargs, *builtin.missing_kwargs, *builtin.optional_kwargs}
    if keys & set(builtin.column_kwargs) and (unsaid := sorted(frozenset(builtin.with_columns) - keys)):
        return (
            f'{name}() through a mapping does not name {", ".join(f"{k}=" for k in unsaid)}. A sum through a '
            f'mapping names in over= the columns it sums away.\n'
            f'Write: {builtin.usage}'
        )
    fits = positional == 1 and keys - optional == builtin.required
    return None if fits else f'{name}() expects {builtin.usage}'


def unknown_operator_message(name: str) -> str:
    """The one wording for "that is not an operator"."""
    return (
        f"Unknown operator '{name}'.\n"
        f'Available: {sorted(BUILTIN_NAMES)}\n'
        f"Define '{name}' as a macro under 'macros:' if it composes built-ins. "
        f'A file cannot add an operator: see docs/about/limits.md.'
    )

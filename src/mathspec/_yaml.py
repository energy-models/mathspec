# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""How this project reads and writes a YAML file, and the canonical form behind ``Spec.to_yaml(canonical=True)``.

`yaml.safe_load` implements YAML 1.1, and two of its rules are wrong for a
language whose scalars are user data; both are fixed here:

- **1.2 booleans.** ``on``/``off``/``yes``/``no``/``y``/``n`` are ordinary
  names in this language — a country code as a dimension, a mode as a table.
  YAML 1.1 resolves them to ``True``/``False``; only ``true``/``false`` are
  booleans here, which is the YAML 1.2 core schema.
- **Duplicate keys.** 1.1 lets the last one win silently, discarding an
  entry the file plainly contains.

The output is plain ``dict``/``str``: no loader wrapper reaches the schema
or the AST.

Every spec this package writes is laid out by ``dump_yaml``.
"""

from __future__ import annotations

import re
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast, override

import yaml

from mathspec._grammar import MISSING_ABSENT, parse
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
from mathspec.errors import SchemaError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from mathspec._syntax import ParsedNode
    from mathspec.spec import Spec


_BOOL_1_2 = re.compile(r'^(?:true|True|TRUE|false|False|FALSE)$')


if TYPE_CHECKING:
    # Typed as SafeLoader: typeshed declares CSafeLoader unconditionally, and a PyYAML without libyaml lacks it.
    _BaseLoader = yaml.SafeLoader
else:
    # Same document either way: both drive the Python Resolver and SafeConstructor.
    _BaseLoader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


class _StrictLoader(_BaseLoader):
    """SafeLoader with 1.2 booleans. Duplicate keys are checked on the nodes."""


# Rebuilt rather than edited: the table is inherited, and mutating it reconfigures PyYAML process-wide.
_StrictLoader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in pairs if tag != 'tag:yaml.org,2002:bool']
    for ch, pairs in _BaseLoader.yaml_implicit_resolvers.items()
}
_StrictLoader.add_implicit_resolver('tag:yaml.org,2002:bool', _BOOL_1_2, list('tTfF'))


_MERGE = 'tag:yaml.org,2002:merge'


def _check_duplicate_keys(node: yaml.Node, origin: str) -> None:
    """Reject a mapping that declares the same key twice, or a key that is not a scalar.

    Checked on the node tree, so a ``<<:`` merge key a mapping overrides is not a duplicate.
    """
    if isinstance(node, yaml.MappingNode):
        seen: dict[str, int] = {}
        pairs: list[tuple[yaml.Node, yaml.Node]] = node.value
        for key_node, value_node in pairs:
            line = key_node.start_mark.line + 1
            if not isinstance(key_node, yaml.ScalarNode):
                msg = f'{origin}:{line}: a key is a list or a mapping. Write a name as the key.'
                raise SchemaError(msg)
            key = key_node.value
            if key_node.tag == _MERGE:
                _check_duplicate_keys(value_node, origin)
                continue
            if key in seen:
                msg = (
                    f'{origin}:{line}: duplicate key {key!r}, first declared on line {seen[key]}. Rename or delete one.'
                )
                raise SchemaError(msg)
            seen[key] = line
            _check_duplicate_keys(value_node, origin)
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            _check_duplicate_keys(item, origin)


def read_yaml(path: Path | str) -> dict[str, object]:
    """Read *path* off disk and parse it, in YAML 1.2's reading of scalars."""
    return parse_yaml(Path(path).read_text(encoding='utf-8'), str(path))


def read_spec(spec: str | Path) -> dict[str, object]:
    """A spec from a file or from its text: a ``str`` with a newline is the YAML, any other names a file.

    Raises:
        FileNotFoundError: A ``str`` with no newline that names no file.
    """
    if isinstance(spec, str) and '\n' not in spec and not Path(spec).is_file():
        msg = f'no file named {spec!r}. End YAML text with a newline, or pass a Path for a file.'
        raise FileNotFoundError(msg)
    if isinstance(spec, Path) or '\n' not in spec:
        return read_yaml(Path(spec))
    return parse_yaml(spec, 'YAML text')


def parse_yaml(text: str, origin: str = '<string>') -> dict[str, object]:
    """Parse YAML *text* as a mapping of sections; *origin* is what a load error calls the source."""
    loader = _StrictLoader(text)
    try:
        node = loader.get_single_node()
        if node is None:
            return {}
        _check_duplicate_keys(node, origin)
        data = loader.construct_document(node)
    finally:
        loader.dispose()
    if not data:
        return {}
    if not isinstance(data, dict):
        msg = f'{origin}: the file holds a {type(data).__name__}, not a mapping of sections. Write sections such as dimensions: at the top level.'
        raise SchemaError(msg)
    return data


_SENTENCE_BREAK = re.compile(r'(?<=[.!?]) (?=[A-Z`])')


_LINE_LIMIT = 100


class _Dumper(yaml.SafeDumper):
    """A dumper writing short lists and mappings on one line, and prose one sentence to a line."""

    @override
    def expect_node(
        self, root: bool = False, sequence: bool = False, mapping: bool = False, simple_key: bool = False
    ) -> None:
        """Write a list or a mapping in block style when its one line would pass the limit.

        Only the emitter knows the column the collection starts at; the
        representer leaves the collection's width in its flow style.
        """
        event = self.event
        if isinstance(event, yaml.CollectionStartEvent) and event.flow_style:
            event.flow_style = self.column + 1 + event.flow_style <= _LINE_LIMIT
        super().expect_node(root, sequence, mapping, simple_key)

    @override
    def write_folded(self, text: str) -> None:
        """Write *text* as a folded scalar with one sentence on each line, which reads back as the one-line string."""
        self.write_indicator('>' + self.determine_block_hints(text), True)
        for sentence in _SENTENCE_BREAK.split(text):
            self.write_line_break()
            self.write_indent()
            self.stream.write(sentence)
            self.column += len(sentence)


_WORD = re.compile(r'[\w.+-]+')


def _one_line(value: object) -> bool:
    """Whether *value* is a list or a mapping that may be written on one line.

    A list of one-line scalars may, and a mapping of numbers, booleans, names
    and such lists, as ``bounds`` does; an entry with prose keeps one key a line.
    """
    if isinstance(value, list):
        return all(_one_line(item) if isinstance(item, list) else _one_line_scalar(item) for item in value)
    return isinstance(value, dict) and all(
        _one_line(item) if isinstance(item, list) else _WORD.fullmatch(str(item)) is not None for item in value.values()
    )


def _width(value: object) -> int:
    """How wide *value* is on one line, brackets and separators included, each scalar as ``str`` prints it.

    An empty list or mapping is its two brackets wide.
    """
    if isinstance(value, list):
        return sum(_width(item) + 2 for item in value) or 2
    if isinstance(value, dict):
        return sum(len(str(key)) + _width(item) + 4 for key, item in value.items()) or 2
    return len(str(value))


def _one_line_scalar(value: object) -> bool:
    """Whether *value* is a scalar with no line break, which a flow collection can hold."""
    return not isinstance(value, (dict, list)) and not (isinstance(value, str) and '\n' in value)


def _string(dumper: yaml.SafeDumper, text: str) -> yaml.ScalarNode:
    if '\n' in text:
        return dumper.represent_scalar('tag:yaml.org,2002:str', text, style='|')
    prose = text == text.strip() and _SENTENCE_BREAK.search(text) is not None
    return dumper.represent_scalar('tag:yaml.org,2002:str', text, style='>' if prose else None)


def _flow_style(value: list[object] | dict[object, object]) -> int | bool:
    """The width of *value* on one line, where it may go on one line, and ``False`` where not.

    The width rides to [`_Dumper.expect_node`][mathspec._yaml._Dumper.expect_node]
    as the flow style, which PyYAML reads only as true or false.
    """
    return _width(value) if _one_line(value) else False


def _sequence(dumper: yaml.SafeDumper, items: list[object]) -> yaml.SequenceNode:
    width = _flow_style(items)
    return dumper.represent_sequence('tag:yaml.org,2002:seq', items, flow_style=width)  # pyrefly: ignore[bad-argument-type] -- the width rides to expect_node, and PyYAML reads it only as true or false


def _mapping(dumper: yaml.SafeDumper, entries: dict[object, object]) -> yaml.MappingNode:
    width = _flow_style(entries)
    return dumper.represent_mapping('tag:yaml.org,2002:map', entries, flow_style=width)  # pyrefly: ignore[bad-argument-type] -- the width rides to expect_node, and PyYAML reads it only as true or false


_Dumper.add_representer(str, _string)
_Dumper.add_representer(list, _sequence)
_Dumper.add_representer(dict, _mapping)


def dump_yaml(data: dict[str, object]) -> str:
    """*data* as YAML text, in the one layout every spec this package writes shares.

    A list, and a mapping of numbers and names, is one line where it fits in
    100 characters. Prose of several sentences is a folded scalar with one
    sentence a line, so an edit to one sentence changes one line of a diff.
    """
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=float('inf'))


# ---------------------------------------------------------------------------
# the canonical form: one text for every file that means the same thing
# ---------------------------------------------------------------------------


Sign = Literal['+', '-']

_EXPRESSION_KEYS = ('expression', 'otherwise', 'template')

_CONDITION_KEYS = ('where', 'when', 'condition', 'holds')


def _signed(sign: Sign, node: ParsedNode) -> tuple[Sign, ParsedNode]:
    """One term with a leading sign folded into the sign it is written under, so it sorts under one spelling.

    The inverse of [`_sum`][mathspec._yaml._sum], which writes a leading minus
    term as the negation it is.
    """
    while isinstance(node, UnaryOperatorNode):
        if node.op == '-':
            sign = '-' if sign == '+' else '+'
        node = node.operand
    return sign, node


def _signed_terms(node: ParsedNode, sign: Sign = '+') -> Iterator[tuple[Sign, ParsedNode]]:
    """The sum *node* stands for under *sign*, as each term with the sign it carries.

    A sum under a plus is spliced in, since a group left whole would print flat
    and read back as several terms (#530). A sum under a minus keeps its
    brackets, so ``a - (b - c)`` is not redistributed.
    """
    sign, node = _signed(sign, node)
    if sign == '+' and isinstance(node, BinaryOperatorNode) and node.op in ('+', '-'):
        yield from _signed_terms(node.left)
        yield from _signed_terms(node.right, node.op)
    else:
        yield sign, node


def _factors(node: ParsedNode) -> Iterator[ParsedNode]:
    """The product *node* is, as its factors, spliced for the reason a sum is; a division stays one factor."""
    if isinstance(node, BinaryOperatorNode) and node.op == '*':
        yield from _factors(node.left)
        yield from _factors(node.right)
    else:
        yield node


def _order(term: tuple[Sign, ParsedNode]) -> tuple[str, Sign]:
    """The key a term of a sum sorts under: its text, then its sign, so ``a - b`` and ``b - a`` order alike."""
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

    Operands of ``+``, ``*``, ``AND`` and ``OR``, a list of names and a table's
    columns are sorted by the text they print as, a total order over trees;
    everything else keeps the file's order. Each term is flattened after it is
    normalised as well as before, since normalising reveals sums a tree hid.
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
        return _normalised_product(node)
    if isinstance(node, (AndNode, OrNode)):
        return _normalised_chain(node)
    return with_children(node, normalised)


def _normalised_product(node: BinaryOperatorNode) -> ParsedNode:
    factors: list[ParsedNode] = []
    for factor in _factors(node):
        factors.extend(_factors(normalised(factor)))
    factors.sort(key=str)
    product = factors[0]
    for factor in factors[1:]:
        product = BinaryOperatorNode('*', product, factor)
    return product


def _normalised_chain(node: AndNode | OrNode) -> ParsedNode:
    items = sorted((normalised(item) for item in _chain(node)), key=partial(_chained, chain=node))
    chained = items[0]
    for item in items[1:]:
        chained = type(node)(chained, item)
    return chained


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
    """*node* as text, one term of its leading sum per line, so a changed term is one line of a diff.

    Every line after the first opens with its sign, and a comparison's operator
    opens the last. Each term is bracketed as an operand, since a line is read
    back as part of the whole.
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
    """One condition string in the normal form, parsed and printed: keywords upper case, brackets only where needed."""
    return str(normalised(parse(text)))


def _canonical_entry(entry: object) -> object:
    """One entry, with every expression under it normalised and everything else untouched."""
    if isinstance(entry, dict):
        return {key: _canonical_field(key, value) for key, value in entry.items()}
    if isinstance(entry, list):
        return [_canonical_entry(item) for item in entry]
    return entry


def _canonical_links(links: dict[str, object]) -> dict[str, object]:
    """A piecewise entry's links by name, in the order the file wrote them; a list link's expression is its first item."""
    return {
        name: [canonical_text(cast('str', link[0])), *link[1:]] if isinstance(link, list) else link
        for name, link in links.items()
    }


def _canonical_entries(section: dict[str, object], *, bare: Callable[[str], str] | None = None) -> dict[str, object]:
    """One section's entries, each with its expressions and conditions in the normal form, a one-line entry through *bare*."""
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

    Every expression and condition is printed from its parsed tree and entries
    arrive sorted by name, so what is left of a difference is a difference in
    the spec; a piecewise entry's links keep their order. Loading the result
    gives the same spec back, though not an equal `Spec`.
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
    """The file a reviewer diffs — [`canonical_dict`][mathspec._yaml.canonical_dict] as YAML, each expression term on its own line."""
    return dump_yaml(canonical_dict(spec))

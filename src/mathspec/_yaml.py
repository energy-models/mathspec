# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""How this project reads and writes a YAML file.

`yaml.safe_load` implements YAML 1.1, and three of its rules are wrong for a
language whose scalars are user data; all are fixed here:

- **1.2 booleans.** ``on``/``off``/``yes``/``no``/``y``/``n`` are ordinary
  names in this language — a country code as a dimension, a mode as a table.
  YAML 1.1 resolves them to ``True``/``False``; only ``true``/``false`` are
  booleans here, which is the YAML 1.2 core schema.
- **The language's numbers.** 1.1 resolves ``010`` to 8 and ``12:30`` to 750,
  and leaves ``1e-5`` as text. A number is spelled here as in an expression,
  with a ``-`` before it where it is negative, and any other scalar is text.
- **Duplicate keys.** 1.1 lets the last one win silently, discarding an
  entry the file plainly contains.

The output is plain ``dict``/``str``: no loader wrapper reaches the schema
or the AST.

Every spec this package writes is laid out by ``dump_yaml``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, override

import yaml

from mathspec._grammar import INTEGER, NUMBER
from mathspec.errors import SchemaError

_BOOL = 'tag:yaml.org,2002:bool'
_BOOL_1_2 = re.compile(r'^(?:true|True|TRUE|false|False|FALSE)$')

_INT = 'tag:yaml.org,2002:int'
_INT_SPELLED = re.compile(rf'^-?{INTEGER}$')

_FLOAT = 'tag:yaml.org,2002:float'
_FLOAT_SPELLED = re.compile(rf'^(?:-?{NUMBER}|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$')
_FLOAT_STARTS = list('-+0123456789.')


if TYPE_CHECKING:
    # Typed as SafeLoader: typeshed declares CSafeLoader unconditionally, and a PyYAML without libyaml lacks it.
    _BaseLoader = yaml.SafeLoader
else:
    # Same document either way: both drive the Python Resolver and SafeConstructor.
    _BaseLoader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


class _StrictLoader(_BaseLoader):
    """SafeLoader with 1.2 booleans and the language's numbers. Duplicate keys are checked on the nodes."""


# Rebuilt rather than edited: the table is inherited, and mutating it reconfigures PyYAML process-wide.
_StrictLoader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in pairs if tag not in (_BOOL, _INT, _FLOAT)]
    for ch, pairs in _BaseLoader.yaml_implicit_resolvers.items()
}
_StrictLoader.add_implicit_resolver(_BOOL, _BOOL_1_2, list('tTfF'))
# An integer matches the float's pattern too, and the first rule added is the first one tried.
_StrictLoader.add_implicit_resolver(_INT, _INT_SPELLED, list('-0123456789'))
_StrictLoader.add_implicit_resolver(_FLOAT, _FLOAT_SPELLED, _FLOAT_STARTS)


_MERGE = 'tag:yaml.org,2002:merge'


def _check_duplicate_keys(node: yaml.Node, origin: str) -> None:
    """Reject a mapping that declares the same key twice, or a key that is not a scalar.

    Checked on the node tree before construction, so a ``<<:`` merge key that
    a mapping overrides is not a duplicate — the override is the point — and
    two merge keys are two merges, which PyYAML accumulates.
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
    """A spec from a file or from its text — a newline decides which a ``str`` is.

    A [`Path`][] names a file, and so does a ``str`` with no
    newline in it, since no path holds one; a ``str`` with a newline is the
    YAML itself, which every file and every ``to_yaml()`` ends with. Nothing
    else is read off the content and nothing is read off the disk to decide.

    Raises:
        FileNotFoundError: A ``str`` with no newline that names no file — a
            one-line text is told to end with one.
    """
    if isinstance(spec, str) and '\n' not in spec and not Path(spec).is_file():
        msg = f'no file named {spec!r}. End YAML text with a newline, or pass a Path for a file.'
        raise FileNotFoundError(msg)
    if isinstance(spec, Path) or '\n' not in spec:
        return read_yaml(Path(spec))
    return parse_yaml(spec, 'YAML text')


def parse_yaml(text: str, origin: str = '<string>') -> dict[str, object]:
    """Parse YAML *text* as a mapping of sections.

    Args:
        text: The YAML source.
        origin: What a load error calls this source — a file's path, or the default for text that never was one.
    """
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
    """A dumper writing short lists and mappings on one line, and prose one sentence to a line.

    It quotes text that is another type under YAML 1.1 or under the rules of
    ``_StrictLoader``, so either reader gets the text back.
    """

    @override
    def expect_node(
        self, root: bool = False, sequence: bool = False, mapping: bool = False, simple_key: bool = False
    ) -> None:
        """Write a list or a mapping in block style when its one line would pass the limit.

        Only the emitter knows the column the collection starts at, after its
        key or its ``-``. The representer leaves the collection's width in its
        flow style, and the one-line form adds a space and that width to the
        column.
        """
        event = self.event
        if isinstance(event, yaml.CollectionStartEvent) and event.flow_style:
            event.flow_style = self.column + 1 + event.flow_style <= _LINE_LIMIT
        super().expect_node(root, sequence, mapping, simple_key)

    @override
    def write_folded(self, text: str) -> None:
        """Write *text* as a folded scalar with one sentence on each line.

        YAML folds a line break between two lines of text into one space, so
        the file reads back as the single-line string it came from.
        """
        self.write_indicator('>' + self.determine_block_hints(text), True)
        for sentence in _SENTENCE_BREAK.split(text):
            self.write_line_break()
            self.write_indent()
            self.stream.write(sentence)
            self.column += len(sentence)


_WORD = re.compile(r'[\w.+-]+')


def _one_line(value: object) -> bool:
    """Whether *value* is a list or a mapping that may be written on one line.

    A list may, when it holds only one-line scalars and such lists. A mapping
    may, when it holds only numbers, booleans, names and such lists, as
    ``bounds`` does. An entry with a description or an expression in it
    keeps one key on each line, so its text is never quoted to fit a flow
    mapping. Whether the line fits is for the emitter to decide.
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

    PyYAML reads a flow style only as true or false, and a width is never 0,
    so the width rides to [`_Dumper.expect_node`][mathspec._yaml._Dumper.expect_node]
    on the event.
    """
    return _width(value) if _one_line(value) else False


def _sequence(dumper: yaml.SafeDumper, items: list[object]) -> yaml.SequenceNode:
    width = _flow_style(items)
    return dumper.represent_sequence('tag:yaml.org,2002:seq', items, flow_style=width)  # pyrefly: ignore[bad-argument-type] -- the width rides to expect_node, and PyYAML reads it only as true or false


def _mapping(dumper: yaml.SafeDumper, entries: dict[object, object]) -> yaml.MappingNode:
    width = _flow_style(entries)
    return dumper.represent_mapping('tag:yaml.org,2002:map', entries, flow_style=width)  # pyrefly: ignore[bad-argument-type] -- the width rides to expect_node, and PyYAML reads it only as true or false


_Dumper.add_implicit_resolver(_FLOAT, _FLOAT_SPELLED, _FLOAT_STARTS)
_Dumper.add_representer(str, _string)
_Dumper.add_representer(list, _sequence)
_Dumper.add_representer(dict, _mapping)


def dump_yaml(data: dict[str, object]) -> str:
    """*data* as YAML text, in the one layout every spec this package writes shares.

    A list, and a mapping of numbers and names, is written on one line when
    the whole line holds 100 characters or fewer, as ``dims: [day, hour]`` and
    ``bounds: {lower: 0}``. Text of two or more sentences is a folded scalar
    with one sentence on each line, and a multi-line string is a literal block
    scalar. No sentence is wrapped, so an edit to one sentence changes one line
    of a diff.
    """
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=float('inf'))

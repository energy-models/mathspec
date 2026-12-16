# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Typeset a validated spec — a *reading* of the math.

Symbols are **derived** by default, aiming at unambiguous rather than
beautiful, so it prints with no setup; a
[`SymbolTable`][] (``--symbols``) makes it
conventional. It does not line-break: a wide equation runs off the page.

Usage::

    import mathspec

    print(mathspec.to_latex('spec.yaml'))
    print(mathspec.to_typst('spec.yaml', standalone=True))
    print(mathspec.to_markdown('spec.yaml'))  # renders as-is on GitHub
    print(mathspec.to_latex('spec.yaml', symbols='spec.symbols.yaml'))

or from a shell::

    python -m mathspec latex spec.yaml --symbols spec.symbols.yaml --standalone -o spec.tex
    python -m mathspec typst spec.yaml --standalone -o spec.typ
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, TypedDict, Unpack

from mathspec._typesetting.latex import LatexFormat
from mathspec._typesetting.legend import Legend, notice
from mathspec._typesetting.markdown import MarkdownFormat
from mathspec._typesetting.symbols import Symbols, SymbolTable, resolve
from mathspec._typesetting.typst import TypstFormat
from mathspec._typesetting.walk import Walk
from mathspec._validation import to_spec
from mathspec.errors import SchemaError
from mathspec.program import Program

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from mathspec._typesetting.format import Format
    from mathspec.spec import Spec

__all__ = [
    'FORMATS',
    'FormatName',
    'SymbolTable',
    'Symbols',
    'to_latex',
    'to_markdown',
    'to_typst',
    'typeset',
    'typeset_line',
    'typeset_symbols',
]

FormatName = Literal['latex', 'markdown', 'typst']
"""The name of an output format, as the command line takes it."""

FORMATS: dict[FormatName, Format] = {
    'latex': LatexFormat(),
    'markdown': MarkdownFormat(),
    'typst': TypstFormat(),
}


class _Options(TypedDict, total=False):
    """The keyword arguments [`typeset`][] takes, which the three per-format doors forward whole."""

    symbols: str | Path | Mapping[str, object] | SymbolTable | None
    standalone: bool
    legend: bool
    numbered: bool
    inline_expressions: bool


def _resolved(
    spec: str | Path | Mapping[str, object] | Spec | Program,
    fmt: FormatName,
    symbols: str | Path | Mapping[str, object] | SymbolTable | None,
) -> tuple[Program, Symbols, Format]:
    """The program, symbols and format that [`typeset`][] and [`typeset_symbols`][] both start from."""
    if fmt not in FORMATS:
        msg = f"'{fmt}' is not a format this package prints. Formats: {', '.join(FORMATS)}."
        raise ValueError(msg)
    program = spec if isinstance(spec, Program) else to_spec(spec).program
    format_ = FORMATS[fmt]
    if symbols is None:
        symbols = SymbolTable(format_.notation)
    table = symbols if isinstance(symbols, SymbolTable) else SymbolTable.load(symbols)
    return program, resolve(program, format_, table.checked_against(program)), format_


def _walk(
    spec: str | Path | Mapping[str, object] | Spec | Program,
    fmt: FormatName,
    symbols: str | Path | Mapping[str, object] | SymbolTable | None,
    *,
    inline_expressions: bool,
) -> Walk:
    """The loaded, symbol-resolved walk every renderer builds from spec, format and table."""
    return Walk(*_resolved(spec, fmt, symbols), inline_expressions=inline_expressions)


def typeset_symbols(
    spec: str | Path | Mapping[str, object] | Spec | Program,
    fmt: FormatName,
    *,
    symbols: str | Path | Mapping[str, object] | SymbolTable | None = None,
) -> Symbols:
    """Return the symbols [`typeset`][] prints for *spec* in *fmt*.

    A tool that lays out its own legend or table reads the symbols here. A name
    that *symbols* lists keeps that spelling, and every other name has its
    derived symbol.

    Args:
        spec: Anything [`mathspec.to_spec`][] accepts, or a [`Program`][].
        fmt: What spells the math — a [`FormatName`][].
        symbols: How names print; see [`typeset`][].

    Returns:
        The [`Symbols`][], each map keyed by the name the spec declares.

    Raises:
        ValueError: *fmt* names no format.
        LanguageError: A spec that does not compile.
        SchemaError: A symbol table entry naming nothing in the spec, or a
            table written in a notation *fmt* does not read.
    """
    return _resolved(spec, fmt, symbols)[1]


def typeset(
    spec: str | Path | Mapping[str, object] | Spec | Program,
    fmt: FormatName,
    *,
    symbols: str | Path | Mapping[str, object] | SymbolTable | None = None,
    standalone: bool = False,
    legend: bool = True,
    numbered: bool = True,
    inline_expressions: bool = False,
) -> str:
    """Render *spec*'s math in *fmt*.

    Args:
        spec: Anything [`mathspec.to_spec`][] accepts, or a
            [`Program`][]. A ``Spec`` or a ``Program``
            is rendered as it stands, so printing one spec in several formats
            reads and checks the file once rather than once per format, and a
            curve prints as the curve it states. Pass ``spec.expand()`` for the rows a solver holds
            instead.
        fmt: What spells the math — a [`FormatName`][].
        symbols: How names print, as a [`SymbolTable`][], a path or a
            mapping. Names it does not carry are derived, and it must be
            written in *fmt*'s notation.
        standalone: Emit a compilable document rather than a fragment.
        legend: Prepend the symbol tables, the notation the equations use
            included. The spec's own ``description:`` opens the document
            either way — it is what the file says it is, not a symbol table.
        numbered: Number the equations.
        inline_expressions: Substitute each plain named expression into the equations that
            use it, rather than printing its symbol there and its definition
            once. A cased expression is a definition either way: its block is
            taller than the line it would sit in.

    Returns:
        The rendered text.

    Raises:
        ValueError: *fmt* names no format.
        LanguageError: A spec that does not compile; it does not print.
        SchemaError: A symbol table entry naming nothing in the spec, or a
            table written in a notation *fmt* does not read.
    """
    walk = _walk(spec, fmt, symbols, inline_expressions=inline_expressions)
    program, format_ = walk.program, walk.format

    rendered = [
        format_.section(title, format_.equations(lines, numbered=numbered))
        for title, lines in walk.equations()
        if lines
    ]

    blocks = [format_.note(format_.escape(program.description))] if program.description else []
    if legend:
        explained = Legend(program, walk.symbols, format_, walk.parameter_masks(), walk.variable_ranges())
        noticed = notice(program)
        blocks += [
            format_.section(title, format_.glossary(items))
            for title, items in explained.glossaries(noticed, walk.defined())
        ]
    return format_.document([*blocks, *rendered], standalone=standalone)


def typeset_line(
    spec: str | Path | Mapping[str, object] | Spec | Program,
    name: str,
    fmt: FormatName,
    *,
    symbols: str | Path | Mapping[str, object] | SymbolTable | None = None,
    inline_expressions: bool = True,
) -> str:
    """Render one entry as the bare line the document prints for it.

    The line the whole-spec render prints for it — a named expression's
    or a named condition's definition, a constraint, an ``sos:`` set, a ``piecewise:``
    curve, an assumption, or a variable's domain, quantifier included —
    with no document, label, equation number or math delimiters around it, for
    a math context the caller lays out: a docstring, a table cell. A line on
    its own has no Definitions section beside it, so the plain named
    expressions it uses are substituted unless *inline_expressions* says otherwise; a cased
    one prints by symbol, and a second call with its name prints its definition.

    Args:
        spec: Anything [`mathspec.to_spec`][] accepts, or a [`Program`][].
        name: A named expression, named condition, constraint, ``sos:`` entry,
            ``piecewise:`` entry, assumption or variable the spec declares.
        fmt: What spells the math — a [`FormatName`][].
        symbols: How names print; see [`typeset`][].
        inline_expressions: Substitute the plain named expressions the line uses, so it
            stands on its own; ``False`` prints their symbols, as the document
            does. A plain expression asked for by name prints its definition
            either way.

    Returns:
        The line, math only.

    Raises:
        ValueError: *fmt* names no format.
        LanguageError: A spec that does not compile; it does not print.
        SchemaError: *name* is declared as none of the seven, as two — a
            constraint may share a variable's name — or under ``given:``, which
            prints in the legend rather than as a line; or a symbol table entry
            names nothing in the spec.
    """
    walk = _walk(spec, fmt, symbols, inline_expressions=inline_expressions)
    given = walk.program.given
    givens = {
        'parameter': given.parameters,
        'variable': given.variables,
        'expression': given.expressions,
        'constraint': given.constraints,
        'condition': given.conditions,
    }
    given_kind = next((kind for kind, group in givens.items() if name in group), None)
    if given_kind is not None:
        msg = (
            f"'{name}' is a given {given_kind}, which prints no line of its own. Call typeset() for the "
            f"whole spec, and find it in the legend under 'Given'."
        )
        raise SchemaError(msg)
    return walk.format.equation(walk.line(name))


def to_latex(spec: str | Path | Mapping[str, object] | Spec | Program, **options: Unpack[_Options]) -> str:
    """Render *spec* as LaTeX (amsmath ``align``). See [`typeset`][]."""
    return typeset(spec, 'latex', **options)


def to_typst(spec: str | Path | Mapping[str, object] | Spec | Program, **options: Unpack[_Options]) -> str:
    """Render *spec* as Typst. See [`typeset`][]."""
    return typeset(spec, 'typst', **options)


def to_markdown(spec: str | Path | Mapping[str, object] | Spec | Program, **options: Unpack[_Options]) -> str:
    """Render *spec* as GitHub-flavoured Markdown. See [`typeset`][]."""
    return typeset(spec, 'markdown', **options)

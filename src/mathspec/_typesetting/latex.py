# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""LaTeX (amsmath), and GitHub-flavoured Markdown, whose math is LaTeX's.

The preamble must stay installable from a two-package TeX, which is what CI compiles with.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar, override

from mathspec._typesetting.format import OPERATOR_SPELLINGS, aligned_rows, escaped, paragraphs

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mathspec._typesetting.format import LegendItem, Line, Notation, OperatorName


_ESCAPES = {
    '\\': r'\textbackslash{}',
    '&': r'\&',
    '%': r'\%',
    '$': r'\$',
    '#': r'\#',
    '_': r'\_',
    '{': r'\{',
    '}': r'\}',
    '~': r'\textasciitilde{}',
    '^': r'\textasciicircum{}',
}

_PREAMBLE = r"""\documentclass[11pt]{article}
\usepackage{amsmath}
\usepackage{amssymb}
\usepackage[margin=2.5cm]{geometry}
\allowdisplaybreaks
\begin{document}
"""


def _escape(text: str) -> str:
    return ''.join(_ESCAPES.get(c, c) for c in text)


class LatexFormat:
    """See [`mathspec._typesetting.format.Format`][]."""

    notation: ClassVar[Notation] = 'latex'
    dash: ClassVar[str] = '---'

    operators: ClassVar[Mapping[OperatorName, str]] = {name: latex for name, (latex, _) in OPERATOR_SPELLINGS.items()}

    # -- atoms -------------------------------------------------------------

    def italic(self, name: str) -> str:
        return rf'\mathit{{{_escape(name)}}}'

    def upright(self, name: str) -> str:
        return rf'\mathrm{{{_escape(name)}}}'

    def script(self, letter: str) -> str:
        return rf'\mathcal{{{letter}}}'

    def greek(self, name: str) -> str:
        return f'\\{name}'

    def prose(self, text: str) -> str:
        return rf'\text{{{_escape(text)}}}'

    def quoted(self, label: str) -> str:
        r"""The quotes in text mode and the label upright in math mode, since MathJax renders ``\_`` inside ``\text`` literally."""
        return rf"\text{{'}}{self.upright(label)}\text{{'}}"

    def mono(self, text: str) -> str:
        return rf'\texttt{{{_escape(text)}}}'

    def escape(self, prose: str) -> str:
        return escaped(prose, _escape, self.mono)

    def math(self, expression: str) -> str:
        return f'${expression}$'

    # -- structure ---------------------------------------------------------

    def subscript(self, base: str, indices: list[str]) -> str:
        return f'{base}_{{{",".join(indices)}}}' if indices else base

    def superscript(self, base: str, tail: str) -> str:
        return f'{base}^{{{tail}}}'

    def parenthesise(self, inner: str) -> str:
        return rf'\left( {inner} \right)'

    def cardinality(self, inner: str) -> str:
        return rf'\lvert {inner} \rvert'

    def fraction(self, numerator: str, denominator: str) -> str:
        return rf'\frac{{{numerator}}}{{{denominator}}}'

    def set_of(self, members: str, condition: str) -> str:
        return rf'\{{ {members} {self.operators["such_that"]} {condition} \}}'

    def cases(self, arms: list[tuple[str, str]]) -> str:
        rows = r' \\ '.join(f'{value} & {condition}' for value, condition in arms)
        return rf'\begin{{cases}} {rows} \end{{cases}}'

    def summation(self, domain: str, body: str) -> str:
        return rf'\sum_{{{domain}}} {body}'

    def apply(self, function: str, argument: str) -> str:
        return f'{function}({argument})'

    def joined(self, parts: list[str], operator: str) -> str:
        return f' {operator} '.join(parts) if operator else r',\ '.join(parts)

    # -- document ----------------------------------------------------------

    def equation(self, line: Line) -> str:
        body = f'{line.left} {line.right}'.strip()
        return f'{body} \\qquad {line.condition}' if line.condition else body

    def equations(self, lines: list[Line], *, numbered: bool) -> str:
        environment = 'align' if numbered else 'align*'
        body = ' \\\\\n'.join(aligned_rows(lines, self, gap=' && '))
        return f'\\begin{{{environment}}}\n{body}\n\\end{{{environment}}}'

    def glossary(self, items: list[LegendItem]) -> str:
        rows = '\n'.join(rf'\item[{{{self.math(e.symbol)}}}] {e.meaning}' for e in items)
        return f'\\begin{{description}}\n{rows}\n\\end{{description}}'

    def section(self, title: str, body: str) -> str:
        return f'\\paragraph{{{title}}}\n{body}'

    def note(self, text: str) -> str:
        return f'\\noindent {text}'

    def document(self, blocks: list[str], *, standalone: bool) -> str:
        body = paragraphs(blocks)
        return f'{_PREAMBLE}\n{body}\n\\end{{document}}\n' if standalone else body


# ---------------------------------------------------------------------------
# GitHub-flavoured Markdown: the math is LaTeX's, and only the document layer differs
# ---------------------------------------------------------------------------


_SPECIALS = frozenset('\\`*_[]<>~$#')

_LEADING_MARKER = re.compile(r'(^|\n)([-+>]|\d+[.)])(?= )')


def _markdown_escape(text: str) -> str:
    escaped = ''.join(f'\\{c}' if c in _SPECIALS else c for c in text)
    return _LEADING_MARKER.sub(r'\1\\\2', escaped)


def _cell(text: str) -> str:
    """*text* as one table cell: a pipe would end it and a newline would end the row."""
    return text.replace('|', r'\|').replace('\n', ' ')


class MarkdownFormat(LatexFormat):
    r"""See [`mathspec._typesetting.format.Format`][]. Math is LaTeX's; prose is not.

    Both delimiters are the verbatim pair, ``$`…`$`` inline and a ``math``
    fence for a block, because GitHub runs Markdown's escape pass inside a
    ``$…$`` span and strips the backslash from every escape TeX needs.
    """

    dash: ClassVar[str] = '\N{EM DASH}'

    @override
    def mono(self, text: str) -> str:
        """A backtick span — this one lands in prose, not in math."""
        return f'`{text}`'

    @override
    def escape(self, prose: str) -> str:
        """Prose with every special escaped, as the other two notations do, and a backtick span kept as the code span it is."""
        return escaped(prose, _markdown_escape, self.mono)

    @override
    def math(self, expression: str) -> str:
        r"""Bare math in prose, in the verbatim inline pair rather than ``$…$``."""
        return f'$`{expression}`$'

    @override
    def equations(self, lines: list[Line], *, numbered: bool) -> str:
        """One fenced block per equation, with the name *outside* the math.

        A label is the name the file gives the line rather than a symbol, so it
        sets as the code span prose has and math does not, and ``aligned`` has
        nothing to line up across one-equation blocks. ``numbered`` is ignored:
        ``aligned`` cannot carry numbers.
        """
        del numbered
        blocks = []
        for line in lines:
            block = f'```math\n{self.equation(line)}\n```'
            if line.label:
                block = f'**{self.mono(line.label)}**\n\n{block}'
            blocks.append(block)
        return '\n\n'.join(blocks)

    @override
    def glossary(self, items: list[LegendItem]) -> str:
        rows = '\n'.join(f'| {_cell(self.math(e.symbol))} | {_cell(e.meaning)} |' for e in items)
        return f'| Symbol | Meaning |\n|---|---|\n{rows}'

    @override
    def section(self, title: str, body: str) -> str:
        return f'#### {title}\n\n{body}'

    @override
    def note(self, text: str) -> str:
        return text

    @override
    def document(self, blocks: list[str], *, standalone: bool) -> str:
        """No preamble: ``standalone`` adds the heading a fragment is pasted under."""
        body = paragraphs(blocks)
        return f'## The math\n\n{body}' if standalone else body

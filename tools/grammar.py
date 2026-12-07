# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The language reference's grammar, printed from the grammar mathspec parses with.

pixi run python -m tools.grammar           # rewrite the block
pixi run python -m tools.grammar --check   # fail if it has drifted
"""

from __future__ import annotations

import re

from mathspec._grammar import _GRAMMAR, NAME, RESERVED
from tools._page import ROOT, splice
from tools._page import main as page_main

PAGE = ROOT / 'docs' / 'reference' / 'language' / 'expressions.md'
MARKERS = ('<!-- grammar:begin -->', '<!-- grammar:end -->')


# ---------------------------------------------------------------------------
# Printing a Lark grammar as the reference's EBNF
# ---------------------------------------------------------------------------

#: The reference's name for each rule. A rule with no row here stops the
#: print, so a new rule cannot reach the page under its code name.
RULE_NAMES = {
    'start': None,
    'disjunction': 'disjunction',
    'conjunction': 'conjunction',
    'negation': 'negation',
    'comparison': 'comparison',
    'sum': 'arithmetic',
    'product': 'term',
    'unary': 'factor',
    'power': 'power',
    'atom': 'atom',
    'argument': 'argument',
    'names': 'names',
}

#: How the reference writes each reserved word, which any case matches.
KEYWORDS = {word.lower(): word for word in RESERVED}

#: Terminals the reference names rather than spells, with what each is.
NAMED_TERMINALS = {
    'NAME': 'NAME',
    'NUMBER': 'NUMBER',
    'STRING': 'QUOTED',
}

#: Terminals of several literals the reference names, and defines below the rules from their pattern.
LISTED_TERMINALS = {'COMPARATOR': 'COMPARATOR'}


def _spelled(name: str, definition: str) -> str:
    """A terminal as the reference writes it: its literal, or its literals as alternatives.

    Raises:
        KeyError: A terminal whose pattern is neither literals nor named in
            [`NAMED_TERMINALS`][], so its spelling cannot be read off it.
    """
    if name in NAMED_TERMINALS:
        return NAMED_TERMINALS[name]
    literal = re.fullmatch(r'"(.*)"', definition)
    if literal:
        return f'"{literal[1]}"'
    pattern = re.fullmatch(r'/(.*)/', definition)
    body = _without_lookarounds(pattern[1]) if pattern else ''
    if re.fullmatch(r'(?:\\.|[^\\()\[\]?*+.|])+', body):
        return f'"{re.sub(r"\\(.)", r"\1", body)}"'
    if klass := re.fullmatch(r'\[([^\]]+)\]', body):
        chars = klass[1].replace('\\', '')
        return '(' + ' | '.join(f'"{c}"' for c in chars) + ')'
    if re.fullmatch(r'[^\\()\[\]?*+.]+(\|[^\\()\[\]?*+.]+)+', body):
        return '(' + ' | '.join(f'"{alt}"' for alt in body.split('|')) + ')'
    raise KeyError(f'terminal {name} has no spelling for the reference: name it in NAMED_TERMINALS')


#: One piece of the regexes the terminals are written in: an escape, a class, an operator, or a character.
_REGEX_PIECE = re.compile(r'\\d|\(\?:|\[\^?(?:\\.|[^\]])*\]|\\.|[()?*+|.]|.')

#: How a W3C character class writes what a regex class escapes.
_CLASS_ESCAPES = {'\\n': '#xA', '\\r': '#xD', '\\\\': '#x5C', '\\/': '/'}


def _literal(char: str) -> str:
    return f"'{char}'" if char == '"' else f'"{char}"'


def w3c(regex: str) -> str:
    """*regex*, of the few constructs the terminals use, in the W3C EBNF notation of XML 1.0, section 6.

    Raises:
        KeyError: A construct the notation has no spelling for, such as a
            lookaround, so the reference cannot print it.
    """
    pieces = []
    for piece in _REGEX_PIECE.findall(regex):
        if piece == '\\d':
            pieces.append('[0-9]')
        elif piece == '(?:':
            pieces.append('(')
        elif piece.startswith('['):
            inner = piece[1:-1]
            for escape, spelled in _CLASS_ESCAPES.items():
                inner = inner.replace(escape, spelled)
            if inner.endswith('-'):
                inner = '-' + inner[:-1]
            pieces.append(f'[{inner}]')
        elif piece == '.':
            pieces.append('[^#xA]')
        elif piece in '()?*+|':
            pieces.append(piece)
        elif piece.startswith('\\'):
            pieces.append(_literal(piece[1]))
        elif piece == '(?':
            raise KeyError(f'{regex} has a construct W3C EBNF cannot print')
        else:
            pieces.append(_literal(piece))
    text = ''
    for piece in pieces:
        text += piece if not text or text.endswith('(') or piece in (')', '?', '*', '+') else f' {piece}'
    return text


def _without_lookarounds(pattern: str) -> str:
    """*pattern* less its lookarounds, which keep a number off a name and which W3C EBNF has no spelling for."""
    return re.sub(r'\(\?<?[=!](?:\\.|\[[^\]]*\]|[^)])*\)', '', pattern)


def _raw(grammar: str) -> dict[str, str]:
    """Each regex terminal *grammar* defines, by name, as its pattern, less its lookarounds."""
    return {
        m[1]: _without_lookarounds(m[2])
        for m in re.finditer(r'^(_?[A-Z]+)(?:\.\d+)?:\s*/(.+)/$', grammar, re.MULTILINE)
    }


def _terminals(grammar: str) -> dict[str, str]:
    """Each terminal *grammar* defines, by name, as the reference spells it.

    A declared terminal is a reserved word, which the lexer makes of a name.
    """
    found = {}
    for line in grammar.splitlines():
        if m := re.match(r'(_?[A-Z]+)(?:\.\d+)?:\s*(.+)$', line):
            found[m[1]] = _spelled(m[1], m[2].strip())
        elif line.startswith('%declare'):
            found.update({word: f'"{KEYWORDS[word.lstrip("_").lower()]}"' for word in line.split()[1:]})
    return found


def _rules(grammar: str) -> list[tuple[str, list[str]]]:
    """Each rule of *grammar*, in order, as its name and its alternatives as written."""
    rules: list[tuple[str, list[str]]] = []
    for line in grammar.splitlines():
        if m := re.match(r'\??([a-z_]+)(?:\.\d+)?:\s*(.*)$', line):
            rules.append((m[1], [m[2]]))
        elif line.lstrip().startswith('|') and rules:
            rules[-1][1].append(line.lstrip()[1:].strip())
    return rules


def printed(grammar: str, top: str) -> str:
    """*grammar* in the W3C EBNF notation of XML 1.0, section 6: rule names as the reference says them, aliases gone.

    A top rule that only names another is left out, and *top* names that one.
    What the notation cannot say, that a where string reads the reserved words
    in any case, that an expression reads them as names, and that a number is
    not written against a name, is one comment under the rules.

    Raises:
        KeyError: A rule with no row in [`RULE_NAMES`][], or a terminal with no
            spelling.
    """
    terminals = _terminals(grammar)
    rules = _rules(grammar)
    passthrough = rules[0][0] == 'start' and re.fullmatch(r'[a-z_]+', rules[0][1][0])
    if passthrough:
        rules = rules[1:]
    inlined = {rule: alts[0] for rule, alts in rules if rule != 'start' and RULE_NAMES[rule] is None}
    rules = [(rule, alts) for rule, alts in rules if rule not in inlined]
    names = {rule: RULE_NAMES[rule] for rule, _ in rules}
    names[rules[0][0] if passthrough else 'start'] = top

    def shown(alternative: str) -> str:
        written = re.sub(r'\s*->\s*\w+$', '', alternative)
        written = re.sub(r'\[(\w+)\]', r'\1?', re.sub(r'\[([^\[\]]+ [^\[\]]+)\]', r'(\1)?', written))
        return re.sub(r'\b[A-Za-z_]+\b', lambda m: word(m[0]), written)

    def word(token: str) -> str:
        if token in inlined:
            return shown(inlined[token])
        if token in names:
            return names[token]
        if token in LISTED_TERMINALS:
            return LISTED_TERMINALS[token]
        if token in terminals:
            return terminals[token]
        raise KeyError(f'{token} is in the grammar and not in RULE_NAMES or its terminals')

    lines = []
    width = max(len(name) for name in names.values())
    for rule, alternatives in rules:
        first, *rest = (shown(alternative) for alternative in alternatives)
        lines.append(f'{names[rule]:<{width}} ::= {first}')
        lines.extend(f'{"":<{width}}   | {alternative}' for alternative in rest)
    body = '\n'.join(lines)
    raw = _raw(grammar)
    definitions = {
        'NAME': w3c(NAME),
        'NUMBER': w3c(raw['NUMBER']),
        'QUOTED': w3c(raw['STRING']),
        **{listed: terminals[t][1:-1] for t, listed in LISTED_TERMINALS.items() if t in terminals},
    }
    used = [name for name in definitions if re.search(rf'\b{name}\b', body)]
    width = max(len(name) for name in used)
    words = _listed(list(RESERVED))
    comment = (
        f'/* [0-9] is a decimal digit of any script. In a where string, {words} match in any case, '
        f'and NAME is none of them. In an expression, they are names. A NUMBER or ".inf" is not written against a NAME. */'
    )
    fence = '\n'.join(['```text', body, *(f'{name:<{width}} ::= {definitions[name]}' for name in used), comment, '```'])
    return f'\n{fence}\n'


def _listed(words: list[str]) -> str:
    return ', '.join(words[:-1]) + f' and {words[-1]}' if len(words) > 1 else ''.join(words)


def rendered(page: str) -> str:
    """The reference page with its grammar block printed from the parser's grammar."""
    return splice(page, *MARKERS, printed(_GRAMMAR, 'expression'))


def main(argv: list[str] | None = None) -> int:
    return page_main(argv, {PAGE: rendered}, 'grammar')


if __name__ == '__main__':
    raise SystemExit(main())

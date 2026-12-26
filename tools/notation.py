# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The notation reference: every construct beside the math it prints.

    pixi run python -m tools.notation           # rewrite the page's block
    pixi run python -m tools.notation --check   # fail if it has drifted

The source is ``tests/typesetting/golden/model.yaml``, the one spec that
carries every construct — ``tests/typesetting/test_golden.py`` holds it to the
language, and this tool emits a row for every entry in it. The fixture's
own case-label comments become the captions; :data:`FAMILIES` gives each row
its heading and its place on the page.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from mathspec._typesetting import to_markdown
from mathspec._validation import to_spec
from mathspec.spec import _PIECEWISE_METHODS
from tools._page import ROOT, sidecar_for, splice, split_math, without_header
from tools._page import main as page_main

if TYPE_CHECKING:
    from pathlib import Path
PAGE = ROOT / 'docs' / 'reference' / 'notation.md'
MODEL = ROOT / 'tests' / 'typesetting' / 'golden' / 'model.yaml'

#: One spec per ``method:``, because each states the curve its own way, and a
#: section showing one of them would be showing part of the construct. ``tests/test_docs.py`` holds these keys to
#: :data:`mathspec.program.PiecewiseMethod`, so a method added to the
#: language arrives here or the page stops claiming to be all of them.
#:
#: They come from real specs rather than from the fixture because a caption
#: saying what a method is for reads against a spec that had a reason to
#: choose it.
PIECEWISE = {
    'adjacency': ('Adjacency method', ROOT / 'examples' / 'ports' / 'transport_pwl.yaml'),
    'sos2': ('SOS2 method', ROOT / 'examples' / 'sos.yaml'),
    'incremental': ('Incremental method', ROOT / 'examples' / 'piecewise_incremental.yaml'),
    'convex': ('Convex method', ROOT / 'examples' / 'piecewise.yaml'),
    'lp': ('LP method', ROOT / 'examples' / 'piecewise_lp.yaml'),
}
BEGIN, END = '<!-- notation:begin -->', '<!-- notation:end -->'

#: The sections of the fixture that declare math. ``dimensions``, ``mappings``
#: and ``parameters`` are absent on purpose: they declare no equation, and what
#: they print is the legend, which the page shows once rather than a row at a
#: time.
SECTIONS = ('objective', 'constraints', 'expressions', 'conditions', 'variables', 'piecewise', 'sos', 'assumptions')

#: The page's sections in the order of the language reference, and in each the
#: fixture's entries under the construct they show. The entry name
#: is the fixture's and no reader searches for it, so it stays in the YAML and
#: the heading names the construct. Within a section the order is the file's
#: wherever a caption reads against the row above it ("its adjoint", "the same
#: window"). Every entry of the fixture is here exactly once, or the
#: tool refuses to write the page.
FAMILIES: dict[str, dict[str, str]] = {
    'Variable domains': {
        'p': 'Lower and upper bounds',
        'spill': 'Lower bound only',
        'slack': 'Upper bound only',
        'bus_out': 'Bound looked up through a mapping',
        'site_out': 'Variable over a dimension with members',
        'routed': 'Variable narrowed by a dimension with members',
        'theta': 'Unbounded variable',
        'on': 'Binary domain',
        'units': 'Bounded integer domain',
        'spare': 'Unbounded integer domain',
        'reserve': 'Scalar variable',
        'headroom': 'Scalar variable with a condition',
        'weight': 'Variable in a special ordered set',
        'fuel': 'Second axis of a curve',
        'heat': 'Third axis of a curve',
        'op_cost': 'Variable bounded by a curve',
        'warm': 'Binary variable with a condition',
    },
    'Objective': {
        'objective': 'Products and powers in the objective',
    },
    'Mappings': {
        'balance': 'Sum through a mapping',
        'total': 'Sum over every dimension',
        'lookup': '`at` through a mapping',
        'lookup_filled': '`at` with `missing=`',
        'representative_filled': '`at` of a variable with `missing=`',
        'grouped_once': 'Sum through two mappings',
        'looked_up_once': '`at` through two mappings',
        'within_bus': 'Shift within one mapping',
        'wired': 'Sum through the members of a dimension',
        'connected': 'Dimension with members as a condition',
        'routed_total': 'Sum of a variable narrowed by a dimension with members',
        'representative': 'Mapping onto its own dimension',
        'flow_angle': 'Alias of a dimension',
        'exchanged': 'Sum under an alias of its dimension',
        'zonal': 'Sum through a mapping of a dimension with members',
        'zonal_history': 'Sum over the other member',
        'zonal_membership': 'Sum between the two members',
        'zonal_lookup': '`at` through a mapping of a dimension with members',
        'zonal_spread': '`at` spread onto the members of a dimension',
        'site_share': '`at` onto the members of a dimension',
    },
    'Arithmetic and literals': {
        'arithmetic': 'Signs, division and number literals',
        'efficiency': 'Greek parameter name',
    },
    'Named expressions': {
        'budgeted': 'Plain expression in a constraint',
        'netted': 'Signed sum substituted into a plus',
        'starts': 'Cased expression in a constraint',
        'under_rating': 'Expression with a declared frame in a constraint',
        'spend': 'Plain named expression',
        'rating': 'Named expression with a declared frame',
        'net': 'Plain expression that is a signed sum',
        'startup_cost': 'Expression defined by cases',
        'spend_cap': 'Data-only expression',
        'capped': 'Named expression in a condition',
        'lcoe': 'Reported expression',
        'marginal_price': 'Dual of a constraint',
    },
    'Named conditions': {
        'dispatchable': 'Named condition',
        'priced_dispatch': 'Condition that reads a condition',
        'masked': 'Named condition in a condition',
    },
    'Shifts': {
        'ramp': 'Cyclic and acyclic shift',
        'edges': 'Filled and forward shifts',
        'ahead': 'Cyclic forward shift',
        'composed': 'Composed shifts',
        'uncomposed': 'Nested shifts that do not compose',
        'crossed': 'Shift along two dimensions',
        'lead_time': 'Shift by a parameter offset',
        'in_season': 'Cyclic shift within a group',
        'held_in_season': 'Filled shift within a group',
    },
    'Trailing windows': {
        'window': 'Window of fixed width',
        'history': 'Window with a parameter width',
        'uneven_history': 'Window with a width that varies along its dimension',
        'seasonal_window': 'Window within a group',
        'uneven_season': 'Window with a width that varies along its dimension and by group',
    },
    'Piecewise curves': {},
    'Special ordered sets': {
        'adjacent': 'Special ordered set of type 2',
    },
    'Assumptions': {
        'bounds_do_not_cross': 'Two parameters compared',
        'efficiency_is_a_fraction': 'Connective in an assumption',
        'lead_times_are_short': 'Parameter compared to a literal',
        'zones_agree': 'Two mappings compared',
        'budget_covers_the_peak': 'Reduction in an assumption',
        'ramps_are_gentle': 'Shift in an assumption',
        'flexible_units_have_headroom': 'Assumption with a boolean condition',
        'northern_demand_is_real': 'Assumption with a mapping condition',
    },
    'Where conditions': {
        'scalar': 'Parameter as a condition',
        'running': 'Variable and label conditions',
        'first': 'Position in a dimension',
        'last': 'Position counted from the end',
        'northern': 'Mapping compared to a label',
        'always': 'Constant true condition',
        'redundant': 'Constant true inside a condition',
        'never': 'Constant false condition',
        'margin': 'Comparison of two expressions',
        'ramped': 'Shift and lookup in a condition',
        'covered': 'Reduction in a scalar condition',
        'counted': 'Count over a dimension',
        'counted_here': 'Count along a dimension of the frame',
        'counted_pairs': 'Count over a list of dimensions',
        'run_start': 'Condition at the previous coordinate',
        'zoned': 'Condition through a mapping',
    },
}

#: Entries whose caption says nothing its heading does not, so the page
#: prints the heading alone.
NAMED_BY_HEADING = frozenset({'spill', 'slack', 'theta', 'balance'})


class Entry:
    """One entry of the fixture: its name, the section it sits in, its YAML, and the caption beside it."""

    def __init__(self, name: str, section: str, lines: list[str], caption: str) -> None:
        self.name, self.section, self.lines, self.caption = name, section, lines, caption

    def field(self, key: str) -> str:
        """One scalar the entry declares — ``''`` where it declares no such key."""
        for line in self.lines:
            if match := re.match(rf'^\s+{key}:\s*(\S+)', line):
                return match[1]
        return ''

    @property
    def yaml(self) -> str:
        """The entry under the key of its section, with the caption comment removed.

        The key is kept because the heading names the construct rather than
        the section, and a page section mixes sections: the fragment is where a reader
        sees whether the row is a constraint, an expression or a variable.
        """
        kept = [line for line in self.lines if not _described(line, self.lines)]
        kept[0] = re.sub(r'[ ]+#.*$', '', kept[0])
        key = [] if self.section == 'objective' else [f'{self.section}:']
        return '\n'.join([*key, *kept])


def _described(line: str, lines: list[str]) -> bool:
    """Whether *line* belongs to a ``description:`` — prose, not notation.

    A row is a construct beside its math, and a paragraph arguing for the
    modelling choice is neither. The specs the curve rows come from are real
    ones and carry long ones; the fixture carries none.
    """
    start = next((i for i, text in enumerate(lines) if text.strip().startswith('description:')), None)
    if start is None:
        return False
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = next(
        (i for i in range(start + 1, len(lines)) if len(lines[i]) - len(lines[i].lstrip()) <= indent),
        len(lines),
    )
    return line in lines[start:end]


def entries(text: str) -> dict[str, list[Entry]]:
    """The fixture's entries, by section, in file order.

    Scanned rather than parsed by a YAML reader: the comments are the captions,
    and a reader that keeps them is a dependency this repo does not have.
    """
    found: dict[str, list[Entry]] = {section: [] for section in SECTIONS}
    section, current = None, None
    for line in text.splitlines():
        if match := re.match(r'^(\w+):', line):
            section = match[1] if match[1] in SECTIONS else None
            current = None
            if section == 'objective':
                current = Entry('objective', section, [line], _caption(line))
                found[section].append(current)
            continue
        if section is None:
            continue
        if section == 'objective':
            if line.strip():
                assert current is not None
                current.lines.append(line)
            continue
        if match := re.match(r'^  (\w+):', line):
            current = Entry(match[1], section, [line], _caption(line))
            found[section].append(current)
        elif current is not None and line.strip():
            current.lines.append(line)
    return found


def _caption(line: str) -> str:
    """The trailing comment on an entry's first line, if it carries one."""
    match = re.search(r'#\s*(.+)$', line)
    return match[1].strip() if match else ''


def equations(rendered: str) -> dict[str, str]:
    """Label -> the ``math`` fence the walk printed for it.

    The objective's line carries no label — the entry has no name — so it is
    keyed by the section it is the only member of.

    Raises:
        ValueError: Two lines print under one label. A constraint, a set, a
            curve and an assumption sit outside the flat namespace, so each may
            share a name with an entry in it, and a page keyed by the label
            alone would show one line under the other's heading.
    """
    found = {}
    label = None
    for block in rendered.split('\n\n'):
        if block.startswith('#### '):
            label = 'objective' if block.strip() == '#### Objective' else None
        elif match := re.fullmatch(r'\*\*`(.+)`\*\*', block.strip()):
            label = match[1]
        elif block.startswith('```math'):
            if label in found:
                msg = f'two lines print under the label {label!r}: rename one, so each prints under its own heading'
                raise ValueError(msg)
            found[label] = block.strip()
    return found


def legend() -> str:
    """The tables and the translation notes, without the spec's description.

    The description is the fixture's own — a line of escaping torture, there so
    CI's LaTeX run proves the escapes right — and it says nothing about
    notation, which is what this page is for.
    """
    head, _ = split_math(MODEL, numbered=False)
    return head[head.index('#### ') :].strip()


#: What the legend is made of. No equation comes from these, so they are shown
#: once, together, above the tables they turn into.
DECLARED = ('dimensions', 'mappings', 'parameters')


def preamble(text: str) -> str:
    """The fixture's ``dimensions``/``mappings``/``parameters`` sections, verbatim."""
    sections = []
    for name in DECLARED:
        body = text[text.index(f'\n{name}:') + 1 :]
        end = re.search(r'\n(?=\w)', body)
        sections.append(body[: end.start()] if end else body)
    return '\n'.join(sections).strip()


def block() -> str:
    """The page's generated half: the legend, then every construct in its family."""
    rendered = to_markdown(MODEL, numbered=False)
    parts = [
        '### Legend',
        'A dimension, a mapping and a parameter declare no equation; what they '
        'print is the legend every spec opens with.',
        f'```yaml\n{preamble(MODEL.read_text())}\n```',
        legend(),
    ]
    printed = equations(rendered)
    written = equations(to_markdown(to_spec(MODEL).expand('sos'), numbered=False))
    found = {
        one.name: one for section, ones in entries(MODEL.read_text()).items() if section != 'piecewise' for one in ones
    }
    placed = [name for rows in FAMILIES.values() for name in rows]
    twice = sorted({name for name in placed if placed.count(name) > 1})
    assert set(placed) == set(found) and not twice, (
        f'every entry of the fixture has one heading in FAMILIES: missing '
        f'{sorted(set(found) - set(placed))}, not in the fixture {sorted(set(placed) - set(found))}, twice {twice}'
    )
    for family, rows in FAMILIES.items():
        parts.append(f'### {family}')
        if family == 'Piecewise curves':
            parts.append(
                'A curve prints as the curve it states, over the frame the entry builds one per coordinate of, '
                'and its expansion prints the rows that curve stands for. One row per `method:`, each from the '
                "spec named under it, so the symbols in this section are that spec's."
            )
            parts += _curves()
            continue
        if family == 'Special ordered sets':
            parts.append(
                'A set prints under Subject to, after the constraints and before the curves, because a solver '
                'holds it as a constraint. Under it are the rows it is written out as.'
            )
            parts += [
                f'{_row(found[name], heading, printed)}\n\n{_written_out(name, written)}'
                for name, heading in rows.items()
            ]
            continue
        parts += [_row(found[name], heading, printed) for name, heading in rows.items()]
    page = '\n\n'.join(parts)
    headings = re.findall(r'^#{3,4} (.+)$', page, re.MULTILINE)
    shared = sorted({heading for heading in headings if headings.count(heading) > 1})
    assert not shared, f'two sections share a heading, so one anchor is lost: {shared}'
    return page


def _curves() -> list[str]:
    """One row per ``method:``, each captioned with what that method restricts.

    Both readings come from one spec and one symbol table: the entry as the
    file states it, and the rows ``expand('piecewise')`` writes out — which for
    ``sos2`` keeps the set and for ``adjacency`` is the binaries that set states.
    """
    rows = []
    for method, (heading, source) in PIECEWISE.items():
        table = sidecar_for(source)
        spec = to_spec(source)
        stated = equations(to_markdown(spec, symbols=table, numbered=False))
        written = equations(to_markdown(spec.expand('piecewise'), symbols=table, numbered=False))
        found = [
            entry
            for entry in entries(source.read_text())['piecewise']
            if (entry.field('method') or 'adjacency') == method
        ]
        assert found, f'{source.name} declares no piecewise entry with method: {method}'
        for entry in found:
            row = _row(entry, heading, stated)
            caption = f'`method: {method}` \N{EM DASH} {_PIECEWISE_METHODS[method]}, in `{source.relative_to(ROOT)}`.'
            derived = [math for label, math in stated.items() if label.startswith(f'{entry.name} ')]
            assumed = (
                '\n\n'.join(['What the method assumes of the numbers attached to it:', *derived]) if derived else ''
            )
            rows.append(
                row.replace('\n\n', f'\n\n{caption}\n\n{_table_shown(table)}', 1)
                + f'\n\n{_written_out(entry.name, written)}'
            )
            if assumed:
                rows.append(assumed)
    return rows


def _written_out(name: str, printed: dict[str, str]) -> str:
    """The rows the formulation *name* states, as its expansion prints them.

    Everything an expansion writes is named after the entry that stated it, so
    the entry's own name is what collects the lines back together. The set a
    ``sos2`` curve keeps takes that name whole.
    """
    rows = [math for label, math in printed.items() if label == name or label.startswith(f'{name}_')]
    assert rows, f'{name} states rows and its expansion printed none of them'
    body = '\n\n'.join(rows)
    return f'Written out by `spec.expand()`:\n\n{body}'


def _table_shown(table: Path | None) -> str:
    """The symbol table, printed beside the math it renamed.

    A curve prints through its breakpoint parameters, whose names are the data
    preparation's rather than the literature's. Renaming them in the typesetter
    would be a symbol a reader could not trace back to the file, so the rename
    is **declared** — in the same ``--symbols`` sidecar any reader may write —
    and the page shows it rather than performing it.
    """
    if table is None:
        return ''
    body = without_header(table)
    return (
        f'Rendered with the sidecar symbol table `{table.relative_to(ROOT)}`, '
        f'which is what the breakpoints print as:\n\n```yaml\n{body}\n```\n\n'
    )


def _row(entry: Entry, heading: str, printed: dict[str, str]) -> str:
    """One construct: what it is called, what it is for, what it says, and what it prints."""
    shown = entry.caption and entry.name not in NAMED_BY_HEADING
    caption = f'{entry.caption}\n\n' if shown else ''
    assert entry.name in printed, f'{entry.name} declares math and the walk printed none of it'
    math = printed[entry.name]
    return f'#### {heading}\n\n{caption}```yaml\n{entry.yaml}\n```\n\n{math}'


def rendered_page(page: str) -> str:
    return splice(page, BEGIN, END, block())


def main(argv: list[str] | None = None) -> int:
    return page_main(argv, {PAGE: rendered_page}, 'notation')


if __name__ == '__main__':
    raise SystemExit(main())

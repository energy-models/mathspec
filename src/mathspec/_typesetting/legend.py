# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The legend: the glossary of symbols, and a row for each notation the equations use.

What the equations use is read off the program before anything prints
([`read_notes`][]), so the legend explains every symbol the walk will print and
nothing the walk decides is asked of it twice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from mathspec._typesetting.format import LegendItem, number
from mathspec.program import (
    Comparison,
    Constant,
    Count,
    Join,
    Label,
    Mask,
    MissingBy,
    ParameterReference,
    Position,
    Translate,
    WindowSum,
    walk_regions,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from mathspec._typesetting.format import Format, OperatorName
    from mathspec._typesetting.symbols import Symbols
    from mathspec.program import Expression, ParameterMissing, ParameterReading, Program

TranslationPolicy = Literal['plain', 'wrap', 'edge']

PositionForm = Literal['plain', 'grouped', 'from_end']


def policy_of(node: Translate | WindowSum) -> TranslationPolicy:
    """Which translation symbol *node* prints with: cyclic, filled at the edge, or plain."""
    if node.wrap:
        return 'wrap'
    if isinstance(node, Translate) and node.fill is not None:
        return 'edge'
    return 'plain'


@dataclass(frozen=True)
class Notes:
    """What the equations use that the legend has to explain.

    Attributes:
        policies: Each translation policy some ``shift`` or ``sum_back`` prints.
        grouped: Whether some translation is counted inside the group of a mapping.
        positions: Each form a ``position()`` prints in.
        numeric_coordinates: Each dimension whose index is compared against a
            number, where "position 3" and "the coordinate 3" are both
            readings of a line.
    """

    policies: frozenset[TranslationPolicy]
    grouped: bool
    positions: frozenset[PositionForm]
    numeric_coordinates: frozenset[str]


def read_notes(program: Program) -> Notes:
    """What printing *program* uses, read off every tree the walk prints."""
    policies: set[TranslationPolicy] = set()
    grouped = False
    positions: set[PositionForm] = set()
    numeric: set[str] = set()

    def expressions(*roots: Expression) -> None:
        nonlocal grouped
        for node, regions in walk_regions(*roots):
            if isinstance(node, WindowSum) or (isinstance(node, Translate) and node.offset != 0):
                policies.add(policy_of(node))
                grouped = grouped or node.partition is not None
            for region in regions:
                masks(region)

    seen: set[int] = set()

    def masks(mask: Mask) -> None:
        if id(mask) in seen:
            return
        seen.add(id(mask))
        for atom in mask.atoms:
            match atom:
                case Comparison(left=Label(column=None, dimension=name), right=Constant(value=int() | float())):
                    numeric.add(name)
                case Comparison(left=Position(partition=partition), right=Constant(value=int() | float() as at)):
                    positions.add('grouped' if partition is not None else 'plain')
                    if at < 0:
                        positions.add('from_end')
                case Comparison(left=Count(operand=operand)) | Translate(operand=operand) | Join(operand=operand):
                    masks(Mask(operand))
                case Comparison(left=ParameterReference() | Label(), right=Constant() | Label()):
                    pass
                case Comparison(left=left, right=right):
                    expressions(left, right)

    expressions(*program.roots)
    for entry in program.expressions.values():
        expressions(entry.expression)
    for curve in program.piecewise.values():
        expressions(*(link.expression for link in curve.links))
    for named in program.conditions.values():
        masks(named.condition)
    for entry in (*program.constraints.values(), *program.variables.values(), *program.parameters.values()):
        if entry.where is not None:
            masks(entry.where)
    for assumption in program.assumptions.values():
        masks(assumption.holds)
        if assumption.where is not None:
            masks(assumption.where)
    return Notes(frozenset(policies), grouped, frozenset(positions), frozenset(numeric))


@dataclass(frozen=True)
class Legend:
    """The glossary, spelled with one program's symbols in one format."""

    program: Program
    symbols: Symbols
    format: Format
    parameter_masks: Mapping[str, str] = field(default_factory=dict)
    variable_ranges: Mapping[str, list[str]] = field(default_factory=dict)

    def _op(self, name: OperatorName) -> str:
        return self.format.operators[name]

    def glossaries(self, notes: Notes, defined: Iterable[str]) -> list[tuple[str, list[LegendItem]]]:
        """The given entries, sets, parameters, conditions, variables and definitions, each with its symbol, dims and description, then the notation.

        *defined* names the expressions that print under their own symbol.
        """
        fmt, program = self.format, self.program
        sets = [
            self._item(
                self.symbols.set[d],
                f'index {fmt.math(self.symbols.index[d])} {fmt.dash} {fmt.mono(d)}{self._coordinates(d, notes)}',
                entry.description,
            )
            for d, entry in program.dimensions.items()
        ]
        parameters = [
            self._item(
                self.symbols.name[p],
                f'{fmt.mono(p)}{self._over(list(entry.dims))}{"" if (mask := self.parameter_masks.get(p)) is None else f", only where {fmt.math(mask)}"}{self._missing(entry.missing)}',
                entry.description,
            )
            for p, entry in program.parameters.items()
        ]
        variables = [
            self._item(
                self.symbols.name[v],
                f'{fmt.mono(v)}{self._over(self.variable_ranges.get(v, list(entry.dims)))}{self._missing(entry.missing, "absent", "where the mask leaves it out")}',
                entry.description,
            )
            for v, entry in program.variables.items()
        ]
        shown = set(defined)
        definitions = [
            self._item(self.symbols.name[e], f'{fmt.mono(e)}{self._over(list(entry.dims))}', entry.description)
            for e, entry in program.expressions.items()
            if e in shown
        ]
        conditions = [
            self._item(self.symbols.name[m], f'{fmt.mono(m)}{self._over(list(entry.dims))}', entry.description)
            for m, entry in program.conditions.items()
        ]
        groups = (
            ('Given', self._given_items()),
            ('Sets', sets),
            ('Parameters', parameters),
            ('Conditions', conditions),
            ('Variables', variables),
            ('Definitions', definitions),
            ('Notation', self._notation(notes)),
        )
        return [(title, items) for title, items in groups if items]

    def _given_items(self) -> list[LegendItem]:
        """Each entry another file declares, saying what kind of entry it is; an expression names the terms this file adds."""
        fmt, program = self.format, self.program
        return [
            *(
                self._item(
                    self.symbols.name[g],
                    f'{fmt.mono(g)}{self._over(list(entry.dims))}, data another file declares',
                    entry.description,
                )
                for g, entry in program.given.parameters.items()
            ),
            *(
                self._item(self.symbols.name[g], f'{fmt.mono(g)}{self._over(list(entry.dims))}', entry.description)
                for g, entry in program.given.variables.items()
            ),
            *(
                self._item(
                    self.symbols.name[g],
                    f'{fmt.mono(g)}{self._over(list(entry.dims))}, '
                    + (
                        f'an expression this file adds {", ".join(fmt.mono(t) for t in terms)} to'
                        if (terms := [t for t, e in program.expressions.items() if e.adds_to == g])
                        else 'an expression another file defines'
                    ),
                    entry.description,
                )
                for g, entry in program.given.expressions.items()
            ),
            *(
                self._item(
                    self.symbols.constraint[g],
                    f'{fmt.mono(g)}{self._over(list(entry.dims))}, a row family this file reads the dual of',
                    entry.description,
                )
                for g, entry in program.given.constraints.items()
            ),
            *(
                self._item(
                    self.symbols.name[g],
                    f'{fmt.mono(g)}{self._over(list(entry.dims))}, a condition another file defines',
                    entry.description,
                )
                for g, entry in program.given.conditions.items()
            ),
        ]

    def _item(self, symbol: str, what: str, description: str | None) -> LegendItem:
        meaning = f'{what} {self.format.dash} {self.format.escape(description)}' if description else what
        return LegendItem(symbol, meaning)

    def _over(self, dims: list[str]) -> str:
        if not dims:
            return ' (scalar)'
        product = self.format.joined([self.symbols.set[d] for d in dims], self._op('times'))
        return f' over {self.format.math(product)}'

    def _missing(
        self, value: ParameterMissing, default: str = 'refused', where: str = 'where the data has no row'
    ) -> str:
        """What *where* means: the reading or the value ``missing:`` names, and nothing for the *default* reading.

        A reading per label lists each reading with the labels of ``by[column]``
        that take it, by label, and ``otherwise`` last.
        """
        if isinstance(value, MissingBy):
            labels: dict[ParameterReading, list[str]] = {}
            for label, reading in value.fill.items():
                labels.setdefault(reading, []).append(self.format.mono(label))
            column = self.format.mono(f'{value.by}[{value.column}]')
            cases = [
                f'{self._reading(reading)} where {column} is {" or ".join(named)}' for reading, named in labels.items()
            ]
            return f', {where}: {", ".join([*cases, f"{self._reading(value.otherwise)} otherwise"])}'
        if value == default:
            return ''
        return f', {self._reading(value)} {where}'

    def _reading(self, value: ParameterReading) -> str:
        """A reading as the file spells it: a word or a flag in code, a number in math."""
        if isinstance(value, str | bool):
            return self.format.mono(str(value).lower())
        return self.format.math(number(value, self.format))

    def _mappings(self, dim: str) -> list[tuple[str, str]]:
        """Each mapping from *dim* or onto it, as its subject and its name, in the order of the dimension tables."""
        return [
            (subject, column)
            for subject, table in self.program.dimension_tables.items()
            for column in self.program.mappings_of(subject)
            if dim in (subject, table.dim(column))
        ]

    def _coordinates(self, dim: str, notes: Notes) -> str:
        """The dimension's carried structure: the dimension it aliases, its ``one_of`` labels, its members, its mappings, and each mapping that may give no label.

        An alias shares the set symbol of the dimension it aliases. A mapping is
        a function from its subject into its dimension, ``bus: G → B``. The
        dtype is named only where an equation compared the index against a number.
        """
        dimensions = self.program.dimensions
        carried = self._mappings(dim)
        clauses = []
        if (alias := dimensions[dim].alias) is not None:
            clauses.append(f', an alias of {self.format.mono(alias)}')
        if dim in notes.numeric_coordinates:
            clauses.append(f' ({self.format.mono(self.program.dimensions[dim].dtype)} coordinates)')
        if (labels := self.program.dimensions[dim].one_of) is not None:
            clauses.append(f' (labels {", ".join(self.format.mono(m) for m in labels)})')
        if members := dimensions[dim].over:
            product = self.format.joined([self.symbols.set[d] for d in members], self._op('times'))
            holds = self._op('subset_of' if dimensions[dim].missing == 'absent' else 'equal')
            clauses.append(f', {self.format.math(f"{self.symbols.set[dim]} {holds} {product}")}')
        if carried:
            maps = self.format.joined(
                [
                    f'{self.format.upright(mapping)}: {self.symbols.set[subject]} {self._op("maps_to")} '
                    f'{self.symbols.set[self.program.dimension_tables[subject].dim(mapping)]}'
                    for subject, mapping in carried
                ],
                '',
            )
            clauses.append(f' with {self.format.math(maps)}')
            clauses.extend(
                f', {self.format.mono(f"{subject}[{mapping}]")} is {self.format.mono("absent")} where the data gives no label'
                for subject, mapping in carried
                if mapping in self.program.dimension_tables[subject].partial
            )
        return ''.join(clauses)

    def _notation(self, notes: Notes) -> list[LegendItem]:
        """A row for each translation and position symbol printed, meaning the spec spelling it stands for; plain ``t-k`` needs none."""
        fmt, dash = self.format, self.format.dash
        mapping = fmt.apply(fmt.upright('mapping'), 't')
        shifted, t = fmt.math('t-k'), fmt.math('t')
        items = []
        if 'wrap' in notes.policies:
            cyclic = fmt.mono("edge='wrap'")
            items.append(LegendItem(f't {self._op("cyclic_minus")} k', f'{cyclic} {dash} {shifted}, cyclic'))
        if 'edge' in notes.policies:
            items.append(
                LegendItem(
                    f't {fmt.subscript(self._op("edge_minus"), ["v"])} k',
                    f'{fmt.mono("edge=v")} {dash} {shifted}, and {fmt.math("v")} past the edge',
                )
            )
        if notes.grouped:
            items.append(
                LegendItem(
                    f't {fmt.superscript(self._op("cyclic_minus"), mapping)} k',
                    f'{fmt.mono("within=dimension[...]")} {dash} {shifted} inside the group of {t}',
                )
            )
        if notes.positions:
            items.append(
                LegendItem(
                    fmt.apply(self._op('position'), 't'),
                    f'{fmt.mono("position()")} {dash} the position of {t}, counted from {fmt.math("0")}; {t} is the label',
                )
            )
        if 'grouped' in notes.positions:
            items.append(
                LegendItem(
                    fmt.apply(fmt.subscript(self._op('position'), [mapping]), 't'),
                    f'{fmt.mono("position(within=dimension[...])")} {dash} the position of {t} inside its group',
                )
            )
        if 'from_end' in notes.positions:
            size = fmt.cardinality(fmt.script('T'))
            last = f'{size} {self._op("minus")} 1'
            items.append(
                LegendItem(size, f'the size of {fmt.math(fmt.script("T"))}; {fmt.math(last)} is the last position')
            )
        return items

# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Which symbol each declared name prints as, and the sidecar that overrides it.

This module decides *which* symbol a name gets; a [`Format`][] decides how it is written.
"""

from __future__ import annotations

import string
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

from mathspec._piecewise import Emitted
from mathspec._sos import Emitted as EmittedSet
from mathspec._typesetting.format import NOTATIONS
from mathspec._yaml import read_yaml
from mathspec.errors import SchemaError, did_you_mean
from mathspec.program import Dual, VariableReference, walk

if TYPE_CHECKING:
    from mathspec._typesetting.format import Format, Notation
    from mathspec.program import Program

__all__ = ['SymbolTable', 'Symbols', 'resolve']

_INDEX_ALIASES = {'snapshot': 't', 'snapshots': 't', 'time': 't', 'timestep': 't', 'timesteps': 't'}


_GREEK = frozenset(
    {
        'alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta', 'eta', 'theta',
        'iota', 'kappa', 'lambda', 'mu', 'nu', 'xi', 'rho', 'sigma', 'tau',
        'upsilon', 'phi', 'chi', 'psi', 'omega',
    }
)  # fmt: skip


def _word(name: str, fmt: Format, *, upright: bool) -> str:
    r"""One name as one symbol: *upright* where the data supplies it, italic where chosen.

    A Greek name is set as the letter only where chosen. Upright lower-case
    Greek needs ``upgreek``, which the two-package preamble and GitHub's
    MathJax both lack, so an upright ``eta`` prints as ``\mathrm{eta}``; a table
    entry is how an author who loads ``upgreek`` writes ``\upeta``.
    """
    if upright:
        return fmt.upright(name)
    if name in _GREEK:
        return fmt.greek(name)
    return name if len(name) == 1 else fmt.italic(name)


def _derive_name_symbol(name: str, declared: frozenset[str], fmt: Format, *, upright: bool = False) -> str:
    r"""``p`` → ``p``; ``load`` → ``\mathit{load}``; ``p_max`` → ``p^{\mathrm{max}}``.

    An underscore is a qualifier, landing in the superscript, only where its
    head is a symbol in its own right — a single letter, a Greek letter, or a
    declared parameter or variable. A dimension is not a head: ``zone_cap`` is
    a capacity *indexed by* zone. Anywhere else the name prints as written.
    """
    head, _, tail = name.partition('_')
    if tail and (len(head) == 1 or head in _GREEK or head in declared):
        return fmt.superscript(_word(head, fmt, upright=upright), fmt.upright(tail.replace('_', ',')))
    return _word(name, fmt, upright=upright)


def chosen_expressions(program: Program) -> frozenset[str]:
    """The named expressions the solver decides, rather than is handed.

    A ``when`` does not move one: a variable there asks whether the variable
    *exists*, which the model settles when it is built. Only a value reaching a
    variable does — through another named expression too, since a use of one
    stands where the name was written.
    A ``dual`` moves one for the same reason a variable does: the solve settles
    it, and no data hands it over.
    """
    return frozenset(
        name
        for name, entry in program.expressions.items()
        if any(isinstance(node, VariableReference | Dual) for node in walk(entry.expression))
    )


@dataclass(frozen=True)
class Symbols:
    r"""How every declared name prints: overrides first, derivation for the rest.

    Built by [`typeset_symbols`][mathspec.typeset_symbols]. Name symbols settle *before* dimension
    indices, so an index is kept off a single letter a variable owns — a
    dimension ``plant`` beside a variable ``p`` would otherwise render
    ``p_{t,p}``. A parameter is upright, so ``\mathrm{p}`` beside an index
    ``p`` is not a collision.

    Attributes:
        name: Each parameter's, variable's, expression's and named condition's symbol.
            A named condition is upright, being read off the data as a parameter is.
        constraint: Each constraint's symbol, the subscript ``dual(c)`` prints
            λ against. Off the flat namespace, like the constraints themselves
            — a spec may name a constraint after a variable, so this is its
            own map rather than an entry in [`name`][]. Given structure, so
            upright unless a table overrides it.
        index: Each dimension's index letter.
        set: Each dimension's set symbol.
        relation: Each relation's symbol, upright, being read off the data. A relation that a dimension's
            members or alias implies prints as that dimension, so it has no entry.
    """

    name: Mapping[str, str]
    constraint: Mapping[str, str]
    index: Mapping[str, str]
    set: Mapping[str, str]
    relation: Mapping[str, str]


def resolve(program: Program, fmt: Format, table: SymbolTable) -> Symbols:
    """The [`Symbols`][] *program* prints with in *fmt*, *table* overriding the derivation.

    Raises:
        SchemaError: If *table* is written in a notation *fmt* does not read.
    """
    if table.notation != fmt.notation:
        msg = (
            f'symbol table: written in {table.notation}, but this render is {fmt.notation}. '
            f'Write a {fmt.notation} table.'
        )
        raise SchemaError(msg)
    chosen = (
        frozenset(program.variables)
        | frozenset(program.given.variables)
        | frozenset(program.given.expressions)
        | chosen_expressions(program)
    )
    names = (
        *program.parameters,
        *program.given.parameters,
        *program.variables,
        *program.given.variables,
        *program.expressions,
        *program.given.expressions,
        *program.conditions,
        *program.given.conditions,
    )
    declared = frozenset(names)

    name = {
        n: table.names[n] if n in table.names else _derive_name_symbol(n, declared, fmt, upright=n not in chosen)
        for n in names
    }
    spoken_for = {s for s in name.values() if len(s) == 1}
    constraint = {
        n: table.names[n] if n in table.names else _derive_name_symbol(n, declared, fmt, upright=True)
        for n in (*program.constraints, *program.given.constraints)
    }

    index: dict[str, str] = {}
    sets: dict[str, str] = {}
    taken_index, taken_set = set(spoken_for), set()
    aliases = {d: entry.alias for d, entry in program.dimensions.items() if entry.alias is not None}
    for dim in program.dimensions:
        if dim in aliases:
            continue
        overridden = dim in table.indices
        letter = table.indices[dim] if overridden else _first_free(_index_candidates(dim), taken_index)
        taken_index.add(letter)
        index[dim] = letter if len(letter) <= 1 or overridden else fmt.upright(letter)
        upper = _first_free(_set_candidates(dim, letter), taken_set)
        taken_set.add(upper)
        sets[dim] = table.sets[dim] if dim in table.sets else fmt.script(upper)
    for dim, primes in _primed(aliases).items():
        target = aliases[dim]
        index[dim] = table.indices.get(dim, index[target] + primes)
        sets[dim] = table.sets.get(dim, sets[target])
    relation = {n: fmt.upright(n) for n in program.relations if n not in program.dimensions}
    return Symbols(name, constraint, index, sets, relation)


def _primed(aliases: dict[str, str]) -> dict[str, str]:
    """Each alias's primes: one for the first alias of a dimension by name, two for the second, and so on.

    An alias is the same set under a second index, so it prints as the index
    of the dimension it aliases, primed, and over the same set symbol.
    """
    counts: dict[str, int] = {}
    primed: dict[str, str] = {}
    for dim in sorted(aliases):
        counts[aliases[dim]] = counts.get(aliases[dim], 0) + 1
        primed[dim] = "'" * counts[aliases[dim]]
    return primed


def _index_candidates(dim: str) -> list[str]:
    alias = _INDEX_ALIASES.get(dim)
    letters = [c for c in dim.lower() if c.isalpha()]
    return [*([alias] if alias else []), *letters, *string.ascii_lowercase, dim]


def _set_candidates(dim: str, index_letter: str) -> list[str]:
    first = next((c for c in index_letter if c.isalpha()), '')
    letters = [c.upper() for c in dim if c.isalpha()]
    return [*([first.upper()] if first else []), *letters, *string.ascii_uppercase]


def _first_free(candidates: list[str], taken: set[str]) -> str:
    return next((c for c in candidates if c not in taken), candidates[-1])


# ---------------------------------------------------------------------------
# the symbol table (a sidecar file, not the spec)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SymbolTable:
    r"""How a *reader* wants the spec to print — notation only, kept out of the spec.

    Every entry is a spelling, printed verbatim. ``notation:`` says which
    language they are written in, and a render in the other one refuses::

        notation: latex
        dimensions:
          snapshot: {index: t, set: "\\mathcal{T}"}
          plant:    {index: n}
        names:
          marginal_cost: "c^{\\mathrm{marg}}"

    An entry naming nothing in the spec is an error naming the near miss.

    Attributes:
        notation: The language the entries are written in; [`load`][]
            lower-cases it.
    """

    notation: Notation
    indices: dict[str, str] = field(default_factory=dict)
    sets: dict[str, str] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, source: str | Path | Mapping[str, object]) -> SymbolTable:
        """A table from a YAML path or the mapping it parses to.

        Raises:
            SchemaError: An unknown section, a section or a dimension that is
                not a mapping, or a ``notation:`` that is missing or not
                ``latex``/``typst``.
        """
        raw = dict(source) if isinstance(source, Mapping) else read_yaml(Path(source))
        unknown = set(raw) - {'notation', 'dimensions', 'names'}
        if unknown:
            msg = f'symbol table: unknown section(s) {sorted(unknown)}. Valid sections: notation, dimensions, names.'
            raise SchemaError(msg)
        if 'notation' not in raw:
            msg = "symbol table: 'notation:' is missing. Write notation: latex or notation: typst."
            raise SchemaError(msg)
        notation = str(raw['notation']).lower()
        if notation not in NOTATIONS:
            msg = f'symbol table: unknown notation {raw["notation"]!r}. Valid notations: latex, typst.'
            raise SchemaError(msg)

        indices: dict[str, str] = {}
        sets: dict[str, str] = {}
        for dim, spec in _section(raw, 'dimensions').items():
            if not isinstance(spec, Mapping):
                msg = f"symbol table: dimension '{dim}' must be a mapping like {{index: t, set: '\\\\mathcal{{T}}'}}"
                raise SchemaError(msg)
            extra = set(spec) - {'index', 'set'}
            if extra:
                msg = f"symbol table: dimension '{dim}' has unknown key(s) {sorted(extra)}. Valid keys: index, set."
                raise SchemaError(msg)
            if 'index' in spec:
                indices[dim] = str(spec['index'])
            if 'set' in spec:
                sets[dim] = str(spec['set'])

        return cls(
            notation=cast('Notation', notation),
            indices=indices,
            sets=sets,
            names={k: str(v) for k, v in _section(raw, 'names').items()},
        )

    def checked_against(self, program: Program) -> SymbolTable:
        """Reject entries naming nothing in *program* or in what its formulations state, with the near miss.

        A name a ``piecewise:`` or ``sos:`` entry emits counts as declared, so
        one table spells both readings of a spec: the entries as the file states
        them, and the rows [`expand`][mathspec.spec.Spec.expand] writes out.
        """
        dims = set(program.dimensions)
        everything = dims | _declared(program) | _emitted(program)
        errors = [
            *(_unknown_entry(d, 'dimensions', dims) for d in {*self.indices, *self.sets} - dims),
            *(_unknown_entry(n, 'names', everything - dims) for n in set(self.names) - everything),
        ]
        if errors:
            raise SchemaError('\n'.join(sorted(errors)))
        return self


def _declared(program: Program) -> set[str]:
    """Every name *program* declares that a table entry may spell."""
    return (
        set(program.parameters)
        | set(program.given.parameters)
        | set(program.variables)
        | set(program.given.variables)
        | set(program.expressions)
        | set(program.given.expressions)
        | set(program.conditions)
        | set(program.given.conditions)
        | set(program.constraints)
        | set(program.given.constraints)
    )


def _emitted(program: Program) -> set[str]:
    """Every variable and constraint writing *program*'s curves and sets out would declare."""
    curves = (
        Emitted.of(name, curve).written(
            curve.method,
            gated=curve.activity is not None,
            ungated=curve.activity is not None and curve.activity.exists is not None,
        )
        for name, curve in program.piecewise.items()
    )
    sets = (EmittedSet.of(name, entry.sos_type).by_kind for name, entry in program.sos.items())
    return {
        *(name for names in curves for name in names),
        *(name for by_kind in sets for _, names in by_kind for name in names),
    }


def _section(raw: Mapping[str, object], name: str) -> Mapping[str, object]:
    """The *name* section of a symbol table as the mapping it has to be, empty where it is absent or null.

    Raises:
        SchemaError: The section is something else, such as a list.
    """
    section = raw.get(name)
    if section is None:
        return {}
    if not isinstance(section, Mapping):
        msg = f'symbol table: {name}: must be a mapping of names to entries, got {type(section).__name__}.'
        raise SchemaError(msg)
    return section


def _unknown_entry(name: str, section: str, known: set[str]) -> str:
    return f"symbol table: '{name}' under {section}: is not declared by the spec. {did_you_mean(name, known)}"

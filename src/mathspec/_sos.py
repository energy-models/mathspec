# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Expand ``sos:`` entries into the binaries and rows that state the same restriction.

A set becomes ordinary entries under names prefixed with the entry's own,
the way a ``piecewise:`` entry becomes weights and rows; what it emits is
tabled in ``docs/reference/language/piecewise.md``. An unpicked element is held
at zero from both sides, so the rewrite states the same feasible set whatever
sign the element takes — what it needs is a coefficient on each side, which a
spec declaring a set without is refused at load for
([`mathspec.spec.Spec`][] validates it) rather than here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from mathspec._condition_resolver import has_every_row, labelled
from mathspec.program import Join, ParameterReference
from mathspec.spec import AssumptionSpec, Spec

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

    from mathspec.program import Expression, SosType, Variable

Coefficients = tuple[float | str | None, float | str | None]


def coefficients(domain: str, lower: float | str | None, upper: float | str | None) -> Coefficients:
    """What an element's two linking rows multiply its binary by, ``None`` on a side the spec leaves open.

    The 0 and 1 a binary's domain fixes, which no ``bounds:`` carries;
    otherwise the element's own declared bounds, each a number, the name of a
    parameter, or its lookup through a dimension table. A parameter is a coefficient
    like any other: it is what the row multiplies by, and no rewrite needs to
    know its value. Nothing else is a
    coefficient: a number below the bound would cap a picked element the set
    does not cap, and one above it is a looser row than the bound already
    states.
    """
    if domain == 'binary':
        return 0.0, 1.0
    return lower, upper


@dataclass(frozen=True)
class Emitted:
    """Every name one set's expansion writes, spelled once for the emitter and the collision check.

    The linking row is named after what it says, which the two types do not
    share: type 2 admits an element in either half of one segment, and type 1
    admits it alone. ``below`` is the same row from underneath, written only
    where the element may be nonzero below zero, and ``bounds_complete`` is the
    assumption, written only where a bound may have no value. ``carry`` and
    its two rows are written only for type 2 over a variable with a
    ``where:``, where an element's neighbour is the element before it that
    exists.
    """

    seg: str
    pick: str
    link: str
    bounds_complete: str
    carry: str

    @classmethod
    def of(cls, name: str, sos_type: SosType) -> Emitted:
        """The names set *name* of *sos_type* writes."""
        admits = 'adjacency' if sos_type == 2 else 'nonzero'
        return cls(f'{name}_seg', f'{name}_pick', f'{name}_{admits}', f'{name}_bounds_complete', f'{name}_carry')

    @property
    def below(self) -> str:
        """The linking row from underneath."""
        return f'{self.link}_below'

    @property
    def carry_from(self) -> str:
        """The carry row where the element before exists."""
        return f'{self.carry}_from'

    @property
    def carry_through(self) -> str:
        """The carry row where the element before is left out."""
        return f'{self.carry}_through'

    @property
    def by_kind(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Each name by the kind of entry it would collide with."""
        return (
            ('variable', (self.seg, self.carry)),
            ('constraint', (self.pick, self.link, self.below, self.carry_from, self.carry_through)),
            ('assumption', (self.bounds_complete,)),
        )


_SEGMENTS = {
    1: 'a binary per element, 1 where that element may be nonzero',
    2: 'a binary per segment, 1 where the two elements it spans may be nonzero',
}


def expand_sets(spec: Spec) -> Spec:
    """*spec* with every ``sos:`` entry written out as binaries and the rows that link them.

    The curves an expansion wrote out ride along, because a spec whose
    curves are already written out is the one this is usually asked of.
    """
    raw = spec.model_dump()
    program = spec.program
    for name, entry in spec.sos.items():
        emit(raw, name)
        for assumed_name, assumed in assumptions_of(name, spec, program.variables[entry.variable]).items():
            section(raw, 'assumptions')[assumed_name] = assumed.model_dump()
    return Spec.model_validate(raw)


def emit(raw: dict[str, object], name: str) -> None:
    """Write what the set *name* states as entries of *raw*, and drop the entry.

    Args:
        raw: A spec as data, mid-expansion, declaring the set and the variable
            it runs over.
        name: Which set to lower.
    """
    sets = section(raw, 'sos')
    entry = sets.pop(name)
    assert isinstance(entry, dict), 'a validated spec carries each set as a mapping'
    variable, over, sos_type = entry['variable'], entry['along'], entry['type']
    declared = section(raw, 'variables')[variable]
    assert isinstance(declared, dict), 'a validated spec carries each variable as a mapping'
    dims = list(declared['dims'])
    emitted = Emitted.of(name, sos_type)

    section(raw, 'variables')[emitted.seg] = {
        'dims': dims,
        **({'where': declared['where']} if declared.get('where') else {}),
        'domain': 'binary',
        'description': _SEGMENTS[sos_type],
    }
    constraints = section(raw, 'constraints')
    if sos_type == 1:
        picked = emitted.seg
    elif declared.get('where'):
        picked = f'{emitted.seg} + {emitted.carry}'
        _carry(raw, emitted, variable, over, dims)
    else:
        picked = f'sum_back({emitted.seg}, along={over}, window=2)'
    constraints[emitted.pick] = {
        'dims': [d for d in dims if d != over],
        'expression': f'sum({emitted.seg}, over={over}) <= 1',
    }
    below, above = _coefficients(declared)
    constraints[emitted.link] = {'dims': dims, 'expression': f'{variable} <= {_scaled(above, picked)}'}
    if below != 0.0:
        constraints[emitted.below] = {'dims': dims, 'expression': f'{variable} >= {_scaled(below, picked)}'}


def _carry(raw: dict[str, object], emitted: Emitted, variable: str, over: str, dims: list[str]) -> None:
    """Write, at each position, the binary of the segment that ends there, carried through the elements left out.

    An element the ``where:`` of *variable* leaves out is not an element, so the
    two either side of it are consecutive. ``shift`` reads the position
    before, which may be left out, so the carry passes that position's own
    carry on instead, and is 0 before the first element.
    """
    section(raw, 'variables')[emitted.carry] = {
        'dims': dims,
        'bounds': {'lower': 0, 'upper': 1},
        'description': 'the binary of the segment that ends at this element, carried through the elements left out',
    }
    before = f'shift({variable}, along={over}, offset=1)'
    constraints = section(raw, 'constraints')
    constraints[emitted.carry_from] = {
        'dims': dims,
        'where': before,
        'expression': f'{emitted.carry} == shift({emitted.seg}, along={over}, offset=1)',
    }
    constraints[emitted.carry_through] = {
        'dims': dims,
        'where': f'NOT {before}',
        'expression': f'{emitted.carry} == shift({emitted.carry}, along={over}, offset=1, edge=0)',
    }


def assumptions_of(name: str, spec: Spec, lowered: Variable) -> dict[str, AssumptionSpec]:
    """What set *name* of *spec* assumes of the bounds it links its elements through, by the name a refusal quotes.

    *lowered* is the set's variable as lowered, which carries each bound as
    the expression it reads. The linking row multiplies an element's binary
    by its bound, so where the data gives a bound no value the row is
    absent, and nothing holds an unpicked element at zero. Only the data
    says where that happens, so the set states the condition and the tool
    that attaches the data checks it. A bound that has a value at every
    coordinate, a number or a parameter that refuses a missing row, needs
    none: the condition would test nothing, and the loader refuses it. The
    variable's own ``where:`` is the assumption's, so an element that does
    not exist needs no bound. A spec that still declares the set derives the
    same text at load, so the data is held to what the expansion needs on
    either side of [`Spec.expand`][mathspec.spec.Spec.expand].
    """
    variable = spec.sos[name].variable
    declared = spec.variables[variable]
    whole = {parameter for parameter, entry in spec.parameters.items() if has_every_row(entry)}
    sides = ((declared.bounds.upper, lowered.upper), (declared.bounds.lower, lowered.lower))
    held = {
        text: found
        for text, bound in sides
        if isinstance(text, str) and bound is not None and (found := list(_defined(text, bound, whole)))
    }
    if not held:
        return {}
    quoted = ' and '.join(f"'{text}'" for text in held)
    return {
        Emitted.of(name, spec.sos[name].type).bounds_complete: AssumptionSpec(
            holds=' AND '.join(dict.fromkeys(c for conditions in held.values() for c in conditions)),
            where=declared.where,
            description=f"sos '{name}': each element of '{variable}' is linked to its binary through {quoted}, "
            'and where that has no value the set does not hold the element at zero. Attach a row at every '
            f"element, or leave the element out with a where: on '{variable}'.",
        )
    }


def _defined(text: str, bound: Expression, whole: Collection[str]) -> Iterator[str]:
    """The conditions true where *bound*, written *text*, has a value, each one only where the data may give none.

    A parameter in *whole* has a row everywhere, and a lookup with a fill has
    a value everywhere, so neither needs a condition. A lookup through a
    mapping that may give no label needs one condition for the label and one
    for the parameter it reads there.
    """
    read = bound
    if isinstance(bound, Join):
        if bound.fill is not None:
            return
        if (found := labelled(bound.columns)) is not None:
            yield found
        read = bound.operand
    if isinstance(read, ParameterReference) and read.name not in whole:
        yield text


def _scaled(factor: float | str, picked: str) -> str:
    """The binaries an element is admitted by, times *factor*.

    A coefficient of 1 is left out. It is the common one — a weight and a binary
    are both bounded by 1 — and ``x <= 1 * (seg)`` is a factor every reader of
    the row has to work out means nothing.
    """
    return f'({picked})' if factor == 1.0 else f'{factor} * ({picked})'


def _coefficients(declared: dict[str, object]) -> tuple[float | str, float | str]:
    """The two coefficients as an expression writes them, read off the variable's declaration."""
    bounds = declared.get('bounds')
    assert bounds is None or isinstance(bounds, dict), 'a validated spec carries `bounds:` as a mapping'
    lower, upper = (bounds.get('lower'), bounds.get('upper')) if bounds else (None, None)
    assert isinstance(lower, float | str | None) and isinstance(upper, float | str | None), (
        'a bound is a number, a parameter or its lookup, or open'
    )
    below, above = coefficients(str(declared.get('domain', 'continuous')), lower, upper)
    assert below is not None and above is not None, 'a set with a side left open is refused at load'
    return below, above


def section(raw: dict[str, object], name: str) -> dict[str, object]:
    """The *name* section of the raw spec, created empty where the file declares none."""
    section = raw.setdefault(name, {})
    assert isinstance(section, dict), f'{name}: is a mapping in a validated spec'
    return section

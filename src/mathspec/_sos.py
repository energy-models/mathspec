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

from mathspec._condition_resolver import labelled
from mathspec._grammar import is_lexical_name, names_in, with_names
from mathspec._resolution import Namespace, resolve_condition_text
from mathspec.program import BooleanLiteral, Join, Mask, ParameterReference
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

    The linking row is named after what it says, which the two orders do not
    share: order 2 admits an element in either half of one segment, and order 1
    admits it alone. ``below`` is the same row from underneath, written only
    where the element may be nonzero below zero, and ``bounds_complete`` is the
    assumption, written only where a bound may have no value. ``segment_ending``
    and its two rows are written only for order 2 over a variable with a
    ``where:``, where an element's neighbour is the element before it that
    exists.
    """

    segment: str
    at_most_one: str
    link: str
    bounds_complete: str
    segment_ending: str

    @classmethod
    def of(cls, name: str, order: SosType) -> Emitted:
        """The names set *name* of *order* writes."""
        admits = 'adjacency' if order == 2 else 'nonzero'
        return cls(
            f'{name}_segment',
            f'{name}_at_most_one',
            f'{name}_{admits}',
            f'{name}_bounds_complete',
            f'{name}_segment_ending',
        )

    @property
    def below(self) -> str:
        """The linking row from underneath."""
        return f'{self.link}_below'

    @property
    def segment_ending_from(self) -> str:
        """The ``segment_ending`` row where the element before exists."""
        return f'{self.segment_ending}_from'

    @property
    def segment_ending_through(self) -> str:
        """The ``segment_ending`` row where the element before is left out."""
        return f'{self.segment_ending}_through'

    @property
    def by_kind(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Each name by the kind of entry it would collide with."""
        return (
            ('variable', (self.segment, self.segment_ending)),
            (
                'constraint',
                (self.at_most_one, self.link, self.below, self.segment_ending_from, self.segment_ending_through),
            ),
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
    variable, over, order = entry['variable'], entry['along'], entry['type']
    member = section(raw, 'variables')[variable]
    assert isinstance(member, dict), 'a validated spec carries each variable as a mapping'
    dims = list(member['dims'])
    emitted = Emitted.of(name, order)

    section(raw, 'variables')[emitted.segment] = {
        'dims': dims,
        **({'where': member['where']} if member.get('where') else {}),
        'domain': 'binary',
        'description': _SEGMENTS[order],
    }
    constraints = section(raw, 'constraints')
    if order == 1:
        picked = emitted.segment
    elif member.get('where'):
        picked = f'{emitted.segment} + {emitted.segment_ending}'
        _segment_ending(raw, emitted, variable, over, dims)
    else:
        picked = f'sum_back({emitted.segment}, along={over}, window=2)'
    constraints[emitted.at_most_one] = {
        'dims': [d for d in dims if d != over],
        'expression': f'sum({emitted.segment}, over={over}) <= 1',
    }
    below, above = _coefficients(member)
    constraints[emitted.link] = {'dims': dims, 'expression': f'{variable} <= {_scaled(above, picked)}'}
    if below != 0.0:
        constraints[emitted.below] = {'dims': dims, 'expression': f'{variable} >= {_scaled(below, picked)}'}


def _segment_ending(raw: dict[str, object], emitted: Emitted, variable: str, over: str, dims: list[str]) -> None:
    """Write, at each position, the binary of the segment that ends there, carried through the elements left out.

    An element the ``where:`` of *variable* leaves out is not in the set, so
    the two either side of it are consecutive. ``shift`` reads the position
    before, which may be left out, so there the row passes that position's
    own ``segment_ending`` on instead, and it is 0 before the first element.
    """
    section(raw, 'variables')[emitted.segment_ending] = {
        'dims': dims,
        'bounds': {'lower': 0, 'upper': 1},
        'description': 'the binary of the segment that ends at this element, carried through the elements left out',
    }
    exists_before = f'shift({variable}, along={over}, offset=1)'
    constraints = section(raw, 'constraints')
    constraints[emitted.segment_ending_from] = {
        'dims': dims,
        'where': exists_before,
        'expression': f'{emitted.segment_ending} == shift({emitted.segment}, along={over}, offset=1)',
    }
    constraints[emitted.segment_ending_through] = {
        'dims': dims,
        'where': f'NOT {exists_before}',
        'expression': f'{emitted.segment_ending} == shift({emitted.segment_ending}, along={over}, offset=1, edge=0)',
    }


def assumptions_of(name: str, spec: Spec, lowered: Variable) -> dict[str, AssumptionSpec]:
    """What set *name* of *spec* assumes of the bounds it links its elements through, by the name a refusal quotes.

    *lowered* is the set's variable as lowered, which carries each bound as
    the expression it reads. The linking row multiplies an element's binary
    by its bound, so where the data gives a bound no value the row is
    absent, and nothing holds an unpicked element at zero. Only the data
    says where that happens, so the set states the condition and the tool
    that attaches the data checks it. A bound that has a value at every
    coordinate, a number or a parameter that refuses or fills a missing row,
    needs none: the condition would hold everywhere. The variable's own
    ``where:``, stated over the data, is the assumption's, so an element that
    does not exist needs no bound. A spec that still declares the set derives the
    same text at load, so the data is held to what the expansion needs on
    either side of [`Spec.expand`][mathspec.spec.Spec.expand].
    """
    variable = spec.sos[name].variable
    declared = spec.variables[variable]
    everywhere = {
        parameter
        for parameter, entry in spec.parameters.items()
        if entry.where is None and 'absent' not in entry.readings
    }
    sides = ((declared.bounds.upper, lowered.upper), (declared.bounds.lower, lowered.lower))
    conditions = {
        text: needed
        for text, bound in sides
        if isinstance(text, str) and bound is not None and (needed := list(_where_defined(text, bound, everywhere)))
    }
    where = _over_data(declared.where, spec)
    if not conditions or where is False:
        return {}
    quoted = ' and '.join(f"'{text}'" for text in conditions)
    return {
        Emitted.of(name, spec.sos[name].type).bounds_complete: AssumptionSpec(
            holds=' AND '.join(dict.fromkeys(c for needed in conditions.values() for c in needed)),
            where=None if where is True else where,
            description=f"sos '{name}': each element of '{variable}' is linked to its binary through {quoted}, "
            'and where that has no value the set does not hold the element at zero. Attach a row at every '
            f"element, or leave the element out with a where: on '{variable}'.",
        )
    }


def _over_data(where: str | None, spec: Spec) -> str | bool | None:
    """*where* with each variable it reads replaced by the condition that variable exists under, or how it folds.

    An assumption checks only data, but a variable's ``where:`` may name
    another variable. A variable with no ``where:`` exists everywhere, so the
    condition may fold, and ``True`` or ``False`` is returned in its place.
    """
    if where is None or (stated := _stated(where, spec)) == where:
        return where
    errors: list[str] = []
    resolved = resolve_condition_text(stated, Namespace(spec), 'where', errors)
    assert resolved is not None and not errors, f"a variable's `where:` stated over its data reads as it did: {errors}"
    folded = Mask(resolved).root
    return folded.value if isinstance(folded, BooleanLiteral) else stated


def _stated(text: str, spec: Spec) -> str:
    """*text* with each variable, and each named condition that reads one, replaced by its own condition.

    The loader refuses a cycle of ``where:``, so the replacement ends.
    """

    def standing(name: str) -> str | None:
        if name in spec.variables:
            where = spec.variables[name].where
            return 'True' if where is None else _bracketed(_stated(where, spec))
        if name in spec.conditions and (body := _stated(written := spec.conditions[name].condition, spec)) != written:
            return _bracketed(body)
        return None

    return with_names(text, {name: found for name in names_in(text) if (found := standing(name)) is not None})


def _bracketed(condition: str) -> str:
    """*condition* as one operand: a bare name as it is, anything else in brackets."""
    return condition if is_lexical_name(condition) else f'({condition})'


def _where_defined(text: str, bound: Expression, everywhere: Collection[str]) -> Iterator[str]:
    """The conditions true where *bound*, written *text*, has a value, each one only where the data may give none.

    A parameter in *everywhere*, and a lookup with a fill, have a value
    everywhere, so neither needs a condition. A lookup through a
    mapping that may give no label needs one condition for the label and one
    for the parameter it reads there.
    """
    read = bound
    if isinstance(bound, Join):
        if bound.fill is not None:
            return
        if (label := labelled(bound.columns)) is not None:
            yield label
        read = bound.operand
    if isinstance(read, ParameterReference) and read.name not in everywhere:
        yield text


def _scaled(factor: float | str, picked: str) -> str:
    """The binaries an element is admitted by, times *factor*.

    A coefficient of 1 is left out. It is the common one — a weight and a binary
    are both bounded by 1 — and ``x <= 1 * (segment)`` is a factor every reader of
    the row has to work out means nothing.
    """
    return f'({picked})' if factor == 1.0 else f'{factor} * ({picked})'


def _coefficients(member: dict[str, object]) -> tuple[float | str, float | str]:
    """The two coefficients as an expression writes them, read off the member."""
    declared = member.get('bounds')
    assert declared is None or isinstance(declared, dict), 'a validated spec carries `bounds:` as a mapping'
    lower, upper = (declared.get('lower'), declared.get('upper')) if declared else (None, None)
    assert isinstance(lower, float | str | None) and isinstance(upper, float | str | None), (
        'a bound is a number, a parameter or its lookup, or open'
    )
    below, above = coefficients(str(member.get('domain', 'continuous')), lower, upper)
    assert below is not None and above is not None, 'a set with a side left open is refused at load'
    return below, above


def section(raw: dict[str, object], name: str) -> dict[str, object]:
    """The *name* section of the raw spec, created empty where the file declares none."""
    section = raw.setdefault(name, {})
    assert isinstance(section, dict), f'{name}: is a mapping in a validated spec'
    return section

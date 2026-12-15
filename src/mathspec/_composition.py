# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Several files into one spec, and one spec under other names.

[`merge`][] composes peers, [`override`][] lays patches over a base, and
[`rename`][] changes names; each checks every file as a spec where it is one.
The rules are the composition reference's (``docs/reference/composition.md``).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, cast, get_args, get_origin

from pydantic import BaseModel, ValidationError

from mathspec._frozen import Frozen
from mathspec._grammar import NAME, REAL
from mathspec._messages import schema_error
from mathspec._validation import to_spec
from mathspec._yaml import read_spec
from mathspec.errors import LanguageError, SchemaError, did_you_mean
from mathspec.program import variables_of
from mathspec.spec import GivenSpec, MacroSpec, Spec

if TYPE_CHECKING:
    from collections.abc import Iterable

    from mathspec.program import Program
    from mathspec.spec import DimensionSpec


SHARED_SECTIONS = ('dimensions', 'mappings')

SETTINGS: dict[str, frozenset[str]] = {'dimensions': frozenset({'ordered'}), 'mappings': frozenset({'missing'})}
"""The fields of a dimension or a mapping, other than ``description``, that a patch may change. A patch may change no
other field of one that its base declares.
"""

OWNED_SECTIONS = tuple(
    name
    for name, field in Spec.model_fields.items()
    if get_origin(field.annotation) is Frozen and name not in SHARED_SECTIONS
)

GIVEN_KINDS = {
    'parameters': 'given parameter',
    'variables': 'given variable',
    'constraints': 'given constraint',
    'expressions': 'given expression',
    'conditions': 'given condition',
}

type Source = str | Path | Mapping[str, object] | Spec

IRREGULAR = {
    'piecewise': 'piecewise curve',
    'sos': 'special-ordered set',
    'objective': 'objective',
}


def merge(fragments: Sequence[Source], description: str | None = None) -> Spec:
    """*fragments* composed as peers, each owning the math it declares.

    Args:
        fragments: Each fragment as a YAML path, YAML text, a mapping, or a
            loaded [`Spec`][mathspec.spec.Spec]. A sum writes its terms in
            the order of the list.
        description: What the composed spec is. A fragment's own
            ``description`` is about the fragment, and is not carried.

    Returns:
        The composed spec, loaded. A given entry a sibling introduces is
        folded away; one nothing introduces stays under ``given:``.

    Raises:
        LanguageError: A fragment does not load on its own; two fragments
            declare one name; two fragments say different things about one
            dimension, mapping or given entry; a fragment reads a name as
            something other than what its sibling introduces, as another kind
            of thing, or over fewer dimensions than its body carries; a fragment
            adds a term to a variable, a parameter, a constraint or a
            definition written as ``cases:``; a term reads its own sum through
            another fragment; a name no fragment defines is read by nothing
            but the fragments that add a term to it, or by one fragment alone; two
            fragments are written against different language versions; two
            fragments set the objective; or the composed spec does not load.
        FileNotFoundError: A ``str`` with no newline that names no file.
        TypeError: *fragments* is one path rather than a list.
    """
    loaded = {name: _fragment(name, fragment) for name, fragment in _labelled(fragments, 'fragments').items()}
    read = {name: spec.to_dict() for name, spec in loaded.items()}
    merged: dict[str, object] = {'version': _one_version(read)}
    if description is not None:
        merged['description'] = description
    shared = {name: {**sections, 'mappings': _by_read(sections.get('mappings'))} for name, sections in read.items()}
    for section in SHARED_SECTIONS:
        if agreed := _agreed(shared, section, _singular(section), 'give one of them a name of its own'):
            merged[section] = _by_subject(agreed) if section == 'mappings' else agreed
    asked = {name: spec.given.model_dump(exclude_unset=True) for name, spec in loaded.items()}
    readings = {
        kind: _agreed(asked, kind, label, 'read it over the same dims', owner=GivenSpec)
        for kind, label in GIVEN_KINDS.items()
    }
    for section in OWNED_SECTIONS:
        if claimed := _claimed(read, section):
            merged[section] = claimed
    summed = _summed(loaded, merged, readings['expressions'], read)
    if expressions := {**_mapping(merged.get('expressions')), **summed}:
        merged['expressions'] = {key: _without(entry, 'adds_to') for key, entry in expressions.items()}
    if given := _folded(read, merged, loaded, readings):
        merged['given'] = given
    if (objective := _one_objective(read)) is not None:
        merged['objective'] = objective
    return to_spec(merged)


def _labelled(sources: Sequence[Source], noun: str) -> dict[str, Source]:
    """*sources* under what a refusal calls each: a path as the list gives it, and anything else its place.

    A lone string is a sequence of letters, and each letter would be read as
    the path of a file, so it is refused with the list it was meant to be.
    """
    if isinstance(sources, str | Path):
        msg = f'the {noun} are a list, and this is one path: pass [{str(sources)!r}].'
        raise TypeError(msg)
    return {_label(place, source): source for place, source in enumerate(sources, 1)}


def _label(place: int, source: Source) -> str:
    """A file's path, which [`read_spec`][mathspec._yaml.read_spec] tells from YAML text by its lack of a newline."""
    if isinstance(source, Path) or (isinstance(source, str) and '\n' not in source):
        return str(source)
    return f'#{place}'


def _fragment(name: str, source: Source) -> Spec:
    """One fragment loaded as the spec it is on its own, refused under its own name where it is not one."""
    try:
        return to_spec(source)
    except LanguageError as e:
        msg = (
            f"fragment '{name}' does not load on its own. Declare what it builds, and read under 'given:' "
            f'what another fragment builds.\n{e}'
        )
        raise type(e)(msg) from None


def _one_version(read: Mapping[str, dict[str, object]]) -> int:
    """The language version every fragment is written against."""
    declared = {name: cast('int', sections['version']) for name, sections in read.items()}
    if len(set(declared.values())) > 1:
        spelled = ', '.join(f"'{name}' says {version}" for name, version in declared.items())
        raise LanguageError(
            f'the fragments are written against different language versions: {spelled}. Write every '
            f'fragment against the same version.'
        )
    return next(iter(declared.values()), 0)


def _author_of(read: Mapping[str, dict[str, object]], section: str, key: str) -> str:
    """The first fragment declaring *key* under *section*, for a message that names both sides."""
    return next(name for name, sections in read.items() if key in _mapping(sections.get(section)))


def _said(read: Mapping[str, dict[str, object]], section: str, key: str) -> object:
    """The first description of *key* under *section*, in the order the fragments are given in."""
    return next(
        (
            said
            for sections in read.values()
            if (said := _mapping(_mapping(sections.get(section)).get(key)).get('description'))
        ),
        None,
    )


def _read(owner: type[BaseModel], section: str, entry: object) -> BaseModel:
    """*entry* as the schema reads it, so a field written at its default and one left out read the same."""
    try:
        return _entry_class(owner, section).model_validate(entry)
    except ValidationError as e:
        raise schema_error(e) from None


def _by_read(mappings: object) -> dict[str, object]:
    """A ``mappings:`` section with each mapping under ``subject[mapping]``, as a file reads it, and a subject set to ``null`` under its own name.

    The mappings of one subject are joined entry by entry, so the section is
    composed as one level of entries, which [`_by_subject`][] nests again.
    """
    flat: dict[str, object] = {}
    for subject, declared in _mapping(mappings).items():
        if declared is None:
            flat[subject] = None
        flat.update({f'{subject}[{key}]': entry for key, entry in _mapping(declared).items()})
    return flat


def _by_subject(flat: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """A section [`_by_read`][] flattened, nested again under each subject."""
    nested: dict[str, dict[str, object]] = {}
    for read, entry in flat.items():
        subject, _, key = read.partition('[')
        nested.setdefault(subject, {})[key.removesuffix(']')] = entry
    return nested


def _same(owner: type[BaseModel], section: str, a: object, b: object, *, aside: frozenset[str]) -> bool:
    """Whether *a* and *b* say the same, field by field as the schema reads them, each field in *aside* apart.

    A field left out reads as its default. A ``dims:`` list needs no sorting
    here, because the spec sorts it as it loads.
    """
    x, y = _read(owner, section, a), _read(owner, section, b)
    return all(getattr(x, f) == getattr(y, f) for f in type(x).model_fields if f not in aside)


def _restates(section: str, declared: object, restated: dict[str, object], *, aside: frozenset[str]) -> bool:
    """Whether a patch's *restated* fields declare an entry as *declared* does, each field in *aside* apart.

    A restatement the schema refuses on its own, such as a mapping with no
    ``dim:``, does not say what the base says, so the patch's refusal names
    the rewrite. A key the schema does not know stays a schema error, which
    names the near-miss.
    """
    known = restated.keys() <= _entry_class(Spec, section).model_fields.keys()
    try:
        return _same(Spec, section, declared, restated, aside=aside)
    except SchemaError:
        if not known:
            raise
        return False


def _agreed(
    read: Mapping[str, dict[str, object]],
    section: str,
    label: str,
    repair: str,
    *,
    owner: type[BaseModel] = Spec,
) -> dict[str, object]:
    """One section every fragment may declare, peers that say the same thing folded together.

    Equality of the claims rather than "the same or less": between peers
    neither entry is the one being restated, so a field only one of them
    sets to something other than its default is a difference nothing settles.
    *owner* is the schema class the section belongs to, which reads each
    entry. A description is text about the entry rather than part of it, so
    the first one given is carried. A dimension's ``ordered`` folds by
    [`_ordered`][], and every other field has to agree.
    """
    merged: dict[str, object] = {}
    for name, sections in read.items():
        for key, entry in _mapping(sections.get(section)).items():
            if key not in merged:
                merged[key] = entry
            elif not _same(owner, section, merged[key], entry, aside=frozenset({'description', 'ordered'})):
                raise LanguageError(
                    f"fragments '{_author_of(read, section, key)}' and '{name}' say different things about "
                    f'the {label} {key!r}: {merged[key]!r} against {entry!r}. Make the two identical, '
                    f'or {repair}.'
                )
            else:
                merged[key] = _ordered(section, merged[key], entry)
    for key, entry in merged.items():
        if said := _said(read, section, key):
            merged[key] = {**_mapping(entry), 'description': said}
    return merged


def _ordered(section: str, kept: object, entry: object) -> object:
    """*kept*, ordered where *entry* says it is.

    A dimension's ``ordered`` is a claim about the space, not the space: it
    lets a construct read the order the data gives, and the coordinates are
    the same either way. So one entry that makes the claim joins one
    that does not, and the two are one ordered dimension.
    """
    if section == 'dimensions' and cast('DimensionSpec', _read(Spec, section, entry)).ordered:
        return {**_mapping(kept), 'ordered': True}
    return kept


def _claimed(read: Mapping[str, dict[str, object]], section: str) -> dict[str, object]:
    """One section of owned entries, a name claimed twice being the refusal."""
    merged: dict[str, object] = {}
    for name, sections in read.items():
        for key, entry in _mapping(sections.get(section)).items():
            if key in merged:
                author = _author_of(read, section, key)
                if section == 'expressions' and (target := _adds(read[author], key) or _adds(sections, key)):
                    raise LanguageError(
                        f"fragments '{author}' and '{name}' both declare the expression {key!r}, which a fragment "
                        f"adds to {target!r} as a term. Give each fragment's term a name of its own, such as "
                        f'one after its component.'
                    )
                hint = (
                    ' At most one fragment defines a sum: the others read it under '
                    "'given: expressions:' and add their part with `adds_to:`."
                    if section == 'expressions'
                    else ''
                )
                raise LanguageError(
                    f"fragments '{author}' and '{name}' both declare the "
                    f'{_singular(section)} {key!r}. If they are two rows of a dimension, merge the fragment '
                    f'once and put both rows in the data. Otherwise, rename one of them.{hint}'
                )
            merged[key] = entry
    return merged


def _adds(sections: Mapping[str, object], key: str) -> str | None:
    """The name one fragment's expression *key* adds to as a term, or ``None`` where it is no term."""
    return cast('str | None', _as_mapping(_mapping(sections.get('expressions')).get(key)).get('adds_to'))


def _terms(read: Mapping[str, dict[str, object]], key: str) -> list[tuple[str, str]]:
    """Every term the fragments add to *key*, with the fragment that adds it, in the order they are given in."""
    return [
        (name, term)
        for name, sections in read.items()
        for term in _mapping(sections.get('expressions'))
        if _adds(sections, term) == key
    ]


def _summed(
    loaded: Mapping[str, Spec],
    merged: Mapping[str, object],
    readings: Mapping[str, object],
    read: Mapping[str, dict[str, object]],
) -> dict[str, object]:
    """Every name a fragment adds a term to, its body the definer's followed by every term by name.

    The terms join with a plain ``+``, the loosest operator there is, so a
    sum composed in two merges reads as the one composed in one. Where no
    fragment defines the name, the terms are the body, indexed over each dim
    the readers state that a term is indexed over; the
    composed load holds every reader to those dims, as it does to a definer's.
    """
    summed: dict[str, object] = {}
    defined = _mapping(merged.get('expressions'))
    for key, reading in readings.items():
        terms = _terms(read, key)
        if not terms:
            continue
        contributors = [name for name, _ in terms]
        _undeclared(read, merged, key, contributors[0])
        names = [term for _, term in terms]
        if key in defined:
            base = _as_mapping(defined[key])
            summed[key] = {**base, 'expression': ' + '.join([cast('str', base['expression']), *names])}
            continue
        _read_elsewhere(loaded, key, contributors)
        indexed = _definer_frame(loaded, key)
        entry: dict[str, object] = {
            'dims': sorted(indexed & set(cast('list[str]', _mapping(reading)['dims']))),
            'expression': ' + '.join(names),
        }
        if said := _mapping(reading).get('description'):
            entry['description'] = said
        summed[key] = entry
    _acyclic(loaded, {key: _terms(read, key) for key in summed})
    return summed


def _undeclared(read: Mapping[str, dict[str, object]], merged: Mapping[str, object], key: str, adder: str) -> None:
    """Refuse a term on a name a fragment declares as something a term cannot follow, naming what declares it.

    A named expression of that name is what the term adds to, whatever else
    shares the name: a constraint, an assumption, a set or a curve sits outside the
    flat namespace.
    """
    defined = _mapping(merged.get('expressions'))
    if key in defined:
        if not _as_mapping(defined[key]).get('cases'):
            return
        author = _author_of(read, 'expressions', key)
        raise LanguageError(
            f"fragment '{author}' defines {key!r} as `cases:`, and fragment '{adder}' adds a term to it. "
            f'Declare the cased body as an expression of its own, and define {key!r} as that name.'
        )
    section = next((section for section in OWNED_SECTIONS if key in _mapping(merged.get(section))), None)
    if section is None:
        return
    author = _author_of(read, section, key)
    raise LanguageError(
        f"fragment '{author}' declares {key!r} as a {_singular(section)}, and fragment '{adder}' adds a term to "
        f'it. Give the sum a name of its own, or read the '
        f"{_singular(section)} under 'given: {section}:' and add no term to it."
    )


def _acyclic(loaded: Mapping[str, Spec], terms: Mapping[str, list[tuple[str, str]]]) -> None:
    """Refuse a term that reads its own sum through a name another fragment defines.

    Each fragment refuses a term that reads its sum through its own names at
    load. A loop across fragments shows only once they compose, where the
    composed load would name the loop and no fragment, so it is refused here
    with the fragments that close it.
    """
    reads: dict[str, frozenset[str]] = {}
    owner: dict[str, str] = {}
    for name, spec in loaded.items():
        for key, expression in spec.program.expressions.items():
            reads[key] = variables_of(expression.expression)
            owner.setdefault(key, name)
    for key, added in terms.items():
        reads[key] = reads.get(key, frozenset()) | {term for _, term in added}
    for key, added in terms.items():
        for adder, term in added:
            if (path := _path(reads, term, key)) is None:
                continue
            through = ', '.join(
                f"{step!r} of '{owner[step]}'" if step in owner else f'the sum {step!r}' for step in path[1:-1]
            )
            raise LanguageError(
                f"fragment '{adder}' adds {term!r} to {key!r}, and {term!r} reads {key!r} back through "
                f'{through}, so the sum would define itself. Write {term!r} from something else, or define '
                f'{path[-2]!r} without {key!r}.'
            )


def _path(reads: Mapping[str, frozenset[str]], start: str, goal: str) -> list[str] | None:
    """The names from *start* to *goal* along what each name reads, both ends included, or ``None``."""
    trail = {start: [start]}
    frontier = [start]
    while frontier:
        name = frontier.pop()
        for step in sorted(reads.get(name, ())):
            if step == goal:
                return [*trail[name], goal]
            if step not in trail:
                trail[step] = [*trail[name], step]
                frontier.append(step)
    return None


def _read_elsewhere(loaded: Mapping[str, Spec], key: str, contributors: list[str]) -> None:
    """Refuse terms that write into a name nothing but the terms reads.

    A fragment reads the name for more than adding to it where it reads it
    under ``given:`` and adds nothing, or uses it in its math. A name only
    its terms read, or only one fragment reads, is what a misspelt ``given:``
    entry looks like, since the file that uses the sum reads it under the
    right spelling, so the refusal names the near miss among the names the
    fragments read.
    """
    readers = {name: spec for name, spec in loaded.items() if key in spec.program.given.expressions}
    if len(readers) > 1 and any(name not in contributors or _uses(spec.program, key) for name, spec in readers.items()):
        return
    known = {
        n
        for spec in loaded.values()
        for n in (*spec.program.given.expressions, *(n for n, e in spec.program.expressions.items() if not e.adds_to))
    }
    spelled = ', '.join(f"'{name}'" for name in contributors[:-1])
    who = f"fragments {spelled} and '{contributors[-1]}' add" if spelled else f"fragment '{contributors[0]}' adds"
    near = f' {hint}' if (hint := did_you_mean(key, known - {key}, listing=False)) else ''
    raise LanguageError(
        f'{who} a term to {key!r}, and no other fragment reads it. Add the fragment that reads {key!r}, '
        f"or fix the spelling under 'given:'.{near}"
    )


def _uses(program: Program, key: str) -> bool:
    """Whether *program*'s math reads the given expression *key*, which it reads as a column.

    A reported expression builds no row, so a read there is not a read in the
    math, and a fragment whose only use of the name is to report it is still
    one that may have misspelt it.
    """
    trees = [
        *program.roots,
        *(e.expression for e in program.expressions.values() if e.in_math),
        *(link.expression for curve in program.piecewise.values() for link in curve.links),
    ]
    return key in variables_of(*trees)


def _as_mapping(entry: object) -> dict[str, object]:
    """A named expression as ``to_dict`` wrote it, the one-line form read as its mapping."""
    return cast('dict[str, object]', entry) if isinstance(entry, dict) else {'expression': entry}


def _without(entry: object, field: str) -> object:
    """*entry* with *field* dropped, where it is a mapping that has it."""
    return {f: v for f, v in entry.items() if f != field} if isinstance(entry, dict) else entry


def _folded(
    read: Mapping[str, dict[str, object]],
    merged: Mapping[str, object],
    loaded: Mapping[str, Spec],
    readings: Mapping[str, dict[str, object]],
) -> dict[str, object]:
    """The ``given:`` section the composition still carries, once every reading a sibling introduces is spent.

    A given entry is what a fragment expects of a name a sibling owns.
    Where the sibling is in the composition the expectation is checked and
    then dropped, so the composed spec declares the name once. A reader's
    description fills an entry its owner left undescribed, and yields to
    one the owner wrote.
    """
    left: dict[str, object] = {}
    for kind, agreed in readings.items():
        introduced = _mapping(merged.get(kind))
        for key, entry in agreed.items():
            _same_kind(read, merged, kind, key)
            if key in introduced:
                _fits(read, loaded, kind, key, entry, introduced[key])
            if key in introduced and (said := _mapping(entry).get('description')):
                owned = _as_mapping(introduced[key])
                if not owned.get('description'):
                    introduced[key] = {**owned, 'description': said}
        kept = {key: entry for key, entry in agreed.items() if key not in introduced}
        if kept:
            left[kind] = kept
    return left


def _reader_of(read: Mapping[str, dict[str, object]], kind: str, key: str) -> str:
    """The first fragment reading *key* under ``given: {kind}:``."""
    return next(name for name, sections in read.items() if key in _mapping(_mapping(sections.get('given')).get(kind)))


def _fits(
    read: Mapping[str, dict[str, object]],
    loaded: Mapping[str, Spec],
    kind: str,
    key: str,
    reading: object,
    introduced: object,
) -> None:
    """Refuse a reading that says more than the entry it folds into.

    A reading states the frame its introducer declares, and every other field
    it writes is the introducer's. A named condition declares no frame, so its reader
    states the dims the condition reads. A given expression is the one kind
    whose frame may be wider than the composed body: a body over fewer
    dimensions broadcasts, and the composed load refuses a row it would repeat.
    """
    stated = set(cast('list[str]', _mapping(reading)['dims']))
    if kind == 'expressions':
        frame = set(_definer_frame(loaded, key))
        fits = frame <= stated
    elif kind == 'conditions':
        frame = set(
            next(spec.program.conditions[key].dims for spec in loaded.values() if key in spec.program.conditions)
        )
        fits = frame == stated
    else:
        frame = set(cast('list[str]', _mapping(introduced)['dims']))
        fits = frame == stated
    said, owned = _read(GivenSpec, kind, reading), _read(Spec, kind, introduced)
    written = said.model_fields_set - {'dims', 'description'}
    if fits and all(getattr(said, f) == getattr(owned, f) for f in written):
        return
    how = f'over {sorted(frame)}' if kind in ('expressions', 'conditions') else f'as {introduced!r}'
    author = _author_of(read, kind, key)
    raise LanguageError(
        f"fragment '{_reader_of(read, kind, key)}' reads the {GIVEN_KINDS[kind]} {key!r} as {reading!r}, where "
        f"'{author}' introduces it {how}. Restate the dims as '{author}' declares them, or leave the "
        f'field out.'
    )


def _definer_frame(loaded: Mapping[str, Spec], key: str) -> frozenset[str]:
    """The frame of the composed body of *key*: the frame its definer declares, else its body's with every term's."""
    frame: set[str] = set()
    for spec in loaded.values():
        declared = spec.expressions[key].dims if key in spec.expressions else None
        if declared is not None:
            return frozenset(declared)
        if key in spec.program.expressions:
            frame |= set(spec.program.expressions[key].dims)
        frame |= {d for e in spec.program.expressions.values() if e.adds_to == key for d in e.dims}
    return frozenset(frame)


READ_KINDS = ('parameters', 'variables', 'expressions', 'conditions')


def _same_kind(read: Mapping[str, dict[str, object]], merged: Mapping[str, object], kind: str, key: str) -> None:
    """Refuse a given entry whose name a sibling introduces as another kind of thing."""
    if kind not in READ_KINDS:
        return
    for other in READ_KINDS:
        if other != kind and key in _mapping(merged.get(other)):
            raise LanguageError(
                f"fragment '{_reader_of(read, kind, key)}' reads {key!r} as a {GIVEN_KINDS[kind]}, where "
                f"'{_author_of(read, other, key)}' introduces it under '{other}:'. Move it under "
                f"'given: {other}:'."
            )


def _one_objective(read: Mapping[str, dict[str, object]]) -> object | None:
    """The objective the one fragment that sets it wrote, or ``None`` where none sets one.

    A composed spec has one objective, so a second is a collision like a name
    two fragments declare. Several files add to it through a sum that the
    fragment setting the objective reads.
    """
    declared = [name for name, sections in read.items() if sections.get('objective')]
    if len(declared) > 1:
        first, second, *_ = declared
        raise LanguageError(
            f"fragments '{first}' and '{second}' both set the objective. Set it in one fragment, read a sum "
            f"under 'given: expressions:' there, and add each part to it with `adds_to:`."
        )
    return read[declared[0]]['objective'] if declared else None


def override(base: Source, patches: Sequence[Source]) -> Spec:
    """*base* with each patch laid over it in turn.

    Args:
        base: The spec being extended: a YAML path, YAML text, a mapping, or a
            loaded [`Spec`][mathspec.spec.Spec].
        patches: Each patch as a YAML path, YAML text, a mapping, or a loaded
            [`Spec`][mathspec.spec.Spec]. Each is laid on the base with every
            earlier patch laid on it, so a later patch wins a field an earlier
            one writes.

    Returns:
        The patched spec, loaded.

    Raises:
        LanguageError: The base does not load; the patched spec does not
            load; a patch edits or removes an entry its base does not
            declare; a patch creates one that is not whole; a patch redeclares
            or removes a dimension or a dimension table; or a patch sets a whole
            section to ``null``.
        FileNotFoundError: A ``str`` with no newline that names no file.
        TypeError: *patches* is one path rather than a list.
    """
    read = {name: _entries(patch) for name, patch in _labelled(patches, 'patches').items()}
    result = to_spec(base).to_dict()
    for name, patch in read.items():
        result = _lay_over(result, deepcopy(patch), name)
    return to_spec(result)


def _entries(source: Source) -> dict[str, object]:
    """A patch as the mapping it declares, whatever shape it arrived in.

    Deliberately not [`to_spec`][mathspec.to_spec]: a patch carrying a
    ``null`` or naming only the field it changes is not a spec.
    """
    if isinstance(source, Spec):
        return source.to_dict()
    if isinstance(source, Mapping):
        return dict(source)
    return read_spec(source)


def _mapping(value: object) -> dict[str, object]:
    """*value* as the mapping a section or an entry is, an absent one read as empty.

    A file is read before it is validated, so nothing here has checked the
    shape; the closed schema refuses any other shape when the result loads.
    """
    return cast('dict[str, object]', value or {})


def _singular(section: str) -> str:
    """What one entry in *section* is called, ``sos`` and ``piecewise`` not being plurals."""
    return IRREGULAR.get(section, section[:-1])


def _entry_class(owner: type[BaseModel], field: str) -> type[BaseModel]:
    """The schema's own class for one entry under *field* of *owner*.

    Read off the annotation rather than listed here, so a section added to the
    schema cannot be laid over by a rule that does not know what it is made of.
    """
    annotation = owner.model_fields[field].annotation
    while inner := [arg for arg in get_args(annotation) if arg is not type(None)]:
        annotation = inner[0] if get_origin(annotation) is Annotated else inner[-1]
    return cast('type[BaseModel]', annotation)


def _whole(cls: type[BaseModel], entry: object) -> bool:
    """Whether *entry* validates as an entry on its own, which is what lets a patch create one."""
    try:
        cls.model_validate(entry)
    except ValidationError:
        return False
    return True


def _incomplete(label: str, cls: type[BaseModel], entry: object) -> str:
    """What *entry* is short of, in the schema's own words rather than a second list."""
    fields = cls.model_fields
    missing = sorted(name for name, field in fields.items() if field.is_required() and name not in _mapping(entry))
    if missing:
        return f'{_a(label)} needs {_and_list(missing)}'
    try:
        cls.model_validate(entry)
    except ValidationError as e:
        return str(schema_error(e))
    raise AssertionError(f'{_a(label)} asked what it is short of is whole: {entry!r}')


def _a(noun: str) -> str:
    """*noun* under the article that reads: an objective, a constraint."""
    return f'an {noun}' if noun[0] in 'aeiou' else f'a {noun}'


def _and_list(names: Iterable[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``: the field names a message ends on."""
    spelled = [f'`{name}`' for name in names]
    if len(spelled) == 1:
        return spelled[0]
    return f'{", ".join(spelled[:-1])} and {spelled[-1]}'


def _lay_over(base: dict[str, object], patch: dict[str, object], name: str) -> dict[str, object]:
    """One patch over one base, a section at a time, the base left as it was."""
    laid = dict(base)
    for key, value in patch.items():
        if key == 'given':
            laid[key] = _given(_mapping(laid.get(key)), _section(value, key, name), name)
        elif key == 'mappings':
            flat = _shared(_by_read(laid.get(key)), _by_read(_section(value, key, name)), key, name)
            laid[key] = _by_subject(flat)
        elif key in SHARED_SECTIONS:
            laid[key] = _shared(_mapping(laid.get(key)), _section(value, key, name), key, name)
        elif key in OWNED_SECTIONS:
            section = _section(value, key, name)
            if key == 'expressions':
                section = {
                    entry: _body(over) if entry in _mapping(laid.get(key)) else over for entry, over in section.items()
                }
            laid[key] = _owned(_mapping(laid.get(key)), section, _singular(key), _entry_class(Spec, key), name)
        elif key == 'objective':
            laid = _objective(laid, value, name)
        elif value is None:
            laid.pop(key, None)
        else:
            laid[key] = value
    return laid


def _body(over: object) -> object:
    """A patch's edit to a named expression, the one-line form read as a new body that keeps the entry's other fields.

    The one-line form writes a body and nothing else, so laid over an entry
    it replaces the body, whether an ``expression:`` or ``cases:``, and keeps
    what the entry says beside it, such as what a term ``adds_to:``.
    """
    return {'expression': over, 'cases': None, 'otherwise': None} if isinstance(over, str) else over


def _section(value: object, where: str, name: str) -> dict[str, object]:
    """The entries a patch writes under one section, a ``null`` section being refused rather than read as empty.

    A section is not an entry, so the removal marker does not reach it. An
    empty mapping laid over a base says nothing either, and this is the spelling
    a writer reaches for when they mean to empty the section.
    """
    if value is None:
        raise LanguageError(
            f"patch '{name}' sets '{where}' to null, which removes nothing. "
            f'Remove the entries one at a time, each under its '
            f'own name, or leave the section out of the patch.'
        )
    return cast('dict[str, object]', value)


def _given(declared: dict[str, object], patch: dict[str, object], name: str) -> dict[str, object]:
    """The ``given:`` section, one kind laid over at a time, so naming the columns keeps the row families.

    A kind the section does not have is carried as written, and the closed
    schema refuses it at load.
    """
    out = dict(declared)
    for kind, written in patch.items():
        if kind in GIVEN_KINDS:
            cls = _entry_class(GivenSpec, kind)
            entries = _section(written, f'given: {kind}:', name)
            out[kind] = _owned(_mapping(out.get(kind)), entries, GIVEN_KINDS[kind], cls, name)
        else:
            out[kind] = written
    return out


def _shared(declared: dict[str, object], patch: dict[str, object], section: str, name: str) -> dict[str, object]:
    """One ``dimensions`` section, or the mappings of every subject: a patch adds one or restates one, never changes or drops it.

    A patch may change the description and the [`SETTINGS`][] of one its
    base declares, and ``null`` puts back the default. A dimension may gain
    ``ordered: true`` and may not lose it, because a construct in the base
    may step along it. An entry that writes any other field, or no field,
    declares the whole entry again: it has to say what the base says, a
    field it leaves out reading as its default.
    """
    out = dict(declared)
    singular = _singular(section)
    changeable = SETTINGS[section] | {'description'}
    for key, entry in patch.items():
        if entry is None:
            raise LanguageError(
                f"patch '{name}' removes the {singular} '{key}', which a patch cannot change. Leave the "
                f'{singular} out of the patch, and remove the entries written over it one at a time.'
            )
        if key not in out:
            out[key] = entry
            continue
        changed = {f: v for f, v in _mapping(entry).items() if f in changeable}
        restated = {f: v for f, v in _mapping(entry).items() if f not in changeable}
        base, out[key] = out[key], _lay(out[key], changed)
        was, now = (getattr(_read(Spec, section, e), 'ordered', False) for e in (base, out[key]))
        if was and not now:
            raise LanguageError(
                f"patch '{name}' says the {singular} '{key}' is not ordered, where its base declares it "
                f'ordered. A patch can add `ordered: true` but cannot remove it, because a construct in the base '
                f'may step along it. Leave `ordered` out of the patch.'
            )
        if changed and not restated:
            continue
        if not _restates(section, out[key], restated, aside=changeable):
            fields = ' and '.join(f'`{f}`' for f in sorted(changeable))
            raise LanguageError(
                f"patch '{name}' declares the {singular} '{key}' as {entry!r}, where its base "
                f'declares {base!r}. A patch may change only {fields} of {_a(singular)} its base declares, '
                f'because the math in the base is already written over it. Every other field must be as the '
                f'base declares it, and a field the patch leaves out reads as its default. Restate the {singular} as its base '
                f'declares it, leave it out, or give the patch {_a(singular)} of its own under a name of its own.'
            )
    return out


def _lay(declared: object, written: dict[str, object]) -> dict[str, object]:
    """*declared* with each field of *written* as the patch writes it, where ``null`` puts back the default."""
    kept = {f: v for f, v in _mapping(declared).items() if f not in written}
    return {**kept, **{f: v for f, v in written.items() if v is not None}}


def _owned(
    declared: dict[str, object], patch: dict[str, object], label: str, cls: type[BaseModel], name: str
) -> dict[str, object]:
    """One section of the math, each entry editing what is there or creating what is whole."""
    out = dict(declared)
    for key, entry in patch.items():
        if entry is None:
            _removed(out, key, label, name)
        elif key in out:
            out[key] = _field_by_field(out[key], entry)
        elif _whole(cls, entry):
            out[key] = entry
        else:
            raise LanguageError(
                f"patch '{name}' edits the {label} '{key}', which its base does not declare. "
                f'{did_you_mean(key, list(out))} A patch creates an entry only by writing it whole, '
                f'and this one is not: {_incomplete(label, cls, entry)}.'
            )
    return out


def _removed(out: dict[str, object], key: str, label: str, name: str) -> None:
    """Delete what the patch nulled, refusing a removal its base cannot satisfy."""
    if key not in out:
        raise LanguageError(
            f"patch '{name}' removes the {label} '{key}', which its base does not declare. "
            f'Delete the removal from the patch, or fix the name. ' + did_you_mean(key, list(out))
        )
    del out[key]


def _objective(laid: dict[str, object], patch: object, name: str) -> dict[str, object]:
    """The one entry that is not keyed by a name, laid over by the same three rules."""
    out = dict(laid)
    standing = out.get('objective')
    cls = _entry_class(Spec, 'objective')
    if patch is None:
        if standing is None:
            raise LanguageError(
                f"patch '{name}' removes the objective, which its base does not declare. "
                f"Delete 'objective: null' from the patch."
            )
        del out['objective']
    elif standing is not None:
        out['objective'] = _field_by_field(standing, patch)
    elif _whole(cls, patch):
        out['objective'] = patch
    else:
        raise LanguageError(
            f"patch '{name}' edits the objective, which its base does not declare. A patch creates the "
            f'objective only by writing it whole, and this one is not: {_incomplete("objective", cls, patch)}.'
        )
    return out


def _field_by_field(under: object, over: object) -> object:
    """*over* laid on *under*: mappings merge, ``None`` drops the field, and everything else replaces.

    A dropped field takes the schema's default when the result loads, which
    is what makes ``upper: null`` an open bound and ``domain: null`` a
    continuous variable, whatever the schema lets a file write there.
    """
    if isinstance(under, dict) and isinstance(over, dict):
        merged = dict(under)
        for key, value in over.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = _field_by_field(merged.get(key), value)
        return merged
    return over


# ---------------------------------------------------------------------------
# rename
# ---------------------------------------------------------------------------


#: One token of expression or where text: a quoted label, a number, or a name.
#: A number is matched before a name, so the exponent of ``1e6`` is not read as one.
_TOKEN = re.compile(rf"""'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|(?:{REAL})|[0-9]+|(?P<name>{NAME})""")

#: What follows a keyword's name in a call: ``over=``, and not the ``==`` of a comparison.
_KEYWORD = re.compile(r'\s*=(?!=)')

_KEPT = frozenset({'description', 'one_of'})
_LABELLED = frozenset({'cases', 'links'})


def rename(source: Source, names: Mapping[str, str | None] | Callable[[str], str | None]) -> Spec:
    """*source* with each name that *names* changes replaced by its new name.

    A name is replaced everywhere it occurs in the spec: as the key of its
    entry, in ``dims:``, under ``mappings:``, in ``adds_to:``, under ``given:``,
    and in the text of every expression, ``where:``, bound, case and
    assumption. Only whole names are replaced, and the text around each name
    is unchanged. A mapping named after its dimension is renamed with the
    dimension, because an expression reads a mapping as ``subject[mapping]``.

    Prose and labels stay as written: a description, the labels of
    ``one_of:``, the name of a case or of a piecewise link, and the arguments
    of a macro with the template text that uses them.

    The result is a spec like any other. So one fragment written with
    placeholder names can state several components in one merge:
    ``merge([..., rename('unit.yaml', {'unit': 'generator', ...}), ...])``.

    Args:
        source: The spec to rename: a YAML path, YAML text, a mapping, or a
            loaded [`Spec`][mathspec.spec.Spec].
        names: A map from each name to its new name, or a function. All
            names are replaced at once, so two names may swap. A function is
            called once with each name that *source* declares or lists under
            ``given:``. It returns the new name, or ``None`` to keep the name.
            In a map too, ``None`` or the same name keeps the name.

    Returns:
        The renamed spec, loaded. An empty *names* returns *source* loaded.
        A second call with the inverse map returns a spec with the canonical
        form of *source*.

    Raises:
        LanguageError: *source* does not load, or the renamed spec does not
            load. Also when a key of *names* is not a name that *source*
            declares or lists under ``given:``. Also when a new name is the
            name of an entry that is not renamed, or an argument of a macro
            whose template uses the old name.
            Also when two names get the same new name, or when an old or a new
            name is a mapping that is not named after its dimension.
        FileNotFoundError: A ``str`` with no newline that names no file.
        TypeError: *names* is neither a mapping nor a function.
    """
    spec = to_spec(source)
    declared = _declared(spec)
    if isinstance(names, Mapping):
        asked = names
    elif callable(names):
        asked = {old: names(old) for old in declared}
    else:
        msg = f'rename takes a mapping or a function as names, not {type(names).__name__}.'
        raise TypeError(msg)
    changed = _checked(asked, declared, spec)
    return to_spec(cast('dict[str, object]', _renamed(Spec, spec.to_dict(), changed)))


def _declared(spec: Spec) -> dict[str, str]:
    """Every name that *spec* declares or lists under ``given:``, with the kind of its entry for a refusal.

    ``mappings:`` declares no name of its own: its keys are dimensions.
    """
    declared = {name: GIVEN_KINDS[kind] for kind in GIVEN_KINDS for name in getattr(spec.given, kind)}
    for section in (s for s in (*SHARED_SECTIONS, *OWNED_SECTIONS) if s != 'mappings'):
        declared |= dict.fromkeys(getattr(spec, section), _singular(section))
    return declared


def _checked(names: Mapping[str, str | None], declared: Mapping[str, str], spec: Spec) -> dict[str, str]:
    """The names that change, after refusing a map that would change the meaning of *spec* or not load.

    A token in text is renamed wherever it has the spelling, so a new name that
    is the argument of a macro whose template uses the old name, or a name that
    is a mapping named after something else, would change an
    expression without a refusal.
    """
    for old in names:
        if old not in declared:
            msg = (
                f"rename cannot change '{old}', which the spec neither declares nor lists under 'given:'. "
                f'{did_you_mean(old, declared, label="Names")}'
            )
            raise LanguageError(msg)
    changed = {old: new for old, new in names.items() if new is not None and new != old}
    columns = {
        name: subject
        for subject, mappings in spec.mappings.items()
        for name, entry in mappings.items()
        if name != entry.dim
    }
    for old, new in changed.items():
        for macro, entry in spec.macros.items():
            if new in (*entry.args, *entry.kwargs) and old in _names_in(entry.template):
                msg = (
                    f"rename gives the {declared[old]} '{old}' the name '{new}', which is an argument of the macro "
                    f"'{macro}', whose template uses '{old}'. Choose another name."
                )
                raise LanguageError(msg)
        if (column := old if old in columns else new) in columns:
            msg = (
                f"rename changes '{old}' to '{new}', and '{column}' is also a mapping of '{columns[column]}'. "
                f'Give the mapping another name in the file, or choose another name.'
            )
            raise LanguageError(msg)
    for old, new in changed.items():
        if new in declared and new not in changed:
            msg = (
                f"rename gives the {declared[old]} '{old}' the name '{new}', which the {declared[new]} '{new}' "
                f'already has. Rename that one too, or choose another name.'
            )
            raise LanguageError(msg)
    for new, count in Counter(changed.values()).items():
        if count > 1:
            olds = [f"'{old}'" for old, to in changed.items() if to == new]
            msg = (
                f"rename gives {', '.join(olds[:-1])} and {olds[-1]} the one name '{new}'. Give each a name of its own."
            )
            raise LanguageError(msg)
    return changed


def _renamed(cls: type[BaseModel], entry: object, names: Mapping[str, str]) -> object:
    """*entry*, as *cls* is written, with *names* replaced wherever the schema has a name or an expression.

    The annotation of a field sets what the field contains, so a new field
    with a name or an expression is renamed without a change here. A new field
    with prose or labels needs a place in ``_KEPT`` or ``_LABELLED``. A description, the labels
    of ``one_of:`` and a fixed choice (a ``Literal``, such as a dtype) are
    kept, unless the field holds an entry, such as the mapping form of a
    parameter's ``missing:``. A field of entries has its keys renamed, except ``cases:`` and
    ``links:``, whose keys are labels of rows, and ``mappings:`` holds entries by
    subject and then by mapping. Every other string is text that
    may contain names. An entry that is not a mapping is a short form of one:
    an expression on one line, or a piecewise link written as a list.
    """
    if not isinstance(entry, Mapping):
        return _in_text(entry, names)
    if cls is MacroSpec:
        return _macro(entry, names)
    out: dict[str, object] = {}
    for field, value in cast('Mapping[str, object]', entry).items():
        annotation = cls.model_fields[field].annotation
        model = _model_in(annotation)
        if field in _KEPT:
            out[field] = value
        elif (each := _entries_of(annotation)) is not None:
            out[field] = _keyed(each, value, names, labels=field in _LABELLED)
        elif model is not None and isinstance(value, list):
            out[field] = [_renamed(model, item, names) for item in value]
        elif model is not None and isinstance(value, Mapping):
            out[field] = _renamed(model, value, names)
        elif _is_choice(annotation):
            out[field] = value
        else:
            out[field] = _in_text(value, names)
    return out


def _keyed(annotation: object, value: object, names: Mapping[str, str], *, labels: bool = False) -> object:
    """Entries by key, each as *annotation* is written, with each key renamed unless the keys are *labels*."""
    nested = _entries_of(annotation)
    model = _model_in(annotation)
    out: dict[str, object] = {}
    for key, item in cast('Mapping[str, object]', value).items():
        if nested is not None:
            renamed = _keyed(nested, item, names)
        elif model is not None:
            renamed = _renamed(model, item, names)
        else:
            renamed = _in_text(item, names)
        out[key if labels else names.get(key, key)] = renamed
    return out


def _macro(entry: Mapping[str, object], names: Mapping[str, str]) -> dict[str, object]:
    """A macro renamed except for its arguments, which are names of the template and not names the spec declares."""
    formals = {*cast('list[str]', entry.get('args', [])), *cast('list[str]', entry.get('kwargs', []))}
    outside = {old: new for old, new in names.items() if old not in formals}
    return {field: _in_text(value, outside) if field == 'template' else value for field, value in entry.items()}


def _in_text(value: object, names: Mapping[str, str]) -> object:
    """*value* with every name token in *names* replaced: a string, or a list or mapping of strings."""
    if isinstance(value, str):
        return _TOKEN.sub(partial(_token, text=value, names=names), value)
    if isinstance(value, list):
        return [_in_text(item, names) for item in value]
    if isinstance(value, Mapping):
        return {_in_text(key, names): _in_text(item, names) for key, item in value.items()}
    return value


def _names_in(text: str) -> set[str]:
    """The name tokens of *text*, as the rename reads them."""
    return {match['name'] for match in _TOKEN.finditer(text) if match['name']}


def _token(match: re.Match[str], text: str, names: Mapping[str, str]) -> str:
    """One token, renamed where it is a name in *names* and not the keyword of a call, such as ``over=``."""
    name = match['name']
    if name is None or name not in names or _KEYWORD.match(text, match.end()):
        return match[0]
    return names[name]


def _entries_of(annotation: object) -> object | None:
    """The annotation of each entry where a field maps names to entries, as ``parameters:`` and ``cases:`` do."""
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    origin = get_origin(annotation)
    if not (isinstance(origin, type) and issubclass(origin, Mapping)):
        return None
    each = get_args(annotation)[1]
    return each if _model_in(each) is not None else None


def _model_in(annotation: object) -> type[BaseModel] | None:
    """The schema class in an annotation, alone, in a list or beside ``None``, or ``None`` where it has none."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return next((model for arg in get_args(annotation) if (model := _model_in(arg)) is not None), None)


def _is_choice(annotation: object) -> bool:
    """Whether the value of a field is one of a fixed set of words, none of which is a name."""
    return get_origin(annotation) is Literal or any(_is_choice(arg) for arg in get_args(annotation))

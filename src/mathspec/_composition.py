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
from mathspec._messages import listed, schema_error
from mathspec._validation import to_spec
from mathspec._yaml import read_spec
from mathspec.errors import LanguageError, SchemaError, did_you_mean
from mathspec.program import variables_of
from mathspec.spec import GivenSpec, MacroSpec, Spec

if TYPE_CHECKING:
    from mathspec.program import Program
    from mathspec.spec import DimensionSpec


SHARED_SECTIONS = ('dimensions', 'mappings')

PATCH_FIELDS: dict[str, frozenset[str]] = {'dimensions': frozenset({'ordered'}), 'mappings': frozenset({'missing'})}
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
    loaded = {name: _load_fragment(name, fragment) for name, fragment in _by_name(fragments, 'fragments').items()}
    read = {name: spec.to_dict() for name, spec in loaded.items()}
    merged: dict[str, object] = {'version': _check_versions(read)}
    if description is not None:
        merged['description'] = description
    for section in SHARED_SECTIONS:
        if section_merged := _merge_section(read, section, _entry_label(section), 'give one of them a name of its own'):
            merged[section] = section_merged
    given = {name: spec.given.model_dump(exclude_unset=True) for name, spec in loaded.items()}
    readings = {
        kind: _merge_section(given, kind, label, 'read it over the same dims', owner=GivenSpec)
        for kind, label in GIVEN_KINDS.items()
    }
    for section in OWNED_SECTIONS:
        if owned := _merge_owned(read, section):
            merged[section] = owned
    if expressions := _merge_expressions(loaded, merged, readings['expressions'], read):
        merged['expressions'] = expressions
    if left := _merge_given(read, merged, loaded, readings):
        merged['given'] = left
    if objective := _merge_objective(read):
        merged['objective'] = objective
    return to_spec(merged)


def _check_versions(read: Mapping[str, dict[str, object]]) -> int:
    """The one language version every fragment is written against."""
    versions = {name: cast('int', sections['version']) for name, sections in read.items()}
    if len(set(versions.values())) > 1:
        spelled = ', '.join(f"'{name}' says {version}" for name, version in versions.items())
        raise LanguageError(
            f'the fragments are written against different language versions: {spelled}. Write every '
            f'fragment against the same version.'
        )
    return next(iter(versions.values()), 0)


def _merge_objective(read: Mapping[str, dict[str, object]]) -> object:
    """The objective of the one fragment that sets it, or ``None`` where none does."""
    fragments = [name for name, sections in read.items() if sections.get('objective')]
    if len(fragments) > 1:
        first, second, *_ = fragments
        raise LanguageError(
            f"fragments '{first}' and '{second}' both set the objective. Set it in one fragment, read a sum "
            f"under 'given: expressions:' there, and add each part to it with `adds_to:`."
        )
    return read[fragments[0]]['objective'] if fragments else None


def _by_name(sources: Sequence[Source], noun: str) -> dict[str, Source]:
    """*sources* under what a refusal calls each: a path as the list gives it, and anything else its place; a lone string is refused."""
    if isinstance(sources, str | Path):
        msg = f'the {noun} are a list, and this is one path: pass [{str(sources)!r}].'
        raise TypeError(msg)
    return {
        str(source)
        if isinstance(source, Path) or (isinstance(source, str) and '\n' not in source)
        else f'#{place}': source
        for place, source in enumerate(sources, 1)
    }


def _load_fragment(name: str, source: Source) -> Spec:
    """One fragment loaded as the spec it is on its own, refused under its own name where it is not one."""
    try:
        return to_spec(source)
    except LanguageError as e:
        msg = (
            f"fragment '{name}' does not load on its own. Declare what it builds, and read under 'given:' "
            f'what another fragment builds.\n{e}'
        )
        raise type(e)(msg) from None


def _fragment_of(read: Mapping[str, dict[str, object]], section: str, key: str) -> str:
    """The first fragment declaring *key* under *section*, for a message that names both sides."""
    return next(name for name, sections in read.items() if key in _mapping(sections.get(section)))


def _read(owner: type[BaseModel], section: str, entry: object) -> BaseModel:
    """*entry* as the schema reads it, so a field written at its default and one left out read the same."""
    try:
        return _entry_model(owner, section).model_validate(entry)
    except ValidationError as e:
        raise schema_error(e) from None


def _flat_mappings(mappings: object) -> dict[str, object]:
    """A ``mappings:`` section with each mapping under ``subject[mapping]``, so the section composes as one level of entries."""
    flat: dict[str, object] = {}
    for subject, declared in _mapping(mappings).items():
        if declared is None:
            flat[subject] = None
        flat.update({f'{subject}[{key}]': entry for key, entry in _mapping(declared).items()})
    return flat


def _by_subject(flat: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """A section [`_flat_mappings`][] flattened, nested again under each subject."""
    nested: dict[str, dict[str, object]] = {}
    for read, entry in flat.items():
        subject, _, key = read.partition('[')
        nested.setdefault(subject, {})[key.removesuffix(']')] = entry
    return nested


def _same(owner: type[BaseModel], section: str, a: object, b: object, *, aside: frozenset[str]) -> bool:
    """Whether *a* and *b* say the same, field by field as the schema reads them, each field in *aside* apart."""
    x, y = _read(owner, section, a), _read(owner, section, b)
    return all(getattr(x, f) == getattr(y, f) for f in type(x).model_fields if f not in aside)


def _same_as_declared(section: str, declared: object, restated: dict[str, object], *, aside: frozenset[str]) -> bool:
    """Whether a patch's *restated* fields declare an entry as *declared* does, each field in *aside* apart.

    A restatement the schema refuses on its own does not say what the base
    says, so the patch's refusal names the rewrite.
    """
    known = restated.keys() <= _entry_model(Spec, section).model_fields.keys()
    try:
        return _same(Spec, section, declared, restated, aside=aside)
    except SchemaError:
        if not known:
            raise
        return False


def _merge_section(
    read: Mapping[str, dict[str, object]],
    section: str,
    label: str,
    repair: str,
    *,
    owner: type[BaseModel] = Spec,
) -> dict[str, object]:
    """One section every fragment may declare, peers that say the same thing folded together.

    ``mappings:`` composes as one level of entries, each mapping under
    ``subject[mapping]``, and comes back nested under each subject. Between peers neither entry restates the other, so every field must be
    equal: the first description, in the order the fragments are given in, is carried, and ``ordered`` folds by
    [`_ordered`][]. *owner* is the schema class that reads each entry.
    """
    if section == 'mappings':
        read = {name: {**sections, section: _flat_mappings(sections.get(section))} for name, sections in read.items()}
    merged: dict[str, object] = {}
    for name, sections in read.items():
        for key, entry in _mapping(sections.get(section)).items():
            if key not in merged:
                merged[key] = entry
            elif not _same(owner, section, merged[key], entry, aside=frozenset({'description', 'ordered'})):
                raise LanguageError(
                    f"fragments '{_fragment_of(read, section, key)}' and '{name}' say different things about "
                    f'the {label} {key!r}: {merged[key]!r} against {entry!r}. Make the two identical, '
                    f'or {repair}.'
                )
            else:
                merged[key] = _ordered(section, merged[key], entry)
    _merge_descriptions(read, section, merged)
    return dict(_by_subject(merged)) if section == 'mappings' else merged


def _merge_descriptions(read: Mapping[str, dict[str, object]], section: str, merged: dict[str, object]) -> None:
    """Give each entry of *merged* the first description a fragment writes for it."""
    for key, entry in merged.items():
        descriptions = (
            _mapping(_mapping(sections.get(section)).get(key)).get('description') for sections in read.values()
        )
        if said := next((said for said in descriptions if said), None):
            merged[key] = {**_mapping(entry), 'description': said}


def _ordered(section: str, kept: object, entry: object) -> object:
    """*kept*, ordered where *entry* says it is: ``ordered`` is a claim about the space, so one claim orders both."""
    if section == 'dimensions' and cast('DimensionSpec', _read(Spec, section, entry)).ordered:
        return {**_mapping(kept), 'ordered': True}
    return kept


def _merge_owned(read: Mapping[str, dict[str, object]], section: str) -> dict[str, object]:
    """One section of owned entries, a name claimed twice being the refusal."""
    merged: dict[str, object] = {}
    for name, sections in read.items():
        for key, entry in _mapping(sections.get(section)).items():
            if key in merged:
                first = _fragment_of(read, section, key)
                if section == 'expressions' and (target := _adds(read[first], key) or _adds(sections, key)):
                    raise LanguageError(
                        f"fragments '{first}' and '{name}' both declare the expression {key!r}, which a fragment "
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
                    f"fragments '{first}' and '{name}' both declare the "
                    f'{_entry_label(section)} {key!r}. If they are two rows of a dimension, merge the fragment '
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


def _merge_expressions(
    loaded: Mapping[str, Spec],
    merged: Mapping[str, object],
    readings: Mapping[str, object],
    read: Mapping[str, dict[str, object]],
) -> dict[str, object]:
    """The composed ``expressions:``, every name a fragment adds a term to its definer's body followed by every term with a plain ``+``.

    Where no fragment defines the name, the terms are the body, indexed over each
    dim the readers state a term is indexed over. No entry keeps its ``adds_to:``.
    """
    summed: dict[str, object] = {}
    defined = _mapping(merged.get('expressions'))
    for key, reading in readings.items():
        terms = _terms(read, key)
        if not terms:
            continue
        fragments = [name for name, _ in terms]
        _check_term(read, merged, key, fragments[0])
        names = [term for _, term in terms]
        if key in defined:
            base = _as_mapping(defined[key])
            summed[key] = {**base, 'expression': ' + '.join([cast('str', base['expression']), *names])}
            continue
        _check_read(loaded, key, fragments)
        indexed = _body_frame(loaded, key)
        entry: dict[str, object] = {
            'dims': sorted(indexed & set(cast('list[str]', _mapping(reading)['dims']))),
            'expression': ' + '.join(names),
        }
        if said := _mapping(reading).get('description'):
            entry['description'] = said
        summed[key] = entry
    _check_cycle(loaded, {key: _terms(read, key) for key in summed})
    return {
        key: {f: v for f, v in entry.items() if f != 'adds_to'} if isinstance(entry, dict) else entry
        for key, entry in {**defined, **summed}.items()
    }


def _check_term(read: Mapping[str, dict[str, object]], merged: Mapping[str, object], key: str, fragment: str) -> None:
    """Refuse a term on a name a fragment declares as something a term cannot follow, naming what declares it."""
    defined = _mapping(merged.get('expressions'))
    if key in defined:
        if not _as_mapping(defined[key]).get('cases'):
            return
        first = _fragment_of(read, 'expressions', key)
        raise LanguageError(
            f"fragment '{first}' defines {key!r} as `cases:`, and fragment '{fragment}' adds a term to it. "
            f'Declare the cased body as an expression of its own, and define {key!r} as that name.'
        )
    section = next((section for section in OWNED_SECTIONS if key in _mapping(merged.get(section))), None)
    if section is None:
        return
    first = _fragment_of(read, section, key)
    raise LanguageError(
        f"fragment '{first}' declares {key!r} as a {_entry_label(section)}, and fragment '{fragment}' adds a term to "
        f'it. Give the sum a name of its own, or read the '
        f"{_entry_label(section)} under 'given: {section}:' and add no term to it."
    )


def _check_cycle(loaded: Mapping[str, Spec], terms: Mapping[str, list[tuple[str, str]]]) -> None:
    """Refuse a term that reads its own sum through a name another fragment defines, naming the fragments that close the loop.

    The loop is the names from the term to its sum along what each name reads, both ends included.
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
        for fragment, term in added:
            if (path := _cycle(reads, term, key)) is None:
                continue
            through = ', '.join(
                f"{step!r} of '{owner[step]}'" if step in owner else f'the sum {step!r}' for step in path[1:-1]
            )
            raise LanguageError(
                f"fragment '{fragment}' adds {term!r} to {key!r}, and {term!r} reads {key!r} back through "
                f'{through}, so the sum would define itself. Write {term!r} from something else, or define '
                f'{path[-2]!r} without {key!r}.'
            )


def _cycle(reads: Mapping[str, frozenset[str]], start: str, end: str) -> list[str] | None:
    """The names from *start* to *end* along what each name reads, both ends included, or ``None`` where none leads there."""
    trail = {start: [start]}
    frontier = [start]
    while frontier:
        at = frontier.pop()
        for step in sorted(reads.get(at, ())):
            if step == end:
                return [*trail[at], end]
            if step not in trail:
                trail[step] = [*trail[at], step]
                frontier.append(step)
    return None


def _check_read(loaded: Mapping[str, Spec], key: str, fragments: list[str]) -> None:
    """Refuse terms that write into a name nothing but the terms reads.

    A name only its terms read, or only one fragment reads, is what a misspelt
    ``given:`` entry looks like, so the refusal names the near miss.
    """
    readings = {name: spec for name, spec in loaded.items() if key in spec.program.given.expressions}
    if len(readings) > 1 and any(name not in fragments or _reads(spec.program, key) for name, spec in readings.items()):
        return
    known = _known_sums(loaded)
    spelled = ', '.join(f"'{name}'" for name in fragments[:-1])
    who = f"fragments {spelled} and '{fragments[-1]}' add" if spelled else f"fragment '{fragments[0]}' adds"
    near = f' {hint}' if (hint := did_you_mean(key, known - {key}, listing=False)) else ''
    raise LanguageError(
        f'{who} a term to {key!r}, and no other fragment reads it. Add the fragment that reads {key!r}, '
        f"or fix the spelling under 'given:'.{near}"
    )


def _known_sums(loaded: Mapping[str, Spec]) -> set[str]:
    """Every name a fragment reads under ``given: expressions:`` or defines without ``adds_to:``."""
    return {
        n
        for spec in loaded.values()
        for n in (*spec.program.given.expressions, *(n for n, e in spec.program.expressions.items() if not e.adds_to))
    }


def _reads(program: Program, key: str) -> bool:
    """Whether *program*'s math reads the given expression *key*; a reported expression builds no row, so is no read."""
    trees = [
        *program.roots,
        *(e.expression for e in program.expressions.values() if e.in_math),
        *(link.expression for curve in program.piecewise.values() for link in curve.links),
    ]
    return key in variables_of(*trees)


def _as_mapping(entry: object) -> dict[str, object]:
    """A named expression as ``to_dict`` wrote it, the one-line form read as its mapping."""
    return cast('dict[str, object]', entry) if isinstance(entry, dict) else {'expression': entry}


def _merge_given(
    read: Mapping[str, dict[str, object]],
    merged: Mapping[str, object],
    loaded: Mapping[str, Spec],
    readings: Mapping[str, dict[str, object]],
) -> dict[str, object]:
    """The ``given:`` section the composition still carries, once every reading a sibling introduces is checked and spent.

    A given entry whose name a sibling introduces as another kind of thing is
    refused. A reader's description fills an entry its owner left undescribed.
    """
    left: dict[str, object] = {}
    for kind, agreed in readings.items():
        introduced = _mapping(merged.get(kind))
        for key, entry in agreed.items():
            _check_kind(read, merged, kind, key)
            if key in introduced:
                _check_reading(read, loaded, kind, key, entry, introduced[key])
            if key in introduced and (said := _mapping(entry).get('description')):
                owned = _as_mapping(introduced[key])
                if not owned.get('description'):
                    introduced[key] = {**owned, 'description': said}
        kept = {key: entry for key, entry in agreed.items() if key not in introduced}
        if kept:
            left[kind] = kept
    return left


def _check_kind(read: Mapping[str, dict[str, object]], merged: Mapping[str, object], kind: str, key: str) -> None:
    """Refuse a given entry whose name a sibling introduces as another kind of thing."""
    for other in READ_KINDS if kind in READ_KINDS else ():
        if other != kind and key in _mapping(merged.get(other)):
            raise LanguageError(
                f"fragment '{_given_fragment_of(read, kind, key)}' reads {key!r} as a {GIVEN_KINDS[kind]}, where "
                f"'{_fragment_of(read, other, key)}' introduces it under '{other}:'. Move it under "
                f"'given: {other}:'."
            )


def _given_fragment_of(read: Mapping[str, dict[str, object]], kind: str, key: str) -> str:
    """The first fragment reading *key* under ``given: {kind}:``."""
    return next(name for name, sections in read.items() if key in _mapping(_mapping(sections.get('given')).get(kind)))


def _check_reading(
    read: Mapping[str, dict[str, object]],
    loaded: Mapping[str, Spec],
    kind: str,
    key: str,
    reading: object,
    introduced: object,
) -> None:
    """Refuse a reading that says more than the entry it folds into.

    A reading states its introducer's frame, a named condition's being the dims
    it reads; a given expression's frame may be wider than the body, which broadcasts.
    """
    stated = set(cast('list[str]', _mapping(reading)['dims']))
    if kind == 'expressions':
        frame = set(_body_frame(loaded, key))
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
    first = _fragment_of(read, kind, key)
    raise LanguageError(
        f"fragment '{_given_fragment_of(read, kind, key)}' reads the {GIVEN_KINDS[kind]} {key!r} as {reading!r}, where "
        f"'{first}' introduces it {how}. Restate the dims as '{first}' declares them, or leave the "
        f'field out.'
    )


def _body_frame(loaded: Mapping[str, Spec], key: str) -> frozenset[str]:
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
    read = {name: _read_patch(patch) for name, patch in _by_name(patches, 'patches').items()}
    result = to_spec(base).to_dict()
    for name, patch in read.items():
        result = _override_patch(result, deepcopy(patch), name)
    return to_spec(result)


def _read_patch(source: Source) -> dict[str, object]:
    """A patch as the mapping it declares, whatever shape it arrived in; a patch is not a spec, so not [`to_spec`][mathspec.to_spec]."""
    if isinstance(source, Spec):
        return source.to_dict()
    if isinstance(source, Mapping):
        return dict(source)
    return read_spec(source)


def _mapping(value: object) -> dict[str, object]:
    """*value* as the mapping a section or an entry is, an absent one read as empty; the schema checks the shape at load."""
    return cast('dict[str, object]', value or {})


def _entry_label(section: str) -> str:
    """What one entry in *section* is called, ``sos`` and ``piecewise`` not being plurals."""
    return {'piecewise': 'piecewise curve', 'sos': 'special-ordered set', 'objective': 'objective'}.get(
        section, section[:-1]
    )


def _entry_model(owner: type[BaseModel], field: str) -> type[BaseModel]:
    """The schema's own class for one entry under *field* of *owner*, read off the annotation."""
    annotation = owner.model_fields[field].annotation
    while inner := [arg for arg in get_args(annotation) if arg is not type(None)]:
        annotation = inner[0] if get_origin(annotation) is Annotated else inner[-1]
    return cast('type[BaseModel]', annotation)


def _is_entry(cls: type[BaseModel], entry: object) -> bool:
    """Whether *entry* validates as an entry on its own, which is what lets a patch create one."""
    try:
        cls.model_validate(entry)
    except ValidationError:
        return False
    return True


def _missing_fields(label: str, cls: type[BaseModel], entry: object) -> str:
    """What *entry* is short of, in the schema's own words rather than a second list."""
    fields = cls.model_fields
    missing = sorted(name for name, field in fields.items() if field.is_required() and name not in _mapping(entry))
    if missing:
        return f'{_a(label)} needs {listed([f"`{name}`" for name in missing], quoted=False)}'
    try:
        cls.model_validate(entry)
    except ValidationError as e:
        return str(schema_error(e))
    raise AssertionError(f'{_a(label)} asked what it is short of is whole: {entry!r}')


def _a(noun: str) -> str:
    """*noun* under the article that reads: an objective, a constraint."""
    return f'an {noun}' if noun[0] in 'aeiou' else f'a {noun}'


def _override_patch(base: dict[str, object], patch: dict[str, object], name: str) -> dict[str, object]:
    """One patch over one base, a section at a time, the base left as it was."""
    laid = dict(base)
    for key, value in patch.items():
        if key == 'given':
            laid[key] = _override_given(_mapping(laid.get(key)), _section(value, key, name), name)
        elif key == 'mappings':
            flat = _override_shared(
                _flat_mappings(laid.get(key)), _flat_mappings(_section(value, key, name)), key, name
            )
            laid[key] = _by_subject(flat)
        elif key in SHARED_SECTIONS:
            laid[key] = _override_shared(_mapping(laid.get(key)), _section(value, key, name), key, name)
        elif key in OWNED_SECTIONS:
            section = _section(value, key, name)
            if key == 'expressions':
                section = {
                    entry: {'expression': over, 'cases': None, 'otherwise': None}
                    if isinstance(over, str) and entry in _mapping(laid.get(key))
                    else over
                    for entry, over in section.items()
                }
            laid[key] = _override_owned(
                _mapping(laid.get(key)), section, _entry_label(key), _entry_model(Spec, key), name
            )
        elif key == 'objective':
            laid = _override_objective(laid, value, name)
        elif value is None:
            laid.pop(key, None)
        else:
            laid[key] = value
    return laid


def _override_given(declared: dict[str, object], patch: dict[str, object], name: str) -> dict[str, object]:
    """The ``given:`` section, laid over one kind at a time; a kind it does not have is carried for the schema to refuse."""
    given = dict(declared)
    for kind, written in patch.items():
        if kind in GIVEN_KINDS:
            entries = _section(written, f'given: {kind}:', name)
            given[kind] = _override_owned(
                _mapping(given.get(kind)), entries, GIVEN_KINDS[kind], _entry_model(GivenSpec, kind), name
            )
        else:
            given[kind] = written
    return given


def _section(value: object, where: str, name: str) -> dict[str, object]:
    """The entries a patch writes under one section; a ``null`` section is refused rather than read as empty."""
    if value is None:
        raise LanguageError(
            f"patch '{name}' sets '{where}' to null, which removes nothing. "
            f'Remove the entries one at a time, each under its '
            f'own name, or leave the section out of the patch.'
        )
    return cast('dict[str, object]', value)


def _override_shared(
    declared: dict[str, object], patch: dict[str, object], section: str, name: str
) -> dict[str, object]:
    """One ``dimensions`` section, or the mappings of every subject: a patch adds one or restates one, never changes or drops it.

    A patch may change the description and the [`PATCH_FIELDS`][] of one its base
    declares, and may add ``ordered: true`` but not drop it. Any other field
    restates the whole entry, which must say what the base says.
    """
    out = dict(declared)
    for key, entry in patch.items():
        if entry is None:
            label = _entry_label(section)
            raise LanguageError(
                f"patch '{name}' removes the {label} '{key}', which a patch cannot change. Leave the "
                f'{label} out of the patch, and remove the entries written over it one at a time.'
            )
        out[key] = _override_shared_entry(out[key], entry, section, key, name) if key in out else entry
    return out


def _override_shared_entry(base: object, entry: object, section: str, key: str, name: str) -> object:
    """One entry a patch restates or changes the [`PATCH_FIELDS`][] of, by the rules of [`_override_shared`][]."""
    label = _entry_label(section)
    changeable = PATCH_FIELDS[section] | {'description'}
    changed, restated = _patch_fields(entry, changeable)
    kept = {f: v for f, v in _mapping(base).items() if f not in changed}
    out = {**kept, **{f: v for f, v in changed.items() if v is not None}}
    _check_ordered(base, out, section, key, name)
    if (changed and not restated) or _same_as_declared(section, out, restated, aside=changeable):
        return out
    fields = ' and '.join(f'`{f}`' for f in sorted(changeable))
    raise LanguageError(
        f"patch '{name}' declares the {label} '{key}' as {entry!r}, where its base "
        f'declares {base!r}. A patch may change only {fields} of {_a(label)} its base declares, '
        f'because the math in the base is already written over it. Every other field must be as the '
        f'base declares it, and a field the patch leaves out reads as its default. Restate the {label} as its base '
        f'declares it, leave it out, or give the patch {_a(label)} of its own under a name of its own.'
    )


def _patch_fields(entry: object, changeable: frozenset[str]) -> tuple[dict[str, object], dict[str, object]]:
    """The fields of *entry* a patch may change, and the rest, which restate the entry."""
    fields = _mapping(entry)
    return {f: v for f, v in fields.items() if f in changeable}, {
        f: v for f, v in fields.items() if f not in changeable
    }


def _check_ordered(base: object, out: object, section: str, key: str, name: str) -> None:
    """Refuse a patch that drops ``ordered`` from an entry its base declares ordered."""
    was, now = (getattr(_read(Spec, section, e), 'ordered', False) for e in (base, out))
    if was and not now:
        raise LanguageError(
            f"patch '{name}' says the {_entry_label(section)} '{key}' is not ordered, where its base declares it "
            f'ordered. A patch can add `ordered: true` but cannot remove it, because a construct in the base '
            f'may step along it. Leave `ordered` out of the patch.'
        )


def _override_owned(
    declared: dict[str, object], patch: dict[str, object], label: str, cls: type[BaseModel], name: str
) -> dict[str, object]:
    """One section of the math, each entry editing what is there or creating what is whole."""
    out = dict(declared)
    for key, entry in patch.items():
        if entry is None:
            if key not in out:
                raise LanguageError(
                    f"patch '{name}' removes the {label} '{key}', which its base does not declare. "
                    f'Delete the removal from the patch, or fix the name. ' + did_you_mean(key, list(out))
                )
            del out[key]
        elif key in out:
            out[key] = _merge_fields(out[key], entry)
        elif _is_entry(cls, entry):
            out[key] = entry
        else:
            raise LanguageError(
                f"patch '{name}' edits the {label} '{key}', which its base does not declare. "
                f'{did_you_mean(key, list(out))} A patch creates an entry only by writing it whole, '
                f'and this one is not: {_missing_fields(label, cls, entry)}.'
            )
    return out


def _override_objective(laid: dict[str, object], patch: object, name: str) -> dict[str, object]:
    """The one entry that is not keyed by a name, laid over by the same three rules."""
    out = dict(laid)
    standing = out.get('objective')
    cls = _entry_model(Spec, 'objective')
    if patch is None:
        if standing is None:
            raise LanguageError(
                f"patch '{name}' removes the objective, which its base does not declare. "
                f"Delete 'objective: null' from the patch."
            )
        del out['objective']
    elif standing is not None:
        out['objective'] = _merge_fields(standing, patch)
    elif _is_entry(cls, patch):
        out['objective'] = patch
    else:
        raise LanguageError(
            f"patch '{name}' edits the objective, which its base does not declare. A patch creates the "
            f'objective only by writing it whole, and this one is not: {_missing_fields("objective", cls, patch)}.'
        )
    return out


def _merge_fields(under: object, over: object) -> object:
    """*over* laid on *under*: mappings merge, ``None`` drops the field to its default, and everything else replaces."""
    if isinstance(under, dict) and isinstance(over, dict):
        merged = dict(under)
        for key, value in over.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = _merge_fields(merged.get(key), value)
        return merged
    return over


# ---------------------------------------------------------------------------
# rename
# ---------------------------------------------------------------------------


#: One token of expression or where text: a quoted label, a number, or a name.
#: A number is matched before a name, so the exponent of ``1e6`` is not read as one.
_TOKEN = re.compile(rf"""'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|(?:{REAL})|[0-9]+|(?P<name>{NAME})""")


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
    declared = {name: GIVEN_KINDS[kind] for kind in GIVEN_KINDS for name in getattr(spec.given, kind)}
    for section in (s for s in (*SHARED_SECTIONS, *OWNED_SECTIONS) if s != 'mappings'):
        declared |= dict.fromkeys(getattr(spec, section), _entry_label(section))
    changed = _changed_names(names, declared)
    _check_rename(changed, declared, spec)
    return to_spec(cast('dict[str, object]', _rename_entry(Spec, spec.to_dict(), changed)))


def _changed_names(
    names: Mapping[str, str | None] | Callable[[str], str | None], declared: Mapping[str, str]
) -> dict[str, str]:
    """Each name *names* changes to its new name, a name the spec does not declare being refused."""
    if isinstance(names, Mapping):
        asked = names
    elif callable(names):
        asked = {old: names(old) for old in declared}
    else:
        msg = f'rename takes a mapping or a function as names, not {type(names).__name__}.'
        raise TypeError(msg)
    for old in asked:
        if old not in declared:
            msg = (
                f"rename cannot change '{old}', which the spec neither declares nor lists under 'given:'. "
                f'{did_you_mean(old, declared, label="Names")}'
            )
            raise LanguageError(msg)
    return {old: new for old, new in asked.items() if new is not None and new != old}


def _check_rename(changed: Mapping[str, str], declared: Mapping[str, str], spec: Spec) -> None:
    """Refuse the names that change where they would change the meaning of *spec* or not load.

    A token in text is renamed wherever it has the spelling, so a new name that
    is a macro argument, or a mapping named after something else, would change
    an expression silently.
    """
    columns = {
        name: subject
        for subject, mappings in spec.mappings.items()
        for name, entry in mappings.items()
        if name != entry.dim
    }
    for old, new in changed.items():
        _check_macro_args(old, new, declared, spec)
        if (column := old if old in columns else new) in columns:
            raise LanguageError(
                f"rename changes '{old}' to '{new}', and '{column}' is also a mapping of '{columns[column]}'. "
                f'Give the mapping another name in the file, or choose another name.'
            )
    _check_new_names(changed, declared)


def _check_macro_args(old: str, new: str, declared: Mapping[str, str], spec: Spec) -> None:
    """Refuse a new name that is an argument of a macro whose template uses the old one."""
    for macro, entry in spec.macros.items():
        if new in (*entry.args, *entry.kwargs) and old in {m['name'] for m in _TOKEN.finditer(entry.template)}:
            raise LanguageError(
                f"rename gives the {declared[old]} '{old}' the name '{new}', which is an argument of the macro "
                f"'{macro}', whose template uses '{old}'. Choose another name."
            )


def _check_new_names(changed: Mapping[str, str], declared: Mapping[str, str]) -> None:
    """Refuse a new name an entry that keeps its name already has, or that two names get."""
    for old, new in changed.items():
        if new in declared and new not in changed:
            raise LanguageError(
                f"rename gives the {declared[old]} '{old}' the name '{new}', which the {declared[new]} '{new}' "
                f'already has. Rename that one too, or choose another name.'
            )
    for new, count in Counter(changed.values()).items():
        if count > 1:
            olds = [f"'{old}'" for old, to in changed.items() if to == new]
            raise LanguageError(
                f"rename gives {', '.join(olds[:-1])} and {olds[-1]} the one name '{new}'. Give each a name of its own."
            )


def _rename_entry(cls: type[BaseModel], entry: object, names: Mapping[str, str]) -> object:
    """*entry*, as *cls* is written, with *names* replaced wherever the schema has a name or an expression.

    The annotation of a field says what it holds, so a new field is renamed
    without a change here; prose and labels are named in it. A field of entries has its keys renamed, except ``cases:``
    and ``links:``. A non-mapping entry is a short form of one.
    """
    if not isinstance(entry, Mapping):
        return _in_text(entry, names)
    if cls is MacroSpec:
        args = {*cast('list[str]', entry.get('args', [])), *cast('list[str]', entry.get('kwargs', []))}
        kept = {old: new for old, new in names.items() if old not in args}
        return {field: _in_text(value, kept) if field == 'template' else value for field, value in entry.items()}
    return {
        field: _rename_field(cls.model_fields[field].annotation, field, value, names)
        for field, value in cast('Mapping[str, object]', entry).items()
    }


def _rename_field(annotation: object, field: str, value: object, names: Mapping[str, str]) -> object:
    """One field's *value*, renamed as its *annotation* says it holds names."""
    model = _model_in(annotation)
    if field in ('description', 'one_of'):
        return value
    if (each := _entries_of(annotation)) is not None:
        return _keyed(each, value, names, labels=field in ('cases', 'links'))
    if model is not None and isinstance(value, list):
        return [_rename_entry(model, item, names) for item in value]
    if model is not None and isinstance(value, Mapping):
        return _rename_entry(model, value, names)
    return value if _is_literal(annotation) else _in_text(value, names)


def _keyed(annotation: object, value: object, names: Mapping[str, str], *, labels: bool = False) -> object:
    """Entries by key, each as *annotation* is written, with each key renamed unless the keys are *labels*."""
    nested = _entries_of(annotation)
    model = _model_in(annotation)
    out: dict[str, object] = {}
    for key, item in cast('Mapping[str, object]', value).items():
        if nested is not None:
            entry = _keyed(nested, item, names)
        elif model is not None:
            entry = _rename_entry(model, item, names)
        else:
            entry = _in_text(item, names)
        out[key if labels else names.get(key, key)] = entry
    return out


def _in_text(value: object, names: Mapping[str, str]) -> object:
    """*value* with every name token in *names* replaced: a string, or a list or mapping of strings."""
    if isinstance(value, str):
        return _TOKEN.sub(partial(_token, text=value, names=names), value)
    if isinstance(value, list):
        return [_in_text(item, names) for item in value]
    if isinstance(value, Mapping):
        return {_in_text(key, names): _in_text(item, names) for key, item in value.items()}
    return value


def _token(match: re.Match[str], text: str, names: Mapping[str, str]) -> str:
    """One token, renamed where it is a name in *names* and not the keyword of a call, such as ``over=``."""
    name = match['name']
    if name is None or name not in names or re.match(r'\s*=(?!=)', text[match.end() :]):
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


def _is_literal(annotation: object) -> bool:
    """Whether the value of a field is one of a fixed set of words, none of which is a name."""
    return get_origin(annotation) is Literal or any(_is_literal(arg) for arg in get_args(annotation))

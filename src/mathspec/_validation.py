# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The front door, and the rules an entry is held to against the others before any expression is read.

[`to_spec`][] reads a spec definition into a [`Spec`][].
[`reference_errors`][] holds the rules one entry is held to against
the others — a name declared once, a frame over declared dimensions, a bound
naming a numeric parameter, a set over one dim of one variable, a curve
through parameters carrying its breakpoints — which lowering runs before it
reads any expression, since resolution assumes every one of them.
[`emitted_name_errors`][] is read off the program instead: what an entry's
expansion writes is decided by the entry as lowered. The rules that need a
typed expression stay with the expressions in [`lower`][mathspec._lowering.lower]:
a macro formal against a dimension, a curve's links, and every dim rule.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from mathspec._dimensions import aliased, keyed, members_declared, overlaps, shared_refusal, spreads
from mathspec._expression_resolver import NUMERIC_DTYPES
from mathspec._grammar import NAME, NAME_RULE, columns_of, is_lexical_name, parse
from mathspec._json import COMPILED, read_compiled, saved_program
from mathspec._messages import listed, unordered
from mathspec._operators import OPERATOR_NAMES
from mathspec._piecewise import Emitted as EmittedCurve
from mathspec._piecewise import gate_of
from mathspec._resolution import dimension_tables_of, labels_of
from mathspec._sos import Emitted as EmittedSet
from mathspec._sos import coefficients
from mathspec._syntax import FunctionCallNode, NameNode
from mathspec._yaml import is_text, read_spec
from mathspec.errors import SchemaError, did_you_mean
from mathspec.spec import MissingBySpec, Spec

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from mathspec._syntax import ColumnsNode
    from mathspec.program import DimensionTable, Program
    from mathspec.spec import PiecewiseLinkSpec, PiecewiseSpec


def to_spec(spec: str | Path | Mapping[str, object] | Spec) -> Spec:
    """Load and validate a spec definition — the language's front door.

    Everything decidable without data is decided here: schema shape, every
    rule one entry is held to against the others, every expression and
    condition, and every macro template.

    A compiled spec that [`Spec.to_json`][mathspec.spec.Spec.to_json] saved
    loads from a file whose name ends in ``.json``, and from nothing else. It
    loads without the compile where the installed mathspec has the files that
    saved it, and with it otherwise.

    Args:
        spec: A path — a [`Path`][], or a ``str`` with no newline in it —
            the YAML text itself as a ``str`` with one, a mapping, or a
            loaded [`Spec`][]. A file whose name ends in ``.json`` is read
            as a compiled spec, and any other file as YAML.

    Returns:
        The spec *as the file declares it*, ``piecewise:`` intact.

    Raises:
        LanguageError: Anything the language does not accept, a text that is
            not a mapping of sections included.
        FileNotFoundError: A ``str`` with no newline that names no file.
    """
    if isinstance(spec, (list, tuple)):
        msg = 'to_spec takes one file, one dict or one Spec, not a list. Merge the entries into one dict.'
        raise SchemaError(msg)
    if isinstance(spec, Spec):
        return spec
    if isinstance(spec, Mapping):
        return Spec.model_validate(spec)
    if not is_text(spec) and Path(spec).suffix == '.json':
        compiled = read_compiled(Path(spec))
        program = saved_program(compiled)
        return Spec.model_validate(compiled['spec'], context=None if program is None else {COMPILED: program})
    return Spec.model_validate(read_spec(spec))


def emitted_name_errors(spec: Spec, program: Program) -> list[str]:
    """Every name a set or curve of *program* would write out that *spec* declares, or another one writes too.

    Read off the program rather than the file, since what a curve writes is
    decided by the curve as lowered — its links, its method, its mask.
    """
    emitters = [
        *((f"Sos '{name}'", EmittedSet.of(name, entry.sos_type).by_kind) for name, entry in program.sos.items()),
        *((f"piecewise '{name}'", EmittedCurve.of(name, curve).by_kind) for name, curve in program.piecewise.items()),
    ]
    errors = [
        f"piecewise '{name}': link '{row.removeprefix(f'{name}_')}' has the row '{row}', which the "
        f'expansion of the entry already writes. Rename the link.'
        for name, curve in program.piecewise.items()
        for row in EmittedCurve.of(name, curve).reused
    ]
    for context, by_kind in emitters:
        errors.extend(_collisions(spec, context, by_kind))
    errors.extend(_shared(emitters))
    return errors


def _shared(emitters: Iterable[tuple[str, Iterable[tuple[str, Iterable[str]]]]]) -> Iterator[str]:
    """The refusal for each name two expansions both write, since the second would overwrite the first."""
    first: dict[tuple[str, str], str] = {}
    for context, by_kind in emitters:
        for kind, names in by_kind:
            for one in names:
                if (owner := first.setdefault((kind, one), context)) != context:
                    yield (
                        f"{context}: its expansion writes {kind} '{one}', which {owner} also writes. Rename one of "
                        f'the entries, or the link whose row it is.'
                    )


def reference_errors(spec: Spec) -> list[str]:
    """Every cross-entry rule *spec* breaks, collected rather than raised on the first."""
    return [
        *_name_collisions(spec),
        *_frame_dimensions(spec),
        *_members(spec),
        *_opaque_tuples(spec),
        *_mappings(spec),
        *_aliases(spec),
        *_missing_by(spec),
        *_bound_names(spec),
        *_sos_shapes(spec),
        *_sos_bounds(spec),
        *_piecewise_references(spec),
        *_given_constraint_collisions(spec),
    ]


def undeclared_dimension(kind: str, name: str, dimension: str, declared: Iterable[str] = ()) -> str:
    """The one wording for an entry naming a dimension the file does not declare, with the near match in *declared*."""
    meant = did_you_mean(dimension, declared, listing=False)
    meant = f' {meant}' if meant else ''
    return f"{kind} '{name}' references undeclared dimension '{dimension}'.{meant} Declare it under 'dimensions:'."


def _flat_namespace(spec: Spec) -> list[tuple[str, Iterable[str]]]:
    """Each kind of entry whose names share the one namespace an expression reads."""
    return [
        ('dimension', spec.dimensions),
        ('parameter', spec.parameters),
        ('given parameter', spec.given.parameters),
        ('variable', spec.variables),
        ('given variable', spec.given.variables),
        ('named expression', spec.expressions),
        ('given expression', spec.given.expressions),
        ('condition', spec.conditions),
        ('given condition', spec.given.conditions),
        ('macro', spec.macros),
    ]


def _name_collisions(spec: Spec) -> Iterator[str]:
    """A name is declared once, and never as an operator, of an expression or of a where string."""
    seen: dict[str, str] = {}
    for kind, group in _flat_namespace(spec):
        for name in group:
            if name in OPERATOR_NAMES:
                yield f"{kind.capitalize()} '{name}' collides with the built-in operator '{name}'. Rename the {kind}."
            if name in seen:
                yield (
                    f"{kind.capitalize()} '{name}' collides with the {seen[name]} of the same name. Rename one of them."
                )
            else:
                seen[name] = kind


def _given_constraint_collisions(spec: Spec) -> Iterator[str]:
    """A row family is either built here or given, never both.

    Constraint names sit outside the flat namespace [`_name_collisions`][]
    walks, so this is the one place the two constraint sections meet.
    """
    for name in spec.given.constraints:
        if name in spec.constraints:
            yield f"Given constraint '{name}' is also declared under 'constraints:'. Delete one of the two."


def _frames(spec: Spec) -> list[tuple[str, str, Iterable[str]]]:
    """Each entry that declares ``dims:``, as its kind, its name and the dims."""
    return [
        *(('Parameter', name, p.dims) for name, p in spec.parameters.items()),
        *(('Variable', name, v.dims) for name, v in spec.variables.items()),
        *(('Given parameter', name, g.dims) for name, g in spec.given.parameters.items()),
        *(('Given variable', name, g.dims) for name, g in spec.given.variables.items()),
        *(('Given expression', name, g.dims) for name, g in spec.given.expressions.items()),
        *(('Given constraint', name, g.dims) for name, g in spec.given.constraints.items()),
        *(('Given condition', name, g.dims) for name, g in spec.given.conditions.items()),
        *(('Constraint', name, c.dims) for name, c in spec.constraints.items()),
        *(('Named expression', name, e.dims or ()) for name, e in spec.expressions.items()),
    ]


def _frame_dimensions(spec: Spec) -> Iterator[str]:
    """Every frame is a product of distinct, declared dimensions."""
    for kind, name, dims in _frames(spec):
        yield from (undeclared_dimension(kind, name, d) for d in dims if d not in spec.dimensions)
        yield from (
            f"{kind} '{name}' names dimension '{d}' twice. Delete one."
            for d, count in Counter(dims).items()
            if count > 1
        )


def _members(spec: Spec) -> Iterator[str]:
    """A dimension lists plain, declared dimensions as its members, each once.

    The dimension table has a column named after each member, so one
    dimension twice is two columns of one name; a second name for it is an
    alias.
    """
    for name, entry in spec.dimensions.items():
        dims = entry.members
        yield from (undeclared_dimension('Dimension', name, d) for d in dict.fromkeys(dims) if d not in spec.dimensions)
        for d in dict.fromkeys(dims):
            if d in spec.dimensions and (inner := spec.dimensions[d].members):
                flat = sorted({*dims, *inner} - {d, name})
                yield (
                    f"Dimension '{name}' lists '{d}' under 'over:', and '{d}' has members of its own. A member is "
                    f'a dimension without `over:`. List the members themselves: over: {flat}.'
                )
        yield from (
            f"Dimension '{name}' lists '{d}' twice under 'over:'. Declare an alias of it under dimensions:, "
            f'from_{d}: {{alias: {aliased(d, spec)}}}, and list both: over: [from_{d}, {d}].'
            for d, count in Counter(dims).items()
            if count > 1
        )


def _opaque_tuples(spec: Spec) -> Iterator[str]:
    """No frame is over dimensions whose cross product pairs tuples that disagree on a member ([`overlaps`][]).

    A dimension with members is opaque, so a frame over two that share a
    member pairs tuples whose shared member differs, and a frame over one and
    its member pairs each tuple with every label of the member. The ``where:``
    of the entry does not change this. A curve is over its ``along:`` too.
    The join over the members spreads the operands of an entry with an
    expression, and is a ``where:`` on any other entry, which has none.
    """
    frames = [*_frames(spec), *(('piecewise', name, pw.dims) for name, pw in spec.piecewise.items())]
    for kind, name, dims in frames:
        shared, beside = overlaps(dims, spec)
        for group, members in shared:
            flat = sorted({*dims, *(m for d in group for m in spec.dimensions[d].members)} - set(group))
            join = (
                f'and spread each operand onto them: {spreads(group, spec)}'
                if kind in ('Constraint', 'Named expression')
                else f'with where: {keyed(group, spec)}'
            )
            rewrite = f'Write the entry over the members, dims: [{", ".join(flat)}], {join}'
            yield shared_refusal(
                f"{kind} '{name}' lists", ' in dims:', dims, group, members, 'the entry', rewrite, spec
            )
        for one, stray in beside:
            columns = ', '.join(stray)
            yield (
                f"{kind} '{name}' lists '{one}' and its member {listed(stray)} in dims:, so the entry would pair "
                f'every {one} with every {listed(stray, quoted=False)}. Drop {listed(stray)} from dims:, and read '
                f'it at each {one} as {one}[{columns}], as in at(<operand>, by={one}[{columns}]).'
            )
    for name, pw in spec.piecewise.items():
        for one in sorted(d for d in pw.dims if d in spec.dimensions and pw.along in spec.dimensions[d].members):
            alias = f'{name}_{pw.along}'
            yield (
                f"piecewise '{name}': along: '{pw.along}' is a member of '{one}' in dims:, so the curve would pair "
                f'every {one} with every {pw.along}. Step along an alias of it, {alias}: '
                f"{{alias: {aliased(pw.along, spec)}}}, and declare the breakpoints over '{alias}'."
            )


def _mappings(spec: Spec) -> Iterator[str]:
    """A mapping is under a dimension that is no alias, refers to a declared dimension, and is a column name of its own.

    A mapping is named after the dimension it refers to or after no dimension,
    so a name in a call reads the same as a column and as a dimension. The
    dimension table of the subject already has a column for each member and
    each alias, so a mapping takes the name of none, and not the name of the
    subject, which is the key.
    """
    for subject, mappings in spec.mappings.items():
        declared = spec.dimensions.get(subject)
        if declared is None:
            yield (
                f"mappings: '{subject}' is no declared dimension, and a mapping gives each label of a dimension a "
                f'label of another. {did_you_mean(subject, spec.dimensions, label="Dimensions")}'
            )
            continue
        if declared.alias is not None:
            yield (
                f"mappings: '{subject}' is an alias of '{declared.alias}', and an alias has no mappings of its own. "
                f'Declare them on the dimension it is an alias of: mappings: {declared.alias}:.'
            )
            continue
        for name, mapping in mappings.items():
            shown = f"Mapping '{subject}[{name}]'"
            if not is_lexical_name(name):
                yield f'{shown}: {name!r} is not a name. {NAME_RULE}'
            if mapping.dim not in spec.dimensions:
                yield undeclared_dimension('Mapping', f'{subject}[{name}]', mapping.dim, spec.dimensions)
            elif name == subject:
                yield (
                    f'{shown} has the name of its subject, which is the key column of the dimension table. Rename the '
                    f'mapping after what it holds: {subject}: {{<name>: {{dim: {mapping.dim}}}}}.'
                )
            elif name in declared.members:
                yield (
                    f"{shown} has the name of a member of '{subject}', and {subject}[{name}] already reads the "
                    f'member. Rename the mapping after what it holds.'
                )
            elif name in spec.dimensions and spec.dimensions[name].alias == subject:
                yield (
                    f"{shown} has the name of '{name}', an alias of '{subject}', and {subject}[{name}] is already the "
                    f'column of that alias. Give the mapping another name: {subject}: {{<name>: {{dim: {mapping.dim}}}}}.'
                )
            elif name in spec.dimensions and name != mapping.dim:
                yield (
                    f"{shown} is named after dimension '{name}', but its dim: is '{mapping.dim}'. Rename the "
                    f'mapping after what it holds.'
                )


def _aliases(spec: Spec) -> Iterator[str]:
    """An alias names a declared dimension that is no alias itself."""
    for name, d in spec.dimensions.items():
        if d.alias is None:
            continue
        head = f"Dimension '{name}': alias: '{d.alias}'"
        if d.alias == name:
            yield f"{head} is the dimension itself. Name the dimension whose labels '{name}' has."
        elif d.alias not in spec.dimensions:
            yield f'{head} is no declared dimension. {did_you_mean(d.alias, spec.dimensions, label="Dimensions")}'
        elif (target := spec.dimensions[d.alias].alias) is not None:
            yield f"{head} is an alias of '{target}' itself. Write alias: {target}."
        elif members := spec.dimensions[d.alias].members:
            yield (
                f"{head} is a dimension with members. Declare '{name}' with the same members instead: "
                f'{name}: {members_declared(members, spec.dimensions[d.alias].missing)}.'
            )


def _missing_by(spec: Spec) -> Iterator[str]:
    """A ``missing: {by: ...}`` names a non-key column of a dimension table over a dimension with ``one_of``, so each ``fill:`` label is checked at load."""
    tables = dimension_tables_of(spec)
    for name, p in spec.parameters.items():
        if not isinstance(by := p.missing, MissingBySpec):
            continue
        selected = _by_column(name, p.dims, by.by, tables)
        if isinstance(selected, str):
            yield selected
            continue
        target = tables[selected.table].view(p.dims).dim(selected.columns[0])
        if target not in spec.dimensions:
            continue
        if (labels := labels_of(spec, target).one_of) is None:
            yield f"Parameter '{name}': missing: by: {by.by} reads dimension {_no_labels(spec, target)}"
            continue
        yield from (
            f"Parameter '{name}': missing: by: {by.by}, and fill: names '{label}', which is not a label of "
            f'{selected}. {did_you_mean(label, labels, label="Labels")}'
            for label in by.fill
            if label not in labels
        )


def _no_labels(spec: Spec, target: str) -> str:
    """Why *target* lists no labels, and the rewrite: ``one_of`` where the dimension that sets its labels takes one.

    An alias takes its labels from the dimension it aliases. A dimension with
    members, or of a dtype other than ``str``, takes no ``one_of``.
    """
    declared = labels_of(spec, target)
    alias = spec.dimensions[target].alias
    source = alias if alias in spec.dimensions else target
    shown = f"'{target}'," if source == target else f"'{target}', an alias of '{source}',"
    if declared.members:
        why = 'whose label is a tuple of its members, and a tuple takes no one_of'
    elif declared.dtype != 'str':
        why = f'of dtype {declared.dtype}, and one_of takes only str labels'
    else:
        return f"{shown} which lists no labels, so fill: cannot be checked. Declare one_of on '{source}'."
    return f'{shown} {why}, so fill: cannot be checked. Name a column over a str dimension that declares one_of.'


def _by_column(name: str, dims: Sequence[str], by: str, tables: Mapping[str, DimensionTable]) -> ColumnsNode | str:
    """The column *by* names, or why it is not one non-key column of a dimension table whose key is over dimensions in *dims*.

    The dimension table is read in the view a parameter over *dims* reads
    ([`view`][mathspec.program.DimensionTable.view]). A bare dimension name is
    refused as ``at(..., by=)`` refuses it, so a dimension may gain a mapping
    without changing what the file means.
    """
    context = f"Parameter '{name}': missing: by: {by}"
    selected = columns_of(by)
    if selected is None and re.fullmatch(NAME, by) is None:
        return (
            f"Parameter '{name}': missing: by: {by!r} is not a dimension with its column in brackets. "
            f'Write by: <dimension>[<column>].'
        )
    rname = by if selected is None else selected.table
    if (keyed := tables.get(rname)) is None:
        return (
            f"{context} names '{rname}', which is no dimension with a column to read. "
            f'{did_you_mean(rname, tables, label="Dimensions with members or mappings")}'
        )
    lk = keyed.view(dims)
    if not lk.values:
        return (
            f"{context} names '{rname}', which has no mapping, so it gives a coordinate no label. "
            f'Declare one under mappings: {rname}:.'
        )
    pick = f"Write by: {rname}[<column>], with a column of '{rname}': {list(lk.values)}."
    if selected is None:
        return f'{context} names the dimension and none of its columns. {pick}'
    if len(selected.columns) > 1:
        return f'{context} names {len(selected.columns)} columns, and a missing row reads one label. {pick}'
    column = selected.columns[0]
    if column in lk.key:
        return (
            f"{context} names '{column}', a key column of '{rname}': it holds the coordinate, not a label of it. {pick}"
        )
    if column not in lk.values:
        return (
            f"{context} names '{column}', which is no column of '{rname}'. "
            f'{did_you_mean(column, lk.values, label="Value columns")}'
        )
    if stray := [d for d in map(lk.dim, lk.key) if d not in dims]:
        return (
            f"{context} names '{rname}', which is keyed by {stray}, and the parameter is not over them "
            f'(dims {list(dims)}). Name a dimension of the parameter, or one whose members it is over.'
        )
    return selected


def _bound_names(spec: Spec) -> Iterator[str]:
    """A named bound is a numeric parameter, declared here or given, bare or looked up through a dimension table."""
    parameters = {**spec.parameters, **spec.given.parameters}
    for vname, vdef in spec.variables.items():
        for side in ('lower', 'upper'):
            val = getattr(vdef.bounds, side)
            if not isinstance(val, str):
                continue
            if val.strip().lstrip('+-').strip() == 'inf' and 'inf' not in parameters:
                yield (
                    f"Variable '{vname}' bounds.{side}: {val} is no number, and no parameter is named inf. The "
                    f'language has no infinite value. For an open side, write {side}: null or leave it out.'
                )
                continue
            try:
                name = _bound_parameter(val)
            except SchemaError as error:
                yield f"Variable '{vname}' bounds.{side}: {error}"
                continue
            if name in parameters:
                dtype = parameters[name].dtype
                if dtype not in NUMERIC_DTYPES:
                    yield (
                        f"Variable '{vname}' bounds.{side}: '{name}' is a {dtype} parameter. Declare it "
                        f'dtype: float or int, or bound the variable by a numeric parameter.'
                    )
                continue
            detail = (
                f"'{name}' is not a declared parameter. Declare it under 'parameters:', or write a number"
                if name is not None
                else f'bounds take a number, a parameter name or at(parameter, by=dimension[column]), not an '
                f'expression (got {val!r}). Precompute it as a parameter'
            )
            yield f"Variable '{vname}' bounds.{side}: {detail}."


def _bound_parameter(text: str) -> str | None:
    """The name a bound reads, bare or as the operand of ``at``; ``None`` for any other expression it parses to."""
    node = parse(text)
    if isinstance(node, FunctionCallNode) and node.name == 'at' and node.args:
        node = node.args[0]
    return node.name if isinstance(node, NameNode) else None


def _sos_shapes(spec: Spec) -> Iterator[str]:
    """A set runs along one dim of one declared variable, and a variable carries one set."""
    claimed: dict[str, str] = {}
    for sname, entry in spec.sos.items():
        context = f"Sos '{sname}'"
        if entry.along not in spec.dimensions:
            yield (undeclared_dimension('Sos', sname, entry.along))
        elif entry.variable not in spec.variables:
            yield (
                f"{context}: '{entry.variable}' is not a declared variable.\n"
                f'  Variables: {sorted(spec.variables)}\n'
                "Name a variable declared under 'variables:'."
            )
        elif entry.along not in spec.variables[entry.variable].dims:
            yield (
                f"{context}: along '{entry.along}' is not a dim of variable "
                f"'{entry.variable}' (dims {list(spec.variables[entry.variable].dims)}). Set 'along:' "
                f'to one of these dims.'
            )
        elif entry.type == 2 and not labels_of(spec, entry.along).ordered:
            yield unordered(
                context,
                f'type: 2 along {entry.along}',
                entry.along,
                spec.dimensions[entry.along].alias,
                spec.dimensions[entry.along].members,
            )
        elif entry.variable in claimed:
            yield (
                f"{context}: variable '{entry.variable}' already carries the set declared by "
                f"'{claimed[entry.variable]}'. Declare a second variable, "
                f'or write the other restriction as a constraint.'
            )
        else:
            claimed[entry.variable] = sname


def _sos_bounds(spec: Spec) -> Iterator[str]:
    """A set states what the binaries it expands to state: each side of an element carries a coefficient.

    The rewrite holds an unpicked element at zero from both sides, so a side
    the spec leaves open leaves the element free of it. Either coefficient
    may be a parameter, because a row multiplies by it rather than reading
    it. Decided here rather than where the rewrite runs, so a set the
    language cannot state twice is refused before any data exists.
    """
    for sname, entry in spec.sos.items():
        if (member := spec.variables.get(entry.variable)) is None:
            continue
        context = f"Sos '{sname}'"
        below, above = coefficients(member.domain, member.bounds.lower, member.bounds.upper)
        if below is None:
            yield (
                f"{context}: variable '{entry.variable}' has no lower bound, and the set expands to rows "
                f'that hold an unpicked element at zero from below as well as above. Declare bounds.lower, '
                f'as a number or a parameter.'
            )
        if above is None:
            yield (
                f"{context}: variable '{entry.variable}' has no upper bound, and the set expands to rows "
                f'that hold an unpicked element at zero from above as well as below. Declare bounds.upper, '
                f'as a number or a parameter.'
            )


def _piecewise_references(spec: Spec) -> Iterator[str]:
    """Every entry a curve names by key exists and has the shape the curve needs.

    The breakpoint dim, the frame ``dims:`` states, each link's values
    parameter, and the gate. What a link's expression, its walk and the
    where carry is resolution's to say, and whether the pieces fit together
    is decided as the entry is lowered
    ([`declaration_of`][mathspec._piecewise.declaration_of]).
    """
    for name, pw in spec.piecewise.items():
        context = f"piecewise '{name}'"
        if pw.along not in spec.dimensions:
            yield undeclared_dimension('piecewise', name, pw.along)
            continue
        if not labels_of(spec, pw.along).ordered:
            yield unordered(
                context,
                f'along: {pw.along}',
                pw.along,
                spec.dimensions[pw.along].alias,
                spec.dimensions[pw.along].members,
            )
        for d in pw.dims:
            if d not in spec.dimensions:
                yield undeclared_dimension('piecewise', name, d)
            elif d == pw.along:
                yield (
                    f"{context}: dims: lists '{pw.along}', the breakpoint dimension. Every curve runs along it, so drop "
                    f'it from dims:.'
                )
        if len(set(pw.dims)) != len(pw.dims):
            yield f'{context}: dims repeats a dimension: {list(pw.dims)}. Write each dimension once.'
        for key, link in pw.links.items():
            yield from _piecewise_link_shape(spec, name, pw, key, link)
        if pw.activity is None:
            continue
        if (activity := gate_of(pw.activity)) is None:
            yield (
                f'{context}: activity: {pw.activity!r} is neither a variable nor one read through a mapping. '
                f'Write activity: <variable>, or activity: at(<variable>, by=<subject>[<mapping>]).'
            )
            continue
        if activity not in spec.variables:
            yield (
                f"{context}: activity '{activity}' is not a declared variable. Declare it as a binary "
                f'variable, or delete activity:.'
            )
        elif (domain := spec.variables[activity].domain) == 'continuous':
            yield f"{context}: activity variable '{activity}' is continuous. Declare it domain: binary."
        elif domain == 'integer' and pw.method != 'incremental':
            yield (
                f"{context}: activity variable '{activity}' is integer, and method: {pw.method} takes a binary "
                f"gate only. Write method: incremental, or declare '{activity}' domain: binary."
            )


def _piecewise_link_shape(spec: Spec, name: str, pw: PiecewiseSpec, key: str, link: PiecewiseLinkSpec) -> Iterator[str]:
    """One link's values parameter exists as the link needs it."""
    context = f"piecewise '{name}' link '{key}'"
    if link.values not in spec.parameters:
        yield f"{context}: values references undeclared parameter '{link.values}'. Declare it under 'parameters:'."
    elif (dtype := spec.parameters[link.values].dtype) not in NUMERIC_DTYPES:
        yield (
            f"{context}: values parameter '{link.values}' is declared dtype: {dtype}, and a breakpoint is a "
            f'number. Declare it dtype: float or int.'
        )
    elif pw.along not in spec.parameters[link.values].dims:
        yield (
            f"{context}: values parameter '{link.values}' is over {list(spec.parameters[link.values].dims)}, without "
            f"'{pw.along}'. Add '{pw.along}' to its dims:."
        )


def _collisions(spec: Spec, context: str, by_kind: Iterable[tuple[str, Iterable[str]]]) -> Iterator[str]:
    """The refusal for each name *context*'s expansion writes that the file already declares, by kind.

    An emitted variable joins the flat namespace, so any entry there
    takes its name; a constraint, a set and an assumption each have their own.
    """
    sections = {'named expression': 'expressions', 'sos': 'sos', 'given variable': 'given: variables'}
    declared: dict[str, dict[str, str]] = {
        'variable': {name: kind for kind, group in _flat_namespace(spec) for name in group},
        'constraint': dict.fromkeys(spec.constraints, 'constraint'),
        'sos': dict.fromkeys(spec.sos, 'sos'),
        'assumption': dict.fromkeys(spec.assumptions, 'assumption'),
    }
    for kind, names in by_kind:
        yield from (
            f"{context}: its expansion writes {kind} '{one}', which this file already declares under "
            f"'{sections.get(declared[kind][one], declared[kind][one] + 's')}:'. Rename one of them."
            for one in names
            if one in declared[kind]
        )

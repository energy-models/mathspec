# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Expand ``piecewise:`` and ``sos:`` entries into plain variables and constraints.

An entry becomes ordinary affine declarations when a caller asks
[`expand`][mathspec.spec.Spec.expand] for them, under names prefixed with the
entry's own; what each method emits is tabled in
``docs/reference/language/piecewise.md``. Every rule an entry is held to is
decided as the spec loads, before its rows are written: the names it
references in [`reference_errors`][mathspec._validation.reference_errors], its
links and its ``where:`` as lowering types them, and the fit of each link's row
to its expression, its values and the mask in [`declaration_of`][]. A refusal
names the link or key the file wrote rather than an emitted declaration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from mathspec._condition_resolver import has_every_row, labelled
from mathspec._expression_resolver import ExpressionResolver
from mathspec._grammar import NAME, columns_of, parse
from mathspec._resolution import mask_of, resolve_condition_text, resolve_expression_text
from mathspec._syntax import ColumnsNode, FunctionCallNode, NameNode
from mathspec.errors import DimensionError, SchemaError
from mathspec.program import (
    Gate,
    Join,
    Link,
    ParameterReference,
    Piecewise,
    PiecewiseMethod,
    Variable,
    carries_variable,
)
from mathspec.spec import AssumptionSpec, Curvature, MissingBySpec, PiecewiseSpec, SosSpec, Spec, VariableSpec

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping

    from mathspec._resolution import Namespace
    from mathspec.program import Expression, JoinColumns, Mask, Program, SosType


_UNGATED = '_ungated'


# ---------------------------------------------------------------------------
# the mask, as each shape of row reads it
# ---------------------------------------------------------------------------


def _masks(where: str | None, along: str, *, ragged: bool) -> tuple[str | None, str | None, str | None]:
    """The entry's ``where:`` as three shapes of row read it: ``(mask, frame, exists)``.

    A ragged where reads the breakpoint dim: a row over it takes the where as
    written (*mask*), and one over the frame alone takes the count of
    breakpoints it admits (*exists*). A where over the frame alone is conjoined
    as written (*frame*, *exists*), and *mask* is ``None``.
    """
    if ragged:
        return where, None, f'count({where}, over={along}) > 0'
    return None, where, where


def _all_of(*clauses: str | None) -> str | None:
    """The where admitting a row only where every clause given does, or ``None`` where none of them speaks.

    A lone clause passes through as written; joined clauses are parenthesised,
    so a disjunction inside one binds whole.
    """
    kept = [clause for clause in clauses if clause]
    if len(kept) <= 1:
        return kept[0] if kept else None
    return ' AND '.join(f'({clause})' for clause in kept)


def _operand(mask: str) -> str:
    """The mask as one operand of a connective: a bare name as it is, anything else parenthesised."""
    return mask if re.fullmatch(NAME, mask) else f'({mask})'


def _present(over: str, mask: str | None, *offsets: Literal[1, -1]) -> str:
    """Where a breakpoint and the one at each offset are all there: ``1`` the one before, ``-1`` the one after.

    With ``1`` it is the rows a claim about a segment is true of, with ``-1`` the
    rows a segment, sat at its lower breakpoint, is true of, and with both the
    rows a claim about a bend is true of. A shift that vacates is false.
    """
    if mask is None:
        return ' AND '.join(f'position({over}) > 0' if o == 1 else f'position({over}) != -1' for o in offsets)
    return ' AND '.join([_operand(mask), *(f'shift({mask}, along={over}, offset={o})' for o in offsets)])


def _edge(over: str, mask: str | None, end: Literal['first', 'last']) -> str:
    """The first or last breakpoint of each curve: where the mask holds and does not one step outward, a vacated shift being false."""
    if mask is None:
        return f'position({over}) == {0 if end == "first" else -1}'
    return f'{_operand(mask)} AND NOT shift({mask}, along={over}, offset={1 if end == "first" else -1})'


# ---------------------------------------------------------------------------
# what an entry assumes of its numbers
# ---------------------------------------------------------------------------


def assumptions_of(name: str, curve: Piecewise, where: str | None, spec: Spec) -> dict[str, AssumptionSpec]:
    """What entry *name* assumes of its numbers, by the name the document prints and a refusal quotes.

    Every curve assumes its breakpoints are there, since a missing row does not
    shorten a curve, a walked link under a name of its own; a table with a row
    at every coordinate by its own ``missing:`` is not asked. A curve tied by two
    links assumes increasing breakpoints and a shape; ``lp`` a segment; a ragged
    ``where:`` one run, except under a set, which crosses a gap. A link bounded
    with ``>=`` drives the weights onto the
    lower hull, which is the curve only where it is convex, and ``lp`` and
    ``convex`` rest on that same shape; with both links pinned, the objective
    drives the weights, and the most a method states is a single bend. Each
    condition is a where string, *where* being the
    entry's ``where:`` as written, and goes under every condition, so a spec
    written out holds the data to what the entry did.
    """
    d = curve.along
    mask, frame, exists = _masks(where, d, ragged=curve.ragged)
    assumed = _row_assumptions(name, curve, where, mask, spec)
    curvature: Curvature | None = None
    if curve.method in ('convex', 'lp'):
        sign = curve.curve[1].sign
        curvature = 'either' if sign == '==' else 'convex' if sign == '>=' else 'concave'
    if curvature is not None:
        x, y = (link.values for link in curve.curve)
        assumed[f'{name}_increasing'] = AssumptionSpec(
            holds=f'{_back(x, d, 1)} < {x}',
            where=_all_of(frame, _present(d, mask, 1)),
            description=f"piecewise '{name}': method: {curve.method} requires strictly increasing breakpoints "
            f"in '{x}' along '{d}'",
        )
        assumed[f'{name}_curvature'] = _curvature_rows(
            name, curve, x, y, curvature, mask=mask, frame=frame, exists=exists
        )
    if curve.method == 'lp':
        assumed[f'{name}_breakpoints'] = AssumptionSpec(
            holds=f'count({mask}, over={d}) >= 2' if mask else f'count(position({d}) > 0, over={d}) >= 1',
            where=exists,
            description=f"piecewise '{name}': method: lp needs at least two breakpoints per curve. Use method: "
            f'adjacency, sos2 or convex, which hold the link to the points the curve does have.',
        )
    gap: dict[PiecewiseMethod, str] = {
        'convex': 'the checks on the shape compare a breakpoint with its neighbours, so a bend across a gap goes '
        'unchecked',
        'lp': "the chord row joins a breakpoint to the one before it, and the domain rows sit on the curve's own "
        'first and last',
        'incremental': 'a segment is filled only once the one before it is full, and a gap leaves a segment with '
        'no end',
    }
    if mask is not None and curve.method in gap:
        assumed[f'{name}_contiguous'] = AssumptionSpec(
            holds=f'count({_edge(d, mask, "first")}, over={d}) == 1',
            where=exists,
            description=f"piecewise '{name}': where: {mask!r} must mark a consecutive run of at least one "
            f'breakpoint per curve, because {gap[curve.method]}.',
        )
    return assumed


def _row_assumptions(
    name: str, curve: Piecewise, where: str | None, mask: str | None, spec: Spec
) -> dict[str, AssumptionSpec]:
    """That every breakpoint the curve runs through has its row: one assumption for the unwalked links, one per walked link.

    A table with a row at every coordinate by its own ``missing:`` is not asked.
    """
    d = curve.along
    if mask is not None:
        rewrite = f'Attach the rows, or narrow where: {mask!r} to where the curve runs.'
    elif where is not None:
        rewrite = f"Attach the rows, or test '{d}' in where: {where!r} too, so that it sets how far each curve runs."
    else:
        rewrite = 'Attach the rows, or declare a where: that sets how far the curve runs.'
    whole = {p for p, declared in spec.parameters.items() if has_every_row(declared)}
    asked = [link for link in curve.links if link.values not in whole]
    assumed: dict[str, AssumptionSpec] = {}
    if values := [link.values for link in asked if not link.walks]:
        assumed[f'{name}_complete'] = AssumptionSpec(
            holds=' AND '.join(dict.fromkeys(values)),
            where=where,
            description=f"piecewise '{name}': every breakpoint the curve runs through needs a row in "
            f'{", ".join(f"'{v}'" for v in dict.fromkeys(values))}. A missing row does not shorten the curve. {rewrite}',
        )
    for link in asked:
        if link.walks:
            assumed[f'{name}_{link.name}_complete'] = AssumptionSpec(
                holds=link.values,
                where=through(where, link, curve)
                if link.reads
                else _all_of(labelled(link.walk) if link.walk else None, where),
                description=f"piecewise '{name}' link '{link.name}': every breakpoint the curve runs through needs a "
                f"row in '{link.values}' at every row of the link. A missing row does not shorten "
                f'the curve. {rewrite}',
            )
    return assumed


def through(text: str | None, link: Link, curve: Piecewise) -> str | None:
    """*text*, a where of *curve*, as *link*'s row reads it: through the link's dimension table where the row reads it so.

    The where is read over the dims it tests, the breakpoint dim aside.
    """
    if text is None or not link.reads:
        return text
    return _walk_where(text, frozenset(curve.where.dims if curve.where is not None else ()) - {curve.along}, link)


def _walk_where(text: str, dims: Iterable[str], link: Link | None) -> str:
    """*text*, over *dims*, as *link*'s row reads it: through its dimension table where the walk drops one of *dims*.

    The read names the columns over *dims* alone, since ``at`` joins on every
    column it names.
    """
    if link is None or link.walk is None or not set(dims) & set(link.walk.dropped_dims):
        return text
    walk = link.walk
    read = [role for role in walk.dropped if walk.dim(role) in set(dims)]
    by = link.by if read == list(walk.dropped) else f'{walk.name}[{", ".join(read)}]'
    return f'at({text}, by={by})'


def _on_walk(text: str | None, link: Link, curve: Piecewise) -> str | None:
    """*text* as *link*'s row reads it, admitted only where the mapping it walks gives a label.

    Where a ``missing: absent`` mapping gives none, the walked read is absent,
    and the row would pin the link to an empty sum.
    """
    if link.walk is None or link.reads or (found := labelled(link.walk)) is None:
        return through(text, link, curve)
    return _all_of(found, text)


def _back(parameter: str, over: str, offset: int) -> str:
    """*parameter* read *offset* breakpoints back with ``edge=0``, the invented zero kept out by the mask beside it."""
    return f'shift({parameter}, along={over}, offset={offset}, edge=0)'


def _curvature_rows(
    name: str,
    curve: Piecewise,
    x: str,
    y: str,
    curvature: Curvature,
    *,
    mask: str | None,
    frame: str | None,
    exists: str | None,
) -> AssumptionSpec:
    """The curve bends the way *curvature* says, as a comparison of the two slopes at each breakpoint.

    The slopes are compared as a cross product, so nothing divides by a run.
    ``either`` counts the bends each way and asks that one direction has none.
    """
    d = curve.along
    rise, run = f'({y} - {_back(y, d, 1)})', f'({x} - {_back(x, d, 1)})'
    next_rise, next_run = f'({_back(y, d, -1)} - {y})', f'({_back(x, d, -1)} - {x})'
    bend = f'{rise} * {next_run} {{}} {next_rise} * {run}'
    interior = _present(d, mask, 1, -1)
    shape = 'a single bend' if curvature == 'either' else f'a {curvature} curve'
    description = (
        f"piecewise '{name}': method: {curve.method} is exact only for {shape}, and '{y}' over '{x}' along "
        f"'{d}' is not one, so the answer is wrong rather than loose. Use method: adjacency "
        f'or sos2, which take a curve of any shape.'
    )
    if curvature == 'either':
        up, down = bend.format('>'), bend.format('<')
        return AssumptionSpec(
            holds=f'count({up} AND {interior}, over={d}) == 0 OR count({down} AND {interior}, over={d}) == 0',
            where=exists,
            description=description,
        )
    return AssumptionSpec(
        holds=bend.format('<=' if curvature == 'convex' else '>='),
        where=_all_of(frame, interior),
        description=description,
    )


# ---------------------------------------------------------------------------
# the names an entry writes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Emitted:
    """Every name one entry's expansion may write, reserved whichever method writes it; ``set`` holds what [`emit`][] writes."""

    name: str
    lam: str
    convexity: str
    set: EmittedSet
    chord: str
    domain_lo: str
    domain_hi: str
    delta: str
    order: str
    delta_bound: str
    fill_order: str
    binary_order: str
    active_bound: str
    links: tuple[str, ...]
    assumptions: tuple[str, ...]

    @classmethod
    def of(cls, name: str, curve: Piecewise) -> Emitted:
        """The names entry *name* writes, a link's row named after the link."""
        return cls(
            name,
            f'{name}_lam',
            f'{name}_convexity',
            EmittedSet.of(name, 2),
            f'{name}_chord',
            f'{name}_domain_lo',
            f'{name}_domain_hi',
            f'{name}_delta',
            f'{name}_order',
            f'{name}_delta_bound',
            f'{name}_fill_order',
            f'{name}_binary_order',
            f'{name}_active_bound',
            tuple(f'{name}_{link.name}' for link in curve.links),
            (
                *(f'{name}_{what}' for what in ('complete', 'increasing', 'curvature', 'breakpoints', 'contiguous')),
                *(f'{name}_{link.name}_complete' for link in curve.links if link.walks),
            ),
        )

    @property
    def ungated(self) -> str:
        """The second gate row, where the gate variable does not exist."""
        return self.convexity + _UNGATED

    def written(self, method: PiecewiseMethod, *, gated: bool, ungated: bool, masked: bool) -> tuple[str, ...]:
        """The variables and constraints [`expand`][mathspec.spec.Spec.expand] declares for an entry of *method*, the set included.

        *gated* is whether the entry names an ``activity:``, *ungated* whether
        some curve does not read it, as [`leaves_ungated`][] says, and *masked*
        whether the entry has a ``where:``, under which the set writes
        ``segment_ending``.
        """
        if method == 'lp':
            return (self.chord, self.domain_lo, self.domain_hi)
        if method == 'incremental':
            links = (*self.links, *(row + _UNGATED for row in self.links)) if ungated else self.links
            order = (self.delta_bound, self.fill_order, self.binary_order)
            return (self.delta, self.order, *order, *((self.active_bound,) if gated else ()), *links)
        convexity = (self.convexity, self.ungated) if ungated else (self.convexity,)
        restriction = (self.set.segment, self.set.at_most_one, self.set.link) if method in ('sos2', 'adjacency') else ()
        ending = (self.set.segment_ending, self.set.segment_ending_from, self.set.segment_ending_through)
        return (self.lam, *convexity, *self.links, *restriction, *(ending if restriction and masked else ()))

    @property
    def rows(self) -> tuple[str, ...]:
        """Every constraint the entry writes for itself, its link rows aside."""
        return (
            self.convexity,
            self.ungated,
            self.set.at_most_one,
            self.set.link,
            self.set.below,
            self.set.segment_ending_from,
            self.set.segment_ending_through,
            self.chord,
            self.domain_lo,
            self.domain_hi,
            self.delta_bound,
            self.fill_order,
            self.binary_order,
            self.active_bound,
            *(row + _UNGATED for row in self.links),
        )

    @property
    def reused(self) -> tuple[str, ...]:
        """Each link row whose name the entry's own rows, variables or assumptions already take."""
        own = {
            self.lam,
            self.set.segment,
            self.set.segment_ending,
            self.delta,
            self.order,
            *self.rows,
            *self.assumptions,
        }
        return tuple(row for row in self.links if row in own)

    @property
    def by_kind(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Each name by the kind of declaration it would collide with."""
        return (
            ('variable', (self.lam, self.set.segment, self.set.segment_ending, self.delta, self.order)),
            ('constraint', (*self.rows, *self.links)),
            ('sos', (self.name,)),
            ('assumption', self.assumptions),
        )


def leaves_ungated(gate: VariableSpec | Variable, walk: JoinColumns | None = None) -> bool:
    """Whether a curve gated by *gate*, read through *walk* if any, can run ungated, which takes a second row.

    A masked gate is absent off its mask unless ``missing: 0`` reads it as 0,
    and a ``missing: absent`` mapping may give a curve no label at all.
    """
    absent = walk is not None and walk.table.missing_at(walk.dropped) == 'absent'
    return absent or (gate.where is not None and gate.missing != 0)


def gate_of(text: str) -> str | None:
    """The variable an ``activity:`` names, bare or as ``at(<name>, by=...)``, or ``None``."""
    try:
        node = parse(text)
    except SchemaError:
        return None
    match node:
        case NameNode(name):
            return name
        case FunctionCallNode('at', (NameNode(name),), kwargs) if set(kwargs) == {'by'}:
            return name
        case _:
            return None


def gate_text(text: str, gate: VariableSpec | Variable, read: Expression) -> tuple[str, str | None]:
    """The gate as a curve reads it, and the where a curve reads it under, or ``None`` where every curve does.

    *text* is the ``activity:`` the file wrote, and *read* what it resolved to.
    Where a curve can run ungated, the where is where the gate and the label exist.
    """
    walk = read.columns if isinstance(read, Join) else None
    if not leaves_ungated(gate, walk):
        return text, None
    return text, text if walk is None or gate.missing != 0 else labelled(walk)


# ---------------------------------------------------------------------------
# the entry as lowering types it
# ---------------------------------------------------------------------------


def resolve_links(name: str, pw: PiecewiseSpec, ns: Namespace, errors: list[str]) -> tuple[Expression, ...] | None:
    """Block *name*'s link expressions typed, in link order, or ``None`` once one failed, its refusal appended.

    A link is read affinely, so it is held to degree 1 where it is read.
    """
    links = [
        resolve_expression_text(link.expression, ns, f"piecewise '{name}' link '{key}'", errors, ceiling=1)
        for key, link in pw.links.items()
    ]
    if any(link is None for link in links):
        return None
    return tuple(link for link in links if link is not None)


def resolve_walks(name: str, pw: PiecewiseSpec, ns: Namespace, errors: list[str]) -> dict[str, JoinColumns] | None:
    """Entry *name*'s walks by link key, each read as ``at(..., by=)`` reads its dimension table, or ``None`` once one failed.

    A walked row is written as ``at(<entry>_lam, by=…)``, so a walk is held to
    that call's rules and refused on the link the file wrote.
    """
    walks: dict[str, JoinColumns] = {}
    failed = False
    weights = frozenset((*pw.dims, pw.along))
    for key, link in pw.links.items():
        if link.by is None:
            continue
        resolver = ExpressionResolver(ns, f"piecewise '{name}' link '{key}'", errors)
        columns = walked_columns(link.by, resolver)
        if columns is not None and resolver.spreads(columns, weights):
            failed = True
            resolver.refuse_dims(
                f"{resolver.context}: by: {link.by} names members of '{columns.table}', and the curve is over "
                f"'{columns.table}'. Leave by: out, and read the expression at each tuple: "
                f'at(<expression>, by={link.by}).'
            )
        elif columns is None or (walk := resolver.lookup(columns, weights)) is None:
            failed = True
        else:
            walks[key] = walk
    return None if failed else walks


def walked_columns(by: str, resolver: ExpressionResolver) -> ColumnsNode | None:
    """A ``by:`` key as ``at(..., by=)`` reads it, or ``None`` with its refusal appended to *resolver*'s errors.

    The expansion pastes *by* into an ``at`` as text, so anything but
    ``dimension[column, ...]`` is refused first.
    """
    if (columns := columns_of(by)) is None:
        resolver.errors.append(
            f'{resolver.context}: by: {by!r} is not a dimension with its columns in brackets. Write '
            f'by: <dimension>[<column>], as in at(..., by=).'
        )
        return None
    return resolver.columns_ref(columns, 'at', 'by')


def resolve_gate(
    name: str, pw: PiecewiseSpec, variables: Mapping[str, Variable], ns: Namespace, errors: list[str]
) -> Gate | None:
    """Entry *name*'s gate typed as the expression the file wrote, or ``None`` once it failed."""
    assert pw.activity is not None
    variable = gate_of(pw.activity)
    assert variable is not None, 'reference_errors refuses a gate of any other shape'
    declared = variables[variable]
    context = f"piecewise '{name}' activity"
    if (read := resolve_expression_text(pw.activity, ns, context, errors, ceiling=1)) is None:
        return None
    _, exists_text = gate_text(pw.activity, declared, read)
    if exists_text is None:
        return Gate(variable, read)
    if not isinstance(read, Join):
        return Gate(variable, read, declared.where)
    exists = mask_of(resolve_condition_text(exists_text, ns, context, errors, frame=read.dims))
    return None if exists is None else Gate(variable, read, exists)


def lp_domain_refusal(name: str, pw: PiecewiseSpec, links: tuple[Expression, ...]) -> str | None:
    """The refusal for a ``method: lp`` curve whose x-link carries no variable, whose domain rows would decide nothing, or ``None``."""
    x = pw.curve[0]
    i, key = next((i, key) for i, (key, link) in enumerate(pw.links.items()) if link is x)
    if carries_variable(links[i]):
        return None
    return (
        f"piecewise '{name}' link '{key}': method: lp bounds the domain with rows on {x.expression!r}, which "
        f'carries no variable. Name a variable in the link, or use method: convex, sos2 or adjacency.'
    )


def declaration_of(
    name: str,
    pw: PiecewiseSpec,
    links: tuple[Expression, ...],
    walks: dict[str, JoinColumns],
    where: Mask | None,
    gate: Gate | None,
    spec: Spec,
) -> Piecewise:
    """Entry *name* as the program carries it, with *links*, *walks*, *where* and *gate* typed, every fit rule decided.

    Each link's row is ``dims:``, or its refinement through the link's walk; its
    expression carries exactly that row, and its values, the ``where:`` and the
    gate stay inside the row and the breakpoint dim. Decided on the link the
    file wrote, not on rows naming ``<entry>_lam``. A walked link's row reads the
    ``where:`` through its dimension table where the mask carries a dim the walk drops.

    Raises:
        DimensionError: A walk that does not fit ``dims:``, a link that does
            not fit its row, or a where or a gate outside ``dims:``.
    """
    ctx = f"piecewise '{name}'"
    rows = {key: _row(f"{ctx} link '{key}'", pw, walks.get(key)) for key in pw.links}
    _check_links(spec, ctx, pw, links, rows)
    _check_where(ctx, pw, where, gate, walks)
    carried = frozenset(where.dims if where is not None else ()) - {pw.along}
    typed = tuple(
        Link(
            key,
            node,
            link.values,
            rows[key],
            link.sign,
            link.by,
            walks.get(key),
            (walk := walks.get(key)) is not None and bool(frozenset(walk.dropped_dims) & carried),
        )
        for node, (key, link) in zip(links, pw.links.items(), strict=True)
    )
    return Piecewise(pw.along, typed, pw.method, tuple(pw.dims), where, activity=gate, description=pw.description)


def _row(ctx: str, entry: PiecewiseSpec, walk: JoinColumns | None) -> tuple[str, ...]:
    """The dims one link's row is built over: ``dims:``, the dims a walk adds standing where the dropped ones did.

    A walk reads the curve's weights, which are over ``dims:`` and the breakpoint
    dim, at dims of ``dims:``. Any other ``at`` reads no curve, one curve twice,
    or a curve per breakpoint, and is refused.
    """
    if walk is None:
        return tuple(entry.dims)
    dropped, added = set(walk.dropped_dims), set(walk.added_dims)
    if entry.along in dropped:
        raise DimensionError(
            f"{ctx}: by: {walk.name} looks the curve up at '{entry.along}', the breakpoint dimension, and the row "
            f'of a link uses every breakpoint of its curve. Name a column over one of {list(entry.dims)}.'
        )
    if missing := sorted(dropped - set(entry.dims)):
        raise DimensionError(
            f'{ctx}: by: {walk.name} looks the curve up at {missing}, which is not in dims: {list(entry.dims)}. Name a '
            f'column over one of {list(entry.dims)}, or add {missing} to dims:.'
        )
    if not added:
        raise DimensionError(
            f'{ctx}: by: {walk.name} adds no dimension, because its key {sorted(walk.grouped_dims)} is already '
            f'in dims:. Drop the key from dims:, so that the walk adds it.'
        )
    if framed := sorted(added & {*entry.dims, entry.along}):
        raise DimensionError(
            f'{ctx}: by: {walk.name} adds {framed}, which the curve is already over. Walk through a mapping '
            f'whose subject is a dimension outside dims: and along:.'
        )
    refined: list[str] = []
    for d in entry.dims:
        for kept in sorted(added) if d in dropped else [d]:
            if kept not in refined:
                refined.append(kept)
    return tuple(refined)


def _check_links(
    spec: Spec, ctx: str, entry: PiecewiseSpec, links: tuple[Expression, ...], rows: dict[str, tuple[str, ...]]
) -> None:
    """Each link expression carries exactly its row's frame, as a constraint's ``dims:`` holds it to; then each values parameter varies along its own link's row and the breakpoint dim, and nothing else.

    A stray dim multiplies the rows, and a missing one pins the expression to one
    point along a dimension the curve varies over, so both are refused.
    """
    for node, (key, own) in zip(links, rows.items(), strict=True):
        found = frozenset(node.dims)
        if entry.along in found:
            raise DimensionError(
                f"{ctx}: link '{key}' expression is over the breakpoint dimension '{entry.along}', which only its "
                f'values parameter is over. Sum the expression over {entry.along!r}, or index it by another dimension.'
            )
        if stray := sorted(found - set(own)):
            raise DimensionError(
                f"{ctx}: link '{key}' expression is over {stray}, and its row {list(own)} is not, so every "
                f'coordinate of {stray} would share one curve. Add {stray} to dims:, sum it out, or look the curve '
                f'up through a mapping with by: <subject>[<mapping>].'
            )
        if added := sorted(set(own) - found - set(entry.dims)):
            by = entry.links[key].by
            raise DimensionError(
                f"{ctx}: link '{key}' expression is not over {added}, which by: {by} adds to its row {list(own)}, "
                f'so one value of the expression would lie on every curve along {added} at once. Write an '
                f'expression over {added}, or walk through a mapping whose subject leaves out {added}.'
            )
        if missing := sorted(set(own) - found):
            raise DimensionError(
                f"{ctx}: link '{key}' expression is not over {missing}, and its row {list(own)} is, so one value "
                f'of the expression would lie on every curve along {missing} at once. Drop {missing} from dims:, '
                f'or write an expression over {missing}.'
            )
    for (key, link), own in zip(entry.links.items(), rows.values(), strict=True):
        if stray := [d for d in spec.parameters[link.values].dims if d != entry.along and d not in own]:
            rewrite = (
                f"Drop {stray} from '{link.values}', or add {stray} to dims:."
                if link.by is None
                else f"by: {link.by} sets that row, so declare '{link.values}' over dimensions of {list(own)} and "
                f"'{entry.along}'."
            )
            raise DimensionError(
                f"{ctx}: link '{key}' values parameter '{link.values}' is over {stray}, and its row {list(own)} "
                f'is not, so a row of the link would have no single curve. {rewrite}'
            )


def _check_where(
    ctx: str, entry: PiecewiseSpec, where: Mask | None, gate: Gate | None, walks: dict[str, JoinColumns]
) -> None:
    """An entry's ``where:`` tests ``dims:`` and the breakpoint dim, and nothing else; raggedness is the curve's."""
    dims = where.dims if where is not None else ()
    stray = sorted(set(dims) - set(entry.dims) - {entry.along})
    for key, walk in walks.items():
        if into := [d for d in stray if d in walk.added_dims]:
            raise DimensionError(
                f"{ctx}: where {entry.where!r} tests {into}, which link '{key}' adds through the mapping it walks. A "
                f'where: sets which curves exist, one per coordinate of dims: {list(entry.dims)}, and only the rows of '
                f'the link are over {into}. Test {list(entry.dims)} in the where:, or declare a where: over {into} on '
                f'the variable of the link, so that its rows are absent.'
            )
    if stray:
        raise DimensionError(
            f'{ctx}: where {entry.where!r} tests {stray}, which is not in dims: {list(entry.dims)}. A where: sets '
            f'which curves exist, and cannot add coordinates. Add {stray} to dims:, or drop it from the where:.'
        )
    if gate is not None:
        _check_gate(ctx, entry, gate, walks)


def _check_gate(ctx: str, entry: PiecewiseSpec, gate: Gate, walks: dict[str, JoinColumns]) -> None:
    """An entry's gate, once looked up, is over dims of ``dims:``, and nothing else."""
    if not (stray := sorted(set(gate.read.dims) - set(entry.dims))):
        return
    unlistable = {entry.along, *(d for walk in walks.values() for d in walk.added_dims)}
    listable = not unlistable & set(stray)
    if entry.activity != gate.variable:
        found = f'over {stray} after the lookup'
        rewrite = 'Look it up through a mapping that leaves it over dims:' + (
            f', or add {stray} to dims:.' if listable else '.'
        )
    else:
        found = f'over {stray}'
        rewrite = (f'Add {stray} to dims:, or gate' if listable else 'Gate') + (
            f' with a variable over dims:, or read the gate through a mapping with '
            f'activity: at({gate.variable}, by=<subject>[<mapping>]).'
        )
    raise DimensionError(
        f"{ctx}: activity '{gate.variable}' is {found}, which is not in dims: {list(entry.dims)}. The gate switches "
        f'the curve of one coordinate of dims:. {rewrite}'
    )


# ---------------------------------------------------------------------------
# the rows an entry writes
# ---------------------------------------------------------------------------


class _Expansion:
    """One ``piecewise:`` entry, written out into the raw spec: every rule was decided at load, so what is left is writing."""

    def __init__(self, spec: Spec, raw: dict[str, object], name: str, pw: PiecewiseSpec, curve: Piecewise) -> None:
        self.spec = spec
        self.raw = raw
        self.name = name
        self.pw = pw
        self.curve = curve
        self.emitted = Emitted.of(name, curve)
        self.frame = list(curve.frame)
        self.mask, self.frame_mask, self.exists = _masks(pw.where, pw.along, ragged=curve.ragged)

    def expand(self) -> None:
        """Write the entry's declarations into the raw spec, what the method assumes of the numbers as language."""
        if self.pw.method == 'lp':
            self._segment_lines()
        elif self.pw.method == 'incremental':
            self._increments()
        else:
            self._weights()
        assumptions = section(self.raw, 'assumptions')
        for name, assumed in assumptions_of(self.name, self.curve, self.pw.where, self.spec).items():
            assumptions[name] = assumed.model_dump()

    # -- emitters ----------------------------------------------------------

    def _constraint(self, name: str, dims: Iterable[str], expression: str, where: str | None = None) -> None:
        section(self.raw, 'constraints')[name] = {
            'dims': list(dims),
            **({'where': where} if where else {}),
            'expression': expression,
        }

    def _weights(self) -> None:
        """The convex-combination form: weights, their convexity, a row per link, and the method's restriction.

        A link reads the weights by name, or through the dimension table that refines its frame.
        """
        pw, emitted, d = self.pw, self.emitted, self.pw.along
        section(self.raw, 'variables')[emitted.lam] = {
            'dims': [*self.frame, d],
            **({'where': pw.where} if pw.where else {}),
            'bounds': {'lower': 0.0, 'upper': 1.0},
            'description': 'convex-combination weight on a breakpoint',
        }
        for suffix, where, gate in self._gate_rows():
            self._constraint(
                emitted.convexity + suffix,
                self.frame,
                f'sum({emitted.lam}, over={d}) == {"1" if gate is None else f"({gate})"}',
                _all_of(self.exists, where),
            )
        for cname, written, link in zip(emitted.links, pw.links.values(), self.curve.links, strict=True):
            weights = f'at({emitted.lam}, by={link.by})'
            self._constraint(
                cname,
                link.dims,
                f'({written.expression}) {link.sign} sum({weights if link.walks else emitted.lam} * {link.values}, over={d})',
                _on_walk(self.exists, link, self.curve),
            )
        if pw.method in ('sos2', 'adjacency'):
            section(self.raw, 'sos')[self.name] = {'variable': emitted.lam, 'along': d, 'type': 2}

    def _increments(self) -> None:
        """The incremental form: a fill fraction per segment, filled in order, and a row per link.

        ``linopy``'s ``_add_incremental`` under its names. ``delta`` sits at a
        segment's lower breakpoint; each link is its first value, times the gate,
        plus every filled rise. A gate that does not exist everywhere splits each
        link row in two.
        """
        pw, emitted, d = self.pw, self.emitted, self.pw.along
        dims = [*self.frame, d]
        pieces = _all_of(self.frame_mask, _present(d, self.mask, -1))
        variables = section(self.raw, 'variables')
        variables[emitted.delta] = {
            'dims': dims,
            'where': pieces,
            'bounds': {'lower': 0.0, 'upper': 1.0},
            'description': 'the filled fraction of a segment',
        }
        variables[emitted.order] = {
            'dims': dims,
            'where': pieces,
            'domain': 'binary',
            'description': '1 where a segment may be filled, which the one before it must be first',
        }
        self._constraint(emitted.delta_bound, dims, f'{emitted.delta} <= {emitted.order}')
        self._constraint(emitted.fill_order, dims, f'{emitted.delta} <= shift({emitted.delta}, along={d}, offset=1)')
        self._constraint(emitted.binary_order, dims, f'{emitted.order} <= shift({emitted.delta}, along={d}, offset=1)')
        if (gate := self._gate_rows()[0][2]) is not None:
            self._constraint(emitted.active_bound, dims, f'{emitted.delta} <= {gate}')
        first = _all_of(self.frame_mask, _edge(d, self.mask, 'first'))
        for cname, written, link in zip(emitted.links, pw.links.values(), self.curve.links, strict=True):
            filled = f'sum({_walk_where(emitted.delta, self.frame, link)} * ({_back(link.values, d, -1)} - {link.values}), over={d})'
            for suffix, where, gate in self._gate_rows(link):
                start = link.values if gate is None else f'{link.values} * ({gate})'
                self._constraint(
                    cname + suffix,
                    [*link.dims, d],
                    f'({written.expression}) {link.sign} {start} + {filled}',
                    _all_of(_on_walk(first, link, self.curve), where),
                )

    def _gate_rows(self, link: Link | None = None) -> tuple[tuple[str, str | None, str | None], ...]:
        """What the weights sum to, as ``(name suffix, where, gate)``, the gate ``None`` where they sum to 1.

        Two rows where the gate does not exist everywhere: there the entry is
        ungated, and one row would be no row, since absence does not spread out of
        a reduction (#1158). ``missing: 0`` pins the curve off there in one row.
        *link* reads the gate and its where as its row does.
        """
        gate, activity = self.curve.activity, self.pw.activity
        if gate is None or activity is None:
            return (('', None, None),)
        read, exists = gate_text(activity, self.spec.variables[gate.variable], gate.read)
        read = _walk_where(read, gate.read.dims, link)
        if exists is None:
            return (('', None, read),)
        assert gate.exists is not None
        exists = _walk_where(exists, gate.exists.dims if isinstance(gate.read, Join) else gate.read.dims, link)
        return (('', exists, read), (_UNGATED, f'NOT {_operand(exists)}', None))

    def _on_a_row(self, values: str) -> str | None:
        """*values* as a guard where a missing row of it may read as a number, so a run divided by never reads one.

        A missing row read as ``0`` would make the run ``0``, and the divisor
        is refused at load where nothing in the row's ``where`` rules that out.
        Every reading of a ``missing: by:`` counts, so one label read as a
        number is enough for the guard. The curve's ``_complete`` assumption
        already asks for every row, so the guard leaves the rows of a complete
        curve as they were.
        """
        readings = self.spec.parameters[values].readings
        return values if any(not isinstance(r, str) for r in readings) else None

    def _on_a_row(self, values: str) -> str | None:
        """*values* as a guard where a missing row of it may read as a number, so a run divided by never reads one.

        A missing row read as ``0`` would make the run ``0``, and the divisor
        is refused at load where nothing in the row's ``where`` rules that out.
        Every reading of a ``missing: by:`` counts, so one label read as a
        number is enough for the guard. The curve's ``_complete`` assumption
        already asks for every row, so the guard leaves the rows of a complete
        curve as they were.
        """
        readings = self.spec.parameters[values].readings
        return values if any(not isinstance(r, str) for r in readings) else None

    def _segment_lines(self) -> None:
        """The segment-line form: a row per segment, and the two domain rows.

        The chord sits at the later breakpoint, so the first has none, and its
        ``where:`` and ``edge=0`` travel together. The bounded expression stands
        alone at coefficient 1, as in ``linopy``'s ``_chord``, so the row's dual is
        the share of that expression's price the segment carries; the run it
        divides by is not 0 where the row stands, since the breakpoints strictly
        increase. The domain rows are ``linopy``'s ``_add_lp``. A where over the
        frame alone is conjoined onto each row.
        """
        pw, emitted, d = self.pw, self.emitted, self.pw.along
        x_link, y_link = pw.curve
        mask, frame = self.mask, self.frame_mask
        dims = (*self.frame, d)
        run = f'({x_link.values} - {_back(x_link.values, d, 1)})'
        rise = f'({y_link.values} - {_back(y_link.values, d, 1)})'
        self._constraint(
            emitted.chord,
            dims,
            f'({y_link.expression}) {y_link.sign} {rise} / {run} * (({x_link.expression}) - {x_link.values}) + {y_link.values}',
            _all_of(frame, _present(d, mask, 1), self._on_a_row(x_link.values)),
        )
        for cname, sense, end in ((emitted.domain_lo, '>=', 'first'), (emitted.domain_hi, '<=', 'last')):
            self._constraint(
                cname, dims, f'({x_link.expression}) {sense} {x_link.values}', _all_of(frame, _edge(d, mask, end))
            )


def refused_under_where(program: Program, spec: Spec) -> Iterator[str]:
    """A refusal for each values parameter of a curve with a ragged ``where:`` that reads a missing row as ``refused``."""
    for entry_name, curve in program.piecewise.items():
        if not curve.ragged:
            continue
        for name in dict.fromkeys(link.values for link in curve.links):
            if 'refused' not in spec.parameters[name].readings:
                continue
            missing = spec.parameters[name].missing
            curve_text = (
                f"it is a values parameter of piecewise '{entry_name}' under where: "
                f"'{spec.piecewise[entry_name].where}', which sets where each curve ends."
            )
            if not isinstance(missing, MissingBySpec):
                yield (
                    f"parameter '{name}' is refused where a row is missing, and {curve_text} "
                    f'Declare missing: absent, or a value of its dtype.'
                )
                continue
            keys = missing.keys_reading('refused')
            which = 'that key' if len(keys) == 1 else 'each of them'
            yield (
                f"parameter '{name}' reads a missing row as refused under {' and '.join(keys)}, and {curve_text} "
                f'Write absent, or a value of its dtype, under {which}.'
            )


def expand_piecewise(spec: Spec) -> Spec:
    """*spec* with every ``piecewise:`` entry written out, *spec* itself where it declares none.

    The set a ``method: adjacency`` entry states is written out too, so the
    result carries no set of its own. Each entry's rows are read off the
    program *spec* lowered to.
    """
    if not spec.piecewise:
        return spec
    program = spec.program
    raw = spec.model_dump()
    raw.setdefault('variables', {})
    raw.setdefault('constraints', {})
    for name, pw in spec.piecewise.items():
        _Expansion(spec, raw, name, pw, program.piecewise[name]).expand()
    raw['piecewise'].clear()
    for name, pw in spec.piecewise.items():
        if pw.method == 'adjacency':
            emit(raw, name)
    return Spec.model_validate(raw)


# ---------------------------------------------------------------------------
# sos: entries
# ---------------------------------------------------------------------------


Coefficient = float | str
Coefficients = tuple[Coefficient | None, Coefficient | None]


def coefficients(domain: str, lower: Coefficient | None, upper: Coefficient | None) -> Coefficients:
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
class EmittedSet:
    """Every name one set's expansion writes, spelled once for the emitter and the collision check.

    The linking row is named after what it says, which the two types do not
    share: type 2 admits an element in either half of one segment, and type 1
    admits it alone. ``below`` is the same row from underneath, written only
    where the element may be nonzero below zero, and ``bounds_complete`` is the
    assumption, written only where a bound may have no value. ``segment_ending``
    and its two rows are written only for type 2 over a variable with a
    ``where:``, where an element's neighbour is the element before it that
    exists.
    """

    segment: str
    at_most_one: str
    link: str
    bounds_complete: str
    segment_ending: str

    @classmethod
    def of(cls, name: str, sos_type: SosType) -> EmittedSet:
        """The names set *name* of *sos_type* writes."""
        admits = 'adjacency' if sos_type == 2 else 'nonzero'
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
        for assumed_name, assumed in set_assumptions_of(name, spec, program.variables[entry.variable]).items():
            section(raw, 'assumptions')[assumed_name] = assumed.model_dump()
    return Spec.model_validate(raw)


def emit(raw: dict[str, object], name: str) -> None:
    """Write what the set *name* states as entries of *raw*, and drop the entry.

    Args:
        raw: A spec as data, mid-expansion, declaring the set and the variable
            it runs over.
        name: Which set to lower.
    """
    entry = SosSpec.model_validate(section(raw, 'sos').pop(name))
    variable, over = entry.variable, entry.along
    declared = VariableSpec.model_validate(section(raw, 'variables')[variable])
    dims = list(declared.dims)
    emitted = EmittedSet.of(name, entry.type)

    section(raw, 'variables')[emitted.segment] = {
        'dims': dims,
        **({'where': declared.where} if declared.where else {}),
        'domain': 'binary',
        'description': _SEGMENTS[entry.type],
    }
    constraints = section(raw, 'constraints')
    if entry.type == 1:
        admitted = emitted.segment
    elif declared.where:
        admitted = f'{emitted.segment} + {emitted.segment_ending}'
        _segment_ending(raw, emitted, variable, over, dims)
    else:
        admitted = f'sum_back({emitted.segment}, along={over}, window=2)'
    constraints[emitted.at_most_one] = {
        'dims': [d for d in dims if d != over],
        'expression': f'sum({emitted.segment}, over={over}) <= 1',
    }
    below, above = _coefficients(declared)
    constraints[emitted.link] = {'dims': dims, 'expression': f'{variable} <= {_scaled(above, admitted)}'}
    if below != 0.0:
        constraints[emitted.below] = {'dims': dims, 'expression': f'{variable} >= {_scaled(below, admitted)}'}


def _segment_ending(raw: dict[str, object], emitted: EmittedSet, variable: str, over: str, dims: list[str]) -> None:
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


def set_assumptions_of(name: str, spec: Spec, lowered: Variable) -> dict[str, AssumptionSpec]:
    """What set *name* of *spec* assumes of the bounds it links its elements through, by the name a refusal quotes.

    *lowered* is the set's variable as lowered, which carries each bound as
    the expression it reads. The linking row multiplies an element's binary
    by its bound, so where the data gives a bound no value the row is
    absent, and nothing holds an unpicked element at zero. Only the data
    says where that happens, so the set states the condition and the tool
    that attaches the data checks it. A bound that has a value at every
    coordinate, a number or a parameter that refuses or fills a missing row,
    needs none: the condition would hold everywhere. A ``given:`` parameter
    needs none here either: the file that declares it states its ``missing:``,
    and the spec they compose into derives the assumption. The variable's own
    ``where:`` is the assumption's, so an element that does not exist needs no
    bound. A ``where:`` that reads a variable is decided by the solve, not the
    data, so the set assumes nothing there. A spec that still declares the set
    derives the same text at load, so the data is held to what the expansion
    needs on either side of [`Spec.expand`][mathspec.spec.Spec.expand].
    """
    variable = spec.sos[name].variable
    declared = spec.variables[variable]
    partial = {
        parameter
        for parameter, entry in spec.parameters.items()
        if entry.where is not None or 'absent' in entry.readings
    }
    sides = ((declared.bounds.upper, lowered.upper), (declared.bounds.lower, lowered.lower))
    conditions = {
        text: needed
        for text, bound in sides
        if isinstance(text, str) and bound is not None and (needed := list(_where_defined(text, bound, partial)))
    }
    if not conditions or (lowered.where is not None and _reads_a_variable(lowered.where.names_read, spec)):
        return {}
    quoted = ' and '.join(f"'{text}'" for text in conditions)
    return {
        EmittedSet.of(name, spec.sos[name].type).bounds_complete: AssumptionSpec(
            holds=' AND '.join(dict.fromkeys(c for needed in conditions.values() for c in needed)),
            where=declared.where,
            description=f"sos '{name}': each element of '{variable}' is linked to its binary through {quoted}, "
            'and where that has no value the set does not hold the element at zero. Attach a row at every '
            f"element, or leave the element out with a where: on '{variable}'.",
        )
    }


def _reads_a_variable(names: Collection[str], spec: Spec) -> bool:
    """Whether *names* include a variable *spec* declares or lists under ``given:``."""
    return any(name in spec.variables or name in spec.given.variables for name in names)


def _where_defined(text: str, bound: Expression, partial: Collection[str]) -> Iterator[str]:
    """The conditions true where *bound*, written *text*, has a value, each one only where the data may give none.

    Only a parameter in *partial* may lack a row. A lookup with a fill has a
    value everywhere and needs no condition. A lookup through a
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
    if isinstance(read, ParameterReference) and read.name in partial:
        yield text


def _scaled(factor: Coefficient, admitted: str) -> str:
    """The binaries an element is admitted by, times *factor*.

    A coefficient of 1 is left out. It is the common one — a weight and a binary
    are both bounded by 1 — and ``x <= 1 * (segment)`` is a factor every reader of
    the row has to work out means nothing.
    """
    return f'({admitted})' if factor == 1.0 else f'{factor} * ({admitted})'


def _coefficients(declared: VariableSpec) -> tuple[Coefficient, Coefficient]:
    """The two coefficients as an expression writes them, read off the variable's declaration."""
    below, above = coefficients(declared.domain, declared.bounds.lower, declared.bounds.upper)
    assert below is not None and above is not None, 'a set with a side left open is refused at load'
    return below, above


def section(raw: dict[str, object], name: str) -> dict[str, object]:
    """The *name* section of the raw spec, created empty where the file declares none."""
    section = raw.setdefault(name, {})
    assert isinstance(section, dict), f'{name}: is a mapping in a validated spec'
    return section

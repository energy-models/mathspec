# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Name resolution — the pass that reads the syntax tree into the program vocabulary.

The grammars emit bare names and calls; resolution builds the
[`mathspec.program`][] node each stands for, so every pass after — the dim
rules, the degree rules, the typesetter, lowering — reads one vocabulary. This
module holds the [`Namespace`][] a resolution reads names from and the doors
lowering calls, one per kind of text; the walks are
[`ExpressionResolver`][] for arithmetic and
[`ConditionResolver`][] for a condition. The rules
live in the language reference.
"""

from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING, Literal, cast, get_args

from mathspec._condition_resolver import ConditionResolver
from mathspec._dimensions import fixed_columns, sorted_dims
from mathspec._exclusivity import overlapping
from mathspec._expression_resolver import ExpressionResolver, check_expression
from mathspec._frozen import Frozen
from mathspec._grammar import NO_INFINITY, parse
from mathspec._messages import case_context, prefixed
from mathspec._syntax import AndNode, ComparisonNode, NameNode, NotNode, OrNode, nodes
from mathspec.errors import DimensionError, LanguageError, SchemaError
from mathspec.program import (
    BooleanLiteral,
    Cases,
    Condition,
    ConditionReference,
    ConstraintSense,
    DimensionTable,
    Expression,
    ExpressionReference,
    Mask,
    Region,
    variables_of,
)
from mathspec.spec import MissingBySpec

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from mathspec._exclusivity import Default
    from mathspec._syntax import ParsedNode
    from mathspec.program import DeclaredDtype
    from mathspec.spec import DimensionSpec, ExpressionSpec, Spec


def labels_of(spec: Spec, name: str) -> DimensionSpec:
    """The declaration that sets the dtype, labels and order of dimension *name*: its own, or that of the one it aliases."""
    declared = spec.dimensions[name]
    return spec.dimensions.get(declared.alias, declared) if declared.alias is not None else declared


def dimension_tables_of(spec: Spec) -> dict[str, DimensionTable]:
    """The dimension table of each dimension with members or mappings, and of each alias and its dimension.

    Keyed by the dimension; its other columns are the
    [`fixed_columns`][mathspec._dimensions.fixed_columns] and its mappings, a
    ``missing: absent`` one [`partial`][mathspec.program.DimensionTable.partial].
    An alias has no mappings of its own, and reads those of its dimension. A
    dimension with members also has the [`flat`][mathspec.program.DimensionTable.flat]
    view, keyed by the members.
    """
    tables: dict[str, DimensionTable] = {}
    for name, d in spec.dimensions.items():
        mappings = spec.mappings.get(d.alias or name, Frozen({}))
        fixed = tuple((c, c) for c in fixed_columns(name, spec))
        if not (fixed or mappings):
            continue
        mapped = tuple(sorted((role, m.dim) for role, m in mappings.items()))
        partial = tuple(sorted(role for role, m in mappings.items() if m.missing == 'absent'))
        flat = DimensionTable((*fixed, *mapped), tuple(m for m, _ in fixed), d.missing, partial) if d.members else None
        values = tuple(sorted((*fixed, *mapped)))
        tables[name] = DimensionTable(((name, name), *values), (name,), partial=partial, flat=flat)
    return tables


class Namespace:
    """The declared names of one spec, by kind — the whole of what a file may name, read once.

    A name has one kind: _validation.py refuses one declared under two sections.
    """

    __slots__ = (
        '_conditions',
        '_loading',
        '_named',
        'bodies',
        'conditions',
        'constraints',
        'defaults',
        'dimension_refusals',
        'dimensions',
        'dtypes',
        'follow_ons',
        'given_conditions',
        'leaf_dims',
        'one_of',
        'parameters',
        'spec',
        'tables',
        'variables',
    )

    def __init__(self, spec: Spec) -> None:
        self.spec = spec
        variables = {**spec.variables, **spec.given.variables, **spec.given.expressions}
        parameters = {**spec.parameters, **spec.given.parameters}
        self.variables = frozenset(variables)
        self.bodies = frozenset(spec.expressions)
        self.conditions = frozenset(spec.conditions)
        self.given_conditions = frozenset(spec.given.conditions)
        self.parameters = frozenset(parameters) | self.given_conditions
        self.dimensions = frozenset(spec.dimensions)
        self.constraints = frozenset({**spec.constraints, **spec.given.constraints})
        self.dtypes: dict[str, DeclaredDtype] = {
            **{p: pd.dtype for p, pd in parameters.items()},
            **{m: cast('DeclaredDtype', 'bool') for m in spec.given.conditions},
            **{d: labels_of(spec, d).dtype for d in spec.dimensions},
        }
        self.one_of: dict[str, tuple[str, ...]] = {
            d: one_of for d in spec.dimensions if (one_of := labels_of(spec, d).one_of) is not None
        }
        self.defaults: dict[str, Default] = {
            p: pd.readings if isinstance(pd.missing, MissingBySpec) else pd.missing
            for p, pd in spec.parameters.items()
            if not isinstance(pd.missing, str) and pd.where is None
        }
        self.tables: dict[str, DimensionTable] = dimension_tables_of(spec)
        self.leaf_dims: dict[str, tuple[str, ...]] = {
            **{p: pd.dims for p, pd in parameters.items()},
            **{m: md.dims for m, md in spec.given.conditions.items()},
            **{v: vd.dims or () for v, vd in variables.items()},
        }
        self._named: dict[str, tuple[ExpressionReference | None, tuple[str, ...]]] = {}
        self._loading: list[str] = []
        self._conditions: dict[tuple[str, frozenset[str]], tuple[ConditionReference | None, tuple[str, ...]]] = {}
        self.dimension_refusals: set[str] = set()
        self.follow_ons: set[str] = set()

    def refused_dims(self, refusal: DimensionError) -> str:
        """*refusal*'s text, recorded as a dim rule's."""
        self.dimension_refusals.add(text := str(refusal))
        return text

    def error(self, errors: list[str]) -> SchemaError | DimensionError:
        """The one error that lists every refusal in *errors*: a ``DimensionError`` where every fault is a dim rule's."""
        faults = [e for e in errors if e not in self.follow_ons]
        if faults and all(e in self.dimension_refusals for e in faults):
            return DimensionError('\n'.join(errors))
        return SchemaError('\n'.join(errors))

    def named(self, name: str, context: str) -> ExpressionReference:
        """The ``expressions:`` entry *name* as the node that stands where its name is written, resolved once.

        Raises:
            SchemaError: The entry reads itself, or does not load.
        """
        if (refusal := self.cycle(name, context)) is not None:
            raise SchemaError(refusal)
        node, _ = self.named_entry(name)
        if node is None:
            msg = f"{context}: named expression '{name}' does not load. Fix the error listed for '{name}' first."
            self.follow_ons.add(msg)
            raise SchemaError(msg)
        return node

    def cycle(self, name: str, context: str, through: Iterable[str] = (), *, noun: str = 'expression') -> str | None:
        """The refusal for reading *name* while it is being resolved, or ``None``; *through* names the macros the read went through."""
        if name not in self._loading:
            return None
        return circular(context, noun, [*self._loading[self._loading.index(name) :], *through, name])

    def condition(self, name: str, context: str, frame: frozenset[str] | None = None) -> ConditionReference:
        """The ``conditions:`` entry *name* as the node that stands where its name is written in an entry over *frame*.

        Resolved once per view, since a named condition reads each dimension table
        in the view the entry that names it does.

        Raises:
            SchemaError: The entry reads itself, or does not load.
        """
        if (refusal := self.cycle(name, context, noun='condition')) is not None:
            raise SchemaError(refusal)
        node, refusals = self.condition_entry(name, frame)
        if node is None:
            if self.condition_entry(name)[0] is not None:
                raise SchemaError(
                    '\n'.join(r.replace(f"Condition '{name}'", f"{context}: condition '{name}'", 1) for r in refusals)
                )
            msg = f"{context}: condition '{name}' does not load. Its refusal is listed with it."
            self.follow_ons.add(msg)
            raise SchemaError(msg)
        return node

    def condition_entry(
        self, name: str, frame: frozenset[str] | None = None
    ) -> tuple[ConditionReference | None, tuple[str, ...]]:
        """The ``conditions:`` entry *name* resolved for an entry over *frame*, or ``None``, with every refusal it earned.

        Resolved once for each set of dimensions with members in *frame*, the only
        dims that change what it reads. A condition decided at load is refused.
        """
        over = frozenset(d for d in frame or () if d in self.tables and self.tables[d].flat is not None)
        if (name, over) not in self._conditions:
            self._loading.append(name)
            errors: list[str] = []
            entry = self.spec.conditions[name]
            context = f"Condition '{name}'"
            node = None
            body = resolve_condition_text(entry.condition, self, context, errors, frame=over)
            if isinstance(body, BooleanLiteral):
                errors.append(
                    f'{context}: the condition {entry.condition!r} folds to {str(body.value).lower()}, so it '
                    f'{"admits every row" if body.value else "admits no row"} and names nothing a `where:` needs. '
                    f'Delete it, or write the condition over the data.'
                )
            elif body is not None:
                node = ConditionReference(name, body)
            self._loading.pop()
            self._conditions[name, over] = (node, tuple(errors))
        return self._conditions[name, over]

    def named_entry(self, name: str) -> tuple[ExpressionReference | None, tuple[str, ...]]:
        """The ``expressions:`` entry *name* resolved, or ``None``, with every refusal it earned.

        The entries it reads are resolved first, from an explicit stack of the path
        of reads, so a chain however long costs no recursion; a read of an entry on
        the path is a cycle, which [`named`][] refuses. An entry reads the
        ``expressions:`` entries its texts write, in first-mention order; a text
        that does not parse reads none.
        """
        base = len(self._loading)
        self._loading.append(name)
        while len(self._loading) > base:
            top = self._loading[-1]
            if top in self._named:
                self._loading.pop()
                continue
            waiting = [n for n in self._expressions_read(top) if n not in self._named and n not in self._loading]
            if waiting:
                self._loading.append(waiting[0])
                continue
            errors: list[str] = []
            node = _named(top, self.spec.expressions[top], self, errors)
            self._named[top] = (node, tuple(errors))
            self._loading.pop()
        return self._named[name]

    def _expressions_read(self, name: str) -> list[str]:
        """The ``expressions:`` entries the texts of entry *name* write, in first-mention order."""
        entry = self.spec.expressions[name]
        cases = (entry.cases or {}).values()
        texts = (entry.expression, *(t for case in cases for t in (case.expression, case.when)), entry.otherwise)
        read: list[ParsedNode] = []
        for text in texts:
            if text is not None:
                try:
                    read.append(parse(text))
                except ValueError:
                    continue
        return list(dict.fromkeys(n.name for n in nodes(*read) if isinstance(n, NameNode) and n.name in self.bodies))

    def kind(self, name: str) -> Literal['variable', 'parameter', 'dimension'] | None:
        """What *name* was declared as, or ``None`` where the file declares it nowhere."""
        if name in self.variables:
            return 'variable'
        if name in self.parameters:
            return 'parameter'
        if name in self.dimensions:
            return 'dimension'
        return None

    def unknown(self, name: str, context: str, *, allow_dims: bool, formals: Iterable[str] = ()) -> str:
        """The refusal for a *name* declared nowhere, listing what it could have been.

        *allow_dims* marks a condition, whose listing carries the dimensions; an
        expression's lists the variables. A macro's *formals* are listed first.
        """
        shown: list[tuple[str, Iterable[str]]] = [('Formals', formals)] if formals else []
        shown += (
            [
                ('Parameters', self.parameters),
                ('Dimensions', self.dimensions),
                *([('Conditions', self.conditions)] if self.conditions else []),
            ]
            if allow_dims
            else [('Variables', self.variables), ('Parameters', self.parameters)]
        )
        listing = '\n'.join(f'  {kind}: {sorted(names)}' for kind, names in shown)
        rewrite = NO_INFINITY if name == 'inf' else f"Check the spelling, or declare '{name}'."
        return f"{context}: '{name}' not found.\n{listing}\n{rewrite}"

    def unknown_constraint(self, name: str, context: str, *, formals: Iterable[str] = ()) -> str:
        """The refusal for a ``dual(name)`` naming no constraint — nor, inside a template, a formal."""
        also = ' or a formal argument of this macro' if formals else ''
        return (
            f"{context}: dual({name}): '{name}' is not a declared constraint{also}.\n"
            f'  Constraints: {sorted(self.constraints)}\n'
            f"Check for typos, or declare '{name}': under 'constraints:' if this file builds the row, "
            f"or under 'given: constraints:' if it reads the dual of a row another model builds."
        )


# ---------------------------------------------------------------------------
# the functions the rest of the package calls
# ---------------------------------------------------------------------------


def mask_of(node: Condition | None) -> Mask | None:
    """The mask an entry carries for a resolved where: ``None`` where there is none, or where every row passes."""
    if node is None or (isinstance(node, BooleanLiteral) and node.value):
        return None
    return Mask(node)


def remainder(masks: Iterable[Mask]) -> Mask:
    """The region left over, where not one of *masks* holds: the ``otherwise`` arm's mask."""
    first, *rest = masks
    left = ~first
    for mask in rest:
        left = left & ~mask
    return left


# ---------------------------------------------------------------------------
# expressions
# ---------------------------------------------------------------------------


def resolve_expression(
    node: ParsedNode,
    ns: Namespace,
    context: str,
    errors: list[str],
    *,
    formals: frozenset[str] = frozenset(),
) -> Expression | None:
    """Build the program tree *node* stands for, checking every name and operator call shape on the way.

    Returns:
        The tree, or ``None`` once anything failed, the refusals appended to
        *errors*. Also ``None``, with nothing appended, where a name in
        *formals* stands under *node*: only a call site has a tree to build.
    """
    before = len(errors)
    resolved = ExpressionResolver(ns, context, errors, formals=formals).build(node)
    return None if len(errors) > before else resolved


def resolve_condition(
    node: ParsedNode,
    ns: Namespace,
    context: str,
    errors: list[str],
    frame: frozenset[str] | None = None,
) -> Condition | None:
    """Read a parsed where string over *frame* into typed conditions, folded as [`Mask`][] folds.

    Returns:
        The typed tree, a mask admitting every row or none as one
        ``BooleanLiteral``, or ``None`` once anything failed.
    """
    resolved = ConditionResolver(ns, context, errors, frame).resolve(node)
    return None if resolved is None else Mask(resolved).root


def resolve_condition_text(
    text: str | None,
    ns: Namespace,
    context: str,
    errors: list[str],
    frame: Iterable[str] | None = None,
) -> Condition | None:
    """Parse and resolve one condition as [`resolve_condition`][] does; ``None`` where there is none, or it failed."""
    if text is None:
        return None
    try:
        node = parse(text)
    except ValueError as e:
        errors.append(f'{context}: {e}')
        return None
    return resolve_condition(node, ns, context, errors, None if frame is None else frozenset(frame))


def resolve_expression_text(
    text: str, ns: Namespace, context: str, errors: list[str], *, ceiling: int | None
) -> Expression | None:
    """Parse, expand, resolve and degree-check one expression string that stands for a value.

    *ceiling* is the degree the position honours, and ``None`` for an
    ``expressions:`` entry's body, which is held to the degree of the position
    that reads it.

    Returns:
        The typed tree, or ``None`` once anything failed.
    """
    ast = _parsed(text, ns, context, errors)
    if ast is None:
        return None
    if isinstance(ast, ComparisonNode):
        errors.append(f'{context}: the expression holds a comparison operator.\nGot: {text!r}\nRemove the comparison.')
        return None
    resolved = resolve_expression(ast, ns, context, errors)
    if resolved is None or ceiling is None:
        return resolved
    return None if _check_degree(resolved, context, errors, ceiling=ceiling) else resolved


def resolve_constraint_text(
    text: str, ns: Namespace, context: str, errors: list[str], frame: Iterable[str]
) -> tuple[Expression, ConstraintSense, Expression] | None:
    """Parse, expand, resolve and degree-check one constraint string: exactly one comparison, a variable on a side (#1171).

    Returns:
        The two sides and the sense between them, or ``None`` once anything failed.
    """
    ast = _parsed(text, ns, context, errors)
    if ast is None or (ast := _constraint_comparison(ast, text, context, errors)) is None:
        return None
    sense = cast('ConstraintSense', ast.op)
    found = len(errors)
    resolver = ExpressionResolver(ns, context, errors, frame=frozenset(frame))
    left, right = resolver.build(ast.left), resolver.build(ast.right)
    if len(errors) > found or left is None or right is None or resolver.met(left, right, str(ast)):
        return None
    if any(_check_degree(side, context, errors, ceiling=2) for side in (left, right)):
        return None
    if not variables_of(left, right):
        errors.append(
            f'{context}: neither side of the comparison carries a variable, so the row decides nothing.\n'
            f'Got: {text!r}\n'
            f'Name the variable it bounds, or state the fact under `assumptions:`.'
        )
        return None
    return left, sense, right


def _constraint_comparison(ast: ParsedNode, text: str, context: str, errors: list[str]) -> ComparisonNode | None:
    """A constraint that is one comparison by ``<=``, ``>=`` or ``==``, or ``None`` with its refusal."""
    if isinstance(ast, AndNode | OrNode | NotNode):
        errors.append(
            f'{context}: the constraint joins conditions with AND, OR or NOT, and a constraint is one comparison.\n'
            f'Got: {text!r}\nWrite each comparison as a constraint of its own, or move the condition to where:.'
        )
        return None
    if not isinstance(ast, ComparisonNode):
        errors.append(
            f'{context}: the constraint has no comparison operator.\nGot: {text!r}\nWrite <=, >= or == between two sides.'
        )
        return None
    if ast.op == '!=':
        errors.append(
            f"{context}: '!=' is not a constraint sense. Write <=, >= or ==, or move the != test to where:.\nGot: {text!r}"
        )
        return None
    if ast.op not in get_args(ConstraintSense):
        errors.append(f"{context}: '{ast.op}' is not a constraint sense. Write '{ast.op}=' instead.\nGot: {text!r}")
        return None
    return ast


def _parsed(text: str, ns: Namespace, context: str, errors: list[str]) -> ParsedNode | None:
    """*text* parsed, or ``None`` with the refusal appended."""
    try:
        return parse(text)
    except ValueError as e:
        errors.append(prefixed(context, e))
        return None


def _check_degree(node: Expression, context: str, errors: list[str], *, ceiling: int) -> bool:
    """Whether *node* breaks the degree rules at *ceiling*, the refusal appended."""
    try:
        check_expression(node, context, ceiling=ceiling)
    except LanguageError as e:
        errors.append(str(e))
        return True
    return False


def _named(name: str, entry: ExpressionSpec, ns: Namespace, errors: list[str]) -> ExpressionReference | None:
    """One ``expressions:`` entry as the node every use of it holds, or ``None`` once anything in it failed.

    A cased entry's arms are each checked, so every fault is collected, and
    proved apart once all resolve; ``otherwise`` becomes the region left over,
    so the regions are disjoint and total.
    """
    context = f"Named expression '{name}'"
    if not entry.cases:
        assert entry.expression is not None
        body = resolve_expression_text(entry.expression, ns, context, errors, ceiling=None)
        return None if body is None else ExpressionReference(name, body, dims=body.dims)

    found = len(errors)
    regions, masks = _regions(name, entry, ns, errors)
    assert entry.otherwise is not None
    fallback = resolve_expression_text(entry.otherwise, ns, case_context(name, None), errors, ceiling=None)
    if len(errors) > found or fallback is None:
        return None
    errors.extend(f'{context}: {problem}' for problem in overlapping(masks, ns.dtypes, ns.defaults))
    if len(errors) > found:
        return None
    left_over = Region(remainder(region.when for region in regions), fallback)
    every = (*regions, left_over)
    cases = Cases(every, dims=sorted_dims(*(r.value.dims for r in every), *(r.when.dims for r in every)))
    return ExpressionReference(name, cases, dims=cases.dims)


def _regions(
    name: str, entry: ExpressionSpec, ns: Namespace, errors: list[str]
) -> tuple[list[Region], dict[str, Condition]]:
    """Each case's region, and each condition not decided at load, read over the entry's frame."""
    assert entry.cases is not None
    regions: list[Region] = []
    masks: dict[str, Condition] = {}
    frame = entry.dims if entry.dims is not None else _case_frame(entry, ns)
    for case_name, case in entry.cases.items():
        context = case_context(name, case_name)
        when = resolve_condition_text(case.when, ns, context, errors, frame=frame)
        if isinstance(when, BooleanLiteral) and when.value:
            errors.append(
                f'{context}: the mask admits every row, so no other arm can hold anywhere and `otherwise:` covers '
                f'nothing. Write the expression without `cases:`, or narrow the `when`.'
            )
        elif isinstance(when, BooleanLiteral):
            errors.append(
                f'{context}: the mask admits no row, so this arm never applies. Delete the arm, or widen the `when`.'
            )
        elif when is not None:
            masks[case_name] = when
        value = resolve_expression_text(case.expression, ns, context, errors, ceiling=None)
        if when is not None and value is not None:
            regions.append(Region(Mask(when), value))
    return regions, masks


def _case_frame(entry: ExpressionSpec, ns: Namespace) -> frozenset[str] | None:
    """The dims the case values of *entry* carry, the frame of a cased entry with no ``dims:``; ``None`` where one does not load."""
    assert entry.cases is not None and entry.otherwise is not None
    dims: set[str] = set()
    for text in (*(case.expression for case in entry.cases.values()), entry.otherwise):
        if (value := resolve_expression_text(text, ns, '', [], ceiling=None)) is None:
            return None
        dims |= set(value.dims)
    return frozenset(dims)


def circular(context: str, noun: str, chain: list[str]) -> str:
    """The refusal for the cycle *chain*, which starts and ends on one name."""
    return f'{context}: circular {noun} reference: {" -> ".join(chain)}. Remove one reference.'


def where_cycle(reads: Mapping[str, Iterable[str]]) -> str | None:
    """The refusal for variables whose ``where:`` name each other in a cycle, or ``None``; *reads* maps each variable to those its ``where:`` names.

    A variable's ``where:`` decides where the variable exists, so no variable
    on a cycle has a ``where:`` that a tool can evaluate first. The cycle
    starts at its first name in sorted order, so one file gets one message.
    """
    try:
        TopologicalSorter({n: sorted(reads[n]) for n in sorted(reads)}).prepare()
    except CycleError as e:
        ring: list[str] = e.args[1][:0:-1]
        start = ring.index(min(ring))
        chain = [*ring[start:], *ring[:start], ring[start]]
        return circular(f"Variable '{chain[0]}'", '`where:`', chain)
    return None

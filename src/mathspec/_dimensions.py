# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Static dim-set checking — a type system whose type is a set of dim names.

Every node states its dims, so every rule is decided at load. Resolution holds
each node to the rule of its operator as it builds the node ([`check_node`][]);
the rules are the "Dim algebra" table in
``docs/reference/language/expressions.md``. [`check_spec`][] holds each entry
to its own: a constraint's two sides together are indexed over exactly its
``dims``, and a where or a bound is indexed over no dim the entry is not.
"""

from __future__ import annotations

from itertools import combinations
from typing import TYPE_CHECKING, assert_never

from mathspec._messages import case_context, listed, tuples_of
from mathspec._spelling import spelled
from mathspec.errors import DimensionError
from mathspec.program import (
    Cases,
    CountComparison,
    DimensionComparison,
    DimensionPosition,
    DimensionTableComparison,
    DimensionTableDefined,
    DimensionTablePairComparison,
    Expression,
    ExpressionComparison,
    ExpressionReference,
    Join,
    JoinColumns,
    JoinedCondition,
    Mask,
    ParameterComparison,
    ParameterDefined,
    ParameterReference,
    Partition,
    Sum,
    Translate,
    TranslatedCondition,
    VariableDefined,
    VariableReference,
    WindowSum,
    walk,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from mathspec.program import LabelMissing, Program
    from mathspec.spec import Spec


def check_node(node: Sum | Join | Translate | WindowSum, spec: Spec, context: str) -> None:
    """The dim rule *node*'s own operator holds it to, on the dims its operand states.

    Resolution calls it on each node it builds, so a tree is checked once,
    bottom up, and no pass walks it again.

    Raises:
        DimensionError: *node* breaks the rule.
    """
    inner = frozenset(node.operand.dims)
    if isinstance(node, Sum):
        _check_sum(node, inner, spec, context)
    elif isinstance(node, Join):
        join_dims(node.columns, inner, context, 'the expression', spec, spelled(node.operand))
    else:
        _check_translation(node, inner, spec, context)


def _not_carried(context: str, call: str, inner: frozenset[str], rewrite: str) -> str:
    """The refusal for an operator reaching a dim its operand does not carry; *rewrite* is the operator's own."""
    return f'{context}: {call} but the expression has only the dims {sorted(inner)}. {rewrite}.'


def _check_sum(node: Sum, inner: frozenset[str], spec: Spec, context: str) -> None:
    """``sum`` reduces each dim in ``over`` away, so the operand carries every one.

    The axes a join opens never reach a frame: the sum over the join closes
    every one, and the join's own rules are the sum's.
    """
    if isinstance(node.operand, Join) and node.operand.columns.axes:
        assert node.over == node.operand.columns.axes, 'a sum by a column closes exactly the axes its join opens'
        return
    for summed in node.over:
        if summed.dimension not in inner:
            rewrite = _sum_through(summed.dimension, node, inner, spec)
            raise DimensionError(
                _not_carried(
                    context, f'sum(over={summed})', inner, rewrite or 'Remove the sum, or correct the dimension'
                )
            )


def _sum_through(summed: str, node: Sum, inner: frozenset[str], spec: Spec) -> str | None:
    """The rewrite for the sum *node* over *summed*, which the operand reaches only through its members, or ``None``.

    A dimension with members is one dimension in a sum, so a sum over a
    member of a dimension the operand carries is over that dimension, and
    groups by the members the call does not sum away. A sum over a dimension
    whose members the operand carries is over the members.
    """
    over, operand = {axis.dimension for axis in node.over}, spelled(node.operand)
    members = spec.dimensions[summed].members if summed in spec.dimensions else ()
    if members and set(members) <= inner:
        rest = sorted((over - {summed}) | set(members))
        return (
            f"The operand is over {listed(sorted(members))}, the members of '{summed}', and not over '{summed}'. "
            f'Write sum({operand}, over=[{", ".join(rest)}])'
        )
    for name in sorted(inner):
        members = spec.dimensions[name].members
        if summed not in members:
            continue
        kept = [member for member in members if member not in over]
        by = f', by={name}[{", ".join(kept)}]' if kept else ''
        return f"'{summed}' is a member of '{name}', which is one dimension here. Write sum({operand}, over={name}{by})"
    return None


def join_dims(
    columns: JoinColumns, inner: frozenset[str], context: str, operand: str, spec: Spec, read: str = '<operand>'
) -> frozenset[str]:
    """The dims *inner* has once *columns* joins it, an expression's or a condition's alike.

    The dims joined on go and the dims grouped by arrive. A column both
    joined on and grouped by keeps its dim. The call a refusal quotes is
    ``at`` where each group is one row, and ``sum`` otherwise. *read* is the
    text of the operand, which a rewrite wraps.

    Raises:
        DimensionError: *operand* does not carry a dim the call joins on,
            already carries one the call adds, or would be over dimensions
            whose cross product pairs tuples that disagree on a member
            ([`overlaps`][]).
    """
    lookup = columns.one_row_per_group
    named = columns.dropped if lookup else columns.added
    call = f'{"at" if lookup else "sum"}(by={columns.name}[{", ".join(named)}])'
    declared = spec.dimensions[columns.name]
    kind = 'its member' if declared.members else 'its dimension' if declared.alias else 'its alias'
    fixed = set(fixed_columns(columns.name, spec))
    if columns.name in inner and (both := sorted(inner & fixed)):
        raise DimensionError(
            f"{context}: {call} reads through '{columns.name}', and {operand} carries both '{columns.name}' and "
            f'{kind} {both} (dims {sorted(inner)}). Sum {both} out of the operand first, or declare the '
            f"operand over '{columns.name}' without {both}."
        )
    if missing := sorted(set(columns.dropped_dims) - inner):
        if lookup:
            raise DimensionError(
                f'{context}: {call} joins on {missing}, which {operand} does not carry (dims '
                f'{sorted(inner)}). To group by those columns, use sum() instead.'
            )
        raise DimensionError(
            _not_carried(
                context, f'{call} joins on {missing} to sum it away,', inner, 'Remove the sum, or correct the dimension'
            )
        )
    added, dropped = set(columns.added_dims), set(columns.dropped_dims)
    if clash := sorted((added & inner) - dropped):
        raise DimensionError(
            f'{context}: {call} groups by {clash}, which the expression already carries.\n'
            f'Move the factor carrying {clash} outside the operator, or group by a column over another '
            f'dimension.'
        )
    _check_joined(call, columns, inner, context)
    result = joined(columns, inner)
    shared, beside = overlaps(result, spec)
    if not (shared or beside):
        return result
    overlapping = {d for group, _ in shared for d in group} | {d for one, stray in beside for d in (one, *stray)}
    carried = sorted(inner & overlapping)
    rewrite = f'Sum {listed(carried)} out of the operand first, or group' if carried else 'Group'
    rewrite = f'{rewrite} by a column over another dimension'
    if shared:
        group, members = shared[0]
        raise DimensionError(
            shared_refusal(f'{context}: {call} is over', '', result, group, members, operand, rewrite, spec)
        )
    one, stray = beside[0]
    if lookup and one == columns.name and one not in inner and columns.table.key == (one,):
        named = ', '.join((*columns.dropped, *stray))
        rewrite = f"Read {listed(stray)} through '{one}' too: at({read}, by={one}[{named}])"
    raise DimensionError(
        f"{context}: {call} is over '{one}' and its member {listed(stray)}, so {operand} would pair every "
        f'{one} with every {listed(stray, quoted=False)}. {rewrite}.'
    )


def overlaps(dims: Iterable[str], spec: Spec) -> tuple[list[tuple[list[str], list[str]]], list[tuple[str, list[str]]]]:
    """The dimensions with members in *dims* whose cross product pairs tuples that disagree on a member.

    A dimension with members is opaque, so two that share a member are
    linked. Each group of linked dimensions comes back once, with every member
    two of them share, so that one rewrite covers the group. A dimension
    beside its own members comes back with those members, unless it is in a
    group, whose rewrite lists the members instead.
    """
    named = set(dims)
    declared = [d for d in sorted(named) if d in spec.dimensions and spec.dimensions[d].members]
    members = {d: set(spec.dimensions[d].members) for d in declared}
    groups: list[set[str]] = []
    for name, inner in members.items():
        linked = [group for group in groups if any(inner & members[d] for d in group)]
        groups = [group for group in groups if group not in linked]
        groups.append({name}.union(*linked))
    shared = [
        (sorted(group), sorted({m for a, b in combinations(sorted(group), 2) for m in members[a] & members[b]}))
        for group in groups
        if len(group) > 1
    ]
    grouped = {d for group, _ in shared for d in group}
    beside = [(d, sorted(inner & named)) for d, inner in members.items() if d not in grouped and inner & named]
    return shared, beside


def shared_refusal(
    subject: str,
    place: str,
    named: Iterable[str],
    group: list[str],
    shared: list[str],
    noun: str,
    rewrite: str,
    spec: Spec,
) -> str:
    """The refusal of *group*, dimensions with members in *named* that share *shared*, with two rewrites.

    *subject* comes before the group and *place* after it, as in
    ``Variable 'x' lists`` and ``' in dims:'``. *noun* is what would pair the tuples, and *rewrite* is
    the join over the members that keeps the pairs that agree. The other
    rewrite keeps every pair through aliases, and leaves out each member that
    *named* lists beside the group, which the aliases would not cover.
    """
    first, *rest = group
    inside = sorted(set(named) & {m for d in group for m in spec.dimensions[d].members})
    leave = f'leave {listed(inside)} out, and ' if inside else ''
    return (
        f'{subject} {listed(group)}{place}, which share {listed(shared)}. A dimension with members is opaque, so '
        f'{noun} would pair every {first} with every {" and every ".join(rest)}, whatever their '
        f'{listed(shared, quoted=False)}. {rewrite}. If every pair is meant, {leave}'
        f'{_own_aliases(group, shared, spec)}.'
    )


def _own_aliases(group: list[str], shared: list[str], spec: Spec) -> str:
    """The aliases that let *group* pair every tuple: each dimension past the first that lists a shared member lists its own alias.

    An alias of an alias is refused, so a member that is an alias has its
    own alias name the dimension the member is an alias of.
    """
    renamed: dict[str, dict[str, str]] = {}
    for member in shared:
        for name in [d for d in group if member in spec.dimensions[d].members][1:]:
            renamed.setdefault(name, {})[member] = f'{name}_{member}'
    declared: list[str] = []
    for name, aliases in sorted(renamed.items()):
        declared += [f'{a}: {{alias: {aliased(m, spec)}}}' for m, a in aliases.items()]
        over = sorted(aliases.get(m, m) for m in spec.dimensions[name].members)
        declared.append(f'{name}: {members_declared(over, spec.dimensions[name].missing)}')
    whose = 'its' if len(renamed) == 1 else 'their'
    which = 'the shared member' if len(shared) == 1 else 'each shared member'
    return f'let {listed(sorted(renamed), quoted=False)} list {whose} own alias of {which}: {listed(declared, quoted=False)}'


def members_declared(members: Iterable[str], missing: LabelMissing) -> str:
    """A dimension with *members* as a file declares it, with its ``missing:`` where that is not the default."""
    stated = ', missing: absent' if missing == 'absent' else ''
    return f'{{over: [{", ".join(members)}]{stated}}}'


def aliased(name: str, spec: Spec) -> str:
    """The dimension *name* is an alias of, or *name* itself: what an alias a refusal suggests names.

    An alias of an alias is refused. *name* may be undeclared, which another
    refusal reports.
    """
    entry = spec.dimensions.get(name)
    return (entry.alias if entry is not None else None) or name


def spreads(group: list[str], spec: Spec, operands: Iterable[Expression] = ()) -> str:
    """An ``at`` per dimension in *group* that spreads an operand onto its members: the join over the members.

    Each ``at`` names the operand in *operands* over the dimension, or
    ``<operand>`` where the refusal has no operand to name.
    """
    calls = []
    for name in group:
        read = operand_over(operands, (name,), '') if operands else '<operand>'
        calls.append(f'at({read}, by={name}[{", ".join(sorted(spec.dimensions[name].members))}])')
    return listed(calls, quoted=False)


def keyed(group: list[str], spec: Spec) -> str:
    """The ``where:`` of the join over the members of each dimension in *group*: the tuples every one of them lists."""
    return ' AND '.join(tuples_of(d, spec.dimensions[d].members) for d in group)


def sorted_dims(*dims: Iterable[str]) -> tuple[str, ...]:
    """Every dim in *dims*, once, sorted by name: what a node states as ``dims``."""
    return tuple(sorted(set().union(*dims)))


def joined(columns: JoinColumns, inner: Iterable[str]) -> frozenset[str]:
    """The dims a join on *columns* leaves of *inner*: the dims joined on go, and the dims grouped by arrive."""
    return (frozenset(inner) - set(columns.joined_dims)) | set(columns.grouped_dims)


_VERBS: dict[type[Translate | WindowSum], str] = {Translate: 'shift', WindowSum: 'sum_back'}


def _check_translation(node: Translate | WindowSum, inner: frozenset[str], spec: Spec, context: str) -> None:
    """``shift`` and ``sum_back`` keep every dim, and a named amount and a partition are checked here."""
    verb = _VERBS[type(node)]
    if node.along not in inner:
        raise DimensionError(
            _not_carried(
                context,
                f'{verb}(along={node.along})',
                inner,
                f'Name a dimension the operand carries, or remove the {verb}',
            )
        )
    _check_named_amount(node, verb, inner, spec, context)
    if node.partition is not None:
        within = f'{node.partition.name}[{", ".join(node.partition.grouped)}]'
        _check_joined(f'{verb}(along={node.along}, within={within})', node.partition, inner, context)


def _check_joined(call: str, use: JoinColumns | Partition, inner: frozenset[str], context: str) -> None:
    """The columns a call joins on are matched at their dimensions, so the operand carries every one, each once.

    Two joined columns over one dimension would match the operand's one
    coordinate twice: the ``over=`` column and an unnamed key column, or two
    unnamed key columns. A partition joins on the key columns it does not
    step along.
    """
    dims = use.joined_dims
    if missing := sorted(set(dims) - inner):
        raise DimensionError(
            f'{context}: {call} joins on {missing} (columns {[r for r in use.joined if use.dim(r) in missing]} '
            f"of '{use.name}'), which the expression does not carry (dims {sorted(inner)}). Index the "
            f'operand over them, or name them in the call.'
        )
    if twice := sorted({d for d in dims if dims.count(d) > 1}):
        raise DimensionError(
            f"{context}: {call} joins '{use.name}' on {twice} through more than one column. Join on "
            f'different dimensions, or read a dimension whose members are different dimensions.'
        )


def _check_named_amount(
    node: Translate | WindowSum, verb: str, inner: frozenset[str], spec: Spec, context: str
) -> None:
    """The rules of an ``offset=`` or ``window=`` naming a parameter that need the operand's dims; resolution holds it to its dtype.

    An offset may not vary along the dimension it moves along. A width may, because each row has one window,
    unless a group column of ``within=`` is over a dimension of both the width and the operand: then the
    row and its group are two positions to read the width at.
    """
    kwarg, amount = ('offset', node.offset) if isinstance(node, Translate) else ('window', node.width)
    if not isinstance(amount, str):
        return
    declared = {**spec.parameters, **spec.given.parameters}[amount]
    if isinstance(node, Translate) and node.along in declared.dims:
        raise DimensionError(
            f"{context}: {verb}({kwarg}={amount}) steps along '{node.along}', and '{amount}' is declared over "
            f"{sorted(declared.dims)}. Declare '{amount}' over dims without '{node.along}'."
        )
    groups = (
        frozenset(node.partition.dim(v) for v in node.partition.grouped) if node.partition is not None else frozenset()
    )
    if node.along in declared.dims and (twice := sorted(frozenset(declared.dims) & inner & groups)):
        raise DimensionError(
            f"{context}: {verb}({kwarg}={amount}): '{amount}' varies along '{node.along}' and over {twice}, which "
            f'the expression carries and within= groups into, so the row and its group each give one. Declare '
            f"'{amount}' over dims without {twice}, or group by a mapping into another dimension."
        )
    if stray := sorted(frozenset(declared.dims) - inner - groups):
        raise DimensionError(
            f"{context}: {verb}({kwarg}={amount}): '{amount}' varies over {stray}, which the expression does "
            f"not carry (dims {sorted(inner)}). Declare '{amount}' over dims the expression carries, or group "
            f'by a mapping into one of {stray}.'
        )


# ---------------------------------------------------------------------------
# entry-level rules
# ---------------------------------------------------------------------------


def _bound_outside(
    context: str, written: str, bound: Expression, outside: frozenset[str], frame: frozenset[str], spec: Spec
) -> str:
    """The refusal of a bound over dims the variable lacks, with the rewrite for where each dim comes from.

    A looked-up bound gains a dim from the parameter it reads, from the key
    of the dimension table it reads through, or from both. Each source has its own
    rewrite, and the bound loads only once every rewrite it needs is made.
    """
    if isinstance(bound, ParameterReference):
        rewrite = _member_rewrite(outside, frame, spec, (bound,)) or f"Declare '{bound.name}' over the variable's dims"
        return (
            f"{context} parameter '{bound.name}' has dims {sorted(outside)} outside the variable's dims "
            f'{sorted(frame)}. {rewrite}.'
        )
    assert isinstance(bound, Join) and isinstance(bound.operand, ParameterReference), (
        'a bound is a number, a parameter, or a lookup of one'
    )
    name = bound.operand.name
    kept = sorted(outside & set(bound.operand.dims))
    rewrites = [
        *([f"declare '{name}' without {kept}"] if kept else []),
        *(
            [f"look '{name}' up through a mapping of a dimension of the variable"]
            if outside & set(bound.columns.grouped_dims)
            else []
        ),
    ]
    rewrite = ', and '.join(rewrites)
    return (
        f"{context} {written!r} has dims {sorted(outside)} outside the variable's dims {sorted(frame)}. "
        f'{rewrite[0].upper()}{rewrite[1:]}.'
    )


def _at_member(
    stray: Iterable[str],
    frame: frozenset[str],
    spec: Spec,
    operands: Iterable[Expression] = (),
    read: str | None = None,
) -> str | None:
    """The rewrite for dims in *stray* that are members of a dimension in *frame*, or ``None`` where one is not.

    An operand over a member does not align with the dimension that lists the
    member, so the file reads it at each tuple with ``at``. The rewrite names
    *read*, or else the operand in *operands* that is over the members.
    """
    wanted = sorted(stray)
    for name in sorted(frame):
        if not set(wanted) <= set(spec.dimensions[name].members):
            continue
        read = read or operand_over(operands, wanted, name)
        return (
            f'{", ".join(map(repr, wanted))} {"is a member" if len(wanted) == 1 else "are members"} of '
            f"'{name}', which is one dimension here. Read the operand at each tuple: "
            f'at({read}, by={name}[{", ".join(wanted)}])'
        )
    return None


def _spread_over(
    stray: Iterable[str],
    frame: frozenset[str],
    spec: Spec,
    operands: Iterable[Expression] = (),
    read: str | None = None,
) -> str | None:
    """The rewrite where *stray* is one dimension whose members are all in *frame*, or ``None`` where it is not.

    An operand over a dimension with members does not align with entries
    over the members, so the file spreads it onto them with ``at``. A spread
    brings the members of one dimension and nothing else, so it is no rewrite
    where another dimension is outside *frame* too.
    """
    match list(stray):
        case [name] if (members := spec.dimensions[name].members) and set(members) <= frame:
            read = read or operand_over(operands, (name,), '')
            return (
                f"'{name}' lists the members {list(members)}, and is one dimension here. Spread the operand onto "
                f'its members: at({read}, by={name}[{", ".join(members)}])'
            )
        case _:
            return None


def _member_rewrite(
    stray: Iterable[str],
    frame: frozenset[str],
    spec: Spec,
    operands: Iterable[Expression] = (),
    read: str | None = None,
) -> str | None:
    """The ``at`` that brings *stray* into *frame* through a dimension with members, or ``None`` where none does."""
    wanted = sorted(stray)
    return _at_member(wanted, frame, spec, operands, read) or _spread_over(wanted, frame, spec, operands, read)


def operand_over(operands: Iterable[Expression], over: Iterable[str], without: str) -> str:
    """The text of the outermost name in *operands* over every dim in *over* and not over *without*.

    A named expression is a name the file wrote, so the walk takes it before
    the body it stands for. Where no name is over them, the text is the
    outermost operand that is, as [`spelled`][mathspec._spelling.spelled]
    writes it, so that a rewrite never prints a placeholder for an operand
    the file wrote.
    """
    wanted, named = set(over), ParameterReference | VariableReference | ExpressionReference
    over_them = [n for n in walk(*operands) if wanted <= set(n.dims) and without not in n.dims]
    names = (n.name for n in over_them if isinstance(n, named))
    return next(names, spelled(over_them[0]) if over_them else '<operand>')


def check_meeting(
    left: Expression, right: Expression, spec: Spec, context: str, text: str, frame: frozenset[str] | None = None
) -> None:
    """An operand over a member never meets one over the dimension that lists it, nor two over dimensions that share one.

    A dimension with members is one plain dimension, so an operand over a
    member does not align with one over the dimension: the two would meet as
    their cross product, which pairs each tuple with members it does not
    contain. Two operands over dimensions that share a member meet as their
    cross product too, which pairs tuples that disagree on the member.
    *text* is the expression where the two meet, as the file writes it, and
    *frame* is the dims of the entry, or ``None`` where it has none.

    Raises:
        DimensionError: One operand carries a dimension with members, and the
            other carries a member of it but not the dimension, or the two
            carry dimensions that share a member.
    """
    for one, other in ((left, right), (right, left)):
        for name in sorted(set(one.dims) - set(other.dims)):
            members = spec.dimensions[name].members
            if stray := sorted((set(members) & set(other.dims)) - set(one.dims)):
                refusal = _meeting_refusal(
                    context, name, stray, spelled(one), spelled(other), spec, frame or frozenset()
                )
                raise DimensionError(refusal)
    named = {*left.dims, *right.dims}
    for group, shared in overlaps(named, spec)[0]:
        rewrite = f'Spread each operand onto its members: {spreads(group, spec, (left, right))}'
        subject = f'{context}: {text} is over'
        raise DimensionError(shared_refusal(subject, '', named, group, shared, 'the expression', rewrite, spec))


def _meeting_refusal(
    context: str, name: str, stray: list[str], over_name: str, over_members: str, spec: Spec, frame: frozenset[str]
) -> str:
    """The refusal of *over_name*, an operand over the dimension *name*, meeting *over_members*, one over its members *stray*.

    Which operand moves depends on the dims of the entry, so the refusal gives
    the rewrite for an entry over *frame*, and both where *frame* is over
    neither side, as in the objective.
    """
    members = spec.dimensions[name].members
    at_tuple = f'at({over_members}, by={name}[{", ".join(stray)}])'
    if stray == sorted(members):
        role, side = f"the members of '{name}'", 'the members'
        to_members = f'at({over_name}, by={name}[{", ".join(members)}])'
    else:
        role = f"{'members' if len(stray) > 1 else 'a member'} of '{name}'"
        side = f'the {"members" if len(stray) > 1 else "member"}'
        to_members = f'sum({over_name}, over={name}, by={name}[{", ".join(stray)}])'
    met = f"{context}: {over_members} is over {listed(stray)}, {role}, and {over_name} is over '{name}'."
    if name in frame:
        return f"{met} The entry is over '{name}', so write {at_tuple}."
    if set(stray) <= frame:
        return f'{met} The entry is over {side}, so write {to_members}.'
    return f"{met} If the entry is over {listed(stray)}, write {to_members}. If it is over '{name}', write {at_tuple}."


def check_spec(spec: Spec, program: Program, bounds: Mapping[str, tuple[Expression | None, Expression | None]]) -> None:
    """Check every entry's dim rules, on the trees *program* holds for *spec*.

    *bounds* holds each variable's bounds as its ``bounds:`` declares them,
    which for a binary are not the 0 and 1 *program* holds.

    Raises:
        DimensionError: On the first entry that breaks one.
    """
    for pname, parameter in program.parameters.items():
        _check_condition_dims(parameter.where, frozenset(parameter.dims), f"Parameter '{pname}'", spec)

    for vname, vdef in spec.variables.items():
        frame = frozenset(vdef.dims)
        context = f"Variable '{vname}'"
        _check_condition_dims(program.variables[vname].where, frame, context, spec)
        for side, bound in zip(('lower', 'upper'), bounds[vname], strict=True):
            if bound is not None and (outside := frozenset(bound.dims) - frame):
                written = getattr(vdef.bounds, side)
                raise DimensionError(_bound_outside(f'{context}: bounds.{side}', written, bound, outside, frame, spec))

    for ename, entry in program.expressions.items():
        declared = spec.expressions[ename]
        if declared.dims is None:
            continue
        frame = frozenset(declared.dims)
        if not isinstance(entry.expression, Cases):
            indexed = _check_value_dims(entry.expression, frame, f"Named expression '{ename}'", spec, 'body')
            _check_dims_are_indexed(ename, frame, indexed, 'the expression is not')
            continue
        indexed = frozenset[str]()
        for region, label in zip(entry.expression.regions, [*declared.cases, None], strict=True):
            context = case_context(ename, label)
            if label is not None:
                _check_condition_dims(region.when, frame, context, spec)
            indexed |= _check_value_dims(region.value, frame, context, spec, 'value') | frozenset(region.when.dims)
        _check_dims_are_indexed(ename, frame, indexed, 'no case value and no `when:` is')

    for ename, entry in program.expressions.items():
        if entry.adds_to is None:
            continue
        stated = program.given.expressions[entry.adds_to].dims
        if extra := [d for d in entry.dims if d not in stated]:
            raise DimensionError(
                f"Named expression '{ename}': it adds to {entry.adds_to!r} over {extra}, which the given entry's "
                f'dims {list(stated)} do not name. Add {extra} to those dims, or leave them out of the term.'
            )

    for cname, constraint in program.constraints.items():
        frame = frozenset(constraint.dims)
        context = f"Constraint '{cname}'"
        _check_condition_dims(constraint.where, frame, context, spec)
        got = frozenset((*constraint.lhs.dims, *constraint.rhs.dims))
        if got != frame:
            stray, missing = sorted(got - frame), sorted(frame - got)
            operands = (constraint.lhs, constraint.rhs)
            detail = (
                f'carries dims {stray} that are not in its dims: {sorted(frame)}. '
                f'{_member_rewrite(stray, frame, spec, operands) or "Add them to dims:, or sum them out"}'
                if stray
                else f'does not carry {missing}, which its dims: declares. Remove them from dims:, or use them '
                f'in the expression'
            )
            raise DimensionError(f'{context}: the expression {detail}.')

    if program.objective is not None:
        context = 'The objective'
        got = program.objective.expression.dims
        if got:
            raise DimensionError(
                f'{context}: the expression carries dims {sorted(got)}, and an objective is one '
                f'number. Wrap each additive term in its own sum(): '
                f'`sum(p * cost) + sum(p_nom * capex)`.'
            )


def _check_value_dims(node: Expression, frame: frozenset[str], context: str, spec: Spec, noun: str) -> frozenset[str]:
    """A named expression's body, or a region's value, carries only dims its ``dims:`` gives; those it carries come back.

    A wider one would give the quantity dims its entry does not, which is
    the second answer a ``dims:`` exists to avoid.
    """
    got = frozenset(node.dims)
    if stray := sorted(got - frame):
        rewrite = _member_rewrite(stray, frame, spec, (node,)) or f'Add them to dims:, or take them out of the {noun}'
        raise DimensionError(
            f'{context}: the {noun} carries dims {stray} outside the dims: {sorted(frame)}. {rewrite}.'
        )
    return got


def _check_dims_are_indexed(name: str, declared: frozenset[str], indexed: frozenset[str], subject: str) -> None:
    """A declared ``dims:`` gives only dims the expression is indexed over, so the entry stands for its expression.

    A dim the expression is not indexed over would make the entry constant
    along it, and then the entry would not be its expression:
    ``sum(entry, over=d)`` would load where the expression summed over ``d``
    is refused.
    """
    if extra := sorted(declared - indexed):
        raise DimensionError(
            f"Named expression '{name}': dims: gives {extra}, but {subject} indexed over {extra}. A named "
            f'expression stands for its expression, so dims: gives only the dimensions it is indexed over. Take '
            f"{extra} out of dims:; an expression that reads '{name}' still repeats it along its own other dims."
        )


def _check_condition_dims(mask: Mask | None, frame: frozenset[str], context: str, spec: Spec) -> None:
    """A condition may only test dims the frame carries; reducing an outside dim to fit would fail open.

    The refusal names the leaf that left the frame, reading its dims as
    [`dims`][mathspec.program.Mask.dims] does.
    """
    if mask is None or frame.issuperset(mask.dims):
        return

    for atom in mask.atoms:
        if not (outside := [d for d in Mask(atom).dims if d not in frame]):
            continue
        match atom:
            case ParameterDefined() | ParameterComparison():
                leaf = f"where-parameter '{atom.name}'"
            case VariableDefined():
                leaf = f"where-variable '{atom.name}'"
            case DimensionComparison() | DimensionPosition():
                leaf = f"where-dimension '{atom.name}'"
            case DimensionTableComparison() | DimensionTablePairComparison() | DimensionTableDefined():
                leaf = f"the dimension table of '{atom.name}'"
            case ExpressionComparison():
                leaf = 'a comparison of expressions'
            case CountComparison():
                leaf = f'a count over {listed(atom.over)}'
            case TranslatedCondition():
                leaf = f"a condition translated along '{atom.along}'"
            case JoinedCondition():
                leaf = f"a condition read through '{atom.columns.name}'"
            case _:
                assert_never(atom)
        read = atom.name if isinstance(atom, ParameterDefined | ParameterComparison | VariableDefined) else None
        rewrite = (
            _member_rewrite(outside, frame, spec, read=read)
            or 'Add them to dims:, or test a name over the declared dims'
        )
        raise DimensionError(
            f'{context}: {leaf} reads dims {outside} outside the declared dims {sorted(frame)}. {rewrite}.'
        )


def fixed_columns(name: str, spec: Spec) -> tuple[str, ...]:
    """The non-key columns of the dimension table of *name* that no mapping declares, each named after its dimension.

    They are the members of *name*, the dimension it aliases, or each alias of
    it, sorted by name. An alias of an alias and an alias of a dimension with
    members are refused, so a dimension has at most one of the three.
    """
    declared = spec.dimensions[name]
    if declared.alias is not None:
        return (declared.alias,) if declared.alias in spec.dimensions else ()
    return declared.members or tuple(sorted(a for a, d in spec.dimensions.items() if d.alias == name))

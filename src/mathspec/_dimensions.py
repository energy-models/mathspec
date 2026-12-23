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

from mathspec._messages import case_context, listed, spelled, tuples_of
from mathspec.errors import DimensionError
from mathspec.program import (
    Cases,
    Comparison,
    Constant,
    Count,
    Defined,
    Expression,
    ExpressionReference,
    Join,
    JoinColumns,
    Label,
    Mask,
    ParameterReference,
    Partition,
    Position,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
    walk,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from mathspec.program import Atom, Constraint, LabelMissing, Program
    from mathspec.spec import Spec, VariableSpec


def check_node(node: Sum | Join | Translate | WindowSum, spec: Spec, context: str) -> None:
    """The dim rule *node*'s own operator holds it to, checked once per node as resolution builds it.

    Raises:
        DimensionError: *node* breaks the rule.
    """
    inner = frozenset(node.operand.dims)
    if isinstance(node, Sum):
        if isinstance(node.operand, Join) and node.operand.columns.axes:
            assert node.over == node.operand.columns.axes, 'a sum by a column closes exactly the axes its join opens'
            return
        for summed in node.over:
            if summed.dimension not in inner:
                rewrite = _sum_rewrite(summed.dimension, node, inner, spec)
                raise DimensionError(
                    _dim_refusal(
                        context, f'sum(over={summed})', inner, rewrite or 'Remove the sum, or correct the dimension'
                    )
                )
    elif isinstance(node, Join) and node.dtype == 'bool':
        join_dims(node, context, 'the condition', spec)
    elif isinstance(node, Join):
        join_dims(node, context, 'the expression', spec, spelled(node.operand))
    else:
        verb = 'shift' if isinstance(node, Translate) else 'sum_back'
        if node.along not in inner:
            raise DimensionError(
                _dim_refusal(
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


def _dim_refusal(context: str, call: str, inner: frozenset[str], rewrite: str) -> str:
    """The refusal for an operator reaching a dim its operand does not carry; *rewrite* is the operator's own."""
    return f'{context}: {call} but the expression has only the dims {sorted(inner)}. {rewrite}.'


def _sum_rewrite(summed: str, node: Sum, inner: frozenset[str], spec: Spec) -> str | None:
    """The rewrite for the sum *node* over *summed*, which the operand reaches only through its members, or ``None``.

    A dimension with members is one dimension in a sum, so a sum over a member
    is over that dimension, grouped by the other members, and a sum over the
    dimension is over its members.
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


def join_dims(join: Join, context: str, operand: str, spec: Spec, read: str = '<operand>') -> None:
    """Hold *join* to the dims it joins on and the dims it leaves: those joined on go, and those grouped by arrive.

    The call a refusal quotes is ``at`` where each group is one row, and
    ``sum`` otherwise; *read* is the operand's text, which a rewrite wraps.

    Raises:
        DimensionError: *operand* lacks a dim the call joins on, already
            carries one it adds, or would pair tuples that disagree on a member.
    """
    columns, inner = join.columns, frozenset(join.operand.dims)
    named = columns.dropped if columns.one_row_per_group else columns.added
    call = f'{"at" if columns.one_row_per_group else "sum"}(by={columns.name}[{", ".join(named)}])'
    if (refusal := _join_refusal(columns, inner, context, operand, call, spec)) is not None:
        raise DimensionError(refusal)
    _check_joined(call, columns, inner, context)
    result = frozenset(join.dims)
    if (refusal := _joined_overlaps(columns, inner, result, f'{context}: {call}', operand, spec, read)) is not None:
        raise DimensionError(refusal)


def _join_refusal(
    columns: JoinColumns, inner: frozenset[str], context: str, operand: str, call: str, spec: Spec
) -> str | None:
    """Why *operand* cannot be joined: it carries the dimension beside a member, lacks a dim joined on, or carries one added."""
    declared = spec.dimensions[columns.name]
    kind = 'its member' if declared.members else 'its dimension' if declared.alias else 'its alias'
    fixed = set(fixed_columns(columns.name, spec))
    if columns.name in inner and (both := sorted(inner & fixed)):
        return (
            f"{context}: {call} reads through '{columns.name}', and {operand} carries both '{columns.name}' and "
            f'{kind} {both} (dims {sorted(inner)}). Sum {both} out of the operand first, or declare the '
            f"operand over '{columns.name}' without {both}."
        )
    if missing := sorted(set(columns.dropped_dims) - inner):
        if columns.one_row_per_group:
            return (
                f'{context}: {call} joins on {missing}, which {operand} does not carry (dims '
                f'{sorted(inner)}). To group by those columns, use sum() instead.'
            )
        return _dim_refusal(
            context, f'{call} joins on {missing} to sum it away,', inner, 'Remove the sum, or correct the dimension'
        )
    if clash := sorted((set(columns.added_dims) & inner) - set(columns.dropped_dims)):
        return (
            f'{context}: {call} groups by {clash}, which the expression already carries.\n'
            f'Move the factor carrying {clash} outside the operator, or group by a column over another '
            f'dimension.'
        )
    return None


def _joined_overlaps(
    columns: JoinColumns,
    inner: frozenset[str],
    result: frozenset[str],
    where: str,
    operand: str,
    spec: Spec,
    read: str,
) -> str | None:
    """Why the joined dims *result* would pair tuples that disagree on a member, with the read that avoids it."""
    shared, beside = overlaps(result, spec)
    if not (shared or beside):
        return None
    overlapping = {d for group, _ in shared for d in group} | {d for one, stray in beside for d in (one, *stray)}
    carried = sorted(inner & overlapping)
    rewrite = f'Sum {listed(carried)} out of the operand first, or group' if carried else 'Group'
    rewrite = f'{rewrite} by a column over another dimension'
    if shared:
        group, members = shared[0]
        return shared_refusal(f'{where} is over', '', result, group, members, operand, rewrite, spec)
    one, stray = beside[0]
    if columns.one_row_per_group and one == columns.name and one not in inner and columns.table.key == (one,):
        named = ', '.join((*columns.dropped, *stray))
        rewrite = f"Read {listed(stray)} through '{one}' too: at({read}, by={one}[{named}])"
    return (
        f"{where} is over '{one}' and its member {listed(stray)}, so {operand} would pair every "
        f'{one} with every {listed(stray, quoted=False)}. {rewrite}.'
    )


def overlaps(dims: Iterable[str], spec: Spec) -> tuple[list[tuple[list[str], list[str]]], list[tuple[str, list[str]]]]:
    """The dimensions with members in *dims* whose cross product pairs tuples that disagree on a member.

    Each group of dimensions linked by a shared member comes back once, with
    every member two of them share; a dimension beside its own members comes
    back with them, unless it is in a group.
    """
    named = set(dims)
    declared = [d for d in sorted(named) if d in spec.dimensions and spec.dimensions[d].members]
    members = {d: set(spec.dimensions[d].members) for d in declared}
    shared = [
        (sorted(group), sorted({m for a, b in combinations(sorted(group), 2) for m in members[a] & members[b]}))
        for group in _member_groups(members)
        if len(group) > 1
    ]
    grouped = {d for group, _ in shared for d in group}
    beside = [(d, sorted(inner & named)) for d, inner in members.items() if d not in grouped and inner & named]
    return shared, beside


def _member_groups(members: Mapping[str, set[str]]) -> list[set[str]]:
    """The dimensions grouped by shared members, a group linking every dimension a shared member reaches."""
    groups: list[set[str]] = []
    for name, inner in members.items():
        linked = [group for group in groups if any(inner & members[d] for d in group)]
        groups = [group for group in groups if group not in linked]
        groups.append({name}.union(*linked))
    return groups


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

    *subject* and *place* frame the group (``Variable 'x' lists`` … ``' in dims:'``),
    *noun* is what would pair the tuples, and *rewrite* is the join over the
    members; the other rewrite keeps every pair through aliases: each dimension
    past the first that lists a shared member lists its own alias.
    """
    first, *rest = group
    inside = sorted(set(named) & {m for d in group for m in spec.dimensions[d].members})
    leave = f'leave {listed(inside)} out, and ' if inside else ''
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
    return (
        f'{subject} {listed(group)}{place}, which share {listed(shared)}. A dimension with members is opaque, so '
        f'{noun} would pair every {first} with every {" and every ".join(rest)}, whatever their '
        f'{listed(shared, quoted=False)}. {rewrite}. If every pair is meant, {leave}let '
        f'{listed(sorted(renamed), quoted=False)} list {whose} own alias of {which}: {listed(declared, quoted=False)}.'
    )


def members_declared(members: Iterable[str], missing: LabelMissing) -> str:
    """A dimension with *members* as a file declares it, with its ``missing:`` where that is not the default."""
    stated = ', missing: absent' if missing == 'absent' else ''
    return f'{{over: [{", ".join(members)}]{stated}}}'


def aliased(name: str, spec: Spec) -> str:
    """The dimension *name* is an alias of, or *name* itself, since an alias of an alias is refused."""
    entry = spec.dimensions.get(name)
    return (entry.alias if entry is not None else None) or name


def spreads(group: list[str], spec: Spec, operands: Iterable[Expression] = ()) -> str:
    """An ``at`` per dimension in *group* that spreads an operand onto its members, naming the operand in *operands* where one is over it."""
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


def _check_joined(call: str, use: JoinColumns | Partition, inner: frozenset[str], context: str) -> None:
    """The columns a call joins on are matched at their dimensions, so the operand carries every one, each once.

    Two joined columns over one dimension would match the operand's one
    coordinate twice. A partition joins on the key columns it does not step along.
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
    """The two rules of an ``offset=`` or ``window=`` naming a parameter that need the operand's dims; resolution holds it to its dtype."""
    kwarg, amount = ('offset', node.offset) if isinstance(node, Translate) else ('window', node.width)
    if not isinstance(amount, str):
        return
    declared = {**spec.parameters, **spec.given.parameters}[amount]
    if node.along in declared.dims:
        raise DimensionError(
            f"{context}: {verb}({kwarg}={amount}) steps along '{node.along}', and '{amount}' is declared over "
            f"{sorted(declared.dims)}. Declare '{amount}' over dims without '{node.along}'."
        )
    groups = (
        frozenset(node.partition.dim(v) for v in node.partition.grouped) if node.partition is not None else frozenset()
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


def _bound_refusal(
    context: str, written: str, bound: Expression, outside: frozenset[str], frame: frozenset[str], spec: Spec
) -> str:
    """The refusal of a bound over dims the variable lacks, with the rewrite for where each dim comes from."""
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


def _member_rewrite(
    stray: Iterable[str],
    frame: frozenset[str],
    spec: Spec,
    operands: Iterable[Expression] = (),
    read: str | None = None,
) -> str | None:
    """The ``at`` that brings *stray* into *frame* through a dimension with members, or ``None`` where none does.

    Either the dims in *stray* are members of a dimension in *frame*, read at
    each tuple, or *stray* is one dimension whose members are all in *frame*,
    spread onto them.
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
    match wanted:
        case [name] if (members := spec.dimensions[name].members) and set(members) <= frame:
            read = read or operand_over(operands, (name,), '')
            return (
                f"'{name}' lists the members {list(members)}, and is one dimension here. Spread the operand onto "
                f'its members: at({read}, by={name}[{", ".join(members)}])'
            )
    return None


def operand_over(operands: Iterable[Expression], over: Iterable[str], without: str) -> str:
    """The text of the outermost name in *operands* over every dim in *over* and not over *without*.

    A named expression is taken before its body; where no name is over them,
    the outermost operand that is, as [`spelled`][mathspec._messages.spelled]
    writes it.
    """
    wanted, named = set(over), ParameterReference | VariableReference | ExpressionReference
    over_them = [n for n in walk(*operands) if wanted <= set(n.dims) and without not in n.dims]
    names = (n.name for n in over_them if isinstance(n, named))
    return next(names, spelled(over_them[0]) if over_them else '<operand>')


def check_meeting(
    left: Expression, right: Expression, spec: Spec, context: str, text: str, frame: frozenset[str] | None = None
) -> None:
    """An operand over a member never meets one over the dimension that lists it, nor two over dimensions that share one.

    Either would meet as a cross product that pairs tuples with members they do
    not contain. *text* is the expression where the two meet, and *frame* the
    dims of the entry, or ``None``.

    Raises:
        DimensionError: The two operands meet that way.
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
    """The refusal of *over_name*, over the dimension *name*, meeting *over_members*, over its members *stray*.

    Which operand moves depends on the dims of the entry, so the rewrite is for
    *frame*, or both where *frame* is over neither side.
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
    """Check every entry's dim rules on the trees *program* holds; *bounds* are the bounds as declared, not a binary's 0 and 1.

    Raises:
        DimensionError: On the first entry that breaks one.
    """
    for name, parameter in program.parameters.items():
        _check_condition_dims(parameter.where, frozenset(parameter.dims), f"Parameter '{name}'", spec)
    for name, variable in spec.variables.items():
        _check_variable(name, variable, program, bounds[name], spec)
    for name, entry in program.expressions.items():
        if (dims := spec.expressions[name].dims) is not None:
            _check_named_expression(name, entry.expression, frozenset(dims), spec)
    _check_term_dims(program)
    for name, constraint in program.constraints.items():
        _check_constraint(name, constraint, spec)
    if program.objective is not None and (got := program.objective.expression.dims):
        raise DimensionError(
            f'The objective: the expression carries dims {sorted(got)}, and an objective is one '
            f'number. Wrap each additive term in its own sum(): '
            f'`sum(p * cost) + sum(p_nom * capex)`.'
        )


def _check_term_dims(program: Program) -> None:
    """A term carries no dim the given entry it adds to does not name."""
    for name, entry in program.expressions.items():
        if entry.adds_to is not None:
            stated = program.given.expressions[entry.adds_to].dims
            if extra := [d for d in entry.dims if d not in stated]:
                raise DimensionError(
                    f"Named expression '{name}': it adds to {entry.adds_to!r} over {extra}, which the given entry's "
                    f'dims {list(stated)} do not name. Add {extra} to those dims, or leave them out of the term.'
                )


def _check_variable(
    name: str,
    declared: VariableSpec,
    program: Program,
    bounds: tuple[Expression | None, Expression | None],
    spec: Spec,
) -> None:
    frame, context = frozenset(declared.dims), f"Variable '{name}'"
    _check_condition_dims(program.variables[name].where, frame, context, spec)
    for side, bound in zip(('lower', 'upper'), bounds, strict=True):
        if bound is not None and (outside := frozenset(bound.dims) - frame):
            written = getattr(declared.bounds, side)
            raise DimensionError(_bound_refusal(f'{context}: bounds.{side}', written, bound, outside, frame, spec))


def _check_named_expression(name: str, expression: Expression, frame: frozenset[str], spec: Spec) -> None:
    if not isinstance(expression, Cases):
        indexed = _check_value_dims(expression, frame, f"Named expression '{name}'", spec, 'body')
        _check_dims_indexed(name, frame, indexed, 'the expression is not')
        return
    indexed = frozenset[str]()
    for region, label in zip(expression.regions, [*spec.expressions[name].cases, None], strict=True):
        context = case_context(name, label)
        if label is not None:
            _check_condition_dims(region.when, frame, context, spec)
        indexed |= _check_value_dims(region.value, frame, context, spec, 'value') | frozenset(region.when.dims)
    _check_dims_indexed(name, frame, indexed, 'no case value and no `when:` is')


def _check_constraint(name: str, constraint: Constraint, spec: Spec) -> None:
    frame, context = frozenset(constraint.dims), f"Constraint '{name}'"
    _check_condition_dims(constraint.where, frame, context, spec)
    got = frozenset((*constraint.lhs.dims, *constraint.rhs.dims))
    if got == frame:
        return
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


def _check_value_dims(node: Expression, frame: frozenset[str], context: str, spec: Spec, noun: str) -> frozenset[str]:
    """A named expression's body, or a region's value, carries only dims its ``dims:`` gives; those it carries come back."""
    got = frozenset(node.dims)
    if stray := sorted(got - frame):
        rewrite = _member_rewrite(stray, frame, spec, (node,)) or f'Add them to dims:, or take them out of the {noun}'
        raise DimensionError(
            f'{context}: the {noun} carries dims {stray} outside the dims: {sorted(frame)}. {rewrite}.'
        )
    return got


def _check_dims_indexed(name: str, declared: frozenset[str], indexed: frozenset[str], subject: str) -> None:
    """A declared ``dims:`` gives only dims the expression is indexed over, so the entry stands for its expression."""
    if extra := sorted(declared - indexed):
        raise DimensionError(
            f"Named expression '{name}': dims: gives {extra}, but {subject} indexed over {extra}. A named "
            f'expression stands for its expression, so dims: gives only the dimensions it is indexed over. Take '
            f"{extra} out of dims:; an expression that reads '{name}' still repeats it along its own other dims."
        )


def _check_condition_dims(mask: Mask | None, frame: frozenset[str], context: str, spec: Spec) -> None:
    """A condition may only test dims the frame carries, since reducing an outside dim to fit would fail open."""
    if mask is None or frame.issuperset(mask.dims):
        return

    for atom in mask.atoms:
        if not (outside := [d for d in atom.dims if d not in frame]):
            continue
        rewrite = (
            _member_rewrite(outside, frame, spec, read=_name_read(atom))
            or 'Add them to dims:, or test a name over the declared dims'
        )
        raise DimensionError(
            f'{context}: {_atom_text(atom)} reads dims {outside} outside the declared dims {sorted(frame)}. {rewrite}.'
        )


def _name_read(atom: Atom) -> str | None:
    """The parameter or variable *atom* tests by name, which a member rewrite reads through; ``None`` for any other."""
    match atom:
        case (
            ParameterReference(name=name)
            | Defined(operand=ParameterReference(name=name) | VariableReference(name=name))
        ):
            return name
        case Comparison(left=ParameterReference(name=name), right=Constant()):
            return name
    return None


def _atom_text(atom: Atom) -> str:
    """What a refusal calls the name or the construct one atom of a condition tests."""
    if (name := _name_read(atom)) is not None:
        kind = 'variable' if isinstance(atom, Defined) and isinstance(atom.operand, VariableReference) else 'parameter'
        return f"where-{kind} '{name}'"
    match atom:
        case Comparison(left=Label(column=None) | Position() as left):
            return f"where-dimension '{left.dimension}'"
        case Comparison(left=Label(column=column)) | Defined(operand=Label(column=column)) if column is not None:
            return f"the dimension table of '{column.table}'"
        case Comparison(left=Count(over=over)):
            return f'a count over {listed(over)}'
        case Translate(along=along):
            return f"a condition translated along '{along}'"
        case Join(columns=columns):
            return f"a condition read through '{columns.name}'"
        case Comparison():
            return 'a comparison of expressions'
        case ParameterReference() | Defined():
            msg = f'{atom!r} is read by name'
            raise AssertionError(msg)
    assert_never(atom)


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

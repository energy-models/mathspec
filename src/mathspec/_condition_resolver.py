# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The condition walk of name resolution: a parsed condition into the program's typed conditions.

A bare name, a column of a dimension table, a comparison, a count and a condition read
through a dimension table or along a dimension are each typed here against the namespace, and a
comparison of expressions hands its sides to the expression walk.
[`mathspec._resolution`][] holds the namespace and the doors that call this.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, NamedTuple

import mathspec._degree as degree
from mathspec._dimensions import join_dims, sorted_dims
from mathspec._divisors import zero_divisor_refusals
from mathspec._expression_resolver import ExpressionResolver, condition_compared
from mathspec._grammar import NO_INFINITY
from mathspec._messages import listed, tuples_of
from mathspec._operators import CONDITION_CALLS
from mathspec._syntax import (
    AndNode,
    BooleanNode,
    ColumnsNode,
    ComparisonNode,
    FunctionCallNode,
    KeywordNode,
    NameListNode,
    NameNode,
    NotNode,
    OrNode,
    ParsedNode,
    literal_number,
    names_in,
    nodes,
    shown,
)
from mathspec.errors import DimensionError, LanguageError, SchemaError, did_you_mean
from mathspec.program import (
    Add,
    And,
    BooleanLiteral,
    ComparisonOperator,
    Condition,
    Constant,
    CountComparison,
    DimensionComparison,
    DimensionPosition,
    DimensionTableComparison,
    DimensionTableDefined,
    DimensionTablePairComparison,
    Divide,
    Expression,
    ExpressionComparison,
    Join,
    JoinedCondition,
    Mask,
    Multiply,
    Negate,
    Not,
    Or,
    ParameterComparison,
    ParameterDefined,
    Power,
    TranslatedCondition,
    VariableDefined,
    carries_variable,
    condition_children,
    variables_of,
    walk,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mathspec._resolution import Namespace
    from mathspec.program import DeclaredDtype, DimensionTable, JoinColumns
    from mathspec.spec import ParameterSpec

GIVEN_IN_A_CONDITION = (
    'A given expression may hold a variable, and a condition is read before variables exist — it may test '
    'parameters and dimension coordinates only.'
)


class _Entry(NamedTuple):
    """A side of a comparison that names one entry: bare, or as one column of a dimension table."""

    name: str
    column: str | None = None

    def __str__(self) -> str:
        return self.name if self.column is None else f'{self.name}[{self.column}]'


class _Plain(NamedTuple):
    """A comparison read as ``name <op> literal`` or ``name <op> name`` — the shape the dtype rules are written for.

    ``value`` is a number, a quoted label, or a name still to look up.
    """

    left: _Entry
    op: ComparisonOperator
    value: float | str | _Entry


def has_every_row(declared: ParameterSpec) -> bool:
    """Whether *declared* has a row at every coordinate, so its bare name drops none: ``missing:`` refuses every missing row, and no ``where:`` limits it."""
    return set(declared.readings) == {'refused'} and declared.where is None


def labelled(columns: JoinColumns) -> str | None:
    """The condition that a join on *columns* finds a label, ``subject[mapping]`` for each mapping it reads that may give none.

    ``None`` where every mapping it reads is under ``missing: refused``.
    """
    partial = [role for role in columns.dropped if role in columns.table.partial]
    return ' AND '.join(f'{columns.name}[{role}]' for role in partial) or None


def _any_tuple(name: str, members: tuple[str, ...], outside: list[str]) -> str:
    """The test of the tuples of *name*, counted over the members in *outside*.

    An entry short of a member cannot test a tuple at its coordinates, so the
    rewrite asks whether any tuple matches.
    """
    spelling = tuples_of(name, members)
    return f'count({spelling}, over={shown(tuple(sorted(outside)))}) >= 1' if outside else spelling


def _bare_parameters(condition: Condition) -> Iterator[str]:
    """The parameters *condition* names bare, less those under an ``at`` that may find no label.

    ``at(ch, by=g[h])`` tests ``ch`` only where ``g[h]`` has a label, so a
    mapping that may have none hides the name under it.
    """
    match condition:
        case ParameterDefined(name=name):
            yield name
        case JoinedCondition(operand=Mask(root=ParameterDefined()), columns=by) if (
            by.table.missing_at(by.dropped) != 'refused'
        ):
            return
        case JoinedCondition(operand=mask) | TranslatedCondition(operand=mask) | CountComparison(condition=mask):
            yield from _bare_parameters(mask.root)
        case _:
            for child in condition_children(condition):
                yield from _bare_parameters(child)


@dataclass(frozen=True)
class ConditionResolver:
    """One resolution walk over a condition, and the things every step of it reads.

    A node that cannot be typed comes back as ``None`` with its refusal
    appended to ``errors``; every sibling is still read, so a mask with two
    faults reports both. ``frame`` is the dims of the entry the condition is
    read in, or ``None`` where it has none, as a named condition has. It decides the view each dimension table is read in
    ([`view`][mathspec.program.DimensionTable.view]): keyed by its dimension where the
    frame is over the dimension, and by its members otherwise. A side
    that is an expression is built by an [`ExpressionResolver`][] over
    the same namespace.
    """

    ns: Namespace
    context: str
    errors: list[str]
    frame: frozenset[str] | None = None

    @property
    def _expressions(self) -> ExpressionResolver:
        return ExpressionResolver(self.ns, self.context, self.errors, frame=self.frame)

    def _table(self, name: str) -> DimensionTable:
        """The view of dimension table *name* that the frame reads.

        It is the flat view where the frame is over a member of the dimension
        and not over the dimension, or where there is no frame. A frame over
        neither reads the dimension table keyed by its dimension, and the dim rules
        refuse the read.
        """
        table = self.ns.tables[name]
        if table.flat is None or self.frame is None:
            return table.view(())
        over_member = bool(self.frame & {table.flat.dim(role) for role in table.flat.key})
        return table.flat if name not in self.frame and over_member else table

    def _within(self, frame: frozenset[str] | None) -> ConditionResolver:
        """This walk at the operand of a call, whose frame is *frame*."""
        return replace(self, frame=frame)

    def resolve(self, node: ParsedNode) -> Condition | None:
        """The condition *node* stands for, or ``None`` with its refusals appended.

        On top of what ``build`` refuses, a bare parameter that is true at
        every coordinate is refused.
        """
        condition = self.build(node)
        if condition is None:
            return None
        refusals = [refusal for name in _bare_parameters(condition) if (refusal := self._always_true_refusal(name))]
        self.errors.extend(refusals)
        return None if refusals else condition

    def _always_true_refusal(self, name: str) -> str | None:
        """The refusal of the bare name of a parameter that is not ``bool`` and has every row, or ``None``."""
        declared = self.ns.spec.parameters.get(name)
        if declared is None or declared.dtype == 'bool' or not has_every_row(declared):
            return None
        rewrite = (
            f'Declare `missing: absent`, or compare the label: where: "{name} == \'...\'".'
            if declared.dtype == 'str'
            else f'Declare `missing: absent` or a value, or compare the value: where: "{name} > 0".'
        )
        return (
            f"{self.context}: '{name}' is declared dtype: {declared.dtype}, and missing: refuses every "
            f'missing row, so the bare name is true at every coordinate. {rewrite}'
        )

    def build(self, node: ParsedNode) -> Condition | None:
        """The condition *node* stands for, or ``None`` with its refusal appended."""
        if isinstance(node, BooleanNode):
            return BooleanLiteral(node.value)
        if isinstance(node, NameNode):
            return self._bare_name(node)
        if isinstance(node, ComparisonNode):
            return self._comparison(node)
        if isinstance(node, ColumnsNode):
            return self._column_defined(node)
        if isinstance(node, FunctionCallNode):
            return self._condition_call(node)
        if isinstance(node, NotNode):
            inner = self.build(node.operand)
            return None if inner is None else Not(inner)
        if isinstance(node, AndNode | OrNode):
            left, right = self.build(node.left), self.build(node.right)
            if left is None or right is None:
                return None
            return And(left, right) if isinstance(node, AndNode) else Or(left, right)
        self.errors.append(_not_a_condition(self.context, node))
        return None

    @property
    def conditions(self) -> frozenset[str]:
        """Every named condition this file declares or is given."""
        return self.ns.conditions | self.ns.given_conditions

    def _bare_name(self, node: NameNode) -> Condition | None:
        """A bare name: a named condition's body, a parameter's definedness, a tuple of a dimension with members, or a variable's existence."""
        ns, context = self.ns, self.context
        if node.name in ns.conditions:
            try:
                return ns.condition(node.name, context, self.frame)
            except SchemaError as e:
                self.errors.append(str(e))
                return None
        match ns.kind(node.name):
            case None:
                self.errors.append(ns.unknown(node.name, context, allow_dims=True))
            case 'parameter':
                return ParameterDefined(node.name, ns.leaf_dims[node.name])
            case 'dimension':
                members = ns.spec.dimensions[node.name].members
                if members and node.name not in (self.frame or ()):
                    self.errors.append(
                        f"{context}: '{node.name}' is a dimension with members, and its bare name is one label of "
                        f'it. Test the tuples it lists by naming every member: where: "{tuples_of(node.name, members)}".'
                    )
                    return None
                compared = f"{node.name}[{members[0]}] == '...'" if members else f'{node.name} > 0'
                self.errors.append(
                    f"{context}: '{node.name}' is a dimension, and a bare dimension "
                    f'name is true at every coordinate. '
                    f'Remove it, or compare it: where: "{compared}".'
                )
            case 'variable':
                return VariableDefined(node.name, ns.leaf_dims[node.name])
        return None

    def _operand(self, call: FunctionCallNode) -> Mask | None:
        """The one condition *call* reads, held to the keywords [`CONDITION_CALLS`][] gives the operator over a condition.

        The arithmetic forms of these operators take more — an ``edge=``, a
        ``within=`` — and each is refused rather than ignored, since a
        condition answers the vacated coordinate itself and a grouped form
        has nobody asking for it yet.
        """
        name = call.name
        required, usage = CONDITION_CALLS[name]
        if len(call.args) != 1:
            self.errors.append(
                f'{self.context}: {name}() over a condition reads one condition, and this call passes '
                f'{len(call.args)}. Write {usage}.'
            )
            return None
        if (condition := self._within(self._operand_frame(call)).build(call.args[0])) is None:
            return None
        keys = [f'{key}=' for key in required]
        if missing := [f'{key}=' for key in required if key not in call.kwargs]:
            self.errors.append(f'{self.context}: {name}(<condition>) needs {listed(missing)}.')
            return None
        if extra := sorted(set(call.kwargs) - set(required)):
            self.errors.append(
                f'{self.context}: {name}(<condition>) does not take {listed([f"{key}=" for key in extra])}. '
                f'It takes only {listed(keys)}.'
            )
            return None
        return Mask(condition)

    def _operand_frame(self, call: FunctionCallNode) -> frozenset[str] | None:
        """The frame of the condition *call* reads, or ``None`` where this walk has none.

        A count is over the dimension it counts along as well. An ``at``
        through a dimension with members gathers onto the dimension or
        spreads from it, so its operand is over the dimension where the frame
        is not, and the reverse. Where the frame is over the dimension, the
        operand is also over the dimensions of the columns the ``at`` reads,
        so a test of the tuples of another dimension finds those members.
        """
        if self.frame is None:
            return None
        if (over := call.kwargs.get('over')) is not None and (names := names_in(over)):
            return self.frame | set(names)
        by = call.kwargs.get('by')
        if isinstance(by, ColumnsNode) and by.table in self.ns.tables and self.ns.tables[by.table].flat is not None:
            if by.table in self.frame:
                table = self.ns.tables[by.table]
                read = {table.dim(c) for c in by.columns if c in table.roles}
                return (self.frame - {by.table}) | read
            return self.frame ^ {by.table}
        return self.frame

    def _column_defined(self, node: ColumnsNode) -> Condition | None:
        """``subject[mapping]`` alone: true where the row at the frame's coordinates has a label in the mapping.

        ``dimension[members]`` alone, naming every member of a dimension with
        members, is true at the tuples the dimension lists.
        """
        ns, context, name = self.ns, self.context, node.table
        members = ns.spec.dimensions[name].members if name in ns.spec.dimensions else ()
        if set(node.columns) & set(members):
            return self._tuples_listed(node, members)
        if len(node.columns) != 1:
            each = ' AND '.join(f'{name}[{column}]' for column in node.columns)
            self.errors.append(
                f"{context}: '{node}' names {len(node.columns)} columns, and a condition tests one. Test each "
                f'column on its own: {each}.'
            )
            return None
        (column,) = node.columns
        if name not in ns.tables:
            self.errors.append(
                ns.unknown(name, context, allow_dims=True) if ns.kind(name) is None else _no_columns(ns, context, node)
            )
            return None
        shape = self._table(name)
        if column not in shape.values:
            self.errors.append(_not_a_column(context, str(node), column, name, shape))
            return None
        if shape.missing_at((column,)) == 'refused':
            rewrite = (
                f'declare the mapping missing: absent under mappings: {name}:'
                if column in dict(ns.spec.mappings.get(name, {}))
                else f"compare the label: {node} == '...'"
            )
            self.errors.append(
                f"{context}: '{node}' is true at every coordinate, because every {name} has a label there. "
                f'Remove it, or {rewrite}.'
            )
            return None
        return DimensionTableDefined(name, tuple(sorted(shape.dim(k) for k in shape.key)), column)

    def _tuples_listed(self, node: ColumnsNode, members: tuple[str, ...]) -> DimensionTableDefined | None:
        """``dimension[members]`` alone: true at the tuples the dimension lists, read at its members.

        It names every member and nothing else, because a tuple is one label
        and a condition reads the members of a dimension only through a
        spelling that names them. In an entry over the dimension every
        coordinate is a tuple it lists.
        """
        name = node.table
        outside = [] if self.frame is None or name in self.frame else [m for m in members if m not in self.frame]
        spelling = _any_tuple(name, members, outside)
        if sorted(node.columns) != list(members):
            self.errors.append(
                f"{self.context}: '{node}' names {listed(list(node.columns))}, and a test of the tuples of "
                f"'{name}' names every member of it once, and nothing else: {spelling}."
            )
            return None
        if name in (self.frame or ()):
            self.errors.append(
                f"{self.context}: '{node}' is true at every coordinate of an entry over '{name}'. Remove it."
            )
            return None
        if outside:
            them = 'it' if len(outside) == 1 else 'them'
            self.errors.append(
                f"{self.context}: '{node}' reads {listed(outside)}, which the entry is not over. Add {them} to "
                f'dims:, or test whether a tuple of {name!r} matches: {spelling}.'
            )
            return None
        return DimensionTableDefined(name, members)

    def _condition_call(self, node: FunctionCallNode) -> Condition | None:
        """``shift(<condition>, along=, offset=)`` or ``at(<condition>, by=dimension[column])`` — the two operators that read a condition and answer one.

        ``count`` answers a number, so it stands on a comparison's side and
        [`_count`][] reads it there. Anything else naming a condition is
        refused here rather than resolved into arithmetic it cannot be.
        """
        context = self.context
        if node.name == 'count':
            self.errors.append(
                f'{context}: count() answers a number, and a condition is true or false. Compare it: '
                f'count(<condition>, over=<dimension>) <op> <integer>.'
            )
            return None
        if node.name not in ('shift', 'at'):
            self.errors.append(
                f"{context}: '{node.name}()' does not read a condition, and only shift(), at() and count() do. "
                f'Compare the condition, or name a parameter carrying it.'
            )
            return None
        if (mask := self._operand(node)) is None:
            return None
        if node.name == 'at':
            return self._joined(node, mask)
        along = node.kwargs['along']
        offset = literal_number(node.kwargs['offset'])
        if not isinstance(along, NameNode) or self.ns.kind(along.name) != 'dimension':
            self.errors.append(
                f'{context}: shift(<condition>, along=) is not a declared dimension. Name a declared dimension.'
            )
            return None
        if offset is None or not offset.value.is_integer():
            self.errors.append(
                f'{context}: shift(<condition>, offset=) is not a literal whole number. Write an integer.'
            )
            return None
        if along.name not in mask.dims:
            self.errors.append(
                f"{context}: shift(<condition>, along='{along.name}') steps along a dimension the condition does "
                f'not read. Step along one of {listed(list(mask.dims))}.'
            )
            return None
        if self.ns.unordered(along.name):
            self.errors.append(
                self.ns.unordered_refusal(context, f'shift(<condition>, along={along.name})', along.name)
            )
            return None
        return TranslatedCondition(mask, along.name, int(offset.value), mask.dims)

    def _joined(self, node: FunctionCallNode, mask: Mask) -> Condition | None:
        """``at(<condition>, by=dimension[column])`` — the condition read through a dimension table, as ``at`` reads an array.

        The columns are read by the rules an expression's ``at`` is, so the one
        refusal a file meets for a bad read is the same in a ``where:`` and in
        an expression.
        """
        columns = self._expressions.columns_ref(node.kwargs['by'], 'at', 'by')
        by = None if columns is None else self._expressions.lookup(columns, frozenset(mask.dims))
        if by is None:
            return None
        try:
            dims = join_dims(by, frozenset(mask.dims), self.context, 'the condition', self.ns.spec)
        except DimensionError as refusal:
            self.errors.append(self.ns.refused_dims(refusal))
            return None
        return JoinedCondition(mask, by, sorted_dims(dims))

    def _count(self, call: FunctionCallNode, node: ComparisonNode) -> Condition | None:
        """``count(<condition>, over=<dims>) <op> <integer>`` — how many coordinates the condition admits.

        The reduction leaves every dim but those in ``over``, so the count is
        one number per remaining coordinate and a claim about each group needs
        no word for the group. Over a list, it counts the combinations of their
        labels.
        """
        context = self.context
        if (mask := self._operand(call)) is None:
            return None
        names = names_in(call.kwargs['over'])
        if not names or any(self.ns.kind(n) != 'dimension' for n in names):
            self.errors.append(
                f'{context}: count(<condition>, over=) is not a declared dimension. Name a declared dimension, '
                f'or a list of them.'
            )
            return None
        if len(set(names)) != len(names):
            self.errors.append(
                f'{context}: count(…, over={shown(names)}) names a dimension twice. Name each once: '
                f'over={shown(tuple(sorted(set(names))))}.'
            )
            return None
        over = tuple(sorted(names))
        value = literal_number(node.right)
        if value is None or not value.value.is_integer():
            self.errors.append(
                f'{context}: a count is compared against a value that is not a literal whole number. '
                f'Write count(…, over={shown(over)}) {node.op} <integer>.'
            )
            return None
        if (decided := _decided_count(node.op, value.value)) is not None:
            self.errors.append(
                f'{context}: count(…, over={shown(over)}) {node.op} {value} holds at {decided} coordinate, because '
                f'a count is never negative. Delete the comparison, or write the bound it means.'
            )
            return None
        if unread := [n for n in over if n not in mask.dims]:
            read = tuple(n for n in over if n in mask.dims)
            rewrite = f'Write over={shown(read)}.' if read else f'Count along one of {listed(mask.dims)}.'
            self.errors.append(
                f'{context}: count(<condition>, over={shown(over)}) counts along {listed(unread)}, which the '
                f'condition does not read. {rewrite}'
            )
            return None
        dims = tuple(d for d in mask.dims if d not in over)
        return CountComparison(mask, over, node.op, value.value, dims)

    def _comparison(self, node: ComparisonNode) -> Condition | None:
        """``side <op> side``, read for what each side is.

        A ``count()`` or a ``position()`` call on the left is the form of
        that name. A name against a literal or a second column is the plain
        form the dtype rules are written for, unless a side names a parameter
        or an ``expressions:`` entry against the other, which is arithmetic
        however plain it looks. Everything else is a comparison of
        expressions.
        """
        if isinstance(node.left, FunctionCallNode) and node.left.name == 'count':
            return self._count(node.left, node)
        if isinstance(node.left, FunctionCallNode) and node.left.name == 'position':
            return self._position(node.left, node)
        for side in (node.left, node.right):
            if isinstance(side, ColumnsNode) and len(side.columns) != 1:
                each = ' AND '.join(f'{side.table}[{column}] == …' for column in side.columns)
                self.errors.append(
                    f"{self.context}: '{side}' names {len(side.columns)} columns, and a comparison reads one "
                    f"column of '{side.table}'. Compare each column on its own: {each}."
                )
                return None
            if isinstance(side, NameNode) and side.name in self.conditions:
                self.errors.append(condition_compared(side.name, self.context))
                return None
        plain = self._plain(node)
        if plain is None:
            return self._expression_comparison(node)
        return self._plain_comparison(plain)

    def _plain(self, node: ComparisonNode) -> _Plain | None:
        """The comparison as ``name <op> literal`` or ``name <op> name``, or ``None`` where the language reads it as arithmetic.

        A side that is arithmetic makes it so, and so does a name that is a
        value — a parameter or an ``expressions:`` entry — against another,
        however plain the two look.
        """
        ns = self.ns
        left, right = _entry(node.left), node.right
        value: float | str | _Entry | None
        if isinstance(right, KeywordNode):
            value = right.value
        elif (literal := literal_number(right)) is not None:
            value = literal.value
        else:
            value = _entry(right)
            if (
                value is not None
                and value.column is None
                and (value.name in ns.bodies or ns.kind(value.name) == 'parameter')
            ):
                return None
        if left is None or value is None or (left.column is None and left.name in ns.bodies):
            return None
        return _Plain(left, node.op, value)

    def _expression_comparison(self, node: ComparisonNode) -> ExpressionComparison | None:
        """``expression <op> expression``: each side expanded, typed and held to what a mask may read.

        A side is read as an expression is — macros and named expressions
        expand, every operator and dim rule applies — except that it names no
        variable and no dual, since a mask is built before either exists.
        """
        ns, context = self.ns, self.context
        found = len(self.errors)
        sides: list[Expression] = []
        for side in (node.left, node.right):
            if isinstance(side, ColumnsNode | KeywordNode):
                self.errors.append(_not_arithmetic(context, side))
                continue
            if any(isinstance(n, FunctionCallNode) and n.name == 'count' for n in nodes(side)):
                self.errors.append(
                    f'{context}: count() is not alone on the left of its comparison. '
                    f'Write count(<condition>, over=<dimension>) <op> <integer>.'
                )
                continue
            if (resolved := self._expressions.build(side)) is not None:
                sides.append(resolved)
        if len(self.errors) > found:
            return None
        assert len(sides) == 2, 'a side of a condition builds or refuses, since a condition holds no formal'
        dims: set[str] = set()
        for side in sides:
            if given := sorted(variables_of(side) & set(ns.spec.given.expressions)):
                self.errors.append(
                    f'{context}: a condition compares expressions, and one side reads the given expression '
                    f'{given[0]!r}. {GIVEN_IN_A_CONDITION}'
                )
            elif carries_variable(side):
                self.errors.append(
                    f'{context}: a condition compares expressions, and one side names a variable. Test only '
                    f'parameters and dimension coordinates.'
                )
            elif degree.calls_dual(side):
                self.errors.append(
                    f'{context}: a condition compares expressions, and one side reads a dual. Test only parameters '
                    f'and dimension coordinates.'
                )
            elif (filled := _filled(side)) is not None:
                self.errors.append(
                    f'{context}: at(missing={filled:g}) is in a condition, and a lookup in a condition does not '
                    f"take 'missing='. The comparison is false where the lookup reads nothing. Leave missing= out."
                )
            else:
                try:
                    degree.check_expression(side, context)
                    dims |= set(side.dims)
                except LanguageError as e:
                    self.errors.append(str(e))
                self.errors.extend(zero_divisor_refusals(side, context, ns.spec.parameters, {}))
        if len(self.errors) > found:
            return None
        left, right = sides
        if self._expressions.met(left, right, f'{node.left} {node.op} {node.right}'):
            return None
        if all(_is_number(side) for side in sides):
            self.errors.append(
                f"{context}: '{node.left} {node.op} {node.right}' compares two numbers. Name the parameter one "
                f'side stands for, or remove the comparison.'
            )
            return None
        return ExpressionComparison(left, node.op, right, sorted_dims(dims))

    def _position(self, call: FunctionCallNode, node: ComparisonNode) -> DimensionPosition | None:
        """``position(dim[, within=dimension[column]]) <op> i``: the name a dimension, the dimension table keyed over it."""
        ns, context = self.ns, self.context
        shape = _position_shape(call)
        if shape is None:
            self.errors.append(
                f'{context}: this position() call is not of the form '
                f'position(<dim>[, within=<dimension>[<column>]]). Write it in that form.'
            )
            return None
        dimension, within = shape
        index = literal_number(node.right)
        if index is None or not index.value.is_integer():
            self.errors.append(
                f'{context}: position({dimension}) is compared against a value that is not a literal integer. '
                f'Write position({dimension}) {node.op} <integer>, where 0 is first and -1 is last.'
            )
            return None
        position = int(index.value)
        if dimension not in ns.dimensions:
            self.errors.append(
                f"{context}: position() counts along a dimension's coordinates, and "
                f"'{dimension}' is {_declared_as(ns, dimension)}. "
                f'{did_you_mean(dimension, ns.dimensions, label="Dimensions")}'
            )
            return None
        if ns.unordered(dimension):
            self.errors.append(ns.unordered_refusal(context, f'position({dimension})', dimension))
            return None
        if within is None:
            return DimensionPosition(dimension, node.op, position)
        columns = self._expressions.columns_ref(within, 'position', 'within')
        partition = (
            None
            if columns is None
            else self._expressions.partition(columns, 'position', dimension, self.frame or frozenset())
        )
        if partition is None:
            return None
        return DimensionPosition(dimension, node.op, position, partition)

    def _plain_comparison(self, plain: _Plain) -> Condition | None:
        """``name <op> literal``, or the one structural form ``table <op> table``.

        A bare word on the right that the file declares nowhere is the label
        it spells, as ``tech == wind`` is.
        """
        ns, context = self.ns, self.context
        left, op = plain.left, plain.op
        named = [side for side in (left, plain.value) if isinstance(side, _Entry)]
        for side in named:
            if side.column is not None and (kind := _side_kind(ns, side)) != 'table':
                self.errors.append(
                    ns.unknown(side.name, context, allow_dims=True)
                    if kind is None
                    else _no_columns(ns, context, ColumnsNode(side.name, (side.column,)))
                )
                return None
        value: float | str
        if not isinstance(plain.value, _Entry):
            value = plain.value
        elif (rhs_kind := _side_kind(ns, plain.value)) is None:
            value = plain.value.name
        elif rhs_kind == 'table' and _side_kind(ns, left) == 'table':
            return self._table_pair(left, op, plain.value)
        else:
            given = plain.value.name in ns.spec.given.expressions
            self.errors.append(_declared_rhs_error(context, left, op, plain.value, rhs_kind, given=given))
            return None

        kind = _side_kind(ns, left)
        if kind is None:
            self.errors.append(ns.unknown(left.name, context, allow_dims=True))
            return None
        column = None
        dtype: DeclaredDtype | None = None
        labelled: str | None = None
        if kind == 'table':
            column = self._table_column(left, op)
            if column is None:
                return None
            labelled = self._table(left.name).dim(column)
            dtype = ns.dtypes[labelled]
        elif kind in ('parameter', 'dimension'):
            dtype = ns.dtypes[left.name]
            labelled = left.name if kind == 'dimension' else None
        if labelled is not None and (members := ns.spec.dimensions[labelled].members):
            keyed = self._table(labelled).key == (labelled,)
            member = f'{labelled}[{members[0]}]' if keyed else members[0]
            self.errors.append(
                f"{context}: '{left}' compares a label of '{labelled}', and '{labelled}' lists its members, "
                f'so it has no label to compare. Compare a member: {member} {op} {value!r}.'
            )
            return None
        typed: float | str | datetime.date = value
        if dtype is not None:
            checked = self._typed_literal(left, op, value, dtype)
            if checked is None:
                return None
            typed = checked
        if labelled in ns.one_of and typed not in ns.one_of[labelled]:
            alias = ns.alias_of(labelled)
            named = f"'{labelled}', an alias of '{alias}'" if alias else f"'{labelled}'"
            self.errors.append(
                f'{context}: {typed!r} is not a label of {named}, which allows only '
                f'{list(ns.one_of[labelled])}. Write one of them, or add {typed!r} to the one_of of '
                f"'{alias or labelled}'."
            )
            return None

        match kind:
            case 'parameter':
                assert not isinstance(typed, datetime.date)
                return ParameterComparison(left.name, op, typed, ns.leaf_dims[left.name])
            case 'dimension':
                return DimensionComparison(left.name, op, typed)
            case 'table':
                assert column is not None
                shape = self._table(left.name)
                return DimensionTableComparison(
                    left.name, column, op, typed, tuple(sorted(shape.dim(k) for k in shape.key))
                )
            case 'variable' if left.name in ns.spec.given.expressions:
                self.errors.append(
                    f"{context}: where references the given expression '{left.name}'. {GIVEN_IN_A_CONDITION}"
                )
            case 'variable':
                self.errors.append(
                    f"{context}: where references variable '{left.name}'. Test only parameters "
                    f'and dimension coordinates.'
                )
        return None

    def _table_pair(self, left: _Entry, op: ComparisonOperator, right: _Entry) -> DimensionTablePairComparison | None:
        """``dimension[a] <op> dimension[b]``: a non-key column of each, read at keys over the same dimensions."""
        ns = self.ns
        left_column, right_column = self._table_column(left, op), self._table_column(right, op)
        if left_column is None or right_column is None:
            return None
        shape, other = self._table(left.name), self._table(right.name)
        refusal = _table_pair_error(self.context, (left, shape, left_column), op, (right, other, right_column), ns)
        if refusal is not None:
            self.errors.append(refusal)
            return None
        dims = tuple(sorted(shape.dim(k) for k in shape.key))
        return DimensionTablePairComparison(left.name, left_column, right.name, right_column, op, dims)

    def _table_column(self, side: _Entry, op: ComparisonOperator) -> str | None:
        """The non-key column a where-comparison on the dimension table *side* names reads, or the refusal.

        A comparison reads one label per coordinate, so the column is one the
        key of the view determines: a mapping, or a member where the frame is
        over the dimension.
        """
        context, name, column, spelling = self.context, side.name, side.column, str(side)
        assert column is not None, 'a bare name is no table'
        shape = self._table(name)
        if column in shape.key:
            self.errors.append(
                f"{context}: '{spelling}': '{column}' is a key column of '{name}' here, where the entry is over the "
                f"members. Compare the coordinate itself, {shape.dim(column)} {op} <label>, or compare a mapping of '{name}'."
            )
            return None
        if column not in shape.values:
            self.errors.append(_not_a_column(context, spelling, column, name, shape))
            return None
        return column

    def _inequality_rewrite(self, left: _Entry, op: ComparisonOperator, dtype: DeclaredDtype) -> str:
        """What to write in place of an inequality on a value whose dtype does not define one.

        Only an ordered dimension has a place to select by, so only it is told
        about ``position()``; everywhere else that hint names a construct that
        cannot apply.
        """
        if dtype == 'bool':
            return f"Test the bare name, '{left}' or 'not {left}'"
        name = left.name
        if left.column is None and self.ns.kind(name) == 'dimension' and not self.ns.unordered(name):
            return f'Select members by their place with position({name}) {op} n, or compare it with == or !='
        return 'Compare it with == or !=, or precompute the comparison as a boolean parameter'

    def _typed_literal(
        self, left: _Entry, op: ComparisonOperator, value: float | str, dtype: DeclaredDtype
    ) -> float | str | datetime.date | None:
        """The comparison's literal, checked against the declared dtype.

        Getting it wrong is silent: polars reads a datetime column against an
        integer as an epoch offset, so ``snapshot > 0`` drops every coordinate
        before 1970 without a word (#460). Returns ``None`` once it has recorded
        an error.
        """
        context = self.context

        if op not in ('==', '!=') and dtype not in _INEQUALITY_DTYPES:
            rewrite = self._inequality_rewrite(left, op, dtype)
            self.errors.append(f"{context}: '{left}' has dtype '{dtype}', on which {op} is not defined. {rewrite}.")
            return None

        if dtype == 'datetime':
            if not isinstance(value, str):
                self.errors.append(
                    f"{context}: '{left}' is a datetime dimension, so comparing it to "
                    f'{value!r} compares against 1970-01-01. Quote an ISO date instead: '
                    f"{left} {op} '2030-01-01'."
                )
                return None
            try:
                return (
                    datetime.datetime.fromisoformat(value)
                    if _HAS_TIME.search(value)
                    else datetime.date.fromisoformat(value)
                )
            except ValueError:
                self.errors.append(
                    f"{context}: '{left}' is a datetime dimension and {value!r} is not an "
                    f"ISO date. Write '2030-01-01' or '2030-01-01T06:00'."
                )
                return None

        if dtype == 'str' and not isinstance(value, str):
            self.errors.append(
                f"{context}: '{left}' has dtype 'str', so comparing it to the number "
                f'{value!r} matches no label. Quote it if it is one: {left} {op} '
                f"'{value:g}'."
            )
            return None
        if dtype in ('int', 'float', 'bool') and isinstance(value, str):
            rewrite = NO_INFINITY if value == 'inf' else _number_hint(value)
            self.errors.append(
                f"{context}: '{left}' has dtype '{dtype}', so comparing it to the string "
                f'{value!r} matches nothing. {rewrite}'.rstrip()
            )
            return None
        return value


_HAS_TIME = re.compile(r'[T ]\d')

_ASCII_NUMBER = re.compile(r'-?[0-9]+(\.[0-9]*)?([eE][+-]?[0-9]+)?')


def _number_hint(text: str) -> str:
    """The rewrite for a quoted number, which only a number written with the digits 0 to 9 can take."""
    if _ASCII_NUMBER.fullmatch(text):
        return 'Drop the quotes if it is a number.'
    if any(char.isdecimal() and not char.isascii() for char in text):
        return 'A number is written with the digits 0 to 9, without quotes.'
    return ''


_INEQUALITY_DTYPES: tuple[DeclaredDtype, ...] = ('float', 'int', 'datetime')


def _declared_as(ns: Namespace, name: str) -> str:
    kind = ns.kind(name)
    return f'a {kind}' if kind else 'not declared'


def _side_kind(ns: Namespace, side: _Entry) -> str | None:
    """What a side names: a dimension table where it reads a column of one, so ``connection[unit]`` or an alias's ``from_region[region]`` reads the implied dimension table."""
    return 'table' if side.column is not None and side.name in ns.tables else ns.kind(side.name)


def _entry(side: ParsedNode) -> _Entry | None:
    """The entry a side of a comparison names — bare, or as one column of a dimension table — or ``None`` where it is anything else."""
    if isinstance(side, NameNode):
        return _Entry(side.name)
    if isinstance(side, ColumnsNode) and len(side.columns) == 1:
        return _Entry(side.table, side.columns[0])
    return None


def _position_shape(call: FunctionCallNode) -> tuple[str, ParsedNode | None] | None:
    """``(dim, within)`` off a ``position(...)`` call, or ``None`` where the call is not of that shape."""
    if len(call.args) != 1 or not isinstance(call.args[0], NameNode) or set(call.kwargs) - {'within'}:
        return None
    return call.args[0].name, call.kwargs.get('within')


def _not_a_condition(context: str, node: ParsedNode) -> str:
    """Why *node* may not stand where a condition goes: a label, a list and a column test nothing, and arithmetic is a number."""
    if isinstance(node, KeywordNode):
        return (
            f'{context}: {node} is a quoted label, which is compared against one name. Write the name and the '
            f'comparison before it, as in tech == {node}.'
        )
    if isinstance(node, NameListNode):
        return (
            f'{context}: [{", ".join(node.names)}] is a list of names, which is allowed only as an operator '
            f'argument. Name one entry, or compare one.'
        )
    return f'{context}: \'{node}\' is a number, and a condition is true or false. Compare it: where: "{node} > 0".'


def _decided_count(op: str, value: float) -> str | None:
    """Whether comparing a count with *op* against *value* is settled by the count never being negative.

    Returns ``'every'`` where the comparison always holds, ``'no'`` where it
    never does, and ``None`` where the data decides.
    """
    if value < 0:
        return 'every' if op in ('>', '>=', '!=') else 'no'
    if value == 0 and op in ('>=', '<'):
        return 'every' if op == '>=' else 'no'
    return None


def _filled(side: Expression) -> float | None:
    """The fill of an ``at(missing=)`` under *side*, a macro's or a named expression's included, or ``None``."""
    return next((node.fill for node in walk(side) if isinstance(node, Join) and node.fill is not None), None)


def _is_number(side: Expression) -> bool:
    """Whether *side* is arithmetic over literals alone — a value the language can fold, and a condition may not test."""
    return all(isinstance(n, Constant | Negate | Add | Multiply | Divide | Power) for n in walk(side))


def _not_arithmetic(context: str, side: ColumnsNode | KeywordNode) -> str:
    """Why a dimension table column or a quoted label may not stand on a side of a comparison of expressions."""
    if isinstance(side, ColumnsNode):
        return (
            f"{context}: '{side}' is a dimension table column in arithmetic. Compare it alone against a literal "
            f'or a column, or carry the value in a parameter.'
        )
    return (
        f"{context}: '{side.value}' is a quoted label, which is compared against one name. Put the name alone on "
        f'the other side, or drop the quotes if it is a number.'
    )


def _declared_rhs_error(
    context: str, left: _Entry, op: ComparisonOperator, right: _Entry, kind: str, *, given: bool = False
) -> str:
    """Why the right-hand side of a where-comparison may not name a variable, a dimension table or a dimension.

    A given expression is filed with the variables, and *given* says the name is one.
    """
    value = str(right)
    comparison = f"'{left} {op} {value}'"
    if given:
        return f'{context}: {comparison} compares against the given expression {value!r}. {GIVEN_IN_A_CONDITION}'
    if kind == 'variable':
        return (
            f'{context}: {comparison} compares against variable {value!r}. '
            f'Test only parameters and dimension coordinates.'
        )
    if kind == 'table':
        return (
            f'{context}: {comparison} compares {str(left)!r} against the column {value!r}. Compare against a '
            f'literal, or put a column of a dimension on the left too.'
        )
    if left.column is not None:
        return (
            f'{context}: {comparison} compares the column {str(left)!r} against dimension {value!r}. A condition '
            f'compares a column against a literal or another column, and never against a coordinate. To read an '
            f'operand over {value!r} at the label the column gives, write at(<operand>, by={left}). To add up over '
            f'{left.name!r} for each {value}, write sum(<operand>, over={left.name}, by={left}).'
        )
    return (
        f'{context}: {comparison} compares against dimension {value!r}, and two dimensions cannot be '
        f'compared. If {value!r} is a coordinate, rename the dimension or the coordinate.'
    )


def _table_pair_error(
    context: str,
    left: tuple[_Entry, DimensionTable, str],
    op: ComparisonOperator,
    right: tuple[_Entry, DimensionTable, str],
    ns: Namespace,
) -> str | None:
    """Why two dimension table columns may not be compared, or ``None`` where they may.

    Each side is the entry the file wrote, the view of its dimension table and the
    column. Both dimension tables are read at their keys, so the keys must be over the same
    dimensions or no row carries both; and the two columns must be over one
    dimension, or no value of one is ever a value of the other. Both wrong
    answers are silent, and a build's data library decides which one. Two
    columns over a dimension outside ``_INEQUALITY_DTYPES`` compare only with
    == and !=.
    """
    (left_entry, ls, left_column), (right_entry, rs, right_column) = left, right
    comparison = f"'{left_entry} {op} {right_entry}'"
    left_keys, right_keys = {ls.dim(k) for k in ls.key}, {rs.dim(k) for k in rs.key}
    if left_keys != right_keys:
        return (
            f'{context}: {comparison} compares columns of dimension tables keyed over different dimensions '
            f"('{left_entry.name}' by {sorted(left_keys)}, '{right_entry.name}' by {sorted(right_keys)}). Compare "
            f'columns of one dimension, or of two with the same members.'
        )
    if ls.dim(left_column) != rs.dim(right_column):
        return (
            f"{context}: {comparison} compares '{left_entry}' (a column over '{ls.dim(left_column)}') with "
            f"'{right_entry}' (a column over '{rs.dim(right_column)}'). Compare two columns over the same dimension."
        )
    dtype = ns.dtypes[ls.dim(left_column)]
    if op not in ('==', '!=') and dtype not in _INEQUALITY_DTYPES:
        return (
            f"{context}: {comparison} compares two columns over '{ls.dim(left_column)}', of dtype '{dtype}', "
            f'on which {op} is not defined. Compare them with == or !=, or precompute the comparison as a '
            'boolean parameter.'
        )
    return None


def _no_columns(ns: Namespace, context: str, node: ColumnsNode) -> str:
    """The refusal for ``name[column]`` where *name* is declared and has no dimension table."""
    name = node.table
    if ns.kind(name) == 'dimension':
        return (
            f"{context}: '{node}' reads a column of '{name}', a dimension with no members and no mappings. Declare "
            f'the mapping under mappings: {name}:, as {node.columns[0]}: {{dim: <dimension>}}.'
        )
    return (
        f"{context}: '{node}' reads a column of '{name}', which is a {ns.kind(name)}. Only a dimension with members "
        f'or mappings has columns.'
    )


def _not_a_column(context: str, spelling: str, column: str, name: str, shape: DimensionTable) -> str:
    """The refusal for a column that the view *shape* of dimension table *name* does not have."""
    return f"{context}: '{spelling}': '{column}' is not a column of '{name}', whose columns are {list(shape.roles)}."

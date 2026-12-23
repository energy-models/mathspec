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

from mathspec._dimensions import join_dims, sorted_dims
from mathspec._expression_resolver import (
    ExpressionResolver,
    calls_dual,
    check_expression,
    condition_compared,
    zero_divisor_refusals,
)
from mathspec._grammar import CONDITION_CALLS, NO_INFINITY
from mathspec._messages import listed, tuples_of, unordered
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
    NumberNode,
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

    A node that cannot be typed is ``None`` with its refusal appended, and every
    sibling is still read. ``frame`` is the dims of the entry, and decides the
    [`view`][mathspec.program.DimensionTable.view] each dimension table is read in.
    """

    ns: Namespace
    context: str
    errors: list[str]
    frame: frozenset[str] | None = None

    @property
    def _expressions(self) -> ExpressionResolver:
        return ExpressionResolver(self.ns, self.context, self.errors, frame=self.frame)

    def _table(self, name: str) -> DimensionTable:
        """The view of dimension table *name* the frame reads: flat unless the frame is over the dimension."""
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
        if isinstance(node, NotNode | AndNode | OrNode):
            return self._connective(node)
        self._not_a_condition(node)
        return None

    def _connective(self, node: NotNode | AndNode | OrNode) -> Condition | None:
        """``NOT``, ``AND`` or ``OR`` over the conditions its operands stand for."""
        if isinstance(node, NotNode):
            inner = self.build(node.operand)
            return None if inner is None else Not(inner)
        left, right = self.build(node.left), self.build(node.right)
        if left is None or right is None:
            return None
        return And(left, right) if isinstance(node, AndNode) else Or(left, right)

    def _not_a_condition(self, node: ParsedNode) -> None:
        """Refuse a label, a list or a number written where a condition goes."""
        if isinstance(node, KeywordNode):
            self.errors.append(
                f'{self.context}: {node} is a quoted label, which is compared against one name. Write the name and '
                f'the comparison before it, as in tech == {node}.'
            )
        elif isinstance(node, NameListNode):
            self.errors.append(
                f'{self.context}: [{", ".join(node.names)}] is a list of names, which is allowed only as an operator '
                f'argument. Name one entry, or compare one.'
            )
        else:
            self.errors.append(
                f"{self.context}: '{node}' is a number, and a condition is true or false. Compare it: where: "
                f'"{node} > 0".'
            )

    @property
    def conditions(self) -> frozenset[str]:
        """Every named condition this file declares or is given."""
        return self.ns.conditions | self.ns.given_conditions

    def _bare_name(self, node: NameNode) -> Condition | None:
        """A bare name: a named condition's body, a parameter's definedness, a tuple of a dimension with members, or a variable's existence."""
        ns, context, name = self.ns, self.context, node.name
        if name in ns.conditions:
            try:
                return ns.condition(name, context, self.frame)
            except SchemaError as e:
                self.errors.append(str(e))
                return None
        match ns.kind(name):
            case None:
                self.errors.append(ns.unknown(name, context, allow_dims=True))
            case 'parameter':
                return ParameterDefined(name, ns.leaf_dims[name])
            case 'dimension':
                self._bare_dimension(name)
            case 'variable':
                return VariableDefined(name, ns.leaf_dims[name])
        return None

    def _bare_dimension(self, name: str) -> None:
        """Refuse a bare dimension name, which is true at every coordinate or one label of a dimension with members."""
        ns, context = self.ns, self.context
        if (members := ns.spec.dimensions[name].members) and name not in (self.frame or ()):
            self.errors.append(
                f"{context}: '{name}' is a dimension with members, and its bare name is one label of "
                f'it. Test the tuples it lists by naming every member: where: "{tuples_of(name, members)}".'
            )
            return
        compared = f"{name}[{members[0]}] == '...'" if members else f'{name} > 0'
        self.errors.append(
            f"{context}: '{name}' is a dimension, and a bare dimension name is true at every coordinate. "
            f'Remove it, or compare it: where: "{compared}".'
        )

    def _operand(self, call: FunctionCallNode) -> Mask | None:
        """The one condition *call* reads, held to the keywords [`CONDITION_CALLS`][] gives the operator over a condition.

        A keyword only the arithmetic form takes is refused rather than ignored.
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

        A count is over the dimension it counts along too. An ``at`` through a
        dimension with members moves its operand between the dimension and its
        members, so a tuple test of another dimension finds those members.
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
        """``subject[mapping]`` alone, true where the row has a label; ``dimension[members]`` is true at the tuples it lists."""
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
        """``dimension[members]`` alone: true at the tuples the dimension lists, read at its members, every one named."""
        name = node.table
        outside: list[str] = (
            [] if self.frame is None or name in self.frame else [m for m in members if m not in self.frame]
        )
        spelling = tuples_of(name, members)
        if outside:
            spelling = f'count({spelling}, over={shown(tuple(sorted(outside)))}) >= 1'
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
        """``shift(<condition>, …)`` or ``at(<condition>, …)``, the two operators that read a condition and answer one.

        ``count`` answers a number, so [`_count`][] reads it on a comparison's side.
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
        return self._joined(node, mask) if node.name == 'at' else self._translated(node, mask)

    def _translated(self, node: FunctionCallNode, mask: Mask) -> Condition | None:
        """``shift(<condition>, along=, offset=)``: the condition read a literal whole step along an ordered dimension it reads."""
        context = self.context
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
        if refusal := unordered(context, f'shift(<condition>, along={along.name})', along.name, self.ns.spec):
            self.errors.append(refusal)
            return None
        return TranslatedCondition(mask, along.name, int(offset.value), mask.dims)

    def _joined(self, node: FunctionCallNode, mask: Mask) -> Condition | None:
        """``at(<condition>, by=dimension[column])``, its columns read by the rules an expression's ``at`` is."""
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
        """``count(<condition>, over=<dims>) <op> <integer>``: how many coordinates the condition admits, per remaining coordinate."""
        if (mask := self._operand(call)) is None:
            return None
        if (over := self._count_dims(call)) is None or (value := self._count_value(over, node)) is None:
            return None
        if unread := [n for n in over if n not in mask.dims]:
            read = tuple(sorted(set(over) & set(mask.dims)))
            rewrite = f'Write over={shown(read)}.' if read else f'Count along one of {listed(mask.dims)}.'
            self.errors.append(
                f'{self.context}: count(<condition>, over={shown(over)}) counts along {listed(unread)}, which the '
                f'condition does not read. {rewrite}'
            )
            return None
        dims = tuple(d for d in mask.dims if d not in over)
        return CountComparison(mask, over, node.op, value.value, dims)

    def _count_dims(self, call: FunctionCallNode) -> tuple[str, ...] | None:
        """The dimensions a count runs ``over=``, sorted, each declared and named once."""
        names = names_in(call.kwargs['over'])
        if not names or any(self.ns.kind(n) != 'dimension' for n in names):
            self.errors.append(
                f'{self.context}: count(<condition>, over=) is not a declared dimension. Name a declared dimension, '
                f'or a list of them.'
            )
            return None
        if len(set(names)) != len(names):
            self.errors.append(
                f'{self.context}: count(…, over={shown(names)}) names a dimension twice. Name each once: '
                f'over={shown(tuple(sorted(set(names))))}.'
            )
            return None
        return tuple(sorted(names))

    def _count_value(self, over: tuple[str, ...], node: ComparisonNode) -> NumberNode | None:
        """The whole number a count is compared against, refused where the comparison is decided at load."""
        value = literal_number(node.right)
        if value is None or not value.value.is_integer():
            self.errors.append(
                f'{self.context}: a count is compared against a value that is not a literal whole number. '
                f'Write count(…, over={shown(over)}) {node.op} <integer>.'
            )
            return None
        if value.value < 0:
            decided = 'every' if node.op in ('>', '>=', '!=') else 'no'
        else:
            decided = {'>=': 'every', '<': 'no'}.get(node.op) if value.value == 0 else None
        if decided is not None:
            self.errors.append(
                f'{self.context}: count(…, over={shown(over)}) {node.op} {value} holds at {decided} coordinate, '
                f'because a count is never negative. Delete the comparison, or write the bound it means.'
            )
            return None
        return value

    def _comparison(self, node: ComparisonNode) -> Condition | None:
        """``side <op> side``, read for what each side is.

        A ``count()`` or ``position()`` call on the left is that form; a name against
        a literal or a column is the plain form; anything a value reaches is a
        comparison of expressions.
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
        """The comparison as ``name <op> literal`` or ``name <op> name``, or ``None`` where it is arithmetic."""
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
        """``expression <op> expression``: each side read as an expression is, naming no variable and no dual."""
        context = self.context
        found = len(self.errors)
        left, right = (self._comparison_operand(side) for side in (node.left, node.right))
        if len(self.errors) > found:
            return None
        assert left is not None and right is not None, 'a side of a condition builds or refuses, holding no formal'
        dims = {d for side in (left, right) if self._check_operand(side) for d in side.dims}
        if len(self.errors) > found or self._expressions.met(left, right, f'{node.left} {node.op} {node.right}'):
            return None
        if _is_number(left) and _is_number(right):
            self.errors.append(
                f"{context}: '{node.left} {node.op} {node.right}' compares two numbers. Name the parameter one "
                f'side stands for, or remove the comparison.'
            )
            return None
        return ExpressionComparison(left, node.op, right, sorted_dims(dims))

    def _check_operand(self, side: Expression) -> bool:
        """Whether one side of a comparison of expressions reads only data, its refusals appended where it does not."""
        ns, context = self.ns, self.context
        filled = next((n.fill for n in walk(side) if isinstance(n, Join) and n.fill is not None), None)
        if given := sorted(variables_of(side) & set(ns.spec.given.expressions)):
            self.errors.append(
                f'{context}: a condition compares expressions, and one side reads the given expression '
                f'{given[0]!r}. {GIVEN_IN_A_CONDITION}'
            )
            return False
        if carries_variable(side) or calls_dual(side):
            read = 'names a variable' if carries_variable(side) else 'reads a dual'
            self.errors.append(
                f'{context}: a condition compares expressions, and one side {read}. Test only parameters '
                f'and dimension coordinates.'
            )
            return False
        if filled is not None:
            self.errors.append(
                f'{context}: at(missing={filled:g}) is in a condition, and a lookup in a condition does not '
                f"take 'missing='. The comparison is false where the lookup reads nothing. Leave missing= out."
            )
            return False
        checked = True
        try:
            check_expression(side, context)
        except LanguageError as e:
            self.errors.append(str(e))
            checked = False
        self.errors.extend(zero_divisor_refusals(side, context, ns.spec.parameters, {}))
        return checked

    def _comparison_operand(self, side: ParsedNode) -> Expression | None:
        """One side of a comparison of expressions, built, or ``None`` with its refusal recorded."""
        if isinstance(side, ColumnsNode):
            self.errors.append(
                f"{self.context}: '{side}' is a dimension table column in arithmetic. Compare it alone against a "
                f'literal or a column, or carry the value in a parameter.'
            )
            return None
        if isinstance(side, KeywordNode):
            self.errors.append(
                f"{self.context}: '{side.value}' is a quoted label, which is compared against one name. Put the name "
                f'alone on the other side, or drop the quotes if it is a number.'
            )
            return None
        if any(isinstance(n, FunctionCallNode) and n.name == 'count' for n in nodes(side)):
            self.errors.append(
                f'{self.context}: count() is not alone on the left of its comparison. '
                f'Write count(<condition>, over=<dimension>) <op> <integer>.'
            )
            return None
        return self._expressions.build(side)

    def _position(self, call: FunctionCallNode, node: ComparisonNode) -> DimensionPosition | None:
        """``position(dim[, within=dimension[column]]) <op> i``: the name a dimension, the dimension table keyed over it."""
        ns, context = self.ns, self.context
        if len(call.args) != 1 or not isinstance(call.args[0], NameNode) or set(call.kwargs) - {'within'}:
            self.errors.append(
                f'{context}: this position() call is not of the form '
                f'position(<dim>[, within=<dimension>[<column>]]). Write it in that form.'
            )
            return None
        dimension, within = call.args[0].name, call.kwargs.get('within')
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
                f"'{dimension}' is {f'a {kind}' if (kind := ns.kind(dimension)) else 'not declared'}. "
                f'{did_you_mean(dimension, ns.dimensions, label="Dimensions")}'
            )
            return None
        if refusal := unordered(context, f'position({dimension})', dimension, ns.spec):
            self.errors.append(refusal)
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
        """``name <op> literal``, or ``table <op> table``; a bare undeclared word on the right is the label it spells."""
        ns, context, left, op = self.ns, self.context, plain.left, plain.op
        if (refusal := self._column_of_no_table(plain)) is not None:
            self.errors.append(refusal)
            return None
        if isinstance(plain.value, _Entry) and (rhs_kind := _operand_kind(ns, plain.value)) is not None:
            return self._declared_rhs(plain, plain.value, rhs_kind)
        value = plain.value.name if isinstance(plain.value, _Entry) else plain.value
        match _operand_kind(ns, left):
            case None:
                self.errors.append(ns.unknown(left.name, context, allow_dims=True))
            case 'parameter':
                typed = self._checked_value(left, op, value, ns.dtypes[left.name], None)
                assert not isinstance(typed, datetime.date), 'a parameter is never of dtype datetime'
                if typed is not None:
                    return ParameterComparison(left.name, op, typed, ns.leaf_dims[left.name])
            case 'dimension':
                if (typed := self._checked_value(left, op, value, ns.dtypes[left.name], left.name)) is not None:
                    return DimensionComparison(left.name, op, typed)
            case 'table':
                return self._table_comparison(left, op, value)
            case _ if left.name in ns.spec.given.expressions:
                self.errors.append(
                    f"{context}: where references the given expression '{left.name}'. {GIVEN_IN_A_CONDITION}"
                )
            case _:
                self.errors.append(
                    f"{context}: where references variable '{left.name}'. Test only parameters "
                    f'and dimension coordinates.'
                )
        return None

    def _column_of_no_table(self, plain: _Plain) -> str | None:
        """The refusal for a side written ``name[column]`` where *name* has no dimension table, or ``None``."""
        for side in (plain.left, plain.value):
            if (
                isinstance(side, _Entry)
                and side.column is not None
                and (kind := _operand_kind(self.ns, side)) != 'table'
            ):
                if kind is None:
                    return self.ns.unknown(side.name, self.context, allow_dims=True)
                return _no_columns(self.ns, self.context, ColumnsNode(side.name, (side.column,)))
        return None

    def _checked_value(
        self, left: _Entry, op: ComparisonOperator, value: float | str, dtype: DeclaredDtype, labelled: str | None
    ) -> float | str | datetime.date | None:
        """*value* typed against *dtype*, and against the labels of dimension *labelled* where *left* reads one.

        ``None`` with the refusal recorded: a dimension with members has no
        label of its own, and a ``one_of`` admits only the labels it lists.
        """
        ns, context = self.ns, self.context
        if labelled is not None and (members := ns.spec.dimensions[labelled].members):
            member = f'{labelled}[{members[0]}]' if self._table(labelled).key == (labelled,) else members[0]
            self.errors.append(
                f"{context}: '{left}' compares a label of '{labelled}', and '{labelled}' lists its members, "
                f'so it has no label to compare. Compare a member: {member} {op} {value!r}.'
            )
            return None
        if (typed := self._typed_literal(left, op, value, dtype)) is None:
            return None
        if labelled in ns.one_of and typed not in ns.one_of[labelled]:
            alias = ns.spec.dimensions[labelled].alias
            named = f"'{labelled}', an alias of '{alias}'" if alias else f"'{labelled}'"
            self.errors.append(
                f'{context}: {typed!r} is not a label of {named}, which allows only '
                f'{list(ns.one_of[labelled])}. Write one of them, or add {typed!r} to the one_of of '
                f"'{alias or labelled}'."
            )
            return None
        return typed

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
        """The column a comparison on the dimension table *side* reads, one the key of the view determines, or the refusal."""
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

    def _declared_rhs(self, plain: _Plain, rhs: _Entry, rhs_kind: str) -> Condition | None:
        """A declared name on the right: two dimension tables compare, and anything else is refused."""
        if rhs_kind == 'table' and _operand_kind(self.ns, plain.left) == 'table':
            return self._table_pair(plain.left, plain.op, rhs)
        given = rhs.name in self.ns.spec.given.expressions
        self.errors.append(_declared_rhs_error(self.context, plain.left, plain.op, rhs, rhs_kind, given=given))
        return None

    def _table_comparison(self, left: _Entry, op: ComparisonOperator, value: float | str) -> Condition | None:
        """``table[column] <op> literal``, the literal checked against the column's dimension."""
        if (column := self._table_column(left, op)) is None:
            return None
        shape = self._table(left.name)
        labelled = shape.dim(column)
        if (typed := self._checked_value(left, op, value, self.ns.dtypes[labelled], labelled)) is None:
            return None
        keyed = tuple(sorted(shape.dim(k) for k in shape.key))
        return DimensionTableComparison(left.name, column, op, typed, keyed)

    def _typed_literal(
        self, left: _Entry, op: ComparisonOperator, value: float | str, dtype: DeclaredDtype
    ) -> float | str | datetime.date | None:
        """The comparison's literal, checked against the declared dtype, or ``None`` with the refusal recorded.

        A wrong one is silent: a datetime column against an integer reads as an
        epoch offset (#460).
        """
        context = self.context
        if op not in ('==', '!=') and dtype not in _ORDERED_DTYPES:
            self._unordered_dtype(left, op, dtype)
            return None
        if dtype == 'datetime':
            return self._dated_literal(left, op, value)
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

    def _unordered_dtype(self, left: _Entry, op: ComparisonOperator, dtype: DeclaredDtype) -> None:
        """Refuse an inequality on a dtype with no order, naming the test that reads it."""
        if dtype == 'bool':
            rewrite = f"Test the bare name, '{left}' or 'not {left}'"
        elif (
            left.column is None
            and self.ns.kind(left.name) == 'dimension'
            and not unordered('', '', left.name, self.ns.spec)
        ):
            rewrite = f'Select members by their place with position({left.name}) {op} n, or compare it with == or !='
        else:
            rewrite = 'Compare it with == or !=, or precompute the comparison as a boolean parameter'
        self.errors.append(f"{self.context}: '{left}' has dtype '{dtype}', on which {op} is not defined. {rewrite}.")

    def _dated_literal(
        self, left: _Entry, op: ComparisonOperator, value: float | str
    ) -> datetime.date | datetime.datetime | None:
        """A quoted ISO date or datetime; a number would read as an offset from 1970-01-01."""
        if not isinstance(value, str):
            self.errors.append(
                f"{self.context}: '{left}' is a datetime dimension, so comparing it to "
                f'{value!r} compares against 1970-01-01. Quote an ISO date instead: '
                f"{left} {op} '2030-01-01'."
            )
            return None
        try:
            return (
                datetime.datetime.fromisoformat(value)
                if re.search(r'[T ]\d', value)
                else datetime.date.fromisoformat(value)
            )
        except ValueError:
            self.errors.append(
                f"{self.context}: '{left}' is a datetime dimension and {value!r} is not an "
                f"ISO date. Write '2030-01-01' or '2030-01-01T06:00'."
            )
            return None


_ASCII_NUMBER = re.compile(r'-?[0-9]+(\.[0-9]*)?([eE][+-]?[0-9]+)?')


def _number_hint(text: str) -> str:
    """The rewrite for a quoted number, which only a number written with the digits 0 to 9 can take."""
    if _ASCII_NUMBER.fullmatch(text):
        return 'Drop the quotes if it is a number.'
    if any(char.isdecimal() and not char.isascii() for char in text):
        return 'A number is written with the digits 0 to 9, without quotes.'
    return ''


_ORDERED_DTYPES: tuple[DeclaredDtype, ...] = ('float', 'int', 'datetime')


def _operand_kind(ns: Namespace, side: _Entry) -> str | None:
    """What a side names: a dimension table where it reads a column of one, so ``connection[unit]`` or an alias's ``from_region[region]`` reads the implied dimension table."""
    return 'table' if side.column is not None and side.name in ns.tables else ns.kind(side.name)


def _entry(side: ParsedNode) -> _Entry | None:
    """The entry a side of a comparison names — bare, or as one column of a dimension table — or ``None`` where it is anything else."""
    if isinstance(side, NameNode):
        return _Entry(side.name)
    if isinstance(side, ColumnsNode) and len(side.columns) == 1:
        return _Entry(side.table, side.columns[0])
    return None


def _is_number(side: Expression) -> bool:
    """Whether *side* is arithmetic over literals alone — a value the language can fold, and a condition may not test."""
    return all(isinstance(n, Constant | Negate | Add | Multiply | Divide | Power) for n in walk(side))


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

    The keys must be over the same dimensions, or no row carries both, and the
    columns over one dimension, or no value of one is a value of the other.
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
    if op not in ('==', '!=') and dtype not in _ORDERED_DTYPES:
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

# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Name resolution's one walk: a parsed string into the program's nodes, read by the position it stands in.

[`Resolver.read`][] is one dispatch over the parsed node, given the dtype its
position expects, and builds [`mathspec.program`][] nodes of one family;
[`Resolver.value`][] is its door for a whole value. What each position allows
is checked here, at the node that breaks it: a comparison in arithmetic, a
number in a ``where:``, a variable compared in a condition. Every operator call is read here, its shape against
[`BUILTINS`][] or [`CONDITION_CALLS`][], its dimension and dimension table
arguments against the namespace. [`mathspec._resolution`][] holds the namespace
and the doors that call this.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal, NamedTuple, assert_never, cast

from mathspec._degree import calls_dual, check_expression, zero_divisor_refusals
from mathspec._dimensions import check_meeting, check_node, fixed_columns, operand_over, sorted_dims
from mathspec._grammar import (
    AMOUNTS,
    BUILTINS,
    CONDITION_CALLS,
    EDGE_WRAP,
    MISSING_ABSENT,
    NO_INFINITY,
    RESERVED_WORDS,
    call_shape_error,
    edge_error,
    unknown_operator_message,
)
from mathspec._macros import expand
from mathspec._messages import listed, prefixed, spelled, tuples_of, unordered
from mathspec._syntax import (
    MAX_DEPTH,
    AndNode,
    BinaryOperatorNode,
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
    UnaryOperatorNode,
    depth,
    literal_number,
    names_in,
    nodes,
    shown,
)
from mathspec.errors import DimensionError, LanguageError, SchemaError, did_you_mean
from mathspec.program import (
    Add,
    And,
    Axis,
    Column,
    Comparison,
    Constant,
    Count,
    Defined,
    DimensionTable,
    Divide,
    Dual,
    Expression,
    Join,
    JoinColumns,
    Label,
    Multiply,
    Negate,
    Not,
    Or,
    ParameterReference,
    Partition,
    Position,
    Power,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
    carries_variable,
    children,
    fold,
    variables_of,
    walk,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from mathspec._resolution import Namespace
    from mathspec.program import ComparisonOperator, DeclaredDtype, DimensionDtype, ParameterDtype
    from mathspec.spec import ParameterSpec


_Edge = tuple[bool, float | None]


@dataclass
class _Kwargs:
    """An operator call's kwargs as read; ``unread`` where one of them was refused."""

    along: str | None = None
    over: tuple[str, ...] | None = None
    amounts: dict[str, int | str | None] = field(default_factory=dict)
    edge: _Edge | None = None
    fill: float | None = None
    columns: ColumnsNode | None = None
    unread: bool = False


MAX_RESOLVED_DEPTH = 3 * MAX_DEPTH

NUMERIC_DTYPES: frozenset[ParameterDtype] = frozenset({'float', 'int'})

_SINGLE_LABEL_GROUP = {
    'shift': 'every shift lands at the edge',
    'sum_back': 'every window ends at the edge',
    'position': 'every label is at position 0',
}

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


def _bare_parameters(condition: Expression) -> Iterator[str]:
    """The parameters *condition* tests by their bare name alone, less those under an ``at`` that may find no label.

    ``at(ch, by=g[h])`` tests ``ch`` only where ``g[h]`` has a label, so a
    mapping that may have none hides the name under it. A ``bool`` parameter
    is tested for its value, so it is not one of them.
    """
    match condition:
        case Defined(operand=ParameterReference(name=name)):
            yield name
        case Join(operand=Defined(operand=ParameterReference()), columns=by) if (
            by.table.missing_at(by.dropped) != 'refused'
        ):
            return
        case _:
            for child in children(condition):
                yield from _bare_parameters(child)


@dataclass(frozen=True)
class Resolver:
    """One resolution walk over a string, and the things every step of it reads.

    [`read`][] is the one dispatch, given the dtype the position expects: a
    comparison's sides are read as values, a connective's operands as
    conditions. A node that cannot be built is ``None`` with its
    refusal appended, and every sibling is still read. A node a macro formal
    stands under is ``None`` with nothing appended. ``frame`` is the dims of the
    entry: it decides the rewrite where two operands meet, and the
    [`view`][mathspec.program.DimensionTable.view] each dimension table is read
    in.
    """

    ns: Namespace
    context: str
    errors: list[str]
    formals: frozenset[str] = frozenset()
    frame: frozenset[str] | None = None

    def _is_arg(self, value: ParsedNode) -> bool:
        """Whether *value* is a formal, left for the call site to bind."""
        return isinstance(value, NameNode) and value.name in self.formals

    # -- a value -----------------------------------------------------------

    def value(self, node: ParsedNode) -> Expression | None:
        """The program tree *node* stands for, held to [`MAX_RESOLVED_DEPTH`][] before anything walks it.

        Macro calls are substituted first. The depth counts every named expression
        written in, measured with an explicit stack.
        """
        try:
            expanded = expand(node, self.ns, self.context)
        except SchemaError as e:
            self.errors.append(prefixed(self.context, e))
            return None
        resolved = self.read(expanded, 'float')
        if resolved is None or (found := depth(resolved, children)) <= MAX_RESOLVED_DEPTH:
            return resolved
        self.errors.append(
            f'{self.context}: the expression nests {found} levels deep, with its named expressions written in, '
            f'and the limit is {MAX_RESOLVED_DEPTH}. Write the terms as one sum() over a dimension, or '
            f'precompute the deepest part as a parameter.'
        )
        return None

    def condition(self, node: ParsedNode) -> Expression | None:
        """The condition *node* stands for, folded ([`fold`][mathspec.program.fold]), or ``None`` with its refusals appended.

        On top of what [`read`][] refuses, a bare parameter that is true at
        every coordinate is refused.
        """
        condition = self.read(node, 'bool')
        if condition is None:
            return None
        refusals = [refusal for name in _bare_parameters(condition) if (refusal := self._always_true_refusal(name))]
        self.errors.extend(refusals)
        return None if refusals else fold(condition)

    def _always_true_refusal(self, name: str) -> str | None:
        """The refusal of the bare name of a parameter that has every row, or ``None``."""
        declared = self.ns.spec.parameters.get(name)
        if declared is None or not has_every_row(declared):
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

    def read(self, node: ParsedNode, dtype: Literal['float', 'bool']) -> Expression | None:
        """The program node *node* stands for where *dtype* is expected, or ``None`` with its refusal appended.

        A name and an operator call read by what is expected. A number, a sign
        and arithmetic stand only for a value; ``true``, a comparison, a column
        test and a connective only for a condition.
        """
        boolean = dtype == 'bool'
        match node:
            case NameNode():
                return self._bare_name(node) if boolean else self._name(node)
            case FunctionCallNode():
                return self._condition_call(node) if boolean else self._call(node)
            case NumberNode() if not boolean:
                return Constant(node.value)
            case UnaryOperatorNode() if not boolean:
                operand = self.read(node.operand, 'float')
                if operand is None:
                    return None
                return Negate(operand) if node.op == '-' else operand
            case BinaryOperatorNode() if not boolean:
                return self._binary(node)
            case BooleanNode() if boolean:
                return Constant(node.value)
            case ComparisonNode() if boolean:
                return self._comparison(node)
            case ColumnsNode() if boolean:
                return self._column_defined(node)
            case NotNode() | AndNode() | OrNode() if boolean:
                return self._connective(node)
        self.errors.append(f'{self.context}: {_refusal(node, dtype)}')
        return None

    def _binary(self, node: BinaryOperatorNode) -> Expression | None:
        """A subtraction is an addition of the negation, so a program has one additive node."""
        left, right = self.read(node.left, 'float'), self.read(node.right, 'float')
        if left is None or right is None or self.met(left, right, str(node)):
            return None
        match node.op:
            case '+':
                return Add(left, right)
            case '-':
                return Add(left, Negate(right))
            case '*':
                return Multiply(left, right)
            case '/':
                return Divide(left, right)
            case '**':
                return Power(left, right)
            case _:
                assert_never(node.op)

    def refuse_dims(self, text: str) -> None:
        """Append *text* as a dim rule's refusal, so the load raises a ``DimensionError`` where nothing else failed."""
        self.errors.append(self.ns.refused_dims(DimensionError(text)))

    def met(self, left: Expression, right: Expression, text: str) -> bool:
        """Whether *left* and *right* meet as a cross product that pairs tuples ([`check_meeting`][]), the refusal appended.

        *text* is the expression where the two meet, as the file writes it.
        """
        try:
            check_meeting(left, right, self.ns.spec, self.context, text, self.frame)
        except DimensionError as e:
            self.errors.append(self.ns.refused_dims(e))
            return True
        return False

    def _name(self, node: NameNode) -> Expression | None:
        """A bare name as the variable, parameter or named expression it declares; a dimension or dimension table is not a value."""
        if node.name in self.formals:
            return None
        if node.name in self.ns.conditions or node.name in self.ns.given_conditions:
            self.errors.append(condition_compared(node.name, self.context))
            return None
        if node.name in self.ns.bodies:
            try:
                return cast('Expression', self.ns.named(node.name, self.context))
            except SchemaError as e:
                self.errors.append(str(e))
                return None
        match self.ns.kind(node.name):
            case 'variable':
                return VariableReference(node.name, dims=self.ns.leaf_dims[node.name])
            case 'parameter':
                dtype = cast('ParameterDtype', self.ns.dtypes[node.name])
                if dtype not in NUMERIC_DTYPES:
                    self.errors.append(not_a_number(node.name, dtype, self.context))
                    return None
                return ParameterReference(node.name, dims=self.ns.leaf_dims[node.name], dtype=dtype)
            case 'dimension':
                self.errors.append(
                    f"{self.context}: '{node.name}' is a dimension, and a dimension is "
                    f'not a value. To use its coordinates as data, declare a parameter over it.'
                    + (
                        f' To read through its columns, write sum(<operand>, over=<column>, by={node.name}[<column>]).'
                        if node.name in self.ns.tables
                        else ''
                    )
                )
                return None
            case _:
                self.errors.append(self.ns.unknown(node.name, self.context, allow_dims=False, formals=self.formals))
                return None

    def _call(self, node: FunctionCallNode) -> Expression | None:
        """An operator call as the node it is, every kwarg read by the kind the operator declares, so two faults report both."""
        if node.name not in BUILTINS:
            self.errors.append(f'{self.context}: {unknown_operator_message(node.name)}')
            return None
        shape_error = call_shape_error(node.name, len(node.args), node.kwargs)
        if shape_error is not None:
            self.errors.append(f'{self.context}: {shape_error}')
        if node.name == 'dual':
            return None if shape_error is not None else self._dual(node)
        args = [self.read(a, 'float') for a in node.args]
        kwargs = self._kwargs(node)
        if shape_error is not None or kwargs.unread or not args or args[0] is None:
            return None
        operand = args[0]
        if node.name == 'sum':
            return self._sum(operand, kwargs.over, kwargs.columns)
        if node.name == 'at':
            return self._at(operand, kwargs)
        return self._translate(node.name, operand, kwargs)

    def _at(self, operand: Expression, kwargs: _Kwargs) -> Expression | None:
        """``at(operand, by=..., missing=...)``: the operand read through a dimension table."""
        assert kwargs.columns is not None, 'the call shape requires at(by=)'
        if kwargs.fill is not None and kwargs.fill != 0 and carries_variable(operand):
            self.errors.append(
                f'{self.context}: at(missing={kwargs.fill:g}) reads a variable, and over a variable only missing=0 is '
                f'allowed. Write missing=0, and add the constant to the expression.'
            )
            return None
        join = self.lookup(kwargs.columns, frozenset(operand.dims), operand)
        if join is None or (read := self._joined(operand, join)) is None:
            return None
        return read if kwargs.fill is None else replace(read, fill=kwargs.fill)

    def _kwargs(self, node: FunctionCallNode) -> _Kwargs:
        """Every kwarg of *node*, each read by the kind its operator declares."""
        builtin, read = BUILTINS[node.name], _Kwargs()
        for key, value in node.kwargs.items():
            match builtin.kind_of(key):
                case 'edge':
                    read.edge = self._edge(value, node.name)
                    read.unread |= read.edge is None
                case 'missing':
                    missing = self._missing(value)
                    read.unread |= missing is None
                    read.fill = None if missing is None or missing == MISSING_ABSENT else float(missing)
                case 'dimension' if key == 'along':
                    read.along = self._dim_kwarg(value, node.name, key)
                    read.unread |= read.along is None
                case 'dimension':
                    read.over = self._over(value, node.name, table='by' in node.kwargs)
                    read.unread |= read.over is None
                case 'value':
                    read.amounts[key] = self._amount(value, node.name, key)
                    read.unread |= read.amounts[key] is None
                case 'columns' | None:
                    pass
        if (key := next((k for k in builtin.column_kwargs if k in node.kwargs), None)) is not None:
            read.columns = self.columns_ref(node.kwargs[key], node.name, key)
            read.unread |= read.columns is None
        return read

    def _sum(self, operand: Expression, over: tuple[str, ...] | None, columns: ColumnsNode | None) -> Expression | None:
        """A plain sum over the dims *over* names, or a sum through a dimension table grouped by *columns*, which closes every axis it opens."""
        if columns is None:
            if over is None:
                inner = operand.dims
                if not inner:
                    self.errors.append(
                        f'{self.context}: sum() has no over= or by=, and its operand has no dimensions to sum over. '
                        f'Remove the sum.'
                    )
                    return None
                return self._sum_node(operand, tuple(Axis(d) for d in sorted(inner)))
            return self._sum_node(operand, tuple(Axis(d) for d in over))
        assert over is not None, 'the call shape requires over= beside by='
        grouping = self._group_by(columns, over, operand)
        if grouping is None:
            return None
        join, plain = grouping
        if (through := self._joined(operand, join)) is None:
            return None
        grouped = self._sum_node(through, join.axes)
        return self._sum_node(grouped, tuple(Axis(d) for d in plain)) if plain and grouped is not None else grouped

    def _sum_node(self, operand: Expression, over: tuple[Axis, ...]) -> Sum | None:
        """A [`Sum`][mathspec.program.Sum] over *over*, which removes the dims its plain axes name; a join's axes are no dims."""
        return self._checked(Sum(operand, over))

    def _joined(self, operand: Expression, columns: JoinColumns) -> Join | None:
        """A [`Join`][mathspec.program.Join] of *operand* on *columns*, over the dims the join leaves."""
        return self._checked(Join(operand, columns))

    def _checked[N: Sum | Join | Translate | WindowSum](self, node: N) -> N | None:
        """*node*, or ``None`` with its refusal appended where it breaks the dim rule of its operator."""
        try:
            check_node(node, self.ns.spec, self.context)
        except DimensionError as e:
            self.errors.append(self.ns.refused_dims(e))
            return None
        return node

    def _translate(
        self,
        operator: str,
        operand: Expression,
        kwargs: _Kwargs,
    ) -> Expression | None:
        """``shift`` or ``sum_back`` from its read arguments, within the groups ``within=`` names, or ``None`` with the refusal appended."""
        along, amounts, edge, columns = kwargs.along, kwargs.amounts, kwargs.edge, kwargs.columns
        assert along is not None, 'the call shape requires along='
        partition = None
        if columns is not None and (partition := self.partition(columns, operator, along, operand.dims)) is None:
            return None
        if refusal := unordered(self.context, f'{operator}(along={along})', along, self.ns.spec):
            self.errors.append(refusal)
            return None
        wrap, fill = edge if edge is not None else (False, None)
        if operator == 'shift':
            offset = amounts['offset']
            assert offset is not None
            if not self._check_edge(operand, offset, wrap=wrap, fill=fill):
                return None
            return self._checked(Translate(operand, along, offset, wrap=wrap, fill=fill, partition=partition))
        if fill is not None:
            self.errors.append(
                f"{self.context}: sum_back(edge=...) takes 'wrap' or nothing. To add a constant, "
                f'write it in the expression.'
            )
            return None
        width = amounts['window']
        assert width is not None
        return self._checked(WindowSum(operand, along, width, wrap=wrap, partition=partition))

    def _check_edge(self, operand: Expression, offset: int | str, *, wrap: bool, fill: float | None) -> bool:
        """What a ``shift``'s ``edge=`` may say, and where saying nothing is an answer, each rule decidable from the file.

        A per-entity offset vacates a different slot for each entity, which an
        absent edge keyed by the translated dimension alone cannot say (#850).
        """
        if wrap:
            return True
        has_var = carries_variable(operand)
        if has_var and fill is not None and fill != 0:
            self.errors.append(
                f'{self.context}: shift(edge={fill:g}) reads a variable, and over a variable only edge=0 is '
                f'allowed. Write edge=0, and add the constant to the expression.'
            )
            return False
        if fill is None and offset != 0 and not has_var:
            self.errors.append(
                f'{self.context}: shift() over an expression with no variable leaves the vacated positions with no '
                f'value. Write which you mean:\n'
                f"  shift(x, along=d, offset=n, edge='wrap')   the dimension really is cyclic\n"
                f'  shift(x, along=d, offset=n, edge=0)        the vacated positions contribute zero\n'
                f'  ...and a where: excluding them        the vacated rows should not exist at all\n'
                f'A where: alone does not remove this refusal, and edge=0 alone keeps a row whose bound is that zero.'
            )
            return False
        if fill is None and isinstance(offset, str):
            self.errors.append(
                f'{self.context}: shift(offset={offset}) needs an edge=, because a named offset cannot leave its '
                f"vacated positions absent yet.\nAdd edge='wrap' for a cyclic translation, or edge=<number> for what "
                f'the vacated positions contribute.'
            )
            return False
        return True

    def _amount(self, value: ParsedNode, operator: str, key: str) -> int | str | None:
        """``offset=`` or ``window=``: a whole number in the operator's range, or the name of a parameter."""
        words = AMOUNTS[operator]
        if (literal := literal_number(value)) is not None:
            if not (literal.value.is_integer() and literal.value >= words.minimum):
                self.errors.append(f'{self.context}: {operator}({key}=...) {words.form}')
                return None
            return int(literal.value)
        bare = value.operand if isinstance(value, UnaryOperatorNode) else value
        if not isinstance(bare, NameNode):
            self.errors.append(
                f'{self.context}: {operator}({key}=) takes a number or the name of an integer parameter. '
                f'Precompute it as a parameter.'
            )
            return None
        if self.ns.kind(bare.name) != 'parameter':
            if self._name(bare) is not None:
                self.errors.append(f'{self.context}: {operator}({key}=...) {words.form}')
            return None
        if (dtype := self.ns.dtypes[bare.name]) != 'int':
            self.errors.append(
                f"{self.context}: {operator}({key}={bare.name}) counts positions, but '{bare.name}' is declared "
                f'dtype: {dtype}. Declare it dtype: int.'
            )
            return None
        if isinstance(value, UnaryOperatorNode) and value.op == '-':
            self.errors.append(
                f'{self.context}: {operator}({key}=-{bare.name}) negates a named {words.noun}. {words.negated}'
            )
            return None
        return bare.name

    def _edge(self, value: ParsedNode, operator: str) -> _Edge | None:
        """``edge=``: the closed keyword ``wrap``, or a number to contribute; a name here is a typo."""
        if self._is_arg(value):
            return None
        if isinstance(value, KeywordNode):
            if value.value == EDGE_WRAP:
                return True, None
            self.errors.append(f'{self.context}: {edge_error(operator, repr(value.value))}')
            return None
        if isinstance(value, NameNode):
            if value.name == EDGE_WRAP:
                self.errors.append(
                    f"{self.context}: {operator}(edge={EDGE_WRAP}) has no quotes. Write edge='{EDGE_WRAP}'."
                )
                return None
            self.errors.append(f'{self.context}: {edge_error(operator, value.name)}')
            return None
        if (literal := literal_number(value)) is None:
            self.errors.append(
                f"{self.context}: {operator}(edge=) holds an expression, and edge= takes the keyword '{EDGE_WRAP}' "
                f'or a number. Write the number itself.'
            )
            return None
        return False, literal.value

    def _missing(self, value: ParsedNode) -> float | str | None:
        """``missing=``: the quoted keyword ``'absent'``, or a number to stand where ``at`` reads nothing.

        ``None`` where the value is refused, or is a formal.
        """
        if self._is_arg(value):
            return None
        if isinstance(value, KeywordNode) and value.value == MISSING_ABSENT:
            return MISSING_ABSENT
        if isinstance(value, NameNode) and value.name == MISSING_ABSENT:
            self.errors.append(
                f"{self.context}: at(missing={MISSING_ABSENT}) has no quotes. Write missing='{MISSING_ABSENT}'."
            )
            return None
        if (literal := literal_number(value)) is None:
            self.errors.append(
                f"{self.context}: at(missing=) takes a number or the keyword '{MISSING_ABSENT}'. Write a number, "
                f'such as missing=0.'
            )
            return None
        return literal.value

    def _dim_kwarg(self, value: ParsedNode, operator: str, key: str) -> str | None:
        """An operator kwarg whose *value* must name a declared dimension."""
        if self._is_arg(value):
            return None
        if not isinstance(value, NameNode):
            self.errors.append(
                f'{self.context}: {operator}({key}=...) is not a name. Write the name of a declared dimension.'
            )
            return None
        if value.name not in self.ns.dimensions:
            self.errors.append(
                _undeclared_dim(self.context, operator, f'{key}={value.name}', value.name, self.ns, self.formals)
            )
            return None
        return value.name

    def _dual(self, node: FunctionCallNode) -> Dual | None:
        """``dual(c)``, its one argument the name of a declared constraint; [`check_expression`][] refuses one where the math is built."""
        (value,) = node.args
        if self._is_arg(value):
            return None
        if not isinstance(value, NameNode):
            self.errors.append(
                f'{self.context}: dual() takes the name of a declared constraint. Write dual(<constraint>), '
                f'without quotes.'
            )
            return None
        if value.name not in self.ns.constraints:
            self.errors.append(self.ns.unknown_constraint(value.name, self.context, formals=self.formals))
            return None
        declared = {**self.ns.spec.constraints, **self.ns.spec.given.constraints}[value.name]
        return Dual(value.name, dims=sorted_dims(declared.dims))

    def _over(self, value: ParsedNode, operator: str, *, table: bool) -> tuple[str, ...] | None:
        """``over=``: a dimension or a list of them, each a bare name; beside ``by=``, [`_group_by`][] reads them."""
        if self._is_arg(value):
            return None
        if isinstance(value, ColumnsNode):
            self.errors.append(
                f'{self.context}: {operator}(over={value}) names columns in brackets, and over= takes bare names. Write '
                f'over={shown(value.columns)}. Beside by={value.table}[...], a name in over= is a column of '
                f"'{value.table}', or a dimension."
            )
            return None
        names = names_in(value)
        if not names:
            self.errors.append(
                f'{self.context}: {operator}(over=...) is not a name. Write a declared dimension, or a list of them.'
            )
            return None
        if any(n in self.formals for n in names):
            return None
        found = len(self.errors)
        if not table:
            for n in names:
                if n not in self.ns.dimensions:
                    self.errors.append(_undeclared_dim(self.context, operator, f'over={n}', n, self.ns, self.formals))
        if repeated := sorted({n for n in names if names.count(n) > 1}):
            self.errors.append(
                f'{self.context}: {operator}(over={shown(names)}) names {", ".join(map(repr, repeated))} twice. '
                f'Name each one once.'
            )
        return names if len(self.errors) == found else None

    def columns_ref(self, value: ParsedNode, operator: str, key: str) -> ColumnsNode | None:
        """A kwarg naming columns of one dimension table, ``dimension[column, …]``, each a column the table declares."""
        if self._is_arg(value):
            return None
        if not isinstance(value, ColumnsNode):
            self.errors.append(self._not_columns(value, operator, key))
            return None
        if value.table in self.formals:
            return None
        if (problem := self.not_a_table(value.table, operator, key)) is not None:
            self.errors.append(problem)
            return None
        shape = self.ns.tables[value.table]
        if unknown := [c for c in value.columns if c not in shape.roles and c not in self.formals]:
            self.errors.append(
                f'{self.context}: {operator}({key}={value}) names {unknown}, which is no column of '
                f"'{value.table}'. Name one of its columns, {list(shape.roles)}."
            )
            return None
        if any(c in self.formals for c in value.columns):
            return None
        if len(set(value.columns)) < len(value.columns):
            self.errors.append(f'{self.context}: {operator}({key}={value}) names a column twice. Name each once.')
            return None
        return value

    def _not_columns(self, value: ParsedNode, operator: str, key: str) -> str:
        """Why *value* is not a column selection, with the selection it most likely meant."""
        ns, context = self.ns, self.context
        if isinstance(value, NameNode) and value.name in ns.tables:
            return (
                f'{context}: {operator}({key}={value.name}) names the dimension and none of its columns. Write '
                f"{key}={value.name}[<column>], with a column of '{value.name}': "
                f'{list(ns.tables[value.name].values)}.'
            )
        if isinstance(value, NameNode) and value.name in ns.dimensions:
            over_here = [f'{n}[{r}]' for n, shape in ns.tables.items() for r, dim in shape.columns if dim == value.name]
            hint = (
                f'Columns over {value.name!r}: {over_here}'
                if over_here
                else f'No dimension has a column over {value.name!r}.'
            )
            return (
                f"{context}: {operator}({key}={value.name}): '{value.name}' is a dimension with no members and no "
                f'mappings, and {key}= takes columns of a dimension that has them, written dimension[column]. {hint}'
            )
        return (
            f'{context}: {operator}({key}=...) takes columns of one dimension. Write dimension[column] or '
            f'dimension[column, ...].'
        )

    def _group_by(
        self, columns: ColumnsNode, over: tuple[str, ...], operand: Expression
    ) -> tuple[JoinColumns, tuple[str, ...]] | None:
        """How ``sum(x, over=..., by=dimension[...])`` joins the dimension table, and the dims it sums away with no column.

        A name in *over* is a column of the table where it has one, and a dimension
        otherwise, summed after the group-by. Every column a call touches is written
        in it, so a table may gain a column without changing what the call means.
        """
        shape = self.ns.tables[columns.table].view(operand.dims)
        from_roles = tuple(n for n in over if n in shape.roles)
        plain = tuple(n for n in over if n not in shape.roles)
        if (refusal := self._group_refusal(columns, over, operand, shape, from_roles, plain)) is not None:
            self.errors.append(refusal)
            return None
        join = self._checked_join(columns.table, shape, f'sum(by={columns})', from_roles, columns.columns)
        if join is None:
            return None
        if (refusal := self._group_join_refusal(columns, operand, shape, join, plain)) is not None:
            self.refuse_dims(refusal)
            return None
        if join.one_row_per_group:
            name = columns.table
            carried = (r for r in shape.key if shape.key != (name,) and shape.dim(r) in operand.dims)
            lookup = f'at({spelled(operand)}, by={name}[{", ".join((*carried, *from_roles))}])'
            self.errors.append(
                f'{self.context}: sum(by={columns}): the columns this sum groups by, {list(join.grouped)}, hold the '
                f'whole key {list(shape.key)}, so every group is one row and the sum adds nothing. Write '
                f'{f"sum({lookup}, over={shown(plain)})" if plain else lookup}, or group by another '
                f"column of '{name}'."
            )
            return None
        return join, plain

    def _group_refusal(
        self,
        columns: ColumnsNode,
        over: tuple[str, ...],
        operand: Expression,
        shape: DimensionTable,
        from_roles: tuple[str, ...],
        plain: tuple[str, ...],
    ) -> str | None:
        """Why *over*, split into the columns of the table and the *plain* rest, reads no column of the table, or names a member of a table that is one dimension here."""
        name, ns, call = columns.table, self.ns, f'sum(by={columns})'
        if unknown := [n for n in plain if n not in ns.dimensions]:
            return (
                f"{self.context}: {call}: over={unknown[0]} names no column of '{name}', whose columns are "
                f'{list(shape.roles)}, and no dimension{_or_an_arg(self.formals)}. '
                f'{did_you_mean(unknown[0], [*shape.roles, *ns.dimensions], label="Names")}'
            )
        if not from_roles:
            return (
                f"{self.context}: {call}: over={shown(over)} names no column of '{name}', so the sum reads nothing "
                f"through '{name}'. Name in over= the column that the operand is joined on: "
                f'{self._column_hint(shape, plain)}.'
            )
        declared = ns.spec.dimensions[name]
        fixed = bool(declared.members) or declared.alias is not None
        if shape.key != (name,) or not fixed or name in (*from_roles, *columns.columns):
            return None
        if name in operand.dims:
            rewrite = f'sum({spelled(operand)}, over={name}, by={columns})'
        else:
            read = operand_over((operand,), (shape.dim(r) for r in from_roles), name)
            rewrite = f'sum(at({read}, by={name}[{", ".join(from_roles)}]), over={name}, by={columns})'
        kind = 'the dimension' if declared.alias else 'a member'
        return (
            f"{self.context}: {call}: over={shown(from_roles)} names {kind} of '{name}', which is one "
            f'dimension here. Write {rewrite}.'
        )

    def _column_hint(self, shape: DimensionTable, plain: tuple[str, ...]) -> str:
        """The column a sum meant by its plain ``over=``: the dimension a member stands for, else the table's columns."""
        for n in plain:
            for r in shape.roles:
                if n in self.ns.spec.dimensions[shape.dim(r)].members:
                    return f"{n!r} is a member of '{r}', which is one dimension here, so write over={r}"
        named = [
            f'the columns over {d!r} are {roles}'
            for d in plain
            if (roles := [r for r in shape.roles if shape.dim(r) == d])
        ]
        return ', '.join(named) if named else f'its columns are {list(shape.roles)}, over {list(shape.dims)}'

    def _group_join_refusal(
        self,
        columns: ColumnsNode,
        operand: Expression,
        shape: DimensionTable,
        join: JoinColumns,
        plain: tuple[str, ...],
    ) -> str | None:
        """Why the operand cannot be joined on every key column the sum keeps: it lacks a dim one of them is over."""
        name = columns.table
        if shape.key == (name,) or not (lacking := [r for r in join.kept if shape.dim(r) not in operand.dims]):
            return None
        held = [r for r in shape.key if shape.dim(r) in operand.dims]
        through = f'sum(at({spelled(operand)}, by={name}[{", ".join(held)}]), over={name}, by={columns})'
        return (
            f'{self.context}: sum(by={columns}): the operand is over {listed(held)} and not over {listed(lacking)}, '
            f"and a label of '{name}' has one label of each. Read the operand at each label of '{name}' first: "
            f'{f"sum({through}, over={shown(plain)})" if plain else through}.'
        )

    def lookup(
        self, columns: ColumnsNode, inner: frozenset[str], operand: Expression | None = None
    ) -> JoinColumns | None:
        """How ``at`` reads the columns *columns* names, at an operand carrying *inner*.

        The operand is joined on the named columns and on each other key column over
        a dim it carries; the rest of the key arrives. An operand over a dimension
        with members and none of them is spread onto the members ([`_spread`][]),
        and one over an unnamed member reads the members-keyed view ([`reads_flat`][]).
        """
        name, call = columns.table, f'at(by={columns})'
        shape = self.ns.tables[name]
        if not shape.values:
            self.errors.append(
                f"{self.context}: {call}: '{name}' has every column in its key, so it has no column for at() "
                f'to read. Sum through it instead.'
            )
            return None
        if keyed := [r for r in columns.columns if r in shape.key]:
            self.errors.append(
                f"{self.context}: {call} names {keyed}, a key column of '{name}'. A lookup reads the other "
                f'columns at the key. Name one of them, {list(shape.values)}, or sum through the key column.'
            )
            return None
        if self.spreads(columns, inner):
            return self._spread(columns, operand)
        matched = inner - {shape.dim(r) for r in columns.columns}
        if self.reads_flat(columns, inner):
            assert shape.flat is not None, 'a dimension with members has a flat view'
            shape = shape.flat
        into = tuple(r for r in shape.key if shape.dim(r) not in matched)
        return self._checked_join(name, shape, call, columns.columns, into)

    def reads_flat(self, columns: ColumnsNode, inner: frozenset[str]) -> bool:
        """Whether ``at`` by *columns* reads the view keyed by the members, at an operand carrying *inner*.

        It does where the operand is not over the dimension, the call names mappings
        only, and the operand carries a member no named column is over.
        """
        name = columns.table
        members = set(self.ns.spec.dimensions[name].members)
        carried = inner - {self.ns.tables[name].dim(r) for r in columns.columns}
        return name not in inner and not set(columns.columns) & members and bool(carried & members)

    def spreads(self, columns: ColumnsNode, inner: frozenset[str]) -> bool:
        """Whether ``at`` by *columns* spreads an operand carrying *inner*: it is over the dimension and over no member."""
        members = set(self.ns.spec.dimensions[columns.table].members)
        return columns.table in inner and not inner & members and set(columns.columns) <= members

    def _spread(self, columns: ColumnsNode, operand: Expression | None) -> JoinColumns | None:
        """How ``at`` spreads an operand over the dimension *columns* names onto its members, every one listed, since they identify one tuple."""
        name, call = columns.table, f'at(by={columns})'
        shape = self.ns.tables[name]
        members = tuple(r for r in shape.values if r in self.ns.spec.dimensions[name].members)
        read = '<operand>' if operand is None else operand_over((operand,), (name,), '')
        if left_out := [r for r in members if r not in columns.columns]:
            summed = f' To add up over {left_out}, write sum({read}, over={name}, by={columns}).'
            self.refuse_dims(
                f"{self.context}: {call} lists {list(columns.columns)} of the members {list(members)} of '{name}', "
                f"and the operand is over '{name}'. List every member to spread the operand onto them: "
                f'at({read}, by={name}[{", ".join(members)}]).{"" if operand is None else summed}'
            )
            return None
        return JoinColumns(name, shape, (name,), members, spreads=True)

    def _checked_join(
        self, name: str, shape: DimensionTable, call: str, from_roles: tuple[str, ...], into_roles: tuple[str, ...]
    ) -> JoinColumns | None:
        """The join of the view *shape* of dimension table *name* between the columns that leave the frame and the columns that arrive."""
        context = self.context
        if both := sorted(set(from_roles) & set(into_roles)):
            self.errors.append(f'{context}: {call}: over= and by= both name {both}. Name different columns in each.')
            return None
        for roles in (from_roles, into_roles):
            dims = [shape.dim(r) for r in roles]
            if shared := sorted({d for d in dims if dims.count(d) > 1}):
                self.errors.append(
                    f'{context}: {call}: {list(roles)} are columns over one dimension, {shared}, and the operand '
                    f'carries each dimension once. Read one of them per call.'
                )
                return None
        kept = tuple(r for r in shape.key if r not in from_roles and r not in into_roles)
        return JoinColumns(name, shape, shape.in_order((*from_roles, *kept)), shape.in_order((*into_roles, *kept)))

    def partition(self, columns: ColumnsNode, operator: str, along_dim: str, inner: Iterable[str]) -> Partition | None:
        """How a partition (``shift``, ``sum_back``, ``position``) steps along the dimension table *columns* names, at an operand carrying *inner*.

        It steps along the key column over *along_dim* in the view *inner* selects,
        joins on the other key columns and groups by the columns named. ``None``
        where the view has no key column over that dimension, or *columns* names
        one, or the column between a dimension and its alias, whose groups each
        have one label.
        """
        context = self.context
        name, within_roles = columns.table, columns.columns
        shape = self.ns.tables[name].view(inner)
        call = f'{operator}(within={columns})'
        if shape.key == (name,) and self.ns.spec.dimensions[name].members:
            self.errors.append(cast('str', unordered(context, call, name, self.ns.spec)))
            return None
        if not shape.values:
            self.errors.append(
                f"{context}: {call}: '{name}' has no mapping, so it makes no groups. Declare the mapping to group "
                f'by under mappings: {name}:.'
            )
            return None
        over_keys = [r for r in shape.key if shape.dim(r) == along_dim]
        if not over_keys:
            self.errors.append(
                f"{context}: {call}: '{name}' has no key column over '{along_dim}'. Its key is {list(shape.key)}."
            )
            return None
        if keyed := [r for r in within_roles if r in shape.key]:
            self.errors.append(
                f"{context}: {call}: within= names {keyed}, a key column of '{name}'. Name one of its other "
                f'columns, {list(shape.values)}.'
            )
            return None
        declared = self.ns.spec.dimensions[name]
        if not declared.members and (same := [r for r in within_roles if r in fixed_columns(name, self.ns.spec)]):
            self.errors.append(
                f'{context}: {call}: {name}[{same[0]}] sends each label to itself, so each group has one label and '
                f"{_SINGLE_LABEL_GROUP[operator]}. Delete within=, or group by a mapping of '{declared.alias or name}'."
            )
            return None
        (along,) = over_keys
        joined = tuple(r for r in shape.key if r != along)
        return Partition(name, shape, along, within_roles, joined)

    def not_a_table(self, name: str, operator: str, key: str) -> str | None:
        """Why *name*, written before the columns of a selection, has no columns; ``None`` where it has."""
        ns, context = self.ns, self.context
        if name in ns.tables:
            return None
        if name in ns.dimensions:
            return (
                f"{context}: {operator}({key}={name}[...]): '{name}' is a dimension with no members and no "
                f'mappings, so it has no column to read. Declare the mapping under mappings: {name}:, as '
                f'<name>: {{dim: <dimension>}}.'
            )
        return (
            f'{context}: {operator}({key}={name}[...]) does not name a dimension{_or_an_arg(self.formals)}. '
            f'{did_you_mean(name, ns.tables, label="Dimensions with members or mappings")}\n'
            f"Declare the mapping under 'mappings:' as <dimension>: {{<name>: {{dim: <dimension>}}}}."
        )

    # -- a condition -------------------------------------------------------

    def _table(self, name: str) -> DimensionTable:
        """The view of dimension table *name* the frame reads: flat unless the frame is over the dimension."""
        table = self.ns.tables[name]
        if table.flat is None or self.frame is None:
            return table.view(())
        over_member = bool(self.frame & {table.flat.dim(role) for role in table.flat.key})
        return table.flat if name not in self.frame and over_member else table

    def _within(self, frame: frozenset[str] | None) -> Resolver:
        """This walk at the operand of a call, whose frame is *frame*."""
        return replace(self, frame=frame)

    def _connective(self, node: NotNode | AndNode | OrNode) -> Expression | None:
        """``NOT``, ``AND`` or ``OR`` over the conditions its operands stand for."""
        if isinstance(node, NotNode):
            inner = self.read(node.operand, 'bool')
            return None if inner is None else Not(inner)
        left, right = self.read(node.left, 'bool'), self.read(node.right, 'bool')
        if left is None or right is None:
            return None
        return And(left, right) if isinstance(node, AndNode) else Or(left, right)

    @property
    def conditions(self) -> frozenset[str]:
        """Every named condition this file declares or is given."""
        return self.ns.conditions | self.ns.given_conditions

    def _bare_name(self, node: NameNode) -> Expression | None:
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
                read = ParameterReference(name, dims=ns.leaf_dims[name], dtype=cast('ParameterDtype', ns.dtypes[name]))
                return read if read.dtype == 'bool' else Defined(read)
            case 'dimension':
                self._bare_dimension(name)
            case 'variable':
                return Defined(VariableReference(name, dims=ns.leaf_dims[name]))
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

    def _operand(self, call: FunctionCallNode) -> Expression | None:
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
        if (condition := self._within(self._operand_frame(call)).read(call.args[0], 'bool')) is None:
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
        return fold(condition)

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

    def _column_defined(self, node: ColumnsNode) -> Expression | None:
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
        return Defined(self._label(name, shape, column))

    def _tuples_listed(self, node: ColumnsNode, members: tuple[str, ...]) -> Defined | None:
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
        return Defined(
            Label(name, Column(name, name), dims=members, dtype=cast('DimensionDtype', self.ns.dtypes[name]))
        )

    def _condition_call(self, node: FunctionCallNode) -> Expression | None:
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
        if (operand := self._operand(node)) is None:
            return None
        return self._looked_up(node, operand) if node.name == 'at' else self._translated(node, operand)

    def _translated(self, node: FunctionCallNode, operand: Expression) -> Translate | None:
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
        if along.name not in operand.dims:
            self.errors.append(
                f"{context}: shift(<condition>, along='{along.name}') steps along a dimension the condition does "
                f'not read. Step along one of {listed(list(operand.dims))}.'
            )
            return None
        if refusal := unordered(context, f'shift(<condition>, along={along.name})', along.name, self.ns.spec):
            self.errors.append(refusal)
            return None
        return Translate(operand, along.name, int(offset.value), wrap=False)

    def _looked_up(self, node: FunctionCallNode, operand: Expression) -> Join | None:
        """``at(<condition>, by=dimension[column])``, its columns read by the rules an expression's ``at`` is."""
        columns = self.columns_ref(node.kwargs['by'], 'at', 'by')
        by = None if columns is None else self.lookup(columns, frozenset(operand.dims))
        return None if by is None else self._joined(operand, by)

    def _count(self, call: FunctionCallNode, node: ComparisonNode) -> Expression | None:
        """``count(<condition>, over=<dims>) <op> <integer>``: how many coordinates the condition admits, per remaining coordinate."""
        if (operand := self._operand(call)) is None:
            return None
        if (over := self._count_dims(call)) is None or (value := self._count_value(over, node)) is None:
            return None
        if unread := [n for n in over if n not in operand.dims]:
            read = tuple(sorted(set(over) & set(operand.dims)))
            rewrite = f'Write over={shown(read)}.' if read else f'Count along one of {listed(operand.dims)}.'
            self.errors.append(
                f'{self.context}: count(<condition>, over={shown(over)}) counts along {listed(unread)}, which the '
                f'condition does not read. {rewrite}'
            )
            return None
        return Comparison(Count(operand, over), node.op, Constant(value.value))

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

    def _comparison(self, node: ComparisonNode) -> Expression | None:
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

    def _expression_comparison(self, node: ComparisonNode) -> Comparison | None:
        """``expression <op> expression``: each side read as an expression is, naming no variable and no dual."""
        context = self.context
        found = len(self.errors)
        left, right = (self._comparison_operand(side) for side in (node.left, node.right))
        if len(self.errors) > found:
            return None
        assert left is not None and right is not None, 'a side of a condition builds or refuses, holding no formal'
        for side in (left, right):
            self._check_operand(side)
        if len(self.errors) > found or self.met(left, right, f'{node.left} {node.op} {node.right}'):
            return None
        if _is_number(left) and _is_number(right):
            self.errors.append(
                f"{context}: '{node.left} {node.op} {node.right}' compares two numbers. Name the parameter one "
                f'side stands for, or remove the comparison.'
            )
            return None
        return Comparison(left, node.op, right)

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
        return self.value(side)

    def _position(self, call: FunctionCallNode, node: ComparisonNode) -> Comparison | None:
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
        partition = None
        if within is not None:
            columns = self.columns_ref(within, 'position', 'within')
            frame = self.frame or frozenset()
            if columns is None or (partition := self.partition(columns, 'position', dimension, frame)) is None:
                return None
        return Comparison(Position(dimension, partition), node.op, Constant(position))

    def _plain_comparison(self, plain: _Plain) -> Expression | None:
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
                    dtype = cast('ParameterDtype', ns.dtypes[left.name])
                    read = ParameterReference(left.name, dims=ns.leaf_dims[left.name], dtype=dtype)
                    return Comparison(read, op, Constant(typed))
            case 'dimension':
                if (typed := self._checked_value(left, op, value, ns.dtypes[left.name], left.name)) is not None:
                    label = Label(left.name, dims=(left.name,), dtype=cast('DimensionDtype', ns.dtypes[left.name]))
                    return Comparison(label, op, Constant(typed))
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

    def _table_pair(self, left: _Entry, op: ComparisonOperator, right: _Entry) -> Comparison | None:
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
        return Comparison(self._label(left.name, shape, left_column), op, self._label(right.name, other, right_column))

    def _label(self, name: str, shape: DimensionTable, column: str) -> Label:
        """Column *column* of the view *shape* of dimension table *name*, read at the key of that view."""
        dimension, keyed = shape.dim(column), tuple(sorted(shape.dim(k) for k in shape.key))
        return Label(
            dimension, Column(name, column), dims=keyed, dtype=cast('DimensionDtype', self.ns.dtypes[dimension])
        )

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

    def _declared_rhs(self, plain: _Plain, rhs: _Entry, rhs_kind: str) -> Expression | None:
        """A declared name on the right: two dimension tables compare, and anything else is refused."""
        if rhs_kind == 'table' and _operand_kind(self.ns, plain.left) == 'table':
            return self._table_pair(plain.left, plain.op, rhs)
        given = rhs.name in self.ns.spec.given.expressions
        self.errors.append(_declared_rhs_error(self.context, plain.left, plain.op, rhs, rhs_kind, given=given))
        return None

    def _table_comparison(self, left: _Entry, op: ComparisonOperator, value: float | str) -> Expression | None:
        """``table[column] <op> literal``, the literal checked against the column's dimension."""
        if (column := self._table_column(left, op)) is None:
            return None
        shape = self._table(left.name)
        labelled = shape.dim(column)
        if (typed := self._checked_value(left, op, value, self.ns.dtypes[labelled], labelled)) is None:
            return None
        return Comparison(self._label(left.name, shape, column), op, Constant(typed))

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


def _refusal(node: ParsedNode, dtype: Literal['float', 'bool']) -> str:
    """Why *node* cannot stand where a *dtype* is expected, and the rewrite; [`Resolver.read`][] reads every other pair."""
    match node:
        case KeywordNode() if dtype == 'bool':
            return (
                f'{node} is a quoted label, which is compared against one name. Write the name and the comparison '
                f'before it, as in tech == {node}.'
            )
        case KeywordNode():
            return (
                f'{node.value!r} is a quoted keyword, which is allowed only as an operator argument, such as '
                f"edge='wrap'. Write names and numbers without quotes."
            )
        case NameListNode() if dtype == 'bool':
            return (
                f'[{", ".join(node.names)}] is a list of names, which is allowed only as an operator argument. '
                f'Name one entry, or compare one.'
            )
        case NameListNode():
            return (
                f'[{", ".join(node.names)}] is a list of names, which is allowed only as an operator argument, '
                f'such as over=[snapshot, generator]. Write the terms out and add them.'
            )
        case NumberNode() | UnaryOperatorNode() | BinaryOperatorNode():
            return f'\'{node}\' is a number, and a condition is true or false. Compare it: where: "{node} > 0".'
        case ColumnsNode():
            return (
                f'{node} names columns of a dimension, which is allowed only as an operator argument, such as '
                f'at(x, by={node}). A column is not a value.'
            )
        case BooleanNode():
            return f"'{node}' is {RESERVED_WORDS}, and not a number. Write a number or a parameter in its place."
        case _:
            return (
                f"'{node}' is a condition, which is true or false, and not a number. Move it to a where:, or carry "
                f'its value in a parameter.'
            )


def not_a_number(name: str, dtype: str, context: str) -> str:
    """Why a ``str`` or ``bool`` parameter is refused where a value belongs; the rewrite is the dtype's own."""
    if dtype == 'str':
        instead = (
            f'Compare it in a condition '
            f'("{name} == \'some_label\'"), and carry the numbers it picks out in a '
            f'parameter of its own.'
        )
    else:
        instead = f'Name it in a condition ("{name}", "NOT {name}"), or declare it dtype: int to multiply by 0 and 1.'
    return f"{context}: '{name}' is declared dtype: {dtype}, and an expression reads only float and int. {instead}"


def _undeclared_dim(context: str, operator: str, call: str, name: str, ns: Namespace, formals: frozenset[str]) -> str:
    return (
        f'{context}: {operator}({call}) does not name a declared dimension{_or_an_arg(formals)}. '
        f'{did_you_mean(name, ns.dimensions, label="Dimensions")}\n'
        f"Declare '{name}' under 'dimensions:', or correct the spelling."
    )


def _or_an_arg(formals: frozenset[str]) -> str:
    """The words a refusal inside a template adds, since a formal would have stood there too."""
    return ' or a formal argument of this macro' if formals else ''


def condition_compared(name: str, context: str) -> str:
    """The refusal for a named condition written where a number goes: a side of a comparison, or arithmetic."""
    return (
        f"{context}: '{name}' is a named condition, which is true or false where it is read, and not a number. "
        f'Write it bare — {name}, or NOT {name} — rather than comparing it or computing with it.'
    )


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

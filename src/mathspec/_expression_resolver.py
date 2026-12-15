# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The expression walk of name resolution: an arithmetic syntax tree into the program's expression nodes.

Every operator call is read here — its shape against [`BUILTINS`][],
its dimension and dimension table arguments against the namespace — and the node it
stands for is built. [`mathspec._resolution`][] holds the namespace and the
doors that call this.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, assert_never, cast

from mathspec._dimensions import check_meeting, check_node, joined, operand_over, sorted_dims
from mathspec._grammar import (
    AMOUNTS,
    BUILTINS,
    EDGE_WRAP,
    MISSING_ABSENT,
    RESERVED_WORDS,
    call_shape_error,
    edge_error,
    parse,
    unknown_operator_message,
)
from mathspec._messages import listed, prefixed, spelled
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
    shown,
    with_children,
)
from mathspec.errors import DimensionError, LanguageError, SchemaError, did_you_mean
from mathspec.program import (
    Add,
    And,
    Axis,
    Cases,
    ConditionReference,
    Constant,
    DimensionTable,
    Divide,
    Dual,
    Expression,
    ExpressionReference,
    Join,
    JoinColumns,
    Mask,
    Multiply,
    Negate,
    ParameterComparison,
    ParameterDefined,
    ParameterReference,
    Partition,
    Power,
    Sum,
    Translate,
    VariableReference,
    WindowSum,
    carries_variable,
    children,
    walk,
)
from mathspec.spec import MissingBySpec

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from mathspec._resolution import Namespace
    from mathspec.program import ComparisonOperator, Condition, ParameterDtype
    from mathspec.spec import MacroSpec, ParameterSpec


_Edge = tuple[bool, float | None]

MAX_RESOLVED_DEPTH = 3 * MAX_DEPTH

NUMERIC_DTYPES: frozenset[ParameterDtype] = frozenset({'float', 'int'})


@dataclass(frozen=True)
class ExpressionResolver:
    """One resolution walk over an expression, and the three things every step of it reads.

    A node that cannot be built comes back as ``None`` with its refusal
    appended to ``errors``; every sibling is still read, so an entry
    with two faults reports both. ``formals`` are a macro template's formals:
    a formal has no kind until a call site binds it, so a node one stands
    under is ``None`` with nothing appended. ``frame`` is the dims of the
    entry, or ``None`` where it has none; it decides which rewrite a refusal
    where two operands meet gives.
    """

    ns: Namespace
    context: str
    errors: list[str]
    formals: frozenset[str] = frozenset()
    frame: frozenset[str] | None = None

    def _formal(self, value: ParsedNode) -> bool:
        """Whether *value* is a formal, left for the call site to bind."""
        return isinstance(value, NameNode) and value.name in self.formals

    def build(self, node: ParsedNode) -> Expression | None:
        """The program tree *node* stands for, held to [`MAX_RESOLVED_DEPTH`][] before anything walks it.

        Every macro call under *node* is substituted first, so nothing here
        reads a macro, and a call may stand wherever what its template
        expands to may. The depth is measured with every named expression
        written in, since that is the tree every later pass recurses over,
        and measured with an explicit stack, since a recursion would be the
        crash it prevents.
        """
        try:
            expanded = expand(node, self.ns, self.context)
        except SchemaError as e:
            self.errors.append(prefixed(self.context, e))
            return None
        resolved = self.arith(expanded)
        if resolved is None or (found := depth(resolved, children)) <= MAX_RESOLVED_DEPTH:
            return resolved
        self.errors.append(
            f'{self.context}: the expression nests {found} levels deep, with its named expressions written in, '
            f'and the limit is {MAX_RESOLVED_DEPTH}. Write the terms as one sum() over a dimension, or '
            f'precompute the deepest part as a parameter.'
        )
        return None

    def arith(self, node: ParsedNode) -> Expression | None:
        """The program node *node* stands for, or ``None``.

        The grammar reads a label, a list, a column selection and a condition
        wherever a term may stand, so what is not a number is refused here.
        """
        if isinstance(node, NumberNode):
            return Constant(node.value, dims=())
        if isinstance(node, NameNode):
            return self._name(node)
        if isinstance(node, UnaryOperatorNode):
            operand = self.arith(node.operand)
            if operand is None:
                return None
            return Negate(operand, dims=operand.dims) if node.op == '-' else operand
        if isinstance(node, BinaryOperatorNode):
            return self._binary(node)
        if isinstance(node, FunctionCallNode):
            return self._call(node)
        if isinstance(node, KeywordNode):
            self.errors.append(
                f'{self.context}: {node.value!r} is a quoted keyword, which is allowed only as an operator '
                f"argument, such as edge='wrap'. Write names and numbers without quotes."
            )
            return None
        if isinstance(node, NameListNode):
            self.errors.append(
                f'{self.context}: [{", ".join(node.names)}] is a list of names, which is allowed only as an operator argument, '
                f'such as over=[snapshot, generator]. Write the terms out and add them.'
            )
            return None
        if isinstance(node, ColumnsNode):
            self.errors.append(
                f'{self.context}: {node} names columns of a dimension, which is allowed only as an operator '
                f'argument, such as at(x, by={node}). A column is not a value.'
            )
            return None
        if isinstance(node, BooleanNode):
            self.errors.append(
                f"{self.context}: '{node}' is {RESERVED_WORDS}, and not a number. Write a number or a parameter in its place."
            )
            return None
        if isinstance(node, ComparisonNode | NotNode | AndNode | OrNode):
            self.errors.append(
                f"{self.context}: '{node}' is a condition, which is true or false, and not a number. Move it to "
                f'a where:, or carry its value in a parameter.'
            )
            return None
        assert_never(node)

    def _binary(self, node: BinaryOperatorNode) -> Expression | None:
        """A subtraction is an addition of the negation, so a program has one additive node."""
        left, right = self.arith(node.left), self.arith(node.right)
        if left is None or right is None or self.met(left, right, str(node)):
            return None
        dims = sorted_dims(left.dims, right.dims)
        match node.op:
            case '+':
                return Add(left, right, dims=dims)
            case '-':
                return Add(left, Negate(right, dims=right.dims), dims=dims)
            case '*':
                return Multiply(left, right, dims=dims)
            case '/':
                return Divide(left, right, dims=dims)
            case '**':
                return Power(left, right, dims=dims)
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
        """A bare name as the variable, parameter or named expression it declares; a dimension or dimension table is not a value.

        A named expression arrives as the one node [`Namespace.named`][]
        built for it; the cast is the one place a
        [`ExpressionReference`][mathspec.program.ExpressionReference] enters a tree typed as a program's,
        which lowering makes true.
        """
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
                dtype = self.ns.dtypes.get(node.name)
                if dtype is not None and dtype not in NUMERIC_DTYPES:
                    self.errors.append(not_a_number(node.name, dtype, self.context))
                    return None
                return ParameterReference(node.name, dims=self.ns.leaf_dims[node.name])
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
        """An operator call as the node it is: its shape checked, and each kwarg read by the kind the operator declares for it.

        Every argument is read even after one failed, so a call with two
        faults reports both. A formal anywhere under the call builds nothing
        and refuses nothing.
        """
        if node.name not in BUILTINS:
            self.errors.append(f'{self.context}: {unknown_operator_message(node.name)}')
            return None
        builtin = BUILTINS[node.name]
        shape_error = call_shape_error(node.name, len(node.args), node.kwargs)
        if shape_error is not None:
            self.errors.append(f'{self.context}: {shape_error}')
        if node.name == 'dual':
            return None if shape_error is not None else self._dual(node)
        args = [self.arith(a) for a in node.args]
        along: str | None = None
        over: tuple[str, ...] | None = None
        amounts: dict[str, int | str | None] = {}
        edge: _Edge | None = None
        missing: float | str = MISSING_ABSENT
        unread = False
        for key, value in node.kwargs.items():
            match builtin.kind_of(key):
                case 'edge':
                    edge = self._edge(value, node.name)
                    unread |= edge is None
                case 'missing':
                    read = self._missing(value)
                    unread |= read is None
                    missing = MISSING_ABSENT if read is None else read
                case 'dimension':
                    if key == 'along':
                        along = self._dim_ref(value, node.name, key)
                        unread |= along is None
                    else:
                        over = self._over(value, node.name, table='by' in node.kwargs)
                        unread |= over is None
                case 'value':
                    amounts[key] = self._amount(value, node.name, key)
                    unread |= amounts[key] is None
                case 'columns' | None:
                    pass
        columns = None
        if (key := next((k for k in builtin.column_kwargs if k in node.kwargs), None)) is not None:
            columns = self.columns_ref(node.kwargs[key], node.name, key)
            unread |= columns is None
        if shape_error is not None or unread or not args or args[0] is None:
            return None
        operand = args[0]
        if node.name == 'sum':
            return self._sum(operand, over, columns)
        if node.name == 'at':
            assert columns is not None, 'the call shape requires at(by=)'
            return self._at(operand, columns, None if missing == MISSING_ABSENT else float(missing))
        assert along is not None, 'the call shape requires along='
        partition = None
        if columns is not None and (partition := self.partition(columns, node.name, along, operand.dims)) is None:
            return None
        return self._translation(node.name, operand, along, amounts, edge, partition)

    def _sum(self, operand: Expression, over: tuple[str, ...] | None, columns: ColumnsNode | None) -> Expression | None:
        """A plain sum over the dims *over* names, or a sum through a dimension table, grouped by *columns*.

        Through a dimension table, the join and the sum over the axes it opens are one
        call, so no axis is ever left open. A name in *over* that is no column
        of the dimension table is a dim, summed away after the group-by.
        """
        if columns is None:
            if over is None:
                return self._bare_sum(operand)
            return self._summed(operand, tuple(Axis(d) for d in over))
        assert over is not None, 'the call shape requires over= beside by='
        grouping = self._grouping(columns, over, operand)
        if grouping is None:
            return None
        join, plain = grouping
        if (through := self._joined(operand, join)) is None:
            return None
        grouped = self._summed(through, join.axes)
        return self._summed(grouped, tuple(Axis(d) for d in plain)) if plain and grouped is not None else grouped

    def _summed(self, operand: Expression, over: tuple[Axis, ...]) -> Sum | None:
        """A [`Sum`][mathspec.program.Sum] over *over*, which removes the dims its plain axes name; a join's axes are no dims."""
        closed = {axis.dimension for axis in over if axis.column is None}
        return self._checked(Sum(operand, over, dims=tuple(d for d in operand.dims if d not in closed)))

    def _joined(self, operand: Expression, columns: JoinColumns) -> Join | None:
        """A [`Join`][mathspec.program.Join] of *operand* on *columns*, over the dims the join leaves."""
        return self._checked(Join(operand, columns, dims=sorted_dims(joined(columns, operand.dims))))

    def _checked[N: Sum | Join | Translate | WindowSum](self, node: N) -> N | None:
        """*node*, or ``None`` with its refusal appended where it breaks the dim rule of its operator."""
        try:
            check_node(node, self.ns.spec, self.context)
        except DimensionError as e:
            self.errors.append(self.ns.refused_dims(e))
            return None
        return node

    def _at(self, operand: Expression, columns: ColumnsNode, fill: float | None) -> Expression | None:
        """``at(x, by=dimension[column], missing=fill)``: *operand* read at the value of *columns* each row of the dimension table holds.

        A nonzero *fill* over a variable is refused for the reason
        [`_edge_fits`][] refuses a nonzero ``edge=``.
        """
        if fill is not None and fill != 0 and carries_variable(operand):
            self.errors.append(
                f'{self.context}: at(missing={fill:g}) reads a variable, and over a variable only missing=0 is '
                f'allowed. Write missing=0, and add the constant to the expression.'
            )
            return None
        join = self.lookup(columns, frozenset(operand.dims), operand)
        if join is None or (read := self._joined(operand, join)) is None:
            return None
        return read if fill is None else replace(read, fill=fill)

    def _translation(
        self,
        operator: str,
        operand: Expression,
        along: str,
        amounts: Mapping[str, int | str | None],
        edge: _Edge | None,
        partition: Partition | None,
    ) -> Expression | None:
        """``shift`` or ``sum_back`` from its read arguments, or ``None`` with the refusal appended."""
        if self.ns.unordered(along):
            self.errors.append(self.ns.unordered_refusal(self.context, f'{operator}(along={along})', along))
            return None
        wrap, fill = edge if edge is not None else (False, None)
        if operator == 'shift':
            offset = amounts['offset']
            assert offset is not None
            if not self._edge_fits(operand, offset, wrap=wrap, fill=fill):
                return None
            return self._checked(
                Translate(operand, along, offset, wrap=wrap, fill=fill, partition=partition, dims=operand.dims)
            )
        if fill is not None:
            self.errors.append(
                f"{self.context}: sum_back(edge=...) takes 'wrap' or nothing. To add a constant, "
                f'write it in the expression.'
            )
            return None
        width = amounts['window']
        assert width is not None
        return self._checked(WindowSum(operand, along, width, wrap=wrap, partition=partition, dims=operand.dims))

    def _bare_sum(self, operand: Expression) -> Expression | None:
        """``sum(x)`` with no ``over=`` or ``by=`` reduces every dim the operand carries, which it has to carry some of."""
        inner = operand.dims
        if not inner:
            self.errors.append(
                f'{self.context}: sum() has no over= or by=, and its operand has no dimensions to sum over. '
                f'Remove the sum.'
            )
            return None
        return self._summed(operand, tuple(Axis(d) for d in sorted(inner)))

    def _edge_fits(self, operand: Expression, offset: int | str, *, wrap: bool, fill: float | None) -> bool:
        """What a ``shift``'s ``edge=`` may say, and where saying nothing is an answer.

        Every rule here is decidable from the file — whether the operand
        carries a variable, whether the offset is named, what the edge is
        written as — so a file breaking one is refused at load rather than by
        whoever lowers it.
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
        if fill is None and _vacates(offset) and not has_var:
            self.errors.append(_shift_over_data_message(self.context))
            return False
        if fill is None and isinstance(offset, str):
            self.errors.append(f'{self.context}: {_named_offset_edge_message(offset)}')
            return False
        return True

    def _amount(self, value: ParsedNode, operator: str, key: str) -> int | str | None:
        """``offset=`` or ``window=``: a whole number in the operator's range, or the name of a parameter.

        Closed so that [`mathspec._dimensions._check_named_amount`][] sees
        every parameter an amount carries, and so that a program's
        ``offset`` and ``width`` are the ``int | str`` they say.
        """
        words = AMOUNTS[operator]
        if (literal := literal_number(value)) is not None:
            if not (literal.value.is_integer() and literal.value >= words.minimum):
                self.errors.append(f'{self.context}: {operator}({key}=...) {words.form}')
                return None
            return int(literal.value)
        bare = _without_sign(value)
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
        if self._formal(value):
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
        if self._formal(value):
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

    def _dim_ref(self, value: ParsedNode, operator: str, key: str) -> str | None:
        """An operator kwarg whose *value* must name a declared dimension."""
        if self._formal(value):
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
        """``dual(c)`` as the leaf it is, its one argument the name of a declared constraint.

        Constraints sit outside the flat namespace, so this store is consulted
        only here — a bare name in arithmetic never reaches it. A dual standing
        where the math is built is refused separately
        ([`check_expression`][]); this pass only types the name.
        """
        (value,) = node.args
        if self._formal(value):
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
        """``over=``: a dimension or a list of them, and beside ``by=`` the columns of the dimension table too, each a bare name.

        Beside ``by=`` a name is read against the dimension table in [`_grouping`][],
        so only a plain sum checks its names here.
        """
        if self._formal(value):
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
        """A kwarg naming columns of one dimension table, ``dimension[column, …]``, each a column the dimension table declares.

        The dimension table is written once and its columns after it, so one call
        reads one dimension table by the grammar alone.
        """
        if self._formal(value):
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

    def _grouping(
        self, columns: ColumnsNode, over: tuple[str, ...], operand: Expression
    ) -> tuple[JoinColumns, tuple[str, ...]] | None:
        """How ``sum(x, over=..., by=dimension[...])`` joins the dimension table, and the dims it sums away with no column.

        A name in *over* is a column of the dimension table where it has one, and a
        dimension otherwise, summed away after the group-by. The entry
        refuses a column named after a dimension it is not over, so the two
        readings never disagree. Every column a call touches is written in it,
        so a dimension table may gain a column without changing what the call means.
        """
        name, into_roles = columns.table, columns.columns
        ns, shape = self.ns, self.ns.tables[name].view(operand.dims)
        call = f'sum(by={columns})'
        from_roles = tuple(n for n in over if n in shape.roles)
        plain = tuple(n for n in over if n not in shape.roles)
        if unknown := [n for n in plain if n not in ns.dimensions]:
            self.errors.append(
                f"{self.context}: {call}: over={unknown[0]} names no column of '{name}', whose columns are "
                f'{list(shape.roles)}, and no dimension{_or_a_formal(self.formals)}. '
                f'{did_you_mean(unknown[0], [*shape.roles, *ns.dimensions], label="Names")}'
            )
            return None
        if not from_roles:
            listing = [
                f"{n!r} is a member of '{r}', which is one dimension here, so write over={r}"
                for n in plain
                for r in shape.roles
                if n in ns.spec.dimensions[shape.dim(r)].members
            ]
            self.errors.append(
                f"{self.context}: {call}: over={shown(over)} names no column of '{name}', so the sum reads nothing "
                f"through '{name}'. Name in over= the column that the operand is joined on: "
                f'{listing[0] if listing else _columns_over(shape, plain)}.'
            )
            return None
        if shape.key == (name,) and _has_fixed_columns(ns, name) and name not in (*from_roles, *into_roles):
            if name in operand.dims:
                rewrite = f'sum({spelled(operand)}, over={name}, by={columns})'
            else:
                read = operand_over((operand,), (shape.dim(r) for r in from_roles), name)
                rewrite = f'sum(at({read}, by={name}[{", ".join(from_roles)}]), over={name}, by={columns})'
            self.errors.append(
                f"{self.context}: {call}: over={shown(from_roles)} names a member of '{name}', which is one "
                f'dimension here. Write {rewrite}.'
            )
            return None
        join = self._checked_join(name, shape, call, from_roles, into_roles)
        if join is None:
            return None
        if shape.key != (name,) and (lacking := [r for r in join.kept if shape.dim(r) not in operand.dims]):
            held = [r for r in shape.key if shape.dim(r) in operand.dims]
            through = f'sum(at({spelled(operand)}, by={name}[{", ".join(held)}]), over={name}, by={columns})'
            self.refuse_dims(
                f'{self.context}: {call}: the operand is over {listed(held)} and not over {listed(lacking)}, '
                f"and a label of '{name}' has one label of each. Read the operand at each label of '{name}' first: "
                f'{f"sum({through}, over={shown(plain)})" if plain else through}.'
            )
            return None
        if join.one_row_per_group:
            carried = (r for r in shape.key if shape.key != (name,) and shape.dim(r) in operand.dims)
            read = (*carried, *from_roles)
            self.errors.append(
                f'{self.context}: {call}: the columns this sum groups by, {list(join.grouped)}, hold the whole key '
                f'{list(shape.key)}, so every group is one row and the sum adds nothing. Write '
                f"{_lookup_rewrite(name, read, plain, spelled(operand))}, or group by another column of '{name}'."
            )
            return None
        return join, plain

    def lookup(
        self, columns: ColumnsNode, inner: frozenset[str], operand: Expression | None = None
    ) -> JoinColumns | None:
        """How ``at`` reads the columns *columns* names, at an operand carrying *inner*.

        The operand is joined on the named columns, and on each other key
        column over a dim it carries that the named columns do not already
        match. The rest of the key arrives. So a map into its own dimension
        joins on the non-key column alone, and the key column arrives.

        An operand over a dimension with members, and over none of them, is
        spread onto the members instead ([`_spread`][]). An operand over a
        member the call does not name reads the view keyed by the members
        ([`reads_flat`][]). A refusal names *operand* in its rewrite, where the
        call reads an expression.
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

        It does where the operand is not over the dimension, the call names
        mappings only, and the operand carries a member that no named column
        is over. The call then joins on that member, as a ``sum`` of the
        operand would, and the result is over the members. A call that names a
        member reads the operand at each tuple, so it lands on the dimension.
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
        """How ``at`` spreads an operand over the dimension *columns* names onto the members of that dimension.

        The members together identify one tuple, so the call lists every one:
        a result over some of them has several tuples at a coordinate, which is
        a sum.
        """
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

        It reads the view of the dimension table that *inner* selects
        ([`view`][mathspec.program.DimensionTable.view]). It steps along the one key
        column over *along_dim* (a key has one column per dimension), joins on
        the other key columns and groups by the non-key columns *columns* names.
        ``None`` where the view has no key column over that dimension, or
        *columns* names a key column.
        """
        context = self.context
        name, within_roles = columns.table, columns.columns
        shape = self.ns.tables[name].view(inner)
        call = f'{operator}(within={columns})'
        if shape.key == (name,) and self.ns.spec.dimensions[name].members:
            self.errors.append(self.ns.unordered_refusal(context, call, name))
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
            f'{context}: {operator}({key}={name}[...]) does not name a dimension{_or_a_formal(self.formals)}. '
            f'{did_you_mean(name, ns.tables, label="Dimensions with members or mappings")}\n'
            f"Declare the mapping under 'mappings:' as <dimension>: {{<name>: {{dim: <dimension>}}}}."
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
        f'{context}: {operator}({call}) does not name a declared dimension{_or_a_formal(formals)}. '
        f'{did_you_mean(name, ns.dimensions, label="Dimensions")}\n'
        f"Declare '{name}' under 'dimensions:', or correct the spelling."
    )


def _lookup_rewrite(name: str, columns: tuple[str, ...], plain: tuple[str, ...], operand: str) -> str:
    """The ``at`` a sum of *operand* that groups by the whole key means, with its plain dims summed around it.

    The columns the sum joins on become the columns ``at`` reads. A dim in
    ``over=`` with no column of the dimension table is summed after the group-by, so
    the rewrite sums it around the ``at`` too, or that dim stays in the frame.
    """
    lookup = f'at({operand}, by={name}[{", ".join(columns)}])'
    return f'sum({lookup}, over={shown(plain)})' if plain else lookup


def _has_fixed_columns(ns: Namespace, name: str) -> bool:
    """Whether the dimension *name* has members or is an alias, so its dimension table has a column the file does not declare."""
    declared = ns.spec.dimensions[name]
    return bool(declared.members) or declared.alias is not None


def _columns_over(shape: DimensionTable, dims: tuple[str, ...]) -> str:
    """The columns of *shape* over each of *dims*, for the writer who named a dimension where a column was meant."""
    over = {d: [r for r in shape.roles if shape.dim(r) == d] for d in dims}
    if named := [f'the columns over {d!r} are {roles}' for d, roles in over.items() if roles]:
        return ', '.join(named)
    return f'its columns are {list(shape.roles)}, over {list(shape.dims)}'


def _or_a_formal(formals: frozenset[str]) -> str:
    """The words a refusal inside a template adds, since a formal would have stood there too."""
    return ' or a formal argument of this macro' if formals else ''


def _without_sign(value: ParsedNode) -> ParsedNode:
    """*value* under its sign, if it carries one."""
    return value.operand if isinstance(value, UnaryOperatorNode) else value


def _vacates(offset: int | str) -> bool:
    """Whether a translation leaves anything behind.

    A literal zero step reaches every coordinate from itself, so there is no
    vacated position for an ``edge=`` to answer for and the refusal has
    nothing to refuse. A *named* offset may be zero in the data and is not
    known here, so it vacates until proved otherwise.
    """
    return offset != 0


def condition_compared(name: str, context: str) -> str:
    """The refusal for a named condition written where a number goes: a side of a comparison, or arithmetic."""
    return (
        f"{context}: '{name}' is a named condition, which is true or false where it is read, and not a number. "
        f'Write it bare — {name}, or NOT {name} — rather than comparing it or computing with it.'
    )


def _named_offset_edge_message(name: str) -> str:
    """Why a named offset must say what the vacated positions contribute.

    The absent edge propagates through a presence frame keyed by the translated
    dimension alone, and a per-entity offset vacates a different slot for each
    entity — which that frame cannot say. Refused rather than answered wrongly
    (#850); the two edges that write their own answer are allowed.
    """
    return (
        f'shift(offset={name}) needs an edge=, because a named offset cannot leave its vacated positions '
        f'absent yet.\n'
        f"Add edge='wrap' for a cyclic translation, or edge=<number> for what the "
        f'vacated positions contribute.'
    )


def _shift_over_data_message(context: str) -> str:
    """The three ways out of a translation over data with no ``edge=``, the third being two things at once."""
    return (
        f'{context}: shift() over an expression with no variable leaves the vacated positions with no '
        f'value. Write which you mean:\n'
        f"  shift(x, along=d, offset=n, edge='wrap')   the dimension really is cyclic\n"
        f'  shift(x, along=d, offset=n, edge=0)        the vacated positions contribute zero\n'
        f'  ...and a where: excluding them        the vacated rows should not exist at all\n'
        f'A where: alone does not remove this refusal, and edge=0 alone keeps a row whose bound is that zero.'
    )


# ---------------------------------------------------------------------------
# macro calls, substituted into the syntax tree before an expression resolves
# ---------------------------------------------------------------------------


def expand(node: ParsedNode, ns: Namespace, context: str) -> ParsedNode:
    """Expand every macro call under *node*, which keeps the kind of node it is at its top.

    Args:
        node: The parsed tree.
        ns: Where the macros are declared.
        context: What an error names.
    """
    if not ns.spec.macros:
        return node
    return _expand(node, ns, context, ())


def macro_signature(name: str, macro: MacroSpec) -> str:
    """Human-readable call signature, for error messages."""
    parts = [*macro.args, *(f'{k}=...' for k in macro.kwargs)]
    return f'{name}({", ".join(parts)})'


def parse_template(name: str, macro: MacroSpec, context: str) -> ParsedNode:
    """Parse a macro template, rejecting comparisons."""
    body = parse(macro.template)
    if isinstance(body, ComparisonNode):
        msg = (
            f"{context}: macro '{name}' template {macro.template!r} holds a comparison. "
            f'Move the comparison into the constraint that calls the macro.'
        )
        raise SchemaError(msg)
    return body


def _expand(node: ParsedNode, ns: Namespace, context: str, stack: tuple[str, ...]) -> ParsedNode:
    """*node* with every macro call under it substituted; *stack* is the macros this walk is inside.

    A name a template reads is checked against the entries being resolved
    here, where the macros it came through are known, so a cycle closed
    through a macro is reported with the macros in its chain.
    """
    if isinstance(node, NameNode) and stack and (refusal := ns.cycle(node.name, context, stack)) is not None:
        raise SchemaError(refusal)
    if isinstance(node, FunctionCallNode) and node.name in ns.spec.macros:
        if node.name in stack:
            msg = (
                f"{context}: macro '{node.name}' calls itself through {' -> '.join([*stack, node.name])}. "
                f'Remove one of the calls in that chain.'
            )
            raise SchemaError(msg)
        return _expand_macro(node, ns, context, stack)
    return with_children(node, lambda child: _expand(child, ns, context, stack))


def _expand_macro(call: FunctionCallNode, ns: Namespace, context: str, stack: tuple[str, ...]) -> ParsedNode:
    """Call-by-value: arguments are expanded before substitution, and the substituted body is expanded again."""
    macro = ns.spec.macros[call.name]
    signature = macro_signature(call.name, macro)
    if len(call.args) != len(macro.args):
        msg = (
            f"{context}: macro '{call.name}' expects {len(macro.args)} "
            f'positional argument(s), and the call passes {len(call.args)}. Call it as {signature}.'
        )
        raise SchemaError(msg)
    if set(call.kwargs) != set(macro.kwargs):
        msg = (
            f"{context}: macro '{call.name}' expects the keyword argument(s) "
            f'{sorted(macro.kwargs)}, and the call passes {sorted(call.kwargs)}. Call it as {signature}.'
        )
        raise SchemaError(msg)

    bindings = {
        **{formal: _expand(arg, ns, context, stack) for formal, arg in zip(macro.args, call.args, strict=True)},
        **{formal: _expand(call.kwargs[formal], ns, context, stack) for formal in macro.kwargs},
    }
    body = parse_template(call.name, macro, context)
    substituted = _substitute(body, bindings, f"{context}: macro '{call.name}'")
    return _expand(substituted, ns, context, (*stack, call.name))


def _substitute(node: ParsedNode, bindings: dict[str, ParsedNode], caller: str) -> ParsedNode:
    """Replace formal-name NameNodes in *node* with their bound subtrees, and formals in a list or a column selection with the names bound to them."""
    if isinstance(node, NameNode) and node.name in bindings:
        return bindings[node.name]
    if isinstance(node, NameListNode):
        return NameListNode(tuple(bound for name in node.names for bound in _names(name, node, bindings, caller)))
    if isinstance(node, ColumnsNode):
        return _substitute_columns(node, bindings, caller)
    return with_children(node, lambda child: _substitute(child, bindings, caller))


def _names(name: str, listed: NameListNode, bindings: dict[str, ParsedNode], caller: str) -> tuple[str, ...]:
    """What *name* in the list *listed* stands for: a list holds names, so a formal binds a name or a list spliced in."""
    if name not in bindings:
        return (name,)
    bound = bindings[name]
    if isinstance(bound, NameNode):
        return (bound.name,)
    if isinstance(bound, NameListNode):
        return bound.names
    msg = (
        f"{caller} writes its formal '{name}' in the list {listed}, and the call binds it to {bound}. "
        f'Bind a name, or a list of names.'
    )
    raise SchemaError(msg)


def _substitute_columns(node: ColumnsNode, bindings: dict[str, ParsedNode], caller: str) -> ColumnsNode:
    """``dimension[column, …]`` with each formal in it replaced by the bare name bound to it.

    A selection holds names only, so a formal there takes a name and nothing
    else: a number or an expression has no place between the brackets.
    """
    names: list[str] = []
    for name in (node.table, *node.columns):
        bound = bindings.get(name)
        if bound is not None and not isinstance(bound, NameNode):
            msg = (
                f"{caller}: the formal '{name}' is inside {node}, where only a name is allowed, and the call "
                f'passes {bound}. Pass the name of a dimension or of one of its columns.'
            )
            raise SchemaError(msg)
        names.append(name if bound is None else bound.name)
    return ColumnsNode(names[0], tuple(names[1:]))


# ---------------------------------------------------------------------------
# degree: 2 in the math, 1 in what stands beside it
# ---------------------------------------------------------------------------


def check_binary(node: Multiply | Divide | Power, context: str, *, ceiling: int) -> None:
    """Check that *node* stays inside the degree its position allows.

    Args:
        node: The product, quotient or power to judge.
        context: What to name in the message — the entry being read.
        ceiling: The highest degree this position can honour — 2 in an
            objective or a constraint, 1 everywhere else.

    Raises:
        LanguageError: A product of two variable-carrying factors where the
            position allows only degree 1 or where both factors are sums of
            terms, a power over anything carrying a variable, a divisor carrying
            a variable.
    """
    where = f'{context}: ' if context else ''
    if isinstance(node, Power):
        if carries_variable(node):
            raise LanguageError(_a_variable_under_a_power_message(where))
        return
    if isinstance(node, Divide):
        if carries_variable(node.divisor):
            raise LanguageError(
                f'{where}the divisor contains variables, which is not affine. '
                f'Divide by a parameter, or precompute the reciprocal as one.'
            )
        return
    if not (carries_variable(node.left) and carries_variable(node.right)):
        return
    if ceiling < 2:
        raise LanguageError(_degree_two_here_message(where))
    if (degree := _degree(node)) > ceiling:
        raise LanguageError(_above_the_ceiling_message(where, degree))
    _check_single_term_factor(node, where)


def _degree(node: Expression) -> int:
    """The polynomial degree *node* stands for, counted structurally.

    A product adds its factors' degrees and a division keeps the dividend's
    ([`check_binary`][] has already refused a divisor carrying a variable);
    everything else — a sum, a reduction, a shape operator — is the highest
    degree beneath it. No data, so this answers at ``check`` time, which is
    what stops a cubic from reaching a consumer to be refused by whichever one
    happens to notice.
    """
    if isinstance(node, VariableReference):
        return 1
    if isinstance(node, Multiply):
        return _degree(node.left) + _degree(node.right)
    if isinstance(node, Divide):
        return _degree(node.numerator)
    return max((_degree(child) for child in children(node)), default=0)


def _above_the_ceiling_message(where: str, degree: int) -> str:
    """About the product's own degree, since ``p * p * p`` is two admissible products nested."""
    return (
        f'{where}this product is degree {degree}, and the limit is degree 2.\n'
        f'Multiply by a parameter instead, or declare a variable constrained to equal the inner product.'
    )


def _a_variable_under_a_power_message(where: str) -> str:
    return (
        f'{where}`**` has a variable in its base or exponent.\n'
        f'Write the product out, such as `x * x` for a square, or precompute the factor as a parameter. '
        f'See docs/about/limits.md.'
    )


def _degree_two_here_message(where: str) -> str:
    return (
        f'{where}both factors of a product contain variables, which is degree 2, and only the objective '
        f'and constraints allow degree 2.\n'
        f'Multiply the variable by a parameter instead, or write the product in a constraint of its own, '
        f'with a variable holding the result.'
    )


def _check_single_term_factor(node: Multiply, where: str) -> None:
    """Refuse a degree-2 product of two multi-term factors."""
    if not (_multi_term(node.left) and _multi_term(node.right)):
        return
    raise LanguageError(
        f'{where}both factors of this product are sums of more than one term, which makes an outer product.\n'
        f'Multiply before you reduce: write ``sum(x * y, over=d)``, not '
        f'``sum(x, over=d) * sum(y, over=d)``.'
    )


def _multi_term(node: Expression) -> bool:
    """Whether *node* stands for more than one variable term at a coordinate.

    A reduction does, and so does an addition of two variable-carrying
    operands; a product is multi-term exactly when one of its factors is, a
    coefficient not multiplying the count. Structural, so it needs no data.
    """
    return any(_joins_terms(found) for found in walk(node))


def _joins_terms(node: Expression) -> bool:
    """Whether *node* itself makes several terms of one: a reduction over a variable, or a sum of two variable-carrying sides.

    A lookup and a translation re-index and are not reductions: they move a
    term, leaving one term where there was one.
    """
    if isinstance(node, Sum | WindowSum):
        return carries_variable(node.operand)
    return isinstance(node, Add) and carries_variable(node.left) and carries_variable(node.right)


def check_expression(node: Expression, context: str, *, ceiling: int = 1) -> None:
    """What the math admits at one position: no dual anywhere under *node*, then [`check_binary`][] everywhere in it.

    Asked of the resolved tree, so a dual or a product reached through a
    macro or a named expression is caught alongside one written in place.
    What a plan node can represent is the consumer's question, not this one's.

    Raises:
        LanguageError: A dual, which exists only after a solve; or what
            [`check_binary`][] refuses.
    """
    for found in walk(node):
        if isinstance(found, Dual):
            raise LanguageError(
                f'{context}: a dual exists only after a solve, so it cannot stand here. Keep the entry '
                f'that reads it out of constraints, the objective, bounds and where.'
            )
        if isinstance(found, Multiply | Divide | Power):
            check_binary(found, context, ceiling=ceiling)


def calls_dual(node: Expression) -> bool:
    """Whether a [`Dual`][mathspec.program.Dual] stands anywhere under *node*."""
    return any(isinstance(found, Dual) for found in walk(node))


# ---------------------------------------------------------------------------
# a divisor that the file itself makes 0
# ---------------------------------------------------------------------------


def zero_divisor_refusals(
    expression: Expression,
    context: str,
    parameters: Mapping[str, ParameterSpec],
    guards: Mapping[str, frozenset[str]],
    where: Mask | None = None,
) -> list[str]:
    """A refusal for each ``missing: 0`` parameter or ``edge=0`` shift that can make a divisor under *expression* 0.

    *guards* holds what [`spared_by`][] reads off the ``where`` mask of each
    variable that is absent outside it, and *where* is the mask of the
    declaration that holds *expression*. A named expression is not entered:
    it is read over its own frame, so it is checked as its own entry.
    """
    causes = dict.fromkeys(_zero_divisors(expression, parameters, guards, spared_by(where)))
    return [f'{context}: the divisor {cause}' for cause in causes]


def _missing_zero(name: str, declared: ParameterSpec) -> str:
    """Why a missing row of *name* makes the divisor 0, and the three rewrites that remove it.

    Under a reading per label, the 0 comes from the keys that read 0, so the rewrite changes those.
    """
    guard = f'or guard the quotient with a where such as "{name} > 0".'
    if not isinstance(declared.missing, MissingBySpec):
        return (
            f"contains '{name}', which is declared missing: 0, so a missing row of '{name}' makes the divisor 0. "
            f'Declare missing: refused, absent, or a value other than 0, {guard}'
        )
    keys = declared.missing.keys_reading(0)
    which = 'the reading' if len(keys) == 1 else 'each reading'
    return (
        f"contains '{name}', whose missing: reads 0 under {' and '.join(keys)}, so a missing row of '{name}' there "
        f'makes the divisor 0. Change {which} to refused, absent, or a value other than 0, {guard}'
    )


def _edge_zero(along: str) -> str:
    """Why the edge of an ``edge=0`` shift makes the divisor 0. No guard spares it, so the rewrite is the edge."""
    return f"is 0 where shift(along={along}, edge=0) vacates. Write edge='wrap', or an edge= value other than 0."


def _fill_zero(dimension: str) -> str:
    """Why an ``at(missing=0)`` makes the divisor 0. No guard spares it, so the rewrite is the fill."""
    return (
        f"is 0 where the at(missing=0) through '{dimension}' reads nothing. Leave missing= out, so the row drops "
        f'there, or write a value other than 0.'
    )


def _zero_divisors(
    e: Expression, parameters: Mapping[str, ParameterSpec], guards: Mapping[str, frozenset[str]], spared: frozenset[str]
) -> Iterator[str]:
    """Why each divisor under *e* can be 0, for each cause *spared* does not leave out."""
    match e:
        case Multiply() | Divide():
            for factor in _factors(e):
                if isinstance(factor, VariableReference):
                    spared |= guards.get(factor.name, frozenset())
            if isinstance(e, Divide) and (cause := _zero_in(e.divisor, parameters, spared)) is not None:
                yield cause
        case Cases(regions=regions):
            for region in regions:
                yield from _zero_divisors(region.value, parameters, guards, spared | spared_by(region.when))
            return
        case Sum() | WindowSum() | Translate() | Join():
            spared = frozenset()
        case ExpressionReference():
            return
    for child in children(e):
        yield from _zero_divisors(child, parameters, guards, spared)


def _factors(e: Expression) -> tuple[Expression, ...]:
    """The factors of the product *e* heads, through a negation; a divisor is no factor, since it never is absent alone."""
    match e:
        case Multiply(left=left, right=right):
            return _factors(left) + _factors(right)
        case Divide(numerator=numerator):
            return _factors(numerator)
        case Negate(operand=operand):
            return _factors(operand)
    return (e,)


def _zero_in(e: Expression, parameters: Mapping[str, ParameterSpec], spared: frozenset[str]) -> str | None:
    """Why the file can make *e* 0, or ``None`` where it cannot.

    The cause is a ``missing: 0`` parameter not in *spared*, or a shift
    written ``edge=0`` or a lookup written ``missing=0``, which no guard
    spares. A factor, the numerator of a
    quotient, the base of a power, and the operand of a sum, a shift, a lookup
    or a named expression make *e* 0 where they are 0; a sum of terms only
    where every term is, so ``p + 1`` never is; a case where any region is.
    """
    match e:
        case ParameterReference(name=name):
            declared = parameters.get(name)
            if declared is None or 0 not in declared.readings or name in spared:
                return None
            return _missing_zero(name, declared)
        case Translate(along=along, fill=fill) if fill == 0:
            return _edge_zero(along)
        case Join(columns=columns, fill=fill) if fill == 0:
            return _fill_zero(columns.name)
        case Sum(operand=operand) | WindowSum(operand=operand) | Translate(operand=operand) | Join(operand=operand):
            return _zero_in(operand, parameters, frozenset())
        case Negate(operand=operand) | ExpressionReference(body=operand):
            return _zero_in(operand, parameters, spared)
        case Multiply(left=left, right=right):
            return _zero_in(left, parameters, spared) or _zero_in(right, parameters, spared)
        case Divide(numerator=numerator):
            return _zero_in(numerator, parameters, spared)
        case Power(base=base):
            return _zero_in(base, parameters, spared)
        case Add(left=left, right=right):
            cause = _zero_in(left, parameters, spared)
            return cause if cause is not None and _zero_in(right, parameters, spared) is not None else None
        case Cases(regions=regions):
            return next(
                (c for r in regions if (c := _zero_in(r.value, parameters, spared | spared_by(r.when)))),
                None,
            )
    return None


def spared_by(mask: Mask | None) -> frozenset[str]:
    """The parameters whose every missing row *mask* leaves out, read off its ``AND`` spine."""
    return frozenset() if mask is None else _left_out(mask.root)


def _left_out(condition: Condition) -> frozenset[str]:
    """The parameters *condition* is false at wherever their row is missing and reads as 0, down its ``AND`` spine.

    A named condition's body was folded when the entry was read, so its spine
    is read as it stands.
    """
    match condition:
        case And(left=left, right=right):
            return _left_out(left) | _left_out(right)
        case ParameterDefined(name=name):
            return frozenset({name})
        case ParameterComparison(name=name, op=op, value=float() | int() as value) if not _holds(0.0, op, value):
            return frozenset({name})
        case ConditionReference(body=body):
            return _left_out(body)
    return frozenset()


def _holds(left: float, op: ComparisonOperator, right: float) -> bool:
    """Whether ``left <op> right`` holds."""
    match op:
        case '<':
            return left < right
        case '<=':
            return left <= right
        case '>':
            return left > right
        case '>=':
            return left >= right
        case '==':
            return left == right
        case '!=':
            return left != right

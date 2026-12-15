# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""The walk: program → typeset lines. Written once, for every format.

Everything here is a decision about the *math* — where a bracket changes the
reading, which dimension a reduction binds, that a mask belongs on the ∀ rather
than in the equation, that a translation shows at the leaf it re-indexes. None
of it is about syntax, so none is duplicated per format.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from mathspec._typesetting.format import Line, OperatorName, number
from mathspec._typesetting.legend import TranslationPolicy, policy_of
from mathspec.errors import SchemaError, did_you_mean
from mathspec.program import (
    Add,
    And,
    Cases,
    Column,
    Comparison,
    ComparisonOperator,
    Constant,
    Count,
    Defined,
    Divide,
    Dual,
    Expression,
    ExpressionReference,
    Join,
    JoinColumns,
    Label,
    Mask,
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
)

if TYPE_CHECKING:
    import datetime
    from collections.abc import Iterable, Mapping, Sequence

    from mathspec._syntax import BinaryOperator
    from mathspec._typesetting.format import Format
    from mathspec._typesetting.symbols import Symbols
    from mathspec.program import DimensionTable, Link, Piecewise, Program

_PRECEDENCE: dict[BinaryOperator, int] = {'+': 1, '-': 1, '*': 2, '/': 2, '**': 3}
_ATOM = 5

_CONDITION_PRECEDENCE = {'or': 0, 'and': 1, 'comparison': 2, 'not': 3}

_COMPARISONS: dict[ComparisonOperator, OperatorName] = {
    '==': 'equal',
    '!=': 'ne',
    '<=': 'le',
    '>=': 'ge',
    '<': 'lt',
    '>': 'gt',
}


@dataclass(frozen=True)
class _Step:
    """One translation of an index, and what stands where it vacated.

    ``fill`` is the rendered ``edge=`` value, carried per call site, since one
    spec may pad two operators differently; empty where nothing is substituted.
    """

    by: int | str
    policy: TranslationPolicy
    fill: str = ''
    within: str = ''


@dataclass(frozen=True)
class _Context:
    """What a subscript means at this point in the tree.

    ``offsets`` is how ``shift`` renders, at the leaves, outermost step first.
    ``tuples`` holds, per dimension a spread read at a tuple, the tuple's text
    and the index of each member in it.
    """

    walk: Walk
    offsets: dict[str, tuple[_Step, ...]] = field(default_factory=dict)
    lookups: dict[str, str] = field(default_factory=dict)
    bound: tuple[str, ...] = ()
    tuples: dict[str, tuple[str, dict[str, str]]] = field(default_factory=dict)

    def translated(self, dim: str, step: _Step) -> _Context:
        """*step* applied under the steps already on *dim*: one step where both are numbers under one policy, fill and group."""
        steps = self.offsets.get(dim, ())
        last = steps[-1] if steps else None
        if (
            last is not None
            and isinstance(last.by, int)
            and isinstance(step.by, int)
            and (last.policy, last.fill, last.within) == (step.policy, step.fill, step.within)
        ):
            steps = (*steps[:-1], replace(last, by=last.by + step.by))
        else:
            steps = (*steps, step)
        return replace(self, offsets={**self.offsets, dim: steps})

    def looked_up(self, dim: str, rendered: str) -> _Context:
        return replace(self, lookups={**self.lookups, dim: rendered})

    def spread(self, dim: str, members: dict[str, str]) -> _Context:
        """*dim* read at the tuple of *members*, each member role's index: ``(p, u)``."""
        text = self.walk.format.parenthesise(self.walk.format.joined(list(members.values()), ''))
        return replace(self, lookups={**self.lookups, dim: text}, tuples={**self.tuples, dim: (text, members)})

    def reducing(self, dims: Iterable[str]) -> tuple[list[str], _Context]:
        """A dummy index per reduction over each of *dims* in turn, primed once per enclosing use of its dimension, and the context the body reads under.

        A dummy primes on past every index another dimension or an enclosing
        reduction prints, since an alias prints as its dimension's index primed.
        """
        index = self.walk.symbols.index
        body = self
        dummies = []
        for dim in dims:
            taken = {symbol for other, symbol in index.items() if other != dim} | set(body.lookups.values())
            dummy = index[dim] + "'" * body.bound.count(dim)
            while dummy in taken:
                dummy += "'"
            body = replace(body, lookups={**body.lookups, dim: dummy}, bound=(*body.bound, dim))
            dummies.append(dummy)
        return dummies, body

    def subscript(self, dim: str) -> str:
        """The index for *dim* here: its lookup if it has one, then every translation, since both re-index the one subscript."""
        text = self.lookups.get(dim, self.walk.symbols.index[dim])
        translated = False
        for step in self.offsets.get(dim, ()):
            if step.by == 0:
                continue
            base = self.walk.format.parenthesise(text) if translated else text
            amount = self.walk.symbols.name[step.by] if isinstance(step.by, str) else str(abs(step.by))
            text = f'{base} {self.walk._translate(step)} {amount}'
            translated = True
        return text

    def indexed(self, symbol: str, dims: list[str]) -> str:
        return self.walk.format.subscript(symbol, [self.subscript(d) for d in dims])


def _signed_operand(operand: Expression, op: BinaryOperator) -> tuple[Expression, BinaryOperator]:
    """The right operand of an addition with each leading minus folded into the sign before it."""
    if op != '+':
        return operand, op
    while (unsigned := _unsigned(operand)) is not None:
        operand, op = unsigned, '-' if op == '+' else '+'
    return operand, op


def _unsigned(node: Expression) -> Expression | None:
    """*node* without its leading minus — on the node, or on the first factor of a product it heads — else ``None``."""
    if isinstance(node, Negate):
        return node.operand
    if isinstance(node, Multiply | Divide):
        first, second = (node.left, node.right) if isinstance(node, Multiply) else (node.numerator, node.divisor)
        if (head := _unsigned(first)) is not None:
            return (
                Multiply(head, second, dims=node.dims)
                if isinstance(node, Multiply)
                else Divide(head, second, dims=node.dims)
            )
    return None


class Walk:
    """Walks a program, emitting [`Line`][]s in one format; the legend reads what they use ([`read_notes`][])."""

    def __init__(
        self,
        program: Program,
        symbols: Symbols,
        fmt: Format,
        *,
        inline_expressions: bool = False,
    ) -> None:
        self.program = program
        self.symbols = symbols
        self.format = fmt
        self.inline_expressions = inline_expressions
        self._parameters = {**program.parameters, **program.given.parameters}
        given = program.given
        self._frames = {
            name: entry.dims
            for group in (self._parameters, program.variables, given.variables, given.expressions, program.expressions)
            for name, entry in group.items()
        }

    def _op(self, name: OperatorName) -> str:
        return self.format.operators[name]

    def _translate(self, step: _Step) -> str:
        """The operator for one translation, its fill below and its group above; a named offset is always backward."""
        translations: dict[TranslationPolicy, tuple[OperatorName, OperatorName]] = {
            'plain': ('minus', 'plus'),
            'wrap': ('cyclic_minus', 'cyclic_plus'),
            'edge': ('edge_minus', 'edge_plus'),
        }
        backward, forward = translations[step.policy]
        operator = self._op(backward if isinstance(step.by, str) or step.by > 0 else forward)
        if step.fill:
            operator = self.format.subscript(operator, [step.fill])
        if not step.within:
            return operator
        return self.format.superscript(operator, step.within)

    def _table_read(self, name: str, table: DimensionTable, at: Mapping[str, str], read: str) -> str:
        """Column *read* of the dimension table of *name* as a function at the key *at* fixes: ``bus(g)`` or ``zone(u, p)``.

        *table* is the view read, and *at* maps each key column to its index. An
        alias sends each label to itself, so its read is the index.
        """
        if (dimension := self.program.dimensions.get(name)) is not None and dimension.alias == read:
            return at[name]
        return self.format.apply(self.format.upright(read), self.format.joined([at[k] for k in table.key], ''))

    def _table_row(self, name: str, table: DimensionTable, at: Mapping[str, str], column: str | None = None) -> str:
        """That the table of *name* has a row at the key *at* fixes: ``(u, p) ∈ C``, or with *column*, ``bus1(l) is defined``."""
        key = self.format.joined([at[k] for k in table.key], '')
        if column is not None:
            return f'{self.format.apply(self.format.upright(column), key)} {self.format.prose(" is defined")}'
        return f'{self.format.parenthesise(key)} {self._op("in")} {self.symbols.set[name]}'

    def _frame_key(self, table: DimensionTable, ctx: _Context) -> dict[str, str]:
        """The key columns of *table* at the frame's own indices of their dimensions."""
        return {k: ctx.subscript(table.dim(k)) for k in table.key}

    def _value_read(self, name: str, column: str, dims: Iterable[str], ctx: _Context) -> str:
        """A value *column* of the dimension table of *name*, in the view a read at *dims* uses, at the frame's own indices of its key."""
        table = self.program.dimension_table(name, dims)
        return self._table_read(name, table, self._frame_key(table, ctx), column)

    def _tuple(self, reads: list[str]) -> str:
        """Several reads as one group label: the read alone where there is one, a bracketed tuple otherwise."""
        return reads[0] if len(reads) == 1 else self.format.parenthesise(self.format.joined(reads, ''))

    # -- arithmetic --------------------------------------------------------

    def _expression(self, node: Expression, ctx: _Context, *, need: int = 0) -> str:
        text, precedence = self._arithmetic(node, ctx)
        return self.format.parenthesise(text) if precedence < need else text

    def _arithmetic(self, node: Expression, ctx: _Context) -> tuple[str, int]:
        """Render *node*, returning the text and the precedence it binds at."""
        if isinstance(node, ExpressionReference) and (body := self._substitute(node)) is not node:
            return self._arithmetic(body, ctx)

        if isinstance(node, ExpressionReference | ParameterReference | VariableReference):
            return ctx.indexed(self.symbols.name[node.name], list(self._frames[node.name])), _ATOM

        if isinstance(node, Constant):
            assert isinstance(node.value, float | int), 'arithmetic reads only a number'
            return number(node.value, self.format), _ATOM if node.value >= 0 else 1

        if isinstance(node, Negate):
            text, precedence = self._arithmetic(node.operand, ctx)
            operand = self.format.parenthesise(text) if precedence < 2 else text
            return f'{self._op("minus")}{operand}', 2

        if isinstance(node, Add | Multiply | Divide | Power):
            return self._binary(node, ctx)

        if isinstance(node, Sum):
            return self._sum(node, ctx)

        if isinstance(node, Join):
            return self._join(node, ctx)

        if isinstance(node, Translate):
            fill = '' if node.fill is None else number(node.fill, self.format)
            step = _Step(node.offset, policy_of(node), fill, self._group(node.partition))
            return self._arithmetic(node.operand, ctx.translated(node.along, step))

        if isinstance(node, WindowSum):
            return self._window_sum(node, ctx)

        if isinstance(node, Cases):
            return self.format.cases(self._regions(node, ctx)), _ATOM

        if isinstance(node, Dual):
            return self._dual(node, ctx)

        msg = f'{node!r} is a condition, which arithmetic never holds'
        raise AssertionError(msg)

    def _join(self, node: Join, ctx: _Context) -> tuple[str, int]:
        """``at``: the operand re-indexed at its leaves, and ``missing=`` as cases, the read or the fill."""
        read = self._arithmetic(node.operand, self._lookup(node.columns, ctx))
        if node.fill is None:
            return read
        defined = self.format.prose(' exists' if carries_variable(node.operand) else ' is defined')
        return self.format.cases(
            [
                (read[0], f'{self.format.prose("if ")} {read[0]} {defined}'),
                (number(node.fill, self.format), self.format.prose('otherwise')),
            ]
        ), _ATOM

    def _window_sum(self, node: WindowSum, ctx: _Context) -> tuple[str, int]:
        """``sum_back``: a sum over the positions behind the row, the lag a translation of the index."""
        step = _Step(1, policy_of(node), within=self._group(node.partition))
        width = node.width
        (source,), inner = ctx.reducing([node.along])
        lag = f'{ctx.subscript(node.along)} {self._translate(step)} {source}'
        domain = (
            f'{source} {self._op("in")} {self.symbols.set[node.along]} {self._op("such_that")} '
            f'0 {self._op("le")} {lag} {self._op("lt")} '
            f'{self.symbols.name[width] if isinstance(width, str) else number(float(width), self.format)}'
        )
        return self.format.summation(domain, self._sum_body(node.operand, inner)), _PRECEDENCE['+']

    def _dual(self, node: Dual, ctx: _Context) -> tuple[str, int]:
        """λ subscripted by the constraint's symbol, then the indices of the constraint's own frame."""
        frames = {**self.program.constraints, **self.program.given.constraints}
        dual = [self.symbols.constraint[node.constraint], *map(ctx.subscript, frames[node.constraint].dims)]
        return self.format.subscript(self._op('dual'), dual), _ATOM

    def _binary(self, node: Add | Multiply | Divide | Power, ctx: _Context) -> tuple[str, int]:
        """Render a binary operator, bracketing only where the reading demands.

        An addition of a negation prints as the subtraction it was, the sign
        folding; subtraction raises the requirement on its right operand by one; a
        negated factor is bracketed, and a power is atomic to all but a power.
        """
        if isinstance(node, Divide | Power):
            return self._divide_or_power(node, ctx)
        op: BinaryOperator = '*' if isinstance(node, Multiply) else '+'
        precedence = _PRECEDENCE[op]
        operand = self._substitute(node.right)
        if op == '+' and isinstance(operand, Add):
            head = {*node.left.dims, *operand.left.dims}
            joined = Add(node.left, operand.left, dims=tuple(d for d in node.dims if d in head))
            return self._binary(Add(joined, operand.right, dims=node.dims), ctx)
        left = self._expression(node.left, ctx, need=precedence)
        operand, op = _signed_operand(operand, op)
        negated_factor = op == '*' and isinstance(operand, Negate)
        need = _ATOM if negated_factor else _PRECEDENCE[op] + (1 if op == '-' else 0)
        right = self._expression(operand, ctx, need=need)
        names: dict[BinaryOperator, OperatorName] = {'*': 'cdot', '+': 'plus', '-': 'minus'}
        return self.format.joined([left, right], self._op(names[op])), precedence

    def _divide_or_power(self, node: Divide | Power, ctx: _Context) -> tuple[str, int]:
        """A fraction, atomic, or a power, atomic to all but a power."""
        if isinstance(node, Divide):
            return self.format.fraction(
                self._expression(node.numerator, ctx), self._expression(node.divisor, ctx)
            ), _ATOM
        base = self._expression(node.base, ctx, need=_PRECEDENCE['**'] + 1)
        return self.format.superscript(base, self._expression(node.exponent, ctx)), _PRECEDENCE['**']

    def _substitute(self, node: Expression) -> Expression:
        """*node*, a plain named expression replaced by its body where inlining prints the body.

        [`_binary`][] folds the sign of the result, so a substituted term prints as its body written out.
        """
        while self.inline_expressions and isinstance(node, ExpressionReference) and not isinstance(node.body, Cases):
            node = node.body
        return node

    def _sum(self, node: Sum, ctx: _Context) -> tuple[str, int]:
        """A reduction over named dims: one dummy index per dim, sorted by name, or the group-by over a join.

        A sum of a bare variable ranges over the dimensions with members that narrow it.
        """
        if isinstance(node.operand, Join) and node.operand.columns.axes:
            columns = node.operand.columns
            reduced, inner = ctx.reducing(columns.dropped_dims)
            dummies = dict(zip(columns.dropped_dims, reduced, strict=True))
            conditions = list(self._group_conditions(columns, dummies, ctx))
            domain = (
                f'{self.format.joined([self._member_of(d, dummies[d]) for d in columns.dropped_dims], "")} '
                f'{self._op("such_that")} {self.format.joined(conditions, self._op("and"))}'
            )
            return self.format.summation(domain, self._sum_body(node.operand.operand, inner)), _PRECEDENCE['+']
        dims = sorted({axis.dimension for axis in node.over})
        reduced, inner = ctx.reducing(dims)
        dummies = dict(zip(dims, reduced, strict=True))
        operand = node.operand
        entry = self.program.variables.get(operand.name) if isinstance(operand, VariableReference) else None
        sets = self._narrowed(dims, entry.where)[0] if entry is not None else []
        domain = self._ranges(dims, sets, dummies)
        return self.format.summation(domain, self._sum_body(node.operand, inner)), _PRECEDENCE['+']

    def _lookup(self, columns: JoinColumns, ctx: _Context) -> _Context:
        """*ctx* with each dimension *columns* drops read at the dimension table, as ``at`` re-indexes a leaf.

        A spread reads the dimension at the tuple of its members' indices, ``(p, u)``.
        Read at that tuple, a member is its own index, ``connection.unit((p, u))``
        is ``u``, and a mapping reads the tuple without its brackets, ``zone(g, t)``.
        """
        at = {r: ctx.subscript(columns.dim(r)) for r in columns.grouped}
        if columns.spreads:
            return ctx.spread(columns.name, at)
        text, spread = ctx.tuples.get(columns.name, ('', {}))
        members: dict[str, str] = {}
        if text and at.get(columns.name) == text:
            at, members = {**at, columns.name: self.format.joined(list(spread.values()), '')}, spread
        for read in columns.dropped:
            rendered = members.get(read) or self._table_read(columns.name, columns.table, at, read)
            ctx = ctx.looked_up(columns.dim(read), rendered)
        return ctx

    def _group_conditions(self, join: JoinColumns, dummies: Mapping[str, str], ctx: _Context) -> list[str]:
        """The conditions a grouped sum's domain carries for one join: each non-key column it names, read at the key, or that the row is there."""
        at = {
            **{r: dummies[join.dim(r)] for r in join.dropped},
            **{r: ctx.subscript(join.dim(r)) for r in join.grouped},
        }
        fixed = [r for r in join.table.values if r in at]
        if not fixed:
            return [self._table_row(join.name, join.table, at)]
        return [f'{self._table_read(join.name, join.table, at, r)} {self._op("equal")} {at[r]}' for r in fixed]

    def _group(self, partition: Partition | None) -> str:
        """A ``within=`` as the superscript its operator carries, at the bare index, since the group is the written row's."""
        if partition is None:
            return ''
        at = {r: self.symbols.index[partition.dim(r)] for r in (partition.along, *partition.joined)}
        return self._tuple([self._table_read(partition.name, partition.table, at, r) for r in partition.grouped])

    def _narrowed(self, dims: list[str], mask: Mask | None) -> tuple[list[Defined], list[Expression]]:
        """The dimensions with members that *mask* narrows *dims* to, and the conjuncts of *mask* left as conditions.

        A dimension ranges where the test of its tuples, read in its flat view, is a
        conjunct of the ``AND`` spine and *dims* has its members, and it shares no
        member with one before it.
        """
        sets: list[Defined] = []
        rest: list[Expression] = []
        bound: set[str] = set()
        for conjunct in mask.conjuncts if mask is not None else ():
            narrows = (
                (name := _tuples_tested(conjunct)) is not None
                and (table := self.program.dimension_tables[name]).flat is not None
                and table.view(conjunct.dims) is table.flat
                and set(conjunct.dims) <= set(dims)
            )
            if narrows and isinstance(conjunct, Defined) and not bound & set(conjunct.dims):
                sets.append(conjunct)
                bound |= set(conjunct.dims)
            else:
                rest.append(conjunct)
        return sets, rest

    def _binders(self, dims: list[str], sets: Sequence[Defined]) -> list[str | Defined]:
        """What binds each index of *dims* once, in the order of *dims*: a dimension with members at its first member, else the index's own dimension."""
        first = {min(node.dims, key=dims.index): node for node in sets}
        bound = {d for node in sets for d in node.dims}
        return [first.get(d, d) for d in dims if d in first or d not in bound]

    def _ranges(self, dims: list[str], sets: Sequence[Defined], index: Mapping[str, str]) -> str:
        """The range of a quantifier or a sum: ``(p, u) ∈ C`` for a dimension with members, ``t ∈ T`` for the rest."""
        ranges = []
        for binder in self._binders(dims, sets):
            if isinstance(binder, str):
                ranges.append(self._member_of(binder, index[binder]))
                continue
            name = _tuples_tested(binder)
            assert name is not None, 'only a test of the tuples of a dimension binds'
            table = self.program.dimension_table(name, binder.dims)
            ranges.append(self._table_row(name, table, {k: index[table.dim(k)] for k in table.key}))
        return self.format.joined(ranges, '')

    def variable_ranges(self) -> dict[str, list[str]]:
        """The dimensions each narrowed variable ranges over, for its legend row: ``connection`` in place of its members."""
        ranges = {}
        for name, entry in self.program.variables.items():
            dims = list(entry.dims)
            if sets := self._narrowed(dims, entry.where)[0]:
                ranges[name] = [b if isinstance(b, str) else _tuples_tested(b) or '' for b in self._binders(dims, sets)]
        return ranges

    def _member_of(self, dim: str, index: str | None = None) -> str:
        return f'{index or self.symbols.index[dim]} {self._op("in")} {self.symbols.set[dim]}'

    def _sum_body(self, node: Expression, ctx: _Context) -> str:
        """What sits to the right of a sum: an additive body is bracketed, since a sum binds up to the next ``+`` or ``-``."""
        additive = isinstance(node, Negate | Add)
        return self._expression(node, ctx, need=2 if additive else 0)

    # -- conditions --------------------------------------------------------

    def _condition(self, node: Expression, ctx: _Context, *, need: int = 0) -> str:
        text, precedence = self._boolean(node, ctx)
        return self.format.parenthesise(text) if precedence < need else text

    def _boolean(self, node: Expression, ctx: _Context) -> tuple[str, int]:
        """Render a condition, returning the text and the precedence it binds at."""
        comparison = _CONDITION_PRECEDENCE['comparison']
        match node:
            case Constant(value=value):
                assert value is False, 'an always-true mask is folded away or refused before anything prints it'
                return self._op('false'), _ATOM
            case ExpressionReference(name=name):
                return ctx.indexed(self.symbols.name[name], list(self.program.conditions[name].dims)), _ATOM
            case ParameterReference(name=name, dims=dims):
                return ctx.indexed(self.symbols.name[name], list(dims)), _ATOM
            case Defined(operand=ParameterReference() | VariableReference() as read):
                return self._defined(read, ctx)
            case Defined(operand=Label(column=Column(table=table, name=column)) as label):
                shape = self.program.dimension_table(table, label.dims)
                at = self._frame_key(shape, ctx)
                return self._table_row(table, shape, at, None if label.tests_tuples else column), comparison
            case Comparison():
                left, right = self.sides(node, ctx)
                return f'{left} {right}', comparison
            case Translate(operand=operand, along=along, offset=int() as offset):
                return self._boolean(operand, ctx.translated(along, _Step(offset, 'plain')))
            case Join(operand=operand, columns=columns):
                return self._boolean(operand, self._lookup(columns, ctx))
            case Not() | And() | Or():
                return self._connective(node, ctx)
        msg = f'{node!r} is no condition'
        raise AssertionError(msg)

    def _defined(self, node: ParameterReference | VariableReference, ctx: _Context) -> tuple[str, int]:
        """A parameter that is defined or a variable that exists."""
        indexed = ctx.indexed(self.symbols.name[node.name], list(node.dims))
        verb = ' exists' if isinstance(node, VariableReference) else ' is defined'
        return f'{indexed} {self.format.prose(verb)}', _CONDITION_PRECEDENCE['comparison']

    def _connective(self, node: Not | And | Or, ctx: _Context) -> tuple[str, int]:
        """``NOT``, ``AND`` or ``OR``, each operand bracketed only where it binds looser."""
        if isinstance(node, Not):
            need = _CONDITION_PRECEDENCE['not']
            return f'{self._op("not")} {self._condition(node.operand, ctx, need=need)}', need
        word: OperatorName = 'and' if isinstance(node, And) else 'or'
        need = _CONDITION_PRECEDENCE[word]
        sides = [self._condition(node.left, ctx, need=need), self._condition(node.right, ctx, need=need)]
        return self.format.joined(sides, self._op(word)), need

    def sides(self, node: Comparison, ctx: _Context) -> tuple[str, str]:
        """One comparison as its two sides, the comparison sign leading the right, so the line aligns on it.

        A negative position counts back from the size of the set it is a position
        in, the group's where grouped.
        """
        match node:
            case Comparison(left=ParameterReference(name=name, dims=dims), right=Constant(value=value)):
                left, right = ctx.indexed(self.symbols.name[name], list(dims)), self._literal(value)
            case Comparison(left=Label(column=None, dimension=name), right=Constant(value=value)):
                left, right = ctx.subscript(name), self._literal(value)
            case Comparison(left=Label(column=Column() as column, dims=dims), right=Constant(value=value)):
                left, right = self._value_read(column.table, column.name, dims, ctx), self._literal(value)
            case Comparison(left=Label(column=Column() as column, dims=dims), right=Label(column=Column() as other)):
                left = self._value_read(column.table, column.name, dims, ctx)
                right = self._value_read(other.table, other.name, node.right.dims, ctx)
            case Comparison(left=Position() as position, right=Constant(value=int() | float() as at)):
                left, right = self._position_sides(position, int(at), ctx)
            case Comparison(left=Count(operand=operand, over=over), right=Constant(value=int() | float() as value)):
                reduced, inner = ctx.reducing(over)
                dummies = dict(zip(over, reduced, strict=True))
                counted = self.format.set_of(self._ranges(list(over), [], dummies), self._condition(operand, inner))
                left, right = self.format.cardinality(counted), number(value, self.format)
            case _:
                left, right = self._expression(node.left, ctx), self._expression(node.right, ctx)
        return left, f'{self._op(_COMPARISONS[node.op])} {right}'

    def _position_sides(self, node: Position, at: int, ctx: _Context) -> tuple[str, str]:
        """``position(dim)`` and the position it is compared with, a negative one counted back from the size."""
        partition = node.partition
        grouping = (
            None
            if partition is None
            else self._tuple(
                [
                    self._table_read(partition.name, partition.table, self._frame_key(partition.table, ctx), c)
                    for c in partition.grouped
                ]
            )
        )
        left = self._position(ctx.subscript(node.dimension), grouping)
        if at >= 0:
            return left, number(at, self.format)
        size = self.symbols.set[node.dimension]
        if grouping is not None:
            size = self.format.subscript(size, [grouping])
        return left, f'{self.format.cardinality(size)} {self._op("minus")} {number(-at, self.format)}'

    def _literal(self, value: float | str | datetime.date) -> str:
        return number(value, self.format) if isinstance(value, int | float) else self.format.quoted(str(value))

    def _position(self, index: str, grouping: str | None) -> str:
        """``position(dim)`` applied to the row, *grouping* as a subscript — as an argument it read as a second position."""
        symbol = self._op('position')
        if grouping is not None:
            symbol = self.format.subscript(symbol, [grouping])
        return self.format.apply(symbol, index)

    def _for_all_where(self, dims: list[str], mask: Mask | None, ctx: _Context) -> str:
        """The quantifier over *dims* under *mask*: each dimension *mask* narrows to as a range, the rest after the colon."""
        sets, rest = self._narrowed(dims, mask)
        if not sets:
            return self._for_all(dims, '' if mask is None else self._condition(mask.root, ctx))
        need = _CONDITION_PRECEDENCE['and']
        condition = self.format.joined([self._condition(c, ctx, need=need) for c in rest], self._op('and'))
        return self._for_all(dims, condition, sets)

    def _for_all(self, dims: list[str], condition: str, sets: Sequence[Defined] = ()) -> str:
        if not dims and not condition:
            return ''
        over = self._ranges(dims, sets, self.symbols.index)
        if not condition:
            return f'{self._op("forall")} {over}'
        if not over:
            return f'{self.format.prose("where ")} {condition}'
        return f'{self._op("forall")} {over} {self._op("such_that")} {condition}'

    # -- entries ------------------------------------------------------

    def equations(self) -> list[tuple[str, list[Line]]]:
        """Every titled section of equations.

        The objective prints unlabelled, since the heading says what it is. The
        constraints, sets and curves follow in the order of the file's sections,
        all rows to a solver, and the assumptions in the order a program carries them.
        """
        return [
            ('Conditions', [self.condition(name) for name in self.program.conditions]),
            ('Variable domains', [self._variable(name) for name in self.program.variables]),
            ('Definitions', [self.definition(name) for name in self.defined()]),
            (
                'Objective',
                []
                if (objective := self.program.objective) is None
                else [
                    Line(
                        label='',
                        left=self._op('min' if objective.sense == 'minimize' else 'max'),
                        right=self._expression(objective.expression, _Context(self)),
                    )
                ],
            ),
            (
                'Subject to',
                [
                    *(self._constraint(name) for name in self.program.constraints),
                    *(self._sos(key) for key in self.program.sos),
                    *(self._piecewise(name) for name in self.program.piecewise),
                ],
            ),
            ('Assumptions', [self._assumption(name) for name in self.program.assumptions]),
        ]

    def _constraint(self, name: str) -> Line:
        constraint = self.program.constraints[name]
        ctx = _Context(self, bound=tuple(constraint.dims))
        return Line(
            label=name,
            left=self._expression(constraint.lhs, ctx),
            right=f'{self._op(_COMPARISONS[constraint.sense])} {self._expression(constraint.rhs, ctx)}',
            condition=self._for_all_where(list(constraint.dims), constraint.where, ctx),
        )

    def parameter_masks(self) -> dict[str, str]:
        """Each masked parameter's mask, printed over the parameter's own indices for its legend row."""
        return {
            name: self._condition(entry.where.root, _Context(self, bound=tuple(entry.dims)))
            for name, entry in self.program.parameters.items()
            if entry.where is not None
        }

    def defined(self) -> list[str]:
        """The named expressions that print under their own symbol: every one, or only the unsubstitutable when inlining.

        A cased expression, an entry the math never reads, and a term a file adds
        to a sum cannot be substituted.
        """
        entries = self.program.expressions
        if not self.inline_expressions:
            return list(entries)
        return [
            name
            for name, entry in entries.items()
            if isinstance(entry.expression, Cases) or not entry.in_math or entry.adds_to is not None
        ]

    def definition(self, name: str) -> Line:
        """The line defining one named expression, ``symbol = body`` over its frame."""
        entry = self.program.expressions[name]
        frame = list(entry.dims)
        ctx = _Context(self, bound=tuple(frame))
        if isinstance(entry.expression, Cases):
            rendered = self.format.cases(self._regions(entry.expression, ctx))
        else:
            rendered = self._expression(entry.expression, ctx)
        return Line(
            label=name,
            left=ctx.indexed(self.symbols.name[name], frame),
            right=f'{self._op("equal")} {rendered}',
            condition=self._for_all(frame, ''),
        )

    def condition(self, name: str) -> Line:
        """The line defining one named condition, ``symbol ⟺ condition`` over its frame."""
        entry = self.program.conditions[name]
        frame = list(entry.dims)
        ctx = _Context(self, bound=tuple(frame))
        return Line(
            label=name,
            left=ctx.indexed(self.symbols.name[name], frame),
            right=f'{self._op("iff")} {self._condition(entry.condition.root, ctx)}',
            condition=self._for_all(frame, ''),
        )

    def line(self, name: str) -> Line:
        """The one line *name* prints as: a named expression, a named condition, a constraint, a set, a curve, an assumption, or a variable's domain.

        Raises:
            SchemaError: *name* is declared as none of the seven, or as two.
        """
        program = self.program
        kinds = {
            'named expression': (program.expressions, self.definition),
            'condition': (program.conditions, self.condition),
            'constraint': (program.constraints, self._constraint),
            'special ordered set': (program.sos, self._sos),
            'curve': (program.piecewise, self._piecewise),
            'assumption': (program.assumptions, self._assumption),
            'variable': (program.variables, self._variable),
        }
        found = [kind for kind, (group, _) in kinds.items() if name in group]
        if not found:
            everything = {n for group, _ in kinds.values() for n in group}
            msg = (
                f"'{name}' is not a named expression, condition, constraint, special ordered set, curve, assumption "
                f'or variable. {did_you_mean(name, everything)}'
            )
            raise SchemaError(msg)
        if len(found) > 1:
            msg = f"'{name}' is declared twice, as {found[0]} and as {found[1]}. Rename one."
            raise SchemaError(msg)
        return kinds[found[0]][1](name)

    def _regions(self, node: Cases, ctx: _Context) -> list[tuple[str, str]]:
        """Each region as its value and the words saying where it applies; the last is the ``otherwise``, its mask unprinted."""
        *stated, last = node.regions
        arms = [
            (
                self._expression(region.value, ctx),
                f'{self.format.prose("if ")} {self._condition(region.when.root, ctx, need=_CONDITION_PRECEDENCE["and"])}',
            )
            for region in stated
        ]
        return [*arms, (self._expression(last.value, ctx), self.format.prose('otherwise'))]

    def _variable(self, name: str) -> Line:
        entry = self.program.variables[name]
        ctx = _Context(self, bound=tuple(entry.dims))
        symbol = ctx.indexed(self.symbols.name[name], list(entry.dims))
        condition = self._for_all_where(list(entry.dims), entry.where, ctx)
        lower, upper = entry.lower, entry.upper

        if entry.domain == 'binary':
            left, right = symbol, f'{self._op("in")} {self._op("binary_set")}'
        else:
            if lower is not None and upper is not None:
                left = f'{self._bound(ctx, lower)} {self._op("le")} {symbol}'
                right = f'{self._op("le")} {self._bound(ctx, upper)}'
            elif upper is not None:
                left, right = symbol, f'{self._op("le")} {self._bound(ctx, upper)}'
            elif lower is not None:
                left, right = symbol, f'{self._op("ge")} {self._bound(ctx, lower)}'
            else:
                domain = self._op('integers' if entry.domain == 'integer' else 'reals')
                left, right = symbol, f'{self._op("in")} {domain}'
            if entry.domain == 'integer' and (lower is not None or upper is not None):
                right = f'{right}, {symbol} {self._op("in")} {self._op("integers")}'
        return Line(label=name, left=left, right=right, condition=condition)

    def _sos(self, key: str) -> Line:
        """The variable's family along the set's dim, as one member of the SOS set, quantified over the other dims."""
        entry = self.program.sos[key]
        dims = self.program.variables[entry.variable].dims
        ctx = _Context(self, bound=tuple(dims))
        family = self.format.parenthesise(ctx.indexed(self.symbols.name[entry.variable], list(dims)))
        return Line(
            label=key,
            left=self.format.subscript(family, [self._member_of(entry.along)]),
            right=f'{self._op("in")} {self._op("sos_set")}{entry.sos_type}',
            condition=self._for_all([d for d in dims if d != entry.along], ''),
        )

    # -- assumptions -------------------------------------------------------

    def _assumption(self, name: str) -> Line:
        """One assumption: the condition over the frame both its masks name, under its ``where``."""
        assumption = self.program.assumptions[name]
        holds, where = assumption.holds, assumption.where
        frame = sorted({*holds.dims, *(where.dims if where is not None else ())})
        ctx = _Context(self, bound=tuple(frame))
        if isinstance(holds.root, Comparison):
            left, right = self.sides(holds.root, ctx)
        else:
            left, right = self._condition(holds.root, ctx), ''
        return Line(label=name, left=left, right=right, condition=self._for_all_where(frame, where, ctx))

    def _piecewise(self, name: str) -> Line:
        """One ``piecewise:`` entry as the curve it states, over the ``dims:`` it states one per coordinate of.

        The links' expressions are a point on the locus through the breakpoints.
        Beside one pinned link the locus prints as a function of it, the bounded
        link's sign saying which side; beside more, the point lies on the locus
        plus the cone the signs span.
        """
        entry = self.program.piecewise[name]
        frame = list(entry.frame)
        ctx = _Context(self, bound=(*frame, entry.along))
        points, values = zip(*(self._link(link, ctx) for link in entry.links), strict=True)
        locus = self._locus(entry, list(values), entry.where if entry.ragged else None, ctx)
        bounded = [i for i, link in enumerate(entry.links) if link.sign != '==']
        if not bounded:
            left, right = self._tuple(list(points)), f'{self._op("in")} {locus}'
        elif len(entry.links) == 2:
            (i,) = bounded
            left = points[i]
            function = self.format.parenthesise(locus) if self._counts(entry) else locus
            right = f'{self._op(_COMPARISONS[entry.links[i].sign])} {self.format.apply(function, points[1 - i])}'
        else:
            half_lines: dict[str, OperatorName] = {'==': 'origin', '>=': 'nonnegative', '<=': 'nonpositive'}
            cone = self.format.joined(
                [self._op(half_lines[link.sign]) for link in entry.links],
                self._op('times'),
            )
            left, right = self._tuple(list(points)), f'{self._op("in")} {locus} {self._op("plus")} {cone}'
        where = None if entry.ragged else entry.where
        return Line(label=name, left=left, right=right, condition=self._for_all_where(frame, where, ctx))

    def _link(self, link: Link, ctx: _Context) -> tuple[str, str]:
        """One link's point coordinate and its breakpoints, each a family over the fine indices where the link walks a dimension table."""
        dims = list(self.program.parameters[link.values].dims)
        if not link.walks:
            return self._expression(link.expression, ctx), ctx.indexed(self.symbols.name[link.values], dims)
        walk = link.walk
        assert walk is not None
        reduced, inner = ctx.reducing(walk.dim(role) for role in walk.added)
        dummies = dict(zip(walk.added, reduced, strict=True))
        at = {**{r: ctx.subscript(walk.dim(r)) for r in walk.kept}, **dummies}
        conditions = [
            f'{self._table_read(walk.name, walk.table, at, r)} {self._op("equal")} {ctx.subscript(walk.dim(r))}'
            for r in walk.dropped
        ]
        members = self.format.joined([self._member_of(walk.dim(r), dummies[r]) for r in walk.added], '')
        domain = f'{members} {self._op("such_that")} {self.format.joined(conditions, self._op("and"))}'
        return (
            self.format.subscript(self.format.parenthesise(self._expression(link.expression, inner)), [domain]),
            self.format.subscript(
                self.format.parenthesise(inner.indexed(self.symbols.name[link.values], dims)), [domain]
            ),
        )

    def _locus(self, entry: Piecewise, values: list[str], admitted: Mask | None, ctx: _Context) -> str:
        """The set the links lie on: the curve through the breakpoints a ragged ``where:`` admits, or the hull ``convex`` relaxes it onto.

        A binary gate multiplies it. Under an integer gate the locus is
        ``g·v₀ + min(g, 1)·(curve - v₀)``, as the incremental rows state.
        """
        operator = self._op('hull' if entry.method == 'convex' else 'curve')
        breakpoints = self._member_of(entry.along)
        if admitted is not None:
            breakpoints = f'{breakpoints} {self._op("such_that")} {self._condition(admitted.root, ctx)}'
        through = self.format.subscript(operator, [breakpoints])
        locus = self.format.apply(through, self.format.joined(values, ''))
        gate = self._gate(entry, ctx)
        if not gate:
            return locus
        cdot = self._op('cdot')
        if not self._counts(entry):
            return f'{gate} {cdot} {locus}'
        over = self.symbols.set[entry.along]
        if admitted is not None:
            over = self.format.set_of(self._member_of(entry.along), self._condition(admitted.root, ctx))
        first = ctx.looked_up(entry.along, f'{self._op("min")} {over}')
        start = self._tuple([self._link(link, first)[1] for link in entry.links])
        clipped = self.format.apply(self._op('min'), self.format.joined([gate, '1'], ''))
        moved = self.format.parenthesise(f'{locus} {self._op("minus")} {start}')
        return f'{gate} {cdot} {start} {self._op("plus")} {clipped} {cdot} {moved}'

    def _counts(self, entry: Piecewise) -> bool:
        """Whether the entry's gate is an integer, whose locus is not the gate times the curve."""
        return entry.activity is not None and self.program.variables[entry.activity.variable].domain == 'integer'

    def _gate(self, entry: Piecewise, ctx: _Context) -> str:
        """The factor an ``activity:`` puts on the locus, or ``''`` where the entry has none.

        The gate prints as each curve reads it. Where some curve does not read it,
        the factor is the gate where read and 1 elsewhere, as the expansion's two
        rows state; ``missing: 0`` pins the curve off.
        """
        if (gate := entry.activity) is None:
            return ''
        symbol = self._expression(gate.read, ctx)
        if gate.exists is None:
            return symbol
        where = self._condition(gate.exists.root, ctx, need=_CONDITION_PRECEDENCE['and'])
        return self.format.cases(
            [(symbol, f'{self.format.prose("if ")} {where}'), ('1', self.format.prose('otherwise'))]
        )

    def _bound(self, ctx: _Context, value: Expression) -> str:
        """A bound as the file wrote it: a number, or a parameter or a lookup of one, read at the variable's index."""
        if isinstance(value, Constant):
            assert isinstance(value.value, float | int), 'a bound is a number'
            return number(value.value, self.format)
        return self._expression(value, ctx)


def _tuples_tested(node: Expression) -> str | None:
    """The dimension whose tuples *node* tests, or ``None`` where it tests something else."""
    match node:
        case Defined(operand=Label(column=Column(table=table)) as label) if label.tests_tuples:
            return table
    return None

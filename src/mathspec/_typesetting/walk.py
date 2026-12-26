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
from typing import TYPE_CHECKING, TypeGuard, assert_never

from mathspec._typesetting.format import Line, OperatorName, number
from mathspec._typesetting.legend import TranslationPolicy, policy_of
from mathspec.errors import SchemaError, did_you_mean
from mathspec.program import (
    Add,
    And,
    BooleanLiteral,
    Cases,
    ComparisonOperator,
    Condition,
    ConditionReference,
    Constant,
    CountComparison,
    DimensionComparison,
    DimensionPosition,
    DimensionTableComparison,
    DimensionTableDefined,
    DimensionTablePairComparison,
    Divide,
    Dual,
    Expression,
    ExpressionComparison,
    ExpressionReference,
    Join,
    JoinColumns,
    JoinedCondition,
    Mask,
    Multiply,
    Negate,
    Not,
    Or,
    ParameterComparison,
    ParameterDefined,
    ParameterReference,
    Partition,
    Power,
    Sum,
    Translate,
    TranslatedCondition,
    VariableDefined,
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

AlignedComparison = (
    ParameterComparison
    | ExpressionComparison
    | CountComparison
    | DimensionComparison
    | DimensionPosition
    | DimensionTableComparison
    | DimensionTablePairComparison
)

_COMPARISONS: dict[ComparisonOperator, OperatorName] = {
    '==': 'equal',
    '!=': 'ne',
    '<=': 'le',
    '>=': 'ge',
    '<': 'lt',
    '>': 'gt',
}

_HALF_LINES: dict[ComparisonOperator, OperatorName] = {'==': 'origin', '>=': 'nonnegative', '<=': 'nonpositive'}


_TRANSLATIONS: dict[TranslationPolicy, tuple[OperatorName, OperatorName]] = {
    'plain': ('minus', 'plus'),
    'wrap': ('cyclic_minus', 'cyclic_plus'),
    'edge': ('edge_minus', 'edge_plus'),
}


@dataclass(frozen=True)
class _Step:
    """One translation of an index, and what stands where it vacated.

    ``fill`` is the rendered ``edge=`` value, and it rides on the operator
    rather than in the legend because it is per call site: one spec may pad a
    sum with ``0`` and a product with ``1``, and one legend entry cannot say
    which term is which. It is empty for the two policies that substitute
    nothing.
    """

    by: int | str
    policy: TranslationPolicy
    fill: str = ''
    within: str = ''

    def merged(self, other: _Step) -> _Step | None:
        """*other* applied under this one as a single translation, or ``None`` where it is two.

        Only numbers add, and only under an identical policy, fill and group:
        a cyclic step under an acyclic one folded into ``t ⊖ 2`` claims the
        outer step wraps when it drops.
        """
        if isinstance(self.by, str) or isinstance(other.by, str):
            return None
        same = (self.policy, self.fill, self.within) == (other.policy, other.fill, other.within)
        return replace(self, by=self.by + other.by) if same else None


def _unclaimed(index: Mapping[str, str], dim: str, primes: int, enclosing: Iterable[str]) -> str:
    """The index of *dim* with *primes* primes, and more until no other dimension and no *enclosing* index prints with it.

    An alias prints as its dimension's index primed, so a reduction over the
    dimension inside an entry over the alias would take the alias's own index
    as its dummy and read two indices as one. Priming past it can land on the
    dummy of an enclosing reduction over the alias, so those are taken too.
    """
    taken = {symbol for other, symbol in index.items() if other != dim} | set(enclosing)
    dummy = index[dim] + "'" * primes
    while dummy in taken:
        dummy += "'"
    return dummy


@dataclass(frozen=True)
class _Context:
    """What a subscript means at this point in the tree.

    ``offsets`` is how ``shift`` renders: it emits no operator of its own but
    re-indexes its operand, so the translation shows at the *leaves*. Its steps
    are outermost first, the order they apply to the index — the outer shift of
    ``shift(shift(x, offset=a), offset=b)`` moves ``t`` to ``t - b``, and the inner one
    reads ``x`` from there.

    ``tuples`` holds, per dimension a spread read at a tuple, that tuple's
    text and the index of each member in it.
    """

    walk: Walk
    offsets: dict[str, tuple[_Step, ...]] = field(default_factory=dict)
    lookups: dict[str, str] = field(default_factory=dict)
    bound: tuple[str, ...] = ()
    tuples: dict[str, tuple[str, dict[str, str]]] = field(default_factory=dict)

    def translated(self, dim: str, step: _Step) -> _Context:
        steps = self.offsets.get(dim, ())
        merged = steps[-1].merged(step) if steps else None
        steps = (*steps[:-1], merged) if merged is not None else (*steps, step)
        return replace(self, offsets={**self.offsets, dim: steps})

    def looked_up(self, dim: str, rendered: str) -> _Context:
        return replace(self, lookups={**self.lookups, dim: rendered})

    def spread(self, dim: str, members: dict[str, str]) -> _Context:
        """*dim* read at the tuple of *members*, each member role's index: ``(p, u)``."""
        text = self.walk.format.parenthesise(self.walk.format.joined(list(members.values()), ''))
        return replace(self, lookups={**self.lookups, dim: text}, tuples={**self.tuples, dim: (text, members)})

    def member(self, dim: str, at: Mapping[str, str], read: str) -> str | None:
        """The index of member *read* where *at* reads *dim* at the tuple a spread fixed, else ``None``.

        ``connection.unit((p, u))`` is ``u``, and the equation shows it so.
        """
        text, members = self.tuples.get(dim, ('', {}))
        return members.get(read) if text and at.get(dim) == text else None

    def unspread(self, dim: str, at: Mapping[str, str]) -> Mapping[str, str]:
        """*at* with the tuple a spread fixed for *dim* written without its brackets, so a mapping reads ``zone(g, t)``."""
        text, members = self.tuples.get(dim, ('', {}))
        if not text or at.get(dim) != text:
            return at
        return {**at, dim: self.walk.format.joined(list(members.values()), '')}

    def reducing(self, dim: str) -> tuple[str, _Context]:
        """A dummy index for a reduction over *dim*, and the context its body reads under.

        The plain index where nothing outside the reduction uses it; primed
        once per enclosing use of the same dimension, so ``sum(q, over=generator, by=bus_of[bus])``
        under ``∀ g`` sums over ``g'`` and its condition can still name ``g``.
        """
        dummy = _unclaimed(self.walk.symbols.index, dim, self.bound.count(dim), self.lookups.values())
        body = replace(self, lookups={**self.lookups, dim: dummy}, bound=(*self.bound, dim))
        return dummy, body

    def subscript(self, dim: str) -> str:
        """The index for *dim* here: its lookup if it has one, then every translation.

        A lookup is a base like any other rather than a stopping point.
        ``at`` and ``shift`` both re-index the leaf and the leaf has one
        subscript, so a reading that showed only whichever ran last dropped the
        other operator out of the equation.
        """
        text = self.lookups.get(dim, self.walk.symbols.index[dim])
        translated = False
        for step in self.offsets.get(dim, ()):
            if step.by == 0:
                continue
            base = self.walk.format.parenthesise(text) if translated else text
            amount = self.walk.symbols.name[step.by] if isinstance(step.by, str) else str(abs(step.by))
            text = f'{base} {self.walk._translation(step)} {amount}'
            translated = True
        return text

    def indexed(self, symbol: str, dims: list[str]) -> str:
        return self.walk.format.subscript(symbol, [self.subscript(d) for d in dims])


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
    """Walks a program, emitting [`Line`][]s in one format.

    [`equations`][] prints every section; what those sections use, the
    legend reads off the program ([`notice`][]).
    """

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

    def _frame_of(self, name: str) -> list[str]:
        """The dims named expression *name* is read over, as its entry carries them."""
        entry = self.program.expressions.get(name) or self.program.given.expressions[name]
        return list(entry.dims)

    def _op(self, name: OperatorName) -> str:
        return self.format.operators[name]

    def _translation(self, step: _Step) -> str:
        """The operator for one translation, its fill below and its group above.

        Two slots, because one subscript holding both says nothing about which
        is the fill and which the group. A named offset is always backward,
        since ``offset=-p`` is refused at load.
        """
        backward, forward = _TRANSLATIONS[step.policy]
        operator = self._op(backward if isinstance(step.by, str) or step.by > 0 else forward)
        if step.fill:
            operator = self.format.subscript(operator, [step.fill])
        if not step.within:
            return operator
        return self.format.superscript(operator, step.within)

    def _table_read(self, name: str, table: DimensionTable, at: Mapping[str, str], read: str) -> str:
        """Column *read* of the dimension table of *name* as a function at the key *at* fixes: ``bus(g)`` or ``zone(u, p)``.

        *table* is the view read, and *at* maps each of its key columns to the
        index it is read at. A mapping prints as a function named after the
        mapping, applied to the key. A column between a dimension and its
        alias sends each label to itself, so its read is the index it is read
        at.
        """
        dimensions = self.program.dimensions
        if any((d := dimensions.get(a)) is not None and d.alias == b for a, b in ((name, read), (read, name))):
            return at[name]
        return self.format.apply(self.format.upright(read), self.format.joined([at[k] for k in table.key], ''))

    def _table_row(self, name: str, table: DimensionTable, at: Mapping[str, str], column: str | None = None) -> str:
        """That the dimension table of *name* has a row at the key *at* fixes, and with *column*, a label in that mapping.

        A mapping is a function, so the claim is that it is defined there:
        ``bus1(l) is defined``. Without a column the claim is that the tuple
        is one the dimension lists: ``(u, p) ∈ C``.
        """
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

    def _partition_read(self, partition: Partition, column: str, ctx: _Context) -> str:
        """A column *partition* groups by, read at the frame's own indices of the key of its dimension table."""
        return self._table_read(partition.name, partition.table, self._frame_key(partition.table, ctx), column)

    def _tuple(self, reads: list[str]) -> str:
        """Several reads as one group label: the read alone where there is one, a bracketed tuple otherwise."""
        return reads[0] if len(reads) == 1 else self.format.parenthesise(self.format.joined(reads, ''))

    def _context(self, frame: Iterable[str] = ()) -> _Context:
        return _Context(self, bound=tuple(frame))

    def _number(self, value: float) -> str:
        return number(value, self.format)

    # -- arithmetic --------------------------------------------------------

    def _expression(self, node: Expression, ctx: _Context, *, need: int = 0) -> str:
        text, precedence = self._arithmetic(node, ctx)
        return self.format.parenthesise(text) if precedence < need else text

    def _arithmetic(self, node: Expression, ctx: _Context) -> tuple[str, int]:
        """Render *node*, returning the text and the precedence it binds at."""
        if isinstance(node, ExpressionReference):
            if self.inline_expressions and not isinstance(node.body, Cases):
                return self._arithmetic(node.body, ctx)
            return ctx.indexed(self.symbols.name[node.name], self._frame_of(node.name)), _ATOM

        if isinstance(node, Constant):
            return self._number(node.value), _ATOM if node.value >= 0 else 1

        if isinstance(node, ParameterReference):
            return ctx.indexed(self.symbols.name[node.name], list(self._parameters[node.name].dims)), _ATOM

        if isinstance(node, VariableReference):
            frames = {**self.program.variables, **self.program.given.variables, **self.program.given.expressions}
            return ctx.indexed(self.symbols.name[node.name], list(frames[node.name].dims)), _ATOM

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
            return self._translate(node, ctx)

        if isinstance(node, WindowSum):
            return self._window_sum(node, ctx)

        if isinstance(node, Cases):
            return self.format.cases(self._arms(node, ctx)), _ATOM

        if isinstance(node, Dual):
            return self._dual(node, ctx), _ATOM

        assert_never(node)

    def _dual(self, node: Dual, ctx: _Context) -> str:
        """λ subscripted by the constraint's symbol, then the indices of the constraint's own frame."""
        frames = {**self.program.constraints, **self.program.given.constraints}
        frame = frames[node.constraint].dims
        return self.format.subscript(
            self._op('dual'), [self.symbols.constraint[node.constraint], *(ctx.subscript(d) for d in frame)]
        )

    def _binary(self, node: Add | Multiply | Divide | Power, ctx: _Context) -> tuple[str, int]:
        """Render a binary operator, bracketing only where the reading demands.

        A subtraction arrives as an addition of a negation and prints as the
        subtraction it was: ``a + -b`` is ``a - b`` and ``a - -b`` is ``a + b``,
        the sign folding until the right operand carries none. Subtraction
        raises the requirement on its right operand by one: ``a - (b - c)``
        and ``a - (b + c)`` need the bracket; ``a - b*c`` does not. A negated
        factor is bracketed, since ``a · -b`` is a spelling nobody reads. A
        power is atomic to everything but another power, a stacked
        superscript being ambiguous.
        """
        if isinstance(node, Divide):
            top = self._expression(node.numerator, ctx)
            bottom = self._expression(node.divisor, ctx)
            return self.format.fraction(top, bottom), _ATOM
        if isinstance(node, Power):
            base = self._expression(node.base, ctx, need=_PRECEDENCE['**'] + 1)
            return self.format.superscript(base, self._expression(node.exponent, ctx)), _PRECEDENCE['**']
        op: BinaryOperator = '*' if isinstance(node, Multiply) else '+'
        precedence = _PRECEDENCE[op]
        operand = self._substituted(node.right)
        if op == '+' and isinstance(operand, Add):
            head = {*node.left.dims, *operand.left.dims}
            joined = Add(node.left, operand.left, dims=tuple(d for d in node.dims if d in head))
            return self._binary(Add(joined, operand.right, dims=node.dims), ctx)
        left = self._expression(node.left, ctx, need=precedence)
        if op == '+':
            while (unsigned := _unsigned(operand)) is not None:
                operand, op = unsigned, '-' if op == '+' else '+'
        negated_factor = op == '*' and isinstance(operand, Negate)
        need = _ATOM if negated_factor else _PRECEDENCE[op] + (1 if op == '-' else 0)
        right = self._expression(operand, ctx, need=need)
        names: dict[BinaryOperator, OperatorName] = {'*': 'cdot', '+': 'plus', '-': 'minus'}
        return self.format.joined([left, right], self._op(names[op])), precedence

    def _substituted(self, node: Expression) -> Expression:
        """*node*, a plain named expression replaced by its body where inlining prints the body.

        [`_binary`][] folds the sign of the result, so a substituted term prints as its body written out.
        """
        while self.inline_expressions and isinstance(node, ExpressionReference) and not isinstance(node.body, Cases):
            node = node.body
        return node

    def _sum(self, node: Sum, ctx: _Context) -> tuple[str, int]:
        """A reduction over named dims: one dummy index per dim, sorted by name, or the group-by over a join.

        The tuples of a dimension with members bind the indices of its members
        where it narrows the variable summed.
        """
        if isinstance(node.operand, Join) and node.operand.columns.axes:
            return self._grouped_sum(node.operand, ctx)
        dims = sorted({axis.dimension for axis in node.over})
        dummies: dict[str, str] = {}
        inner = ctx
        for d in dims:
            dummies[d], inner = inner.reducing(d)
        domain = self._ranges(dims, self._summed_sets(node.operand, dims), dummies)
        return self.format.summation(domain, self._reduction_body(node.operand, inner)), _PRECEDENCE['+']

    def _summed_sets(self, operand: Expression, dims: list[str]) -> list[DimensionTableDefined]:
        """The dimensions with members a sum over *dims* ranges over: those narrowing a bare variable it sums.

        A variable is absent outside the dimension its ``where:`` narrows it
        to, so the sum over that dimension is the sum over the product. Any
        other operand has no domain of its own, and its sum keeps the product.
        """
        if not isinstance(operand, VariableReference) or (entry := self.program.variables.get(operand.name)) is None:
            return []
        return self._narrowed(dims, entry.where)[0]

    def _grouped_sum(self, join: Join, ctx: _Context) -> tuple[str, int]:
        """A sum over the axes a join opens: a dummy per dim it drops, and the row it joins on as the domain's condition."""
        columns = join.columns
        dummies: dict[str, str] = {}
        inner = ctx
        for d in columns.dropped_dims:
            dummies[d], inner = inner.reducing(d)
        conditions = list(self._grouping(columns, dummies, ctx))
        domain = (
            f'{self.format.joined([self._membership(d, dummies[d]) for d in columns.dropped_dims], "")} '
            f'{self._op("such_that")} {self.format.joined(conditions, self._op("and"))}'
        )
        return self.format.summation(domain, self._reduction_body(join.operand, inner)), _PRECEDENCE['+']

    def _join(self, node: Join, ctx: _Context) -> tuple[str, int]:
        """``at`` emits no operator of its own: it re-indexes the operand, so the lookup shows at the leaves.

        ``missing=`` prints as cases: the read where it is defined, and the
        fill otherwise.
        """
        read = self._arithmetic(node.operand, self._looked_up(node.columns, ctx))
        if node.fill is None:
            return read
        text = read[0]
        defined = self.format.prose(' exists' if carries_variable(node.operand) else ' is defined')
        return self.format.cases(
            [
                (text, f'{self.format.prose("if ")} {text} {defined}'),
                (self._number(node.fill), self.format.prose('otherwise')),
            ]
        ), _ATOM

    def _translate(self, node: Translate, ctx: _Context) -> tuple[str, int]:
        """``shift`` emits no operator of its own: it re-indexes the operand, so the translation shows at the leaves.

        ``edge='wrap'`` and a number are the two policies that print a symbol
        of their own; absent is the bare shift, whose vacated positions are
        absent.
        """
        fill = '' if node.fill is None else self._number(node.fill)
        step = _Step(node.offset, policy_of(node), fill, self._group(node.partition))
        return self._arithmetic(node.operand, ctx.translated(node.along, step))

    def _window_sum(self, node: WindowSum, ctx: _Context) -> tuple[str, int]:
        """``sum_back``: a sum over the positions behind the row, the lag written as a translation of the index."""
        step = _Step(1, policy_of(node), within=self._group(node.partition))
        source, inner = ctx.reducing(node.along)
        lag = f'{ctx.subscript(node.along)} {self._translation(step)} {source}'
        domain = (
            f'{source} {self._op("in")} {self.symbols.set[node.along]} {self._op("such_that")} '
            f'0 {self._op("le")} {lag} {self._op("lt")} {self._width(node, ctx)}'
        )
        body = self._reduction_body(node.operand, inner)
        return self.format.summation(domain, body), _PRECEDENCE['+']

    def _looked_up(self, columns: JoinColumns, ctx: _Context) -> _Context:
        """*ctx* with each dimension *columns* drops read at the dimension table, as ``at`` re-indexes a leaf.

        A spread reads the dimension at the tuple of its members' indices, ``(p, u)``.
        """
        at = {r: ctx.subscript(columns.dim(r)) for r in columns.grouped}
        if columns.spreads:
            return ctx.spread(columns.name, at)
        for read in columns.dropped:
            rendered = ctx.member(columns.name, at, read) or self._table_read(
                columns.name, columns.table, ctx.unspread(columns.name, at), read
            )
            ctx = ctx.looked_up(columns.dim(read), rendered)
        return ctx

    def _grouping(self, join: JoinColumns, dummies: Mapping[str, str], ctx: _Context) -> list[str]:
        """The conditions a grouped sum's domain carries for one join: what it fixes of the row it joins on.

        A join fixes its dimension table's key either way, so each non-key column it
        names — joined on or grouped by, one read at the key either way — is
        that column read there. One that fixes none of them asks only that the
        row is there, because a non-key column it does not touch is not read,
        and a bare dimension table has no non-key column to read at all.
        """
        at = {
            **{r: dummies[join.dim(r)] for r in join.dropped},
            **{r: ctx.subscript(join.dim(r)) for r in join.grouped},
        }
        fixed = [r for r in join.table.values if r in at]
        if not fixed:
            return [self._table_row(join.name, join.table, at)]
        return [f'{self._table_read(join.name, join.table, at, r)} {self._op("equal")} {at[r]}' for r in fixed]

    def _group(self, partition: Partition | None) -> str:
        """A ``within=`` as the superscript its translation operator carries.

        The bare index, not the subscript in force: the group is a property of
        the row being written, and a window whose operand is itself translated
        still asks which group *that row* is in.
        """
        if partition is None:
            return ''
        at = {r: self.symbols.index[partition.dim(r)] for r in (partition.along, *partition.joined)}
        return self._tuple([self._table_read(partition.name, partition.table, at, r) for r in partition.grouped])

    def _width(self, node: WindowSum, ctx: _Context) -> str:
        """``sum_back``'s ``window=``: a number, or a parameter's own symbol.

        Unsubscripted where it is named, as a translation's named offset is:
        the symbol identifies the parameter and the legend carries its dims,
        where repeating them inside a summation's domain crowds out the
        condition that domain exists to state. A width that varies along the
        summed dimension keeps its subscript, which says that the row's
        position sets it and not the summed one's.
        """
        if not isinstance(node.width, str):
            return self._number(float(node.width))
        symbol, dims = self.symbols.name[node.width], self._parameters[node.width].dims
        if node.along not in dims:
            return symbol
        if (partition := node.partition) is not None:
            for column in partition.grouped:
                if partition.dim(column) not in node.dims:
                    ctx = ctx.looked_up(partition.dim(column), self._partition_read(partition, column, ctx))
        return ctx.indexed(symbol, list(dims))

    def _narrowed(self, dims: list[str], mask: Mask | None) -> tuple[list[DimensionTableDefined], list[Condition]]:
        """The dimensions with members that *mask* narrows *dims* to, and the conjuncts of *mask* left as conditions.

        A dimension ranges where the test of its tuples, as
        ``connection[port, unit]``, is a conjunct of the ``AND`` spine and
        *dims* has all its members, so one under ``OR`` or ``NOT``
        stays a condition. So does one that shares a member with a dimension
        before it, because each index is bound once.
        """
        sets: list[DimensionTableDefined] = []
        rest: list[Condition] = []
        bound: set[str] = set()
        for conjunct in mask.conjuncts if mask is not None else ():
            if self._narrows(conjunct, dims) and not bound & set(conjunct.dims):
                sets.append(conjunct)
                bound |= set(conjunct.dims)
            else:
                rest.append(conjunct)
        return sets, rest

    def _narrows(self, node: Condition, dims: list[str]) -> TypeGuard[DimensionTableDefined]:
        """Whether *node* tests the tuples of a dimension with members, read in its flat view at members all in *dims*."""
        if not isinstance(node, DimensionTableDefined) or node.column is not None:
            return False
        table = self.program.dimension_tables[node.name]
        return table.flat is not None and table.view(node.dims) is table.flat and set(node.dims) <= set(dims)

    def _binders(self, dims: list[str], sets: Sequence[DimensionTableDefined]) -> list[str | DimensionTableDefined]:
        """What binds each index of *dims* once, in the order of *dims*: a dimension with members at its first member, else the index's own dimension."""
        first = {min(node.dims, key=dims.index): node for node in sets}
        bound = {d for node in sets for d in node.dims}
        return [first.get(d, d) for d in dims if d in first or d not in bound]

    def _ranges(self, dims: list[str], sets: Sequence[DimensionTableDefined], index: Mapping[str, str]) -> str:
        """The range of a quantifier or a sum: ``(p, u) ∈ C`` for a dimension with members, ``t ∈ T`` for the rest."""
        ranges = []
        for binder in self._binders(dims, sets):
            if isinstance(binder, str):
                ranges.append(self._membership(binder, index[binder]))
                continue
            table = self.program.dimension_table(binder.name, binder.dims)
            ranges.append(self._table_row(binder.name, table, {k: index[table.dim(k)] for k in table.key}))
        return self.format.joined(ranges, '')

    def variable_ranges(self) -> dict[str, list[str]]:
        """The dimensions each narrowed variable ranges over, for its legend row: ``connection`` in place of its members."""
        ranges = {}
        for name, entry in self.program.variables.items():
            dims = list(entry.dims)
            if sets := self._narrowed(dims, entry.where)[0]:
                ranges[name] = [b if isinstance(b, str) else b.name for b in self._binders(dims, sets)]
        return ranges

    def _membership(self, dim: str, index: str | None = None) -> str:
        return f'{index or self.symbols.index[dim]} {self._op("in")} {self.symbols.set[dim]}'

    def _reduction_body(self, node: Expression, ctx: _Context) -> str:
        """What sits to the right of a sum, bracketed only where it must be.

        A sum binds everything up to the next ``+`` or ``-`` at its own level,
        so an additive body needs the bracket and nothing else does — including
        a nested reduction, which is unambiguous.
        """
        additive = isinstance(node, Negate | Add)
        return self._expression(node, ctx, need=2 if additive else 0)

    # -- conditions --------------------------------------------------------

    def _condition(self, node: Condition, ctx: _Context, *, need: int = 0) -> str:
        text, precedence = self._boolean(node, ctx)
        return self.format.parenthesise(text) if precedence < need else text

    def _boolean(self, node: Condition, ctx: _Context) -> tuple[str, int]:
        comparison = _CONDITION_PRECEDENCE['comparison']
        if isinstance(node, BooleanLiteral):
            assert not node.value, 'an always-true mask is folded away or refused before anything prints it'
            return self._op('false'), _ATOM

        if isinstance(node, ConditionReference):
            return ctx.indexed(self.symbols.name[node.name], list(self.program.conditions[node.name].dims)), _ATOM

        if isinstance(node, ParameterDefined):
            indexed = ctx.indexed(self.symbols.name[node.name], list(node.dims))
            if node.name in self.program.given.conditions or self._parameters[node.name].dtype == 'bool':
                return indexed, _ATOM
            return f'{indexed} {self.format.prose(" is defined")}', comparison

        if isinstance(node, VariableDefined):
            return (
                f'{ctx.indexed(self.symbols.name[node.name], list(node.dims))} {self.format.prose(" exists")}',
                comparison,
            )

        if isinstance(node, AlignedComparison):
            left, right = self.sides(node, ctx)
            return f'{left} {right}', comparison

        if isinstance(node, TranslatedCondition):
            moved = ctx.translated(node.along, _Step(node.offset, 'plain'))
            return self._boolean(node.operand.root, moved)

        if isinstance(node, JoinedCondition):
            return self._boolean(node.operand.root, self._looked_up(node.columns, ctx))

        if isinstance(node, DimensionTableDefined):
            table = self.program.dimension_table(node.name, node.dims)
            return self._table_row(node.name, table, self._frame_key(table, ctx), node.column), comparison

        if isinstance(node, Not):
            return (
                f'{self._op("not")} {self._condition(node.operand, ctx, need=_CONDITION_PRECEDENCE["not"])}',
                _CONDITION_PRECEDENCE['not'],
            )

        if isinstance(node, And):
            need = _CONDITION_PRECEDENCE['and']
            sides = [self._condition(node.left, ctx, need=need), self._condition(node.right, ctx, need=need)]
            return self.format.joined(sides, self._op('and')), need

        if isinstance(node, Or):
            need = _CONDITION_PRECEDENCE['or']
            sides = [self._condition(node.left, ctx, need=need), self._condition(node.right, ctx, need=need)]
            return self.format.joined(sides, self._op('or')), need

        assert_never(node)

    def sides(self, node: AlignedComparison, ctx: _Context) -> tuple[str, str]:
        """One comparison as its two sides, the comparison sign leading the right.

        Split so that a line whose whole condition is one comparison aligns on
        the sign, as a constraint does.
        """
        if isinstance(node, ParameterComparison):
            left, right = ctx.indexed(self.symbols.name[node.name], list(node.dims)), self._literal(node.value)
        elif isinstance(node, ExpressionComparison):
            left, right = self._expression(node.left, ctx), self._expression(node.right, ctx)
        elif isinstance(node, DimensionComparison):
            left, right = ctx.subscript(node.name), self._literal(node.value)
        elif isinstance(node, DimensionPosition):
            grouping = (
                None
                if node.partition is None
                else self._tuple([self._partition_read(node.partition, c, ctx) for c in node.partition.grouped])
            )
            left = self._position(ctx.subscript(node.name), grouping)
            right = self._ordinal(node.name, node.position, grouping)
        elif isinstance(node, DimensionTableComparison):
            left, right = self._value_read(node.name, node.column, node.dims, ctx), self._literal(node.value)
        elif isinstance(node, DimensionTablePairComparison):
            left = self._value_read(node.name, node.column, node.dims, ctx)
            right = self._value_read(node.other, node.other_column, node.dims, ctx)
        elif isinstance(node, CountComparison):
            dummies: dict[str, str] = {}
            inner = ctx
            for d in node.over:
                dummies[d], inner = inner.reducing(d)
            counted = self.format.set_of(
                self._ranges(list(node.over), [], dummies), self._condition(node.condition.root, inner)
            )
            left, right = self.format.cardinality(counted), self._number(node.value)
        else:
            assert_never(node)
        return left, f'{self._op(_COMPARISONS[node.op])} {right}'

    def _literal(self, value: float | str | datetime.date) -> str:
        return self._number(value) if isinstance(value, int | float) else self.format.quoted(str(value))

    def _position(self, index: str, grouping: str | None) -> str:
        """``position(dim)`` applied to the row, *grouping* as a subscript — as an argument it read as a second position."""
        symbol = self._op('position')
        if grouping is not None:
            symbol = self.format.subscript(symbol, [grouping])
        return self.format.apply(symbol, index)

    def _ordinal(self, dimension: str, at: int, grouping: str | None) -> str:
        """The position compared against; a negative one counts back from the size of the set it is a position in — the group's where grouped."""
        if at >= 0:
            return self._number(at)
        size = self.symbols.set[dimension]
        if grouping is not None:
            size = self.format.subscript(size, [grouping])
        return f'{self.format.cardinality(size)} {self._op("minus")} {self._number(-at)}'

    def _mask_condition(self, ctx: _Context, mask: Mask | None) -> str:
        """The mask on a quantifier, printed.

        A mask every row passes arrives as ``None`` — resolution folds it,
        so this prints what a program carries — and a quantifier with no
        condition prints none.
        """
        return '' if mask is None else self._condition(mask.root, ctx)

    def _quantified(self, dims: list[str], mask: Mask | None, ctx: _Context) -> str:
        """The quantifier over *dims* under *mask*: each dimension *mask* narrows to as a range, the rest after the colon."""
        sets, rest = self._narrowed(dims, mask)
        if not sets:
            return self._quantifier(dims, self._mask_condition(ctx, mask))
        need = _CONDITION_PRECEDENCE['and']
        condition = self.format.joined([self._condition(c, ctx, need=need) for c in rest], self._op('and'))
        return self._quantifier(dims, condition, sets)

    def _quantifier(self, dims: list[str], condition: str, sets: Sequence[DimensionTableDefined] = ()) -> str:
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
        """Every titled section of equations."""
        return [
            ('Conditions', [self.condition(name) for name in self.program.conditions]),
            ('Variable domains', [self._variable(name) for name in self.program.variables]),
            ('Definitions', self._definitions()),
            ('Objective', self._objective()),
            ('Subject to', self._constraints()),
            ('Assumptions', self._assumptions()),
        ]

    def _objective(self) -> list[Line]:
        """The objective's line.

        The expression is scalar — every reduction in it is one the file wrote
        — so it renders like any other, and the line carries no label: the
        objective has no name, and the section heading already says what it is.
        """
        objective = self.program.objective
        if objective is None:
            return []
        sense = self._op('min' if objective.sense == 'minimize' else 'max')
        return [Line(label='', left=sense, right=self._expression(objective.expression, self._context()))]

    def _constraints(self) -> list[Line]:
        """Every constraint, then every set, then every curve: the order of the file's sections.

        A ``sos:`` entry restricts which members of a family may be nonzero at
        once, and a ``piecewise:`` entry what its link expressions may be
        together. A solver holds both as constraints, so both print here.
        """
        return [
            *(self._constraint(name) for name in self.program.constraints),
            *(self._sos(key) for key in self.program.sos),
            *(self._piecewise(name) for name in self.program.piecewise),
        ]

    def _constraint(self, name: str) -> Line:
        constraint = self.program.constraints[name]
        ctx = self._context(frame=constraint.dims)
        return Line(
            label=name,
            left=self._expression(constraint.lhs, ctx),
            right=f'{self._op(_COMPARISONS[constraint.sense])} {self._expression(constraint.rhs, ctx)}',
            condition=self._quantified(list(constraint.dims), constraint.where, ctx),
        )

    def _definitions(self) -> list[Line]:
        """One line per named expression, sorted by name, defining it.

        A use prints the symbol and the entry prints here, as a paper states a
        quantity it names. Every declared one prints, used or not. Inlining
        substitutes away the plain ones the math reads; a cased expression has
        no single body to substitute, and an entry the math never reads has
        nowhere to be substituted *into*, so both still print.
        """
        return [self.definition(name) for name in self.defined()]

    def parameter_masks(self) -> dict[str, str]:
        """Each masked parameter's mask, printed over the parameter's own indices for its legend row."""
        return {
            name: self._condition(entry.where.root, self._context(entry.dims))
            for name, entry in self.program.parameters.items()
            if entry.where is not None
        }

    def defined(self) -> list[str]:
        """The named expressions that print under their own symbol: every one, or only the unsubstitutable when inlining.

        Inlining leaves a name standing only where substitution cannot reach
        it — a cased expression, an entry the objective and constraints never
        read, which is a quantity reported back rather than solved for, and a
        term this file adds to a sum, which the math reads only as that sum's
        symbol.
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
        frame = self._frame_of(name)
        ctx = self._context(frame)
        if isinstance(entry.expression, Cases):
            rendered = self.format.cases(self._arms(entry.expression, ctx))
        else:
            rendered = self._expression(entry.expression, ctx)
        return Line(
            label=name,
            left=ctx.indexed(self.symbols.name[name], frame),
            right=f'{self._op("equal")} {rendered}',
            condition=self._quantifier(frame, ''),
        )

    def condition(self, name: str) -> Line:
        """The line defining one named condition, ``symbol ⟺ condition`` over its frame.

        A named condition is true or false rather than a value, so it is defined with ⟺
        where an expression is defined with =; every use prints the symbol.
        """
        entry = self.program.conditions[name]
        frame = list(entry.dims)
        ctx = self._context(frame)
        return Line(
            label=name,
            left=ctx.indexed(self.symbols.name[name], frame),
            right=f'{self._op("iff")} {self._condition(entry.condition.root, ctx)}',
            condition=self._quantifier(frame, ''),
        )

    def line(self, name: str) -> Line:
        """The one line *name* prints as: a named expression, a named condition, a constraint, a set, a curve, an assumption, or a variable's domain.

        An assumption is looked up where the document prints it from, so a
        condition a curve's method states is a line a reader can ask for
        before the curve is written out.

        Raises:
            SchemaError: *name* is declared as none of the seven, or as two — a
                constraint may share a variable's name, and one line prints
                one of them.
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

    def _arms(self, node: Cases, ctx: _Context) -> list[tuple[str, str]]:
        """Each region as its value and the words saying where it applies.

        Which region is the fallback is a fact about the math, so the *walk*
        says "if" or "otherwise" and a Format only stacks the rows: the last
        region is the ``otherwise``, since resolution builds it as the
        remainder of the others, and its mask is never printed.
        """
        *stated, last = node.regions
        arms = [(self._expression(region.value, ctx), self._arm_condition(region.when, ctx)) for region in stated]
        return [*arms, (self._expression(last.value, ctx), self.format.prose('otherwise'))]

    def _arm_condition(self, when: Mask, ctx: _Context) -> str:
        return f'{self.format.prose("if ")} {self._condition(when.root, ctx, need=_CONDITION_PRECEDENCE["and"])}'

    def _variable(self, name: str) -> Line:
        entry = self.program.variables[name]
        ctx = self._context(frame=entry.dims)
        symbol = ctx.indexed(self.symbols.name[name], list(entry.dims))
        condition = self._quantified(list(entry.dims), entry.where, ctx)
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
        ctx = self._context(frame=dims)
        family = self.format.parenthesise(ctx.indexed(self.symbols.name[entry.variable], list(dims)))
        return Line(
            label=key,
            left=self.format.subscript(family, [self._membership(entry.along)]),
            right=f'{self._op("in")} {self._op("sos_set")}{entry.sos_type}',
            condition=self._quantifier([d for d in dims if d != entry.along], ''),
        )

    # -- assumptions -------------------------------------------------------

    def _assumptions(self) -> list[Line]:
        """What the spec assumes of its data, in the order a program carries it.

        A curve's conditions stand here with the file's own, because the
        method states them in the same language: the reader sees every
        condition the data is held to, whoever stated it.
        """
        return [self._assumption(name) for name in self.program.assumptions]

    def _assumption(self, name: str) -> Line:
        """One assumption: the condition over the frame both its masks name, under its ``where``."""
        assumption = self.program.assumptions[name]
        holds, where = assumption.holds, assumption.where
        frame = sorted({*holds.dims, *(where.dims if where is not None else ())})
        ctx = self._context(frame)
        if isinstance(holds.root, AlignedComparison):
            left, right = self.sides(holds.root, ctx)
        else:
            left, right = self._condition(holds.root, ctx), ''
        return Line(label=name, left=left, right=right, condition=self._quantified(frame, where, ctx))

    def _piecewise(self, name: str) -> Line:
        """One ``piecewise:`` entry as the curve it states, over the ``dims:`` it states one per coordinate of.

        The links' expressions are a point, and the entry says that point lies
        on the piecewise-linear locus through the breakpoints. A bounded link
        states one side of the locus instead. Beside one pinned link the locus
        prints as the function of it that it is, and the bounded link's own
        sign says which side; beside more, the point lies on the locus plus
        the cone the signs span, ``{0}`` for a pinned coordinate and a
        half-line for a bounded one.
        """
        entry = self.program.piecewise[name]
        frame = list(entry.frame)
        ctx = self._context([*frame, entry.along])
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
            cone = self.format.joined([self._op(_HALF_LINES[link.sign]) for link in entry.links], self._op('times'))
            left, right = self._tuple(list(points)), f'{self._op("in")} {locus} {self._op("plus")} {cone}'
        where = None if entry.ragged else entry.where
        return Line(label=name, left=left, right=right, condition=self._quantified(frame, where, ctx))

    def _link(self, link: Link, ctx: _Context) -> tuple[str, str]:
        """One link's point coordinate and its breakpoints, each a family where the link walks a dimension table.

        A walked link is one coordinate per fine index that maps to the curve's
        own, so it prints as the family over those, which is what ties them to
        the one curve rather than to a curve each.
        """
        dims = list(self.program.parameters[link.values].dims)
        if not link.walks:
            return self._expression(link.expression, ctx), ctx.indexed(self.symbols.name[link.values], dims)
        domain, inner = self._walked(link, ctx)
        return (
            self.format.subscript(self.format.parenthesise(self._expression(link.expression, inner)), [domain]),
            self.format.subscript(
                self.format.parenthesise(inner.indexed(self.symbols.name[link.values], dims)), [domain]
            ),
        )

    def _walked(self, link: Link, ctx: _Context) -> tuple[str, _Context]:
        """The fine indices a walked link's family runs over, and the context its members read under.

        The members are every index the join adds whose row in the dimension table
        reads the curve's own coordinate at the columns it drops.
        """
        walk = link.walk
        assert walk is not None
        dummies: dict[str, str] = {}
        inner = ctx
        for role in walk.added:
            dummies[role], inner = inner.reducing(walk.dim(role))
        at = {**{r: ctx.subscript(walk.dim(r)) for r in walk.kept}, **dummies}
        conditions = [
            f'{self._table_read(walk.name, walk.table, at, r)} {self._op("equal")} {ctx.subscript(walk.dim(r))}'
            for r in walk.dropped
        ]
        members = self.format.joined([self._membership(walk.dim(r), dummies[r]) for r in walk.added], '')
        return f'{members} {self._op("such_that")} {self.format.joined(conditions, self._op("and"))}', inner

    def _locus(self, entry: Piecewise, values: list[str], admitted: Mask | None, ctx: _Context) -> str:
        """The set the links lie on: the curve through the breakpoints, or the hull ``convex`` relaxes it onto.

        A binary gate multiplies it, which is what gating a curve does — the
        weights sum to the gate, so the locus is the origin where the gate is 0
        and the curve where it is 1. Under an integer gate the expansion writes
        the same incremental rows, which start each link at the first
        breakpoint times the gate and bound every fill by it. The product is
        then not the locus, which is ``g·v₀ + min(g, 1)·(curve - v₀)``: the origin at 0, and
        the curve moved by ``(g - 1)·v₀`` from 1 up.
        """
        operator = self._op('hull' if entry.method == 'convex' else 'curve')
        through = self.format.subscript(operator, [self._breakpoints(entry, admitted, ctx)])
        locus = self.format.apply(through, self.format.joined(values, ''))
        gate = self._gate(entry, ctx)
        if not gate:
            return locus
        cdot = self._op('cdot')
        if not self._counts(entry):
            return f'{gate} {cdot} {locus}'
        start = self._first_point(entry, admitted, ctx)
        clipped = self.format.apply(self._op('min'), self.format.joined([gate, '1'], ''))
        moved = self.format.parenthesise(f'{locus} {self._op("minus")} {start}')
        return f'{gate} {cdot} {start} {self._op("plus")} {clipped} {cdot} {moved}'

    def _counts(self, entry: Piecewise) -> bool:
        """Whether the entry's gate is an integer, whose locus is not the gate times the curve."""
        return entry.activity is not None and self.program.variables[entry.activity.variable].domain == 'integer'

    def _first_point(self, entry: Piecewise, admitted: Mask | None, ctx: _Context) -> str:
        """The links' values at the first breakpoint each curve runs through, the least one a ragged ``where:`` admits.

        The incremental rows stand there, so it is the point an integer gate
        moves the curve by.
        """
        over = self.symbols.set[entry.along]
        if admitted is not None:
            over = self.format.set_of(self._membership(entry.along), self._condition(admitted.root, ctx))
        first = ctx.looked_up(entry.along, f'{self._op("min")} {over}')
        return self._tuple([self._link(link, first)[1] for link in entry.links])

    def _breakpoints(self, entry: Piecewise, admitted: Mask | None, ctx: _Context) -> str:
        """Which breakpoints the curve runs through: every one of the dimension, or the ones a ragged ``where:`` admits.

        A ``where:`` over the frame alone prints on the quantifier instead,
        because it says which curves exist rather than how far each runs.
        """
        over = self._membership(entry.along)
        if admitted is None:
            return over
        return f'{over} {self._op("such_that")} {self._condition(admitted.root, ctx)}'

    def _gate(self, entry: Piecewise, ctx: _Context) -> str:
        """The factor an ``activity:`` puts on the locus, or ``''`` where the entry has none.

        The gate prints as each curve reads it: the variable on the curve's
        own frame, or read through its dimension table. Where some curve does not read
        it, off a masked variable or where a dimension table declared
        ``missing: absent`` has no row, the factor is the gate where it is
        read and 1 elsewhere: the two rows the expansion writes
        there, because a gate that is not there takes its row with it and would
        leave the curve unstated rather than ungated. ``missing: 0`` is the
        other reading and pins the curve off, which is the factor on its own.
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
        return self._number(value.value) if isinstance(value, Constant) else self._expression(value, ctx)

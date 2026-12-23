# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""Lower a spec to a [`Program`][] — the pass that decides every expression.

One lowering, on the language side, run when a [`Spec`][]
loads: it reads every expression and condition into the program's own
nodes, checks every rule decidable without data, and packages the
entries, section for section. The program mirrors the spec it was
lowered from: a ``piecewise:`` entry the spec still declares is a curve on
the program, and [`expand`][mathspec.spec.Spec.expand] is what writes it out
as rows.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from mathspec._degree import spared_by, zero_divisor_refusals
from mathspec._dimensions import check_spec
from mathspec._grammar import columns_of
from mathspec._macros import parse_template
from mathspec._messages import prefixed, spelled
from mathspec._piecewise import (
    assumptions_of,
    declaration_of,
    lp_domain_refusal,
    refused_under_where,
    resolve_gate,
    resolve_links,
    resolve_walks,
    set_assumptions_of,
)
from mathspec._resolution import (
    Namespace,
    labels_of,
    mask_of,
    resolve_condition_text,
    resolve_constraint_text,
    resolve_expression_text,
    where_cycle,
)
from mathspec._resolver import Resolver
from mathspec._validation import emitted_name_errors, reference_errors
from mathspec.errors import SchemaError, did_you_mean
from mathspec.program import (
    Add,
    And,
    Assumption,
    Constant,
    Constraint,
    Defined,
    Dimension,
    Divide,
    ExpressionReference,
    Given,
    GivenParameter,
    GivenTargets,
    Join,
    Label,
    Mask,
    MissingBy,
    Multiply,
    NamedCondition,
    NamedExpression,
    Negate,
    Objective,
    Or,
    Parameter,
    Power,
    Program,
    Sos,
    Variable,
    VariableReference,
    _atoms,
    _names,
    children,
    variables_of,
    walk,
)
from mathspec.spec import MissingBySpec

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from mathspec.program import Expression, Gate, JoinColumns, ParameterMissing, ParameterReading, Piecewise
    from mathspec.spec import AssumptionSpec, Spec


def lower(spec: Spec) -> Program:
    """Lower *spec*'s own entries, checking every rule decidable without data.

    The rules one entry is held to against the others
    ([`reference_errors`][]) come first, since resolution assumes them. Then
    every expression and condition is parsed, expanded and resolved, each
    section in file order, so every refusal of one load is listed together;
    the dim rules run once every name resolves. A curve's links and
    ``where:`` are decided here on what the file wrote, and what its method
    assumes of the breakpoints stands under the program's assumptions.

    Raises:
        SchemaError: Listing every problem found, one per line. A name a set
            or curve writes that the file declares is listed once every other
            problem is gone, since it is read off the curve as lowered.
        DimensionError: Listing every dim rule an operator breaks, where
            nothing else is wrong; else the first rule an entry breaks, once
            every name resolves.
    """
    if errors := reference_errors(spec):
        raise SchemaError('\n'.join(errors))
    ns = Namespace(spec)
    _check_macros(spec, ns, errors)
    entries = _named_expressions(spec, ns, errors)
    terms = _terms(entries, spec, ns, errors)
    conditions = _named_conditions(spec, ns, errors)
    parameter_masks = _parameter_masks(spec, ns, errors)
    variables, declared = _variables(spec, ns, errors)
    constraints = _constraints(spec, ns, errors)
    objective = _objective(spec, ns, errors)
    assumptions = {
        name: assumption
        for name, entry in spec.assumptions.items()
        if (assumption := _assumption(name, entry, ns, errors)) is not None
    }
    curves = _curves(spec, variables, ns, errors)
    linked = {name: links for name, (links, *_) in curves.items()}
    errors.extend(_zero_divisor_refusals(spec, variables, entries, constraints, objective, linked))
    if errors:
        raise ns.error(errors)

    piecewise = _declared_curves(spec, curves, ns, assumptions)
    for name, entry in spec.sos.items():
        for assumed_name, assumed in set_assumptions_of(name, spec, variables[entry.variable]).items():
            assumptions[assumed_name] = _method_assumption(assumed_name, assumed, ns)
    in_math = _read_in_math(constraints, objective, linked, terms)
    program = Program(
        parameters={
            name: Parameter(pdef.dims, pdef.dtype, _missing(pdef.missing), pdef.description, parameter_masks.get(name))
            for name, pdef in spec.parameters.items()
        },
        variables=variables,
        constraints=constraints,
        objective=objective,
        dimensions=_dimensions(spec),
        dimension_tables=ns.tables,
        sos={
            name: Sos(sdef.variable, sdef.along, sos_type=sdef.type, description=sdef.description)
            for name, sdef in spec.sos.items()
        },
        piecewise=piecewise,
        assumptions=assumptions,
        expressions={
            name: NamedExpression(
                entry.body,
                entry.dims,
                in_math=name in in_math,
                description=spec.expressions[name].description,
                adds_to=spec.expressions[name].adds_to,
            )
            for name, entry in entries.items()
        },
        conditions=conditions,
        given=_given(spec),
        description=spec.description,
    )
    if errors := [*emitted_name_errors(spec, program), *refused_under_where(program, spec)]:
        raise SchemaError('\n'.join(errors))
    check_spec(spec, program, declared)
    return program


def _named_expressions(spec: Spec, ns: Namespace, errors: list[str]) -> dict[str, ExpressionReference]:
    """Each ``expressions:`` entry that resolves, in file order."""
    entries: dict[str, ExpressionReference] = {}
    for name in spec.expressions:
        node, refusals = ns.named_entry(name)
        errors.extend(refusals)
        if node is not None:
            entries[name] = node
    return entries


def _named_conditions(spec: Spec, ns: Namespace, errors: list[str]) -> dict[str, NamedCondition]:
    """Each ``conditions:`` entry that resolves, in file order."""
    conditions: dict[str, NamedCondition] = {}
    for name, entry in spec.conditions.items():
        named, refusals = ns.condition_entry(name)
        errors.extend(refusals)
        if named is not None:
            conditions[name] = NamedCondition(named.body, named.body.dims, entry.description)
    return conditions


def _objective(spec: Spec, ns: Namespace, errors: list[str]) -> Objective | None:
    """The objective, where the file sets one and its expression resolves."""
    if spec.objective is None:
        return None
    expression = resolve_expression_text(spec.objective.expression, ns, 'The objective', errors, ceiling=2)
    return None if expression is None else Objective(spec.objective.sense, expression, spec.objective.description)


def _dimensions(spec: Spec) -> dict[str, Dimension]:
    """Each declared dimension, its labels read off the dimension it aliases."""
    return {
        name: Dimension(
            dtype=labels_of(spec, name).dtype,
            one_of=labels_of(spec, name).one_of,
            ordered=labels_of(spec, name).ordered,
            alias=declared.alias,
            over=declared.members,
            missing=declared.missing,
            description=declared.description,
        )
        for name, declared in spec.dimensions.items()
    }


def _given(spec: Spec) -> GivenTargets:
    """What the file reads under ``given:`` and another file declares."""
    return GivenTargets(
        {n: GivenParameter(g.dims, g.dtype, g.description) for n, g in spec.given.parameters.items()},
        *(
            {n: Given(g.dims, g.description) for n, g in group.items()}
            for group in (spec.given.variables, spec.given.constraints, spec.given.expressions, spec.given.conditions)
        ),
    )


def _declared_curves(
    spec: Spec,
    curves: Mapping[str, tuple[tuple[Expression, ...], dict[str, JoinColumns], Mask | None, Gate | None]],
    ns: Namespace,
    assumptions: dict[str, Assumption],
) -> dict[str, Piecewise]:
    """Each curve's declaration; what its method assumes of the breakpoints joins *assumptions*."""
    piecewise = {}
    for name, (links, walks, where, gate) in curves.items():
        piecewise[name] = declaration_of(name, spec.piecewise[name], links, walks, where, gate, spec)
        for aname, assumed in assumptions_of(name, piecewise[name], spec.piecewise[name].where, spec).items():
            assumptions[aname] = _method_assumption(aname, assumed, ns)
    return piecewise


def _method_assumption(name: str, entry: AssumptionSpec, ns: Namespace) -> Assumption:
    """What a curve's method or a set assumes, which is stated in the language, so it always resolves."""
    errors: list[str] = []
    assumption = _assumption(name, entry, ns, errors)
    assert assumption is not None and not errors, f'what a method assumes is stated in the language: {errors}'
    return assumption


def _read_in_math(
    constraints: Mapping[str, Constraint],
    objective: Objective | None,
    linked: Mapping[str, tuple[Expression, ...]],
    terms: Iterable[Expression],
) -> frozenset[str]:
    """The named expressions a constraint, the objective, a curve's link or a contribution reads."""
    roots = [side for c in constraints.values() for side in (c.lhs, c.rhs)]
    roots += [objective.expression] if objective is not None else []
    roots += [link for links in linked.values() for link in links]
    return frozenset(node.name for node in walk(*roots, *terms) if isinstance(node, ExpressionReference))


def _check_macros(spec: Spec, ns: Namespace, errors: list[str]) -> None:
    """Each macro template, checked by the rules a call site is before anything calls it.

    A formal may shadow the spec's names but not a declared dimension, since
    ``over=snapshot`` under a formal ``snapshot`` cannot say which it means.
    """
    for name, macro in spec.macros.items():
        context = f"Macro '{name}'"
        formals = frozenset((*macro.args, *macro.kwargs))
        try:
            body = parse_template(name, macro, context)
        except ValueError as e:
            errors.append(prefixed(context, e))
            continue
        errors.extend(
            f"{context}: formal '{f}' collides with declared dimension '{f}'. Rename the formal."
            for f in sorted(formals & ns.dimensions)
        )
        Resolver(ns, context, errors, formals=formals).value(body)


def _variables(
    spec: Spec, ns: Namespace, errors: list[str]
) -> tuple[dict[str, Variable], dict[str, tuple[Expression | None, Expression | None]]]:
    """Each variable, and the bounds it declares, which a binary's domain overrides in the program."""
    variables: dict[str, Variable] = {}
    reads: dict[str, frozenset[str]] = {}
    declared: dict[str, tuple[Expression | None, Expression | None]] = {}
    for name, vdef in spec.variables.items():
        context = f"Variable '{name}'"
        where = mask_of(resolve_condition_text(vdef.where, ns, context, errors, vdef.dims))
        reads[name] = frozenset() if where is None else where.names_read & spec.variables.keys()
        declared[name] = (
            _bound(vdef.bounds.lower, ns, f'{context} bounds.lower', errors),
            _bound(vdef.bounds.upper, ns, f'{context} bounds.upper', errors),
        )
        lower_bound, upper_bound = (Constant(0.0), Constant(1.0)) if vdef.domain == 'binary' else declared[name]
        variables[name] = Variable(
            vdef.dims,
            where=where,
            lower=lower_bound,
            upper=upper_bound,
            domain=vdef.domain,
            missing=vdef.missing,
            description=vdef.description,
        )
    if (refusal := where_cycle(reads)) is not None:
        errors.append(refusal)
    return variables, declared


def _constraints(spec: Spec, ns: Namespace, errors: list[str]) -> dict[str, Constraint]:
    constraints: dict[str, Constraint] = {}
    for name, cdef in spec.constraints.items():
        context = f"Constraint '{name}'"
        where = resolve_condition_text(cdef.where, ns, context, errors, frame=cdef.dims)
        if (sides := resolve_constraint_text(cdef.expression, ns, context, errors, cdef.dims)) is not None:
            lhs, sense, rhs = sides
            mask = mask_of(where)
            errors.extend(_unreached_branch_refusals(context, mask, (lhs, rhs)))
            constraints[name] = Constraint(cdef.dims, lhs, sense, rhs, mask, description=cdef.description)
    return constraints


def _curves(
    spec: Spec, variables: Mapping[str, Variable], ns: Namespace, errors: list[str]
) -> dict[str, tuple[tuple[Expression, ...], dict[str, JoinColumns], Mask | None, Gate | None]]:
    """Each ``piecewise:`` entry's links, walks, mask and gate, where every one of them resolves."""
    curves = {}
    for name, pdef in spec.piecewise.items():
        links = resolve_links(name, pdef, ns, errors)
        walks = resolve_walks(name, pdef, ns, errors)
        context = f"piecewise '{name}' where"
        where = mask_of(resolve_condition_text(pdef.where, ns, context, errors, frame=(*pdef.dims, pdef.along)))
        gate = None
        if pdef.activity is not None and (gate := resolve_gate(name, pdef, variables, ns, errors)) is None:
            continue
        if links is None or walks is None:
            continue
        if pdef.method == 'lp' and (refusal := lp_domain_refusal(name, pdef, links)) is not None:
            errors.append(refusal)
        curves[name] = (links, walks, where, gate)
    return curves


def _terms(entries: Iterable[str], spec: Spec, ns: Namespace, errors: list[str]) -> list[ExpressionReference]:
    """Every entry with ``adds_to:`` that loads as a term, with a refusal for each other.

    A term that reads its own sum, directly or through other terms, would
    define that sum by itself.
    """
    resolved = {
        name: (target, entry)
        for name in entries
        if (target := spec.expressions[name].adds_to) is not None
        and (entry := _term(name, target, spec, ns, errors)) is not None
    }
    sums: dict[str, list[ExpressionReference]] = {}
    for target, entry in resolved.values():
        sums.setdefault(target, []).append(entry)
    reads = {target: variables_of(*entries) for target, entries in sums.items()}
    terms = []
    for name, (target, entry) in resolved.items():
        path = read_path({**reads, name: variables_of(entry)}, name, target)
        if path is None:
            terms.append(entry)
            continue
        through = path[1:-1]
        via = f', through {" -> ".join(repr(sum_) for sum_ in through)}' if through else ''
        errors.append(
            f"Named expression '{name}': it reads {target!r}, the sum it adds to{via}, so the sum would define "
            f'itself. Write the term from names this file declares, and not from {target!r}.'
        )
    return terms


def _term(name: str, target: str, spec: Spec, ns: Namespace, errors: list[str]) -> ExpressionReference | None:
    """Named expression *name* as the term it writes into a given expression of its file, or ``None``.

    A term lands only on a name its own file reads, so a misspelt target is
    refused where it was written.
    """
    context = f"Named expression '{name}'"
    if target in spec.expressions:
        errors.append(
            f'{context}: it adds to {target!r}, which this file defines. Write the term into the body of '
            f"{target!r}, or read {target!r} under 'given: expressions:' and add its body as a term."
        )
        return None
    if target not in spec.given.expressions:
        errors.append(
            f"{context}: it adds to {target!r}, which this file does not read under 'given: expressions:'. "
            f'Declare {target!r} there with its dimensions, or fix the spelling. '
            f'{did_you_mean(target, spec.given.expressions)}'
        )
        return None
    entry = resolve_expression_text(name, ns, context, errors, ceiling=2)
    if entry is None:
        return None
    assert isinstance(entry, ExpressionReference), 'a term is a name, and a name resolves to the entry it names'
    return entry


def read_path(reads: Mapping[str, frozenset[str]], start: str, end: str) -> list[str] | None:
    """The names from *start* to *end* along what each name reads, both ends included, or ``None`` where none leads there."""
    trail = {start: [start]}
    frontier = [start]
    while frontier:
        at = frontier.pop()
        for step in sorted(reads.get(at, ())):
            if step == end:
                return [*trail[at], end]
            if step not in trail:
                trail[step] = [*trail[at], step]
                frontier.append(step)
    return None


def _zero_divisor_refusals(
    spec: Spec,
    variables: Mapping[str, Variable],
    entries: Mapping[str, ExpressionReference],
    constraints: Mapping[str, Constraint],
    objective: Objective | None,
    curves: Mapping[str, tuple[Expression, ...]],
) -> list[str]:
    """[`zero_divisor_refusals`][mathspec._degree.zero_divisor_refusals] over every expression the file declares.

    Only a variable absent outside its mask spares a divisor, so this runs
    once every variable mask is resolved.
    """
    guards = {name: spared_by(v.where) for name, v in variables.items() if v.missing == 'absent'}
    found: list[str] = []
    for name, entry in entries.items():
        found += zero_divisor_refusals(entry.body, f"Named expression '{name}'", spec.parameters, guards)
    for name, c in constraints.items():
        for side in (c.lhs, c.rhs):
            found += zero_divisor_refusals(side, f"Constraint '{name}'", spec.parameters, guards, c.where)
    if objective is not None:
        found += zero_divisor_refusals(objective.expression, 'The objective', spec.parameters, guards)
    for name, links in curves.items():
        for link in links:
            found += zero_divisor_refusals(link, f"piecewise '{name}'", spec.parameters, guards)
    return list(dict.fromkeys(found))


def _bound(value: float | str | None, ns: Namespace, context: str, errors: list[str]) -> Expression | None:
    """A bound as the program holds it: a number, or the parameter or the lookup of one that the text names."""
    if value is None:
        return None
    if isinstance(value, str):
        return resolve_expression_text(value, ns, context, errors, ceiling=None)
    return Constant(value)


def _parameter_masks(spec: Spec, ns: Namespace, errors: list[str]) -> dict[str, Mask | None]:
    """Each parameter's ``where:`` typed, a refusal appended for each mask that reads what it may not.

    A tool evaluates a parameter's mask from the data alone, so it reads no
    variable and no masked parameter.
    """
    masked = {name for name, pdef in spec.parameters.items() if pdef.where is not None}
    masks: dict[str, Mask | None] = {}
    for pname in sorted(masked):
        context = f"Parameter '{pname}'"
        declared = spec.parameters[pname]
        mask = masks[pname] = mask_of(resolve_condition_text(declared.where, ns, context, errors, frame=declared.dims))
        if mask is None:
            continue
        errors.extend(
            f"{context}: its `where:` contains variable '{v}', and a tool evaluates the `where:` of a parameter "
            f'from the data alone, before any variable has a value. Test a parameter or a mapping instead.'
            for v in sorted(mask.names_read & {*spec.variables, *spec.given.variables})
        )
        errors.extend(
            f"{context}: its `where:` contains '{pname}' itself, and a tool evaluates that `where:` before it "
            f"reads '{pname}'. Test a mapping or another parameter."
            if read == pname
            else f"{context}: its `where:` contains '{read}', which has a `where:` of its own. Test the "
            f"condition in the `where:` of '{read}', or a mapping."
            for read in sorted(mask.names_read & masked)
        )
    return masks


def _assumption(name: str, entry: AssumptionSpec, ns: Namespace, errors: list[str]) -> Assumption | None:
    """One ``assumptions:`` entry typed, or ``None`` once anything in it failed.

    A condition the connectives decide is refused, and so is a variable: an
    assumption is about the data.
    """
    context = f"Assumption '{name}'"
    found = len(errors)
    holds, where = _assumed(entry, ns, context, errors)
    if isinstance(holds, Constant):
        errors.append(
            f'{context}: the condition {entry.holds!r} folds to true, so it assumes nothing of the data. '
            f'Delete it, or name a parameter it constrains.'
            if holds.value
            else f'{context}: the condition {entry.holds!r} folds to false, so it holds on no data at all. '
            f'Delete it, or write the condition the data can satisfy.'
        )
    if isinstance(where, Constant):
        errors.append(
            f'{context}: the `where:` condition {entry.where!r} folds to true, so it narrows nothing. Delete the '
            f'`where:`.'
            if where.value
            else f'{context}: the `where:` condition {entry.where!r} folds to false, so the assumption is checked '
            f'on no row. Delete the entry, or write a `where:` condition the data can satisfy.'
        )
    for mask, key in ((holds, 'holds'), (where, 'where')):
        if mask is None or isinstance(mask, Constant):
            continue
        errors.extend(
            f"{context}: variable '{variable}' appears in '{key}:', and an assumption checks only data. "
            f'Name a parameter, or state the rule as a constraint.'
            for variable in _existence_tested(mask)
        )
    if len(errors) > found:
        return None
    assert holds is not None, 'a condition that read to nothing appended an error'
    return Assumption(Mask(holds), mask_of(where), entry.description)


def _existence_tested(condition: Expression) -> list[str]:
    """The variables whose existence *condition* tests, through a named condition, in the order it tests them."""
    return [
        atom.operand.name
        for atom in _atoms(condition)
        if isinstance(atom, Defined) and isinstance(atom.operand, VariableReference)
    ]


def _assumed(
    entry: AssumptionSpec, ns: Namespace, context: str, errors: list[str]
) -> tuple[Expression | None, Expression | None]:
    """The ``holds:`` and ``where:`` of *entry*, read in the frame of the dims they read, since it declares none.

    Read again in that frame only where they read a dimension with members,
    whose view the frame decides.
    """
    tried: list[str] = []
    holds = resolve_condition_text(entry.holds, ns, context, tried)
    where = resolve_condition_text(entry.where, ns, f'{context}, where', tried)
    reads = [read for read in (holds, where) if read is not None]
    dimensions = ns.spec.dimensions
    if tried or not any(dimensions[name].members for read in reads for name in _names(read) & dimensions.keys()):
        errors.extend(tried)
        return holds, where
    frame = frozenset(dim for read in reads for dim in read.dims)
    return (
        resolve_condition_text(entry.holds, ns, context, errors, frame=frame),
        resolve_condition_text(entry.where, ns, f'{context}, where', errors, frame=frame),
    )


def _missing(missing: ParameterReading | MissingBySpec) -> ParameterMissing:
    """The program's ``missing``: a [`MissingBySpec`][mathspec.spec.MissingBySpec] sealed into a [`MissingBy`][mathspec.program.MissingBy]."""
    if isinstance(missing, MissingBySpec):
        by = columns_of(missing.by)
        assert by is not None and len(by.columns) == 1, 'reference_errors refuses any other by:'
        return MissingBy(by.table, by.columns[0], missing.fill, missing.otherwise)
    return missing


# ---------------------------------------------------------------------------
# a where: OR that an at() spread turns into an inner join
# ---------------------------------------------------------------------------


def _unreached_branch_refusals(context: str, mask: Mask | None, sides: Iterable[Expression]) -> list[str]:
    """One refusal for each spread whose tuples a branch of the ``where:`` OR does not test, beside another's.

    An ``at`` spread with no ``missing=`` is absent where its dimension lists no
    tuple, so a branch testing another dimension's tuples admits rows absent
    whatever the data. Only an OR at the root is read.
    """
    if mask is None or not isinstance(mask.root, Or):
        return []
    sides = tuple(sides)
    spreads = {join.columns.name: join for side in sides for join in _carried(side)}
    divided = {join.columns.name for side in sides for join in _divided(side)}
    tested = [
        {
            atom.operand.column.table
            for atom in _flat_operands(branch, And)
            if isinstance(atom, Defined) and isinstance(atom.operand, Label) and atom.operand.column is not None
        }
        for branch in _flat_operands(mask.root, Or)
    ]
    return [
        _branch_refusal(context, join, divided=name in divided)
        for name, join in sorted(spreads.items())
        if any(t and name not in t for t in tested)
    ]


def _branch_refusal(context: str, join: Join, *, divided: bool) -> str:
    """The refusal for a branch that does not test the tuples *join* spreads over."""
    test = f'{join.columns.name}[{", ".join(sorted(join.columns.grouped))}]'
    rewrite = (
        f"Test '{test}' in every branch."
        if divided
        else f"Keep those rows at 0 with {spelled(replace(join, fill=0.0))}, or test '{test}' in every branch."
    )
    return (
        f"{context}: where: is an OR, and a branch of it does not test '{test}', where {spelled(join)} is absent "
        f'and the row with it. That branch adds no row there. {rewrite}'
    )


def _carried(e: Expression) -> list[Join]:
    """The unfilled spreads whose absence reaches the row of *e*: only arithmetic carries it there."""
    if isinstance(e, Join):
        return [e] if e.columns.spreads and e.fill is None else []
    if isinstance(e, Add | Multiply | Divide | Power | Negate | ExpressionReference):
        return [join for child in children(e) for join in _carried(child)]
    return []


def _divided(e: Expression) -> list[Join]:
    """The spreads of *e* carried into a divisor, where ``missing=0`` is refused."""
    if isinstance(e, Divide):
        return _carried(e.divisor) + _divided(e.numerator)
    if isinstance(e, Add | Multiply | Power | Negate | ExpressionReference):
        return [join for child in children(e) for join in _divided(child)]
    return []


def _flat_operands(c: Expression, kind: type[And | Or]) -> list[Expression]:
    """The operands of a chain of *kind*, at any nesting."""
    if isinstance(c, kind):
        return _flat_operands(c.left, kind) + _flat_operands(c.right, kind)
    return [c]

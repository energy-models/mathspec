<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Changelog

Each pull request adds its line under `## Upcoming version`. A release pull
request renames that heading to the version and the day, such as
`## 0.1.0 (2026-10-01)`, and edits the section into the release notes. Merging
it releases that version ([RELEASING.md](https://github.com/energy-models/mathspec/blob/main/RELEASING.md)).

## Upcoming version

- refactor(program)!: a condition is a boolean expression ([#1166](https://github.com/energy-models/mathspec/pull/1166))
  - `Expression` holds every node. `Comparison`, `Defined`, `Label`, `Position` and `Count` replace
    `BooleanLiteral`, `ParameterDefined`, `VariableDefined`, `ParameterComparison`, `ExpressionComparison`,
    `DimensionComparison`, `DimensionPosition`, `DimensionTableComparison`, `DimensionTablePairComparison`,
    `DimensionTableDefined`, `CountComparison`, `TranslatedCondition`, `JoinedCondition` and `ConditionReference`,
    which are removed with `Condition`, `TypedCondition`, `Connective` and `condition_children`. A boolean
    literal is a `Constant`, a condition read at a neighbour or through a mapping is a `Translate` or a `Join`, and
    a use of a named condition is an `ExpressionReference`.
  - A `+` before a parameter in a condition reads as the parameter, so cases split on `+p > 10` and `p <= 10`
    are told apart rather than refused.
  - A node derives its `dims` from its operands, and only a leaf (`ParameterReference`, `VariableReference`, `Dual`,
    `Label`) takes `dims=`. `Constant`, `Negate`, `Add`, `Multiply`, `Divide`, `Power`, `Sum`, `Join`, `Translate`,
    `WindowSum`, `Cases` and `ExpressionReference` no longer take the `dims=` argument.
  - A node built by hand is checked for the dtype of its operands. `Not`, `And`, `Or`, `Count` and `Mask` refuse
    an operand that is not a condition. `Negate`, `Add`, `Multiply`, `Divide`, `Power`, `Sum`, `WindowSum` and
    `Region` refuse one that is not a number. `Join` and `Translate` take either, and refuse a `fill` on a condition.
    `Defined` refuses anything but a parameter, a variable or a `Label`. `Comparison` refuses a side that depends on
    the value of a variable or a dual, and two sides whose dtypes do not compare.
  - `Atom` is the union of the conditions in `Mask.atoms`, so a type checker can check that a `match` over them is
    complete.
  - `fold` and `conjuncts` ask of any condition what `Mask` folds at construction and what `Mask.conjuncts` answers.
    `Mask` no longer takes `~`, `&` or `|`: build the `Not`, `And` or `Or` and `fold` it. `NamedCondition.condition`
    is the folded condition itself rather than a `Mask`.

## 0.5.0a2 (2026-12-18)

**This alpha will not load every file written for 0.5.0a1 or 0.4.x.**

This second alpha of 0.5.0 replaces relations with mappings. A dimension with members lists the combinations that exist, and a mapping gives each label of a dimension one label of another. The language has no infinite value, every `missing:` defaults to `refused`, and a dimension's labels are never floats. A large spec loads 2.5 times as fast. The language version stays `0`.

### What to change in a spec file

- Replace `relations:` with a dimension with members, for the combinations that exist, and `mappings:`, for one label per label ([#1089](https://github.com/energy-models/mathspec/pull/1089)):

  ```yaml
  # before
  relations:
    gen_bus: { key: generator, values: bus }
    connection: { key: [unit, port], values: bus, missing: absent }
  # after
  dimensions:
    connection: { over: [unit, port], missing: absent }
  mappings:
    generator: { bus: { dim: bus } }
    connection: { bus: { dim: bus } }
  ```

- Read a mapping as `subject[column]`, such as `by=generator[bus]`, and test the tuples of a dimension with members as `D[…]` with every member once, such as `where: "connection[port, unit]"` ([#1089](https://github.com/energy-models/mathspec/pull/1089), [#1090](https://github.com/energy-models/mathspec/pull/1090)).
- Write `missing: absent` on a dimension with members that lists only some combinations. `refused` is now the default ([#1138](https://github.com/energy-models/mathspec/pull/1138)).
- Replace `missing: .inf` and `missing: -.inf` with `missing: absent`, and delete `inf` from expressions. `inf` is now an ordinary name ([#1102](https://github.com/energy-models/mathspec/pull/1102)).
- Give a bare `float` name in a `where:` a `missing: absent` or a value, or compare it, such as `where: "p_max > 0"`. Under `missing: refused` it is true everywhere and is refused ([#1125](https://github.com/energy-models/mathspec/pull/1125)).
- Declare a dimension `int`, `str` or `datetime`, not `float` ([#1156](https://github.com/energy-models/mathspec/pull/1156)).
- Rename a mapping of a dimension that has the name of one of its aliases ([#1124](https://github.com/energy-models/mathspec/pull/1124)).
- In a `where:` OR whose expression spreads a value with `at`, write `missing=0` in the `at`, or test the dimension in every branch ([#1098](https://github.com/energy-models/mathspec/pull/1098)).
- Break a cycle of variables whose `where:` names each other ([#1123](https://github.com/energy-models/mathspec/pull/1123)).
- Write `count` in lower case, only the digits 0 to 9 in a number, and a space or an operator between a number and a name ([#1121](https://github.com/energy-models/mathspec/pull/1121), [#1122](https://github.com/energy-models/mathspec/pull/1122), [#1064](https://github.com/energy-models/mathspec/pull/1064)).
- Rename an entry called `count`, `position`, `and`, `or`, `not`, `true` or `false` ([#1059](https://github.com/energy-models/mathspec/pull/1059), [#1063](https://github.com/energy-models/mathspec/pull/1063)).
- Rename what a set or a curve names in `dual()`, a `where:` or a symbols file: `_seg` is `_segment`, `_carry` is `_segment_ending`, and a set's at-most-one row is `_at_most_one` ([#1144](https://github.com/energy-models/mathspec/pull/1144), [#1152](https://github.com/energy-models/mathspec/pull/1152)).
- In a `type: 2` set over a variable with a `where:`, an element the `where:` leaves out no longer keeps its place: its two neighbours are adjacent. To keep the place, leave the element in and bound it by 0 ([#1144](https://github.com/energy-models/mathspec/pull/1144)).

### What to change in data

- Give a dimension with members its labels or tuples, and each mapping its own source, named `subject.mapping` ([#1089](https://github.com/energy-models/mathspec/pull/1089)).
- Leave out a row whose value is `inf` or `-inf`, under `missing: absent`. A tool refuses an infinite value ([#1102](https://github.com/energy-models/mathspec/pull/1102)).

### What to change in Python code

- In `mathspec.program`, read `Program.dimension_tables` for `Program.relations`, and `DimensionTable` for `Relation`. The `Relation…` condition classes are `DimensionTable…`. `Symbols.table` is gone ([#1089](https://github.com/energy-models/mathspec/pull/1089), [#1099](https://github.com/energy-models/mathspec/pull/1099)).
- Import from `mathspec.errors` and `mathspec.spec` only the names in their `__all__` ([#1110](https://github.com/energy-models/mathspec/pull/1110)).
- Read `program.CountComparison.over` as a sorted tuple, not a string ([#1096](https://github.com/energy-models/mathspec/pull/1096)).
- Expect `Program.dimension_tables` to hold a table for every dimension an alias names, with one column per alias ([#1124](https://github.com/energy-models/mathspec/pull/1124)).
- Install pydantic 2.12 and pyyaml 6.0.1 or later ([#1109](https://github.com/energy-models/mathspec/pull/1109)).

The pull requests in this release:

### Language

- feat(language)!: mappings replace relations ([#1089](https://github.com/energy-models/mathspec/pull/1089))
- feat(language)!: a test of tuples names every member ([#1090](https://github.com/energy-models/mathspec/pull/1090))
- feat(language)!: every missing: defaults to refused ([#1138](https://github.com/energy-models/mathspec/pull/1138))
- feat(language)!: the language has no infinite value ([#1102](https://github.com/energy-models/mathspec/pull/1102))
- feat(language)!: an always-true float name is refused ([#1125](https://github.com/energy-models/mathspec/pull/1125))
- feat(language)!: a dimension's labels are never floats ([#1156](https://github.com/energy-models/mathspec/pull/1156))
- feat(language)!: at renames an alias onto its dimension ([#1124](https://github.com/energy-models/mathspec/pull/1124))
- feat(language)!: count takes a list of dimensions ([#1096](https://github.com/energy-models/mathspec/pull/1096))
- fix(language)!: an OR branch with no rows is refused ([#1098](https://github.com/energy-models/mathspec/pull/1098))
- fix(language)!: a cycle of variable `where:` is refused ([#1123](https://github.com/energy-models/mathspec/pull/1123))
- fix(language)!: COUNT is refused as an unknown operator ([#1121](https://github.com/energy-models/mathspec/pull/1121))
- fix(language)!: only the digits 0 to 9 make a number ([#1122](https://github.com/energy-models/mathspec/pull/1122))
- feat(language): a dimension may alias another's labels ([#1029](https://github.com/energy-models/mathspec/pull/1029))
- feat(language): an alias reads its dimension's mappings ([#1134](https://github.com/energy-models/mathspec/pull/1134))
- feat(language): a dimension lists its members ([#1014](https://github.com/energy-models/mathspec/pull/1014))
- feat(language): at spreads a tuple over its members ([#1025](https://github.com/energy-models/mathspec/pull/1025))
- feat(language): a bound reads a member's parameter ([#1013](https://github.com/energy-models/mathspec/pull/1013))
- feat(language): a case may branch on at(…, by=…) ([#1012](https://github.com/energy-models/mathspec/pull/1012))
- feat(language): a lookup fills where it reads nothing ([#1097](https://github.com/energy-models/mathspec/pull/1097))
- feat(language): a missing row reads per relation label ([#1008](https://github.com/energy-models/mathspec/pull/1008))
- fix(language): at(name) through an absent mapping loads ([#1142](https://github.com/energy-models/mathspec/pull/1142))
- fix(language): a chained by= says to nest two calls ([#1145](https://github.com/energy-models/mathspec/pull/1145))
- fix(language): a shift within D[A] is refused ([#1132](https://github.com/energy-models/mathspec/pull/1132))
- fix(language): a refusal names the digits 0 to 9 ([#1130](https://github.com/energy-models/mathspec/pull/1130))
- fix(language): a cycle refusal names the same cycle ([#1128](https://github.com/energy-models/mathspec/pull/1128))
- fix(language): a word of the language names no entry ([#1059](https://github.com/energy-models/mathspec/pull/1059))
- fix(language): no entry is named count or position ([#1063](https://github.com/energy-models/mathspec/pull/1063))
- fix(language): a number is not written against a name ([#1064](https://github.com/energy-models/mathspec/pull/1064))

### Sets and piecewise curves

- refactor(sos)!: a set's segment binary is _segment ([#1152](https://github.com/energy-models/mathspec/pull/1152))
- fix(sos)!: a left-out element's neighbours are adjacent ([#1144](https://github.com/energy-models/mathspec/pull/1144))
- fix(sos): a set needs a bound at every element ([#1066](https://github.com/energy-models/mathspec/pull/1066))
- fix(piecewise): an lp curve guards by what a row reads ([#1129](https://github.com/energy-models/mathspec/pull/1129))
- fix(piecewise): an lp curve's duals match linopy's ([#1032](https://github.com/energy-models/mathspec/pull/1032))

### Python API

- refactor(api)!: errors and spec export only `__all__` ([#1110](https://github.com/energy-models/mathspec/pull/1110))
- fix: Table is DimensionTable; a refusal fits its entry ([#1099](https://github.com/energy-models/mathspec/pull/1099))
- feat(api): a tool imports is_name from mathspec.spec ([#1086](https://github.com/energy-models/mathspec/pull/1086))
- feat(api): a tool reads the symbols typeset prints ([#1087](https://github.com/energy-models/mathspec/pull/1087))
- fix(api): advice reads a named expression's sum ([#1135](https://github.com/energy-models/mathspec/pull/1135))
- fix(api): separability sees a dimension's members ([#1127](https://github.com/energy-models/mathspec/pull/1127))
- fix: mathspec requires pydantic 2.12 and pyyaml 6.0.1 ([#1109](https://github.com/energy-models/mathspec/pull/1109))

### Performance and internals

- perf(language): a large spec loads 2.5 times as fast ([#1045](https://github.com/energy-models/mathspec/pull/1045))
- perf(language): checking a spec takes 25% less time ([#1083](https://github.com/energy-models/mathspec/pull/1083))
- refactor(language): one grammar reads every string ([#1058](https://github.com/energy-models/mathspec/pull/1058))
- refactor(language): one parser reads every string ([#1060](https://github.com/energy-models/mathspec/pull/1060))
- refactor: no dead code is left from the 0.5.0 rewrites ([#1107](https://github.com/energy-models/mathspec/pull/1107))

### Documentation

- docs: the pages match the 0.5.0 language ([#1108](https://github.com/energy-models/mathspec/pull/1108))
- docs: the reference lists every kind of join ([#1091](https://github.com/energy-models/mathspec/pull/1091))
- docs(language): a tool chooses how its data is laid out ([#1137](https://github.com/energy-models/mathspec/pull/1137))
- docs(language): the grammars come from the parser ([#1050](https://github.com/energy-models/mathspec/pull/1050))
- docs(howto): how to allow at most one option ([#1143](https://github.com/energy-models/mathspec/pull/1143))

### PyPSA example

- docs(examples): pypsa loads an infinite line reactance ([#1140](https://github.com/energy-models/mathspec/pull/1140))

## 0.5.0a1 (2026-11-20)

**This alpha will not load every file written for 0.4.x.**

This alpha of 0.5.0 gives datarecord a release to depend on. A missing row now reads as the value that `missing:` writes, and `missing: neutral` is gone. A piecewise entry names its keys and its links in a new way. A loaded spec is sorted and read-only. The language version stays `0`.

### What to change in a spec file

- Replace `missing: neutral` with the value a missing row reads as, such as `0` or `false` ([#894](https://github.com/energy-models/mathspec/pull/894)).
- Give a variable that sets `missing:` a `where:`, or delete its `missing:` ([#894](https://github.com/energy-models/mathspec/pull/894)).
- Guard a divisor that a `missing: 0` row or an `edge=0` shift can make 0, with a `where:` or a case, or write `edge='wrap'` ([#894](https://github.com/energy-models/mathspec/pull/894), [#942](https://github.com/energy-models/mathspec/pull/942)).
- In a `piecewise:` entry, rename `over:` to `along:`, add `dims:`, replace `points:` with `where:`, and give each link a name ([#630](https://github.com/energy-models/mathspec/pull/630)):

  ```yaml
  piecewise:
    cost_curve:
      along: bp
      dims: [snapshot, generator]
      where: on_curve
      links:
        p: [p, p_bp]
        cost: [cost, cost_bp, ">="]
  ```

- In a patch over a dimension or a relation of its base, change only `description`, a dimension's `ordered` and a relation's `missing`. Every other field the patch writes must match the base ([#924](https://github.com/energy-models/mathspec/pull/924)).

### What to change in Python code

- Change a spec with `override(spec, [patch])`. A section is a read-only `Frozen` mapping, a list is a tuple, and no field can be set ([#924](https://github.com/energy-models/mathspec/pull/924)).
- In `mathspec.program`, rename `Sealed` to `Frozen`. Read `Mask.dims` as a sorted tuple, not a `frozenset`. Read `Relation.columns` with the key first, each side sorted by role ([#924](https://github.com/energy-models/mathspec/pull/924)).
- Expect every `dims` and `frame` to be sorted by name, which changes the layout of a result ([#924](https://github.com/energy-models/mathspec/pull/924)).
- Expect `to_yaml()` to write only the fields the file wrote, plus `version:`. It prints each `where:`, `when:`, `condition:` and `holds:` from its parsed tree, and a numeric `missing:` as a float ([#924](https://github.com/energy-models/mathspec/pull/924)).
- Replace `program.Missing` and `program.MissingReading` with `program.ParameterMissing` ([#894](https://github.com/energy-models/mathspec/pull/894)).
- Read `program.Piecewise.activity` as a `program.Gate`, not a name ([#784](https://github.com/energy-models/mathspec/pull/784)).

The pull requests in this release:

### Language

- feat(language)!: a missing row takes the value that `missing:` sets, and mathspec refuses `missing: neutral` ([#894](https://github.com/energy-models/mathspec/pull/894))
- feat(language)!: piecewise links are named and may walk ([#630](https://github.com/energy-models/mathspec/pull/630))
- feat(language)!: a piecewise gate may walk a relation ([#784](https://github.com/energy-models/mathspec/pull/784))
- feat: an incremental curve takes an integer gate ([#987](https://github.com/energy-models/mathspec/pull/987))
- feat(language): a parameter may declare the coordinates it has with `where:`, and outside them it is absent ([#945](https://github.com/energy-models/mathspec/pull/945))
- feat(language): a dimension may list the labels it allows, and a condition that names another label fails at load ([#915](https://github.com/energy-models/mathspec/pull/915))
- fix(language): under `missing: 0`, a divisor that a `where:`, a case or an absent variable guards loads, and so does a variable number outside its bounds ([#942](https://github.com/energy-models/mathspec/pull/942))
- fix(language): the case check tells two pairs of columns of one relation apart ([#951](https://github.com/energy-models/mathspec/pull/951))
- fix(language): the case check reads a comparison on a relation as false where the relation has no row ([#949](https://github.com/energy-models/mathspec/pull/949))
- fix(sos): a late-starting curve is no longer its hull ([#994](https://github.com/energy-models/mathspec/pull/994))

### Python API and composition

- feat(spec)!: a loaded spec is sorted and read-only ([#924](https://github.com/energy-models/mathspec/pull/924))
- feat(composition): rename gives a spec other names ([#1002](https://github.com/energy-models/mathspec/pull/1002))
- fix(api): the API pages describe every public attribute of a spec and a program ([#978](https://github.com/energy-models/mathspec/pull/978))

### Documentation

- docs: rewritten with updated language and structure to more closely follow best practice set out by [Diátaxis](https://diataxis.fr/), the [Google developer documentation style guide](https://developers.google.com/style), and others ([#968](https://github.com/energy-models/mathspec/pull/968))
- docs: added figures throughout docs to support descriptions of operations applied with the math language ([#970](https://github.com/energy-models/mathspec/pull/970))
- docs(attribution): add background page to describe how mathspec came to be ([#972](https://github.com/energy-models/mathspec/pull/972))
- docs(attribution): the README credits each contributor in an all-contributors table, linking work on the YAML math in Calliope and lpspec from before mathspec began ([#955](https://github.com/energy-models/mathspec/pull/955), [#956](https://github.com/energy-models/mathspec/pull/956) to [#965](https://github.com/energy-models/mathspec/pull/965), [#966](https://github.com/energy-models/mathspec/pull/966), [#967](https://github.com/energy-models/mathspec/pull/967))
- docs: a SQL reader can read a spec as queries ([#856](https://github.com/energy-models/mathspec/pull/856))
- docs(language): a comparison on a relation is false where the relation has no row, whatever its operator ([#947](https://github.com/energy-models/mathspec/pull/947))
- docs(language): the relations page shows a variable masked by a bare relation, so it exists only at the pairs the relation lists ([#946](https://github.com/energy-models/mathspec/pull/946))

### Examples

- docs(examples): TIMES examples and a sparse-set example ([#1021](https://github.com/energy-models/mathspec/pull/1021))
- docs(examples): units connect to buses through numbered ports that one relation lists, and only the output ports have an efficiency ([#948](https://github.com/energy-models/mathspec/pull/948))
- docs(pypsa): the example page shows one fragment ([#1010](https://github.com/energy-models/mathspec/pull/1010))
- docs(pypsa): the file states the rows PyPSA builds ([#998](https://github.com/energy-models/mathspec/pull/998))
- docs(pypsa): component cites point at PyPSA 3625c816 ([#997](https://github.com/energy-models/mathspec/pull/997))
- docs(pypsa): the reference pins PyPSA at 3625c816 ([#996](https://github.com/energy-models/mathspec/pull/996))
- docs(pypsa): the file states a piecewise marginal cost ([#988](https://github.com/energy-models/mathspec/pull/988))
- docs(pypsa): the reference pins PyPSA at 72a12418 ([#986](https://github.com/energy-models/mathspec/pull/986))
- docs(pypsa): the PyPSA reference targets master at 061974e3, where a Store charges, spills and is rated like a StorageUnit, and the spec states energy limits on every dispatching component, a Store's cycle limit and flow-based market coupling ([#977](https://github.com/energy-models/mathspec/pull/977))
- docs(pypsa): the PyPSA reference targets master at d21e028, where starts and stops take the period weight and the commitment rows start at the first snapshot ([#976](https://github.com/energy-models/mathspec/pull/976))
- docs(pypsa): a PyPSA schedule, weight or limit that the data leaves out is absent rather than zero, and a committable extendable unit is assumed to have its big-M ([#912](https://github.com/energy-models/mathspec/pull/912))

## 0.4.0 (2026-10-21)

**This release will not load most files written for 0.3.x.**

This release makes the words for conditions and masks clearer. A file now names its conditions under `conditions:` instead of `masks:`. A condition is a true-or-false expression, such as `capacity > 0`. To mask means what a `where:` does with a condition: it keeps the coordinates where the condition is true, and drops the others. An assumption's `holds:` reads a condition too, but it only checks the data and masks nothing. So a named condition is not always a mask, and the section is now called `conditions:`.

This release also makes most modules of mathspec private, so the public API is smaller. The language version stays `0`.

### What to change in a spec file

- Rename `masks:` to `conditions:`, also under `given:`, and `where:` to `condition:` inside each entry ([#907](https://github.com/energy-models/mathspec/pull/907)).

  ```yaml
  conditions:
    stands:
      condition: build_year <= period_year AND period_year < build_year + lifetime
  ```

- Remove from a named expression's `dims:` each dimension that its expression is not indexed over ([#898](https://github.com/energy-models/mathspec/pull/898)).
- Replace `<`, `<=`, `>` or `>=` on a `str` or `bool` value with `==` or `!=`, with `position()` on an ordered dimension, or with the bare name of a `bool` parameter ([#931](https://github.com/energy-models/mathspec/pull/931)).
- Replace `canonical --check` and `canonical --write` with `python -m mathspec diff a.yaml b.yaml` ([#874](https://github.com/energy-models/mathspec/pull/874)).
- Expect dimension lists in name order, also in typeset output ([#911](https://github.com/energy-models/mathspec/pull/911), [#899](https://github.com/energy-models/mathspec/pull/899)).
- Expect `to_yaml()` to write a short list or mapping of names on one line ([#871](https://github.com/energy-models/mathspec/pull/871)).

### What to change in Python code

- Import only from `mathspec`, `mathspec.spec`, `mathspec.program` and `mathspec.errors` ([#878](https://github.com/energy-models/mathspec/pull/878)).
- In `mathspec.spec`, rename `VariableBlock` to `VariableSpec`, `MaskBlock` to `ConditionSpec`, and every other class in the same way. Rename `typeset_declaration` to `typeset_line` ([#855](https://github.com/energy-models/mathspec/pull/855), [#907](https://github.com/energy-models/mathspec/pull/907)).
- In `mathspec.program`, rename the reference nodes before you remove the `Declaration` suffixes. Four names now mean something else, and old code that uses them raises no error ([#855](https://github.com/energy-models/mathspec/pull/855), [#907](https://github.com/energy-models/mathspec/pull/907)):

  | 0.3.x | 0.4.0 |
  | --- | --- |
  | `Parameter`, `Variable`, `NamedExpression`, `NamedMask` (the reference nodes) | `ParameterReference`, `VariableReference`, `ExpressionReference`, `ConditionReference` |
  | `ParameterDeclaration`, `VariableDeclaration`, `ExpressionDeclaration`, `MaskDeclaration` | `Parameter`, `Variable`, `NamedExpression`, `NamedCondition` |
  | `ConstraintDeclaration` and every other `*Declaration` | `Constraint`, without the suffix |

- In `mathspec.program`, replace `Predicate` with `Condition` in every class name, but rename `PredicateOperator` to `ComparisonOperator`. Also rename ([#904](https://github.com/energy-models/mathspec/pull/904), [#907](https://github.com/energy-models/mathspec/pull/907)):
  - `CountComparison.predicate` to `.condition`
  - `Assumption.predicate` to `.holds`
  - `MaskDeclaration.where` to `NamedCondition.condition`
  - `where_children()` to `condition_children()`
  - `.masks` to `.conditions` on `Spec`, `GivenSpec`, `Program` and `GivenTargets`
- Pass `dims` to an expression node that you build by hand, and read `node.dims` instead of `dims_of` ([#899](https://github.com/energy-models/mathspec/pull/899)).
- Catch `DimensionError` instead of `SchemaError` for a dimension fault inside `sum(...)` or `at(...)` ([#899](https://github.com/energy-models/mathspec/pull/899)).
- Change links to the reference page `declarations/` to `parameters-variables-constraints/` ([#855](https://github.com/energy-models/mathspec/pull/855)).

The pull requests in this release:

### Language

- refactor(language)!: a file names its conditions under `conditions:` instead of `masks:` ([#907](https://github.com/energy-models/mathspec/pull/907))
- fix(language)!: the loader refuses a named expression whose `dims:` names a dimension that its expression is not indexed over ([#898](https://github.com/energy-models/mathspec/pull/898))
- fix(language): two files that list their dimensions in different orders load to the same program, because the loader sorts dimension lists by name ([#911](https://github.com/energy-models/mathspec/pull/911))
- fix(language)!: the loader refuses a condition that uses `<`, `<=`, `>` or `>=` on a `str` or `bool` value ([#931](https://github.com/energy-models/mathspec/pull/931))
- fix(language): the loader refuses a case-when whose cases test different columns of one relation, when one row can meet both cases ([#934](https://github.com/energy-models/mathspec/pull/934))
- fix(language): when a patch changes a dimension, the error says that a field the patch leaves out takes its default value ([#857](https://github.com/energy-models/mathspec/pull/857))

### Python API

- refactor(api)!: every module except `spec`, `program` and `errors` is private, and its name starts with an underscore ([#878](https://github.com/energy-models/mathspec/pull/878))
- refactor(api)!: the name of a class in `mathspec.spec` ends in `Spec`, a class in `mathspec.program` takes the name of what it declares, and the docs call one named item an entry ([#855](https://github.com/energy-models/mathspec/pull/855))
- refactor(api)!: the docs, the error messages and the classes in `mathspec.program` call a true-or-false expression a condition instead of a predicate ([#904](https://github.com/energy-models/mathspec/pull/904))
- feat(program)!: each expression node in the program lists the dimensions it is indexed over ([#899](https://github.com/energy-models/mathspec/pull/899))

### Writing, comparing and composing specs

- feat(spec)!: `to_yaml()` writes a short list or mapping of names on one line ([#871](https://github.com/energy-models/mathspec/pull/871))
- feat(cli)!: `python -m mathspec diff` compares two specs in their canonical form, and `canonical` no longer checks or rewrites a file ([#874](https://github.com/energy-models/mathspec/pull/874))
- fix(composition): a fragment that `override` returns merges in the same way as the file it came from ([#900](https://github.com/energy-models/mathspec/pull/900))

### Typesetting

- feat(typesetting): the legend lists its notation in a table instead of in paragraphs ([#870](https://github.com/energy-models/mathspec/pull/870))

### Documentation

- docs: the composition guide shows how to add a term to a merged spec, or remove one ([#901](https://github.com/energy-models/mathspec/pull/901))
- docs: the changelog is now under Reference instead of About ([#895](https://github.com/energy-models/mathspec/pull/895))

### PyPSA example

- docs(pypsa): an extendable unit has a capacity to choose only where its active flag is set, as in PyPSA ([#886](https://github.com/energy-models/mathspec/pull/886))

## 0.3.0 (2026-10-15)

The syntax and implementation for relations was changed to a join and sum logic with a new syntax `zone_of[zone]`. A file can now say what a missing row means with `missing:` and refuses missing data by default for both parameters and relations. A new `masks:` spec is introduced for reusable predicates. Dimensions get an `ordered: true` key if their order is meaningful for the model, and order-sensitive operations are refused on unordered dimensions. This release breaks files and imports that 0.2.1 loads as well as the program api. The
language version stays `0`.

- A missing row of a parameter, or of a relation, is refused by default. A relation needs a row for every combination of its key's dimensions, so a sparse bare relation declares `missing: absent`. Opt in to allowing sparse data and define their meaning with the new `missing:` key. 0.2.1 read a missing parameter row as neutral, and `missing: neutral` keeps that reading. A variable's `absence: undefined` and `absence: zero` are now `missing: absent` and `missing: neutral`
  ([#810](https://github.com/energy-models/mathspec/pull/810), [#879](https://github.com/energy-models/mathspec/pull/879)).
- A dimension that `shift`, `sum_back`, `position()`, a curve or a type-2 set
  steps along needs `ordered: true` ([#793](https://github.com/energy-models/mathspec/pull/793)).
- `at(price, by=zone_of[zone])` replaces
  `at(price, by=zone_of, over=zone, into=generator)` ([#664](https://github.com/energy-models/mathspec/pull/664)).
- A spec written back out puts its sections in a new order, so
  `canonical --check` fails on a 0.2.1 file until you rewrite it
  ([#848](https://github.com/energy-models/mathspec/pull/848)).
- `Spec` imports from `mathspec.spec`, `Advice` from `mathspec.program`, and
  the errors from `mathspec.errors`. In `mathspec.program`, `Named` is now
  `NamedExpression` ([#837](https://github.com/energy-models/mathspec/pull/837), [#822](https://github.com/energy-models/mathspec/pull/822)).

The pull requests in this release:

### Language

- feat(language)!: a call names the columns of a relation as relation[column], and a sum through a relation is a sum over the axes its join opens ([#664](https://github.com/energy-models/mathspec/pull/664))
- feat(language): a where predicate is named once under `masks:`, and another file reads it under `given: masks:` ([#821](https://github.com/energy-models/mathspec/pull/821))
- feat(language)!: `missing:` says what a missing row means, a table short of a row is refused unless the file says otherwise, and a variable's `absence:` is now `missing:` ([#810](https://github.com/energy-models/mathspec/pull/810))
- feat(language)!: a bare relation takes `missing:` too, and needs a row for every key combination unless it declares `missing: absent` ([#879](https://github.com/energy-models/mathspec/pull/879))
- feat(language)!: a construct that reads the order of a dimension needs the dimension declared ordered ([#793](https://github.com/energy-models/mathspec/pull/793))
- feat!: a spec written back out and its typeset document follow one section order, with the given block first ([#818](https://github.com/energy-models/mathspec/pull/818), [#848](https://github.com/energy-models/mathspec/pull/848))

### Python API

- refactor(api)!: the top level holds what you call, and spec, program and errors hold what you get back or catch ([#837](https://github.com/energy-models/mathspec/pull/837))
- refactor(program)!: the node a use of a named expression stands as is `NamedExpression`, beside `NamedMask`, and `Named` is gone ([#822](https://github.com/energy-models/mathspec/pull/822))

### Documentation

- docs: every spec in the docs and examples opens with its given block ([#813](https://github.com/energy-models/mathspec/pull/813))
- docs: limits.md names that a count compares only against a whole-number literal ([#851](https://github.com/energy-models/mathspec/pull/851))
- docs: Update prose in docs using an updated Claude Skill file, to improve readability ([#840](https://github.com/energy-models/mathspec/pull/840))

### PyPSA example

- docs(pypsa): a delayed port under uneven snapshot weights is refused, where PyPSA counts weighted time ([#852](https://github.com/energy-models/mathspec/pull/852))
- docs(pypsa): storage that retires before the last counted snapshot closes a global limit at its last active level ([#850](https://github.com/energy-models/mathspec/pull/850))
- docs(pypsa): a risk preference with weight zero builds the CVaR variables and refuses quadratic costs, as in PyPSA ([#849](https://github.com/energy-models/mathspec/pull/849))
- docs(pypsa): the pypsa reference targets master at 51986084, where the eight rungs that diverged now match ([#844](https://github.com/energy-models/mathspec/pull/844))
- docs(pypsa): the linearized unit commitment is a patch over pypsa.yaml, and relaxes a committable link and process too ([#835](https://github.com/energy-models/mathspec/pull/835))
- docs(pypsa): the outage factors of a security-constrained run come from each investment period's own branches ([#834](https://github.com/energy-models/mathspec/pull/834))
- docs(pypsa): the pypsa spec names its repeated row conditions as masks, and its topic files read them under `given: masks:` ([#825](https://github.com/energy-models/mathspec/pull/825))
- docs(pypsa): a committable unit built in a later period starts from off, and the big M follows pypsa for an infinite build cap ([#817](https://github.com/energy-models/mathspec/pull/817))
- docs(pypsa): the pypsa page lists six more refusals and eight data-prep steps, and a capital cost says where fom_cost and overnight_cost enter ([#816](https://github.com/energy-models/mathspec/pull/816))
- docs(pypsa): a line, a transformer, a storage unit and a store may be built in whole modules, and a unit that is not active counts no modules ([#815](https://github.com/energy-models/mathspec/pull/815))
- docs(pypsa): the cycle rows read each investment period's own cycle basis ([#814](https://github.com/energy-models/mathspec/pull/814))
- docs(pypsa): a line or transformer limits its voltage angle difference, as in pypsa master ([#808](https://github.com/energy-models/mathspec/pull/808))
- docs(pypsa): a start-up or shut-down cost may change from snapshot to snapshot, as in pypsa master ([#807](https://github.com/energy-models/mathspec/pull/807))
- docs(pypsa): the pypsa line references point at pypsa master ([#806](https://github.com/energy-models/mathspec/pull/806))
- docs(pypsa): a fixed modular committable unit gets only its per-module commitment rows, as in pypsa master ([#787](https://github.com/energy-models/mathspec/pull/787))
- docs(pypsa): the pypsa references are recorded against pypsa master ([#786](https://github.com/energy-models/mathspec/pull/786))

## 0.2.1 (2026-10-01)

A spec can now be written as several files. [`merge`](https://mathspec.readthedocs.io/en/latest/howto/compose/)
composes **fragments**, each a spec that owns part of the math and reads what
another file declares under `given:`. [`override`](https://mathspec.readthedocs.io/en/latest/howto/compose/#a-base-and-its-patches)
lays **patches** over a base, each changing part of it. A named expression adds
itself as a term to a sum with `adds_to:`, and one fragment sets the objective.
**Every fragment typesets on its own**, in LaTeX, Typst and Markdown, and gets
advice before any merge: what it reads from another file prints in its legend,
so one component's math can be reviewed without the rest of the model.
[PyPSA in 24 files](https://mathspec.readthedocs.io/en/latest/examples/pypsa/)
is the PyPSA spec composed this way, and merges back to the one file.

Nothing a 0.2.0 file or call does stops working. Two rules of the language
are now stated exactly. A consumer that attaches data refuses a null or NaN
parameter value: a coordinate with no value has no row, and `inf` and `-inf`
are values ([#788](https://github.com/energy-models/mathspec/pull/788)). And
`dual(c)` is the rate at which the optimal objective rises with the right side
of `c`, for every comparator and under either sense, which is what engines
return ([#751](https://github.com/energy-models/mathspec/pull/751)).

The pull requests in this release:

### Composition

- feat(language): a spec is composed from files that each state part of it, and patched with files that each change part of it ([#732](https://github.com/energy-models/mathspec/pull/732))
- feat(language): a term names the sum it adds to with `adds_to:`, a `given: expressions:` entry of its own file, and a sum another file defines takes terms too ([#763](https://github.com/energy-models/mathspec/pull/763))
- feat(language): merge refuses a second objective, and a composed objective reads a sum that each file adds its part to ([#763](https://github.com/energy-models/mathspec/pull/763))
- fix(language): merge and override take a list of files, and its order is the order of the terms and of the patches ([#761](https://github.com/energy-models/mathspec/pull/761))
- fix(language): a merged spec's descriptions do not depend on the order the fragments are passed in, and a reader's fills one its owner left out ([#739](https://github.com/energy-models/mathspec/pull/739))
- fix(language): a given declaration that leaves out its domain or dtype folds into an introducer that sets one ([#768](https://github.com/energy-models/mathspec/pull/768))
- fix(language): a file whose terms read each other's sums is refused at load ([#780](https://github.com/energy-models/mathspec/pull/780))
- fix(language): a where that reads a given expression names it as a given expression, not as a variable ([#809](https://github.com/energy-models/mathspec/pull/809))
- refactor(language): a term prints as the definition it is, and one rule folds every reading ([#738](https://github.com/energy-models/mathspec/pull/738))
- fix(typeset): a term a file adds to a sum keeps its definition line when the expressions are inlined ([#766](https://github.com/energy-models/mathspec/pull/766))

### Language

- feat(language): two files that state the same spec write one text, and `canonical --check` fails a file that is not in it ([#731](https://github.com/energy-models/mathspec/pull/731))
- feat(language): a named expression may declare the frame it is read over ([#741](https://github.com/energy-models/mathspec/pull/741))
- feat(language): a sum names several dimensions in one over= list ([#778](https://github.com/energy-models/mathspec/pull/778))
- feat(language): a divisor or a power over parameters may add, so a discount factor is written where it is used ([#757](https://github.com/energy-models/mathspec/pull/757))
- feat(language): a parameter value that is null or NaN is refused when the data is attached ([#788](https://github.com/energy-models/mathspec/pull/788))
- fix(language): dual(c) is the rate at which the optimal objective rises with the right side of c, so an equality has a sign too ([#751](https://github.com/energy-models/mathspec/pull/751))
- fix(language): a cases block with one case may compare expressions in its when: ([#795](https://github.com/energy-models/mathspec/pull/795))
- fix(language): a where string names several columns in at's over= and into=, as an expression does ([#782](https://github.com/energy-models/mathspec/pull/782))
- fix(language): a macro formal written inside a list takes the name the call binds to it ([#779](https://github.com/energy-models/mathspec/pull/779))

### Typesetting and advice

- fix(typeset): a substituted term that opens with a minus prints as a subtraction ([#759](https://github.com/energy-models/mathspec/pull/759))
- fix(advice): an objective that reads a given expression or an empty sum gets advice rather than a KeyError ([#767](https://github.com/energy-models/mathspec/pull/767))

### Documentation

- docs(pypsa): a single spec covers every pypsa model class and component ([#620](https://github.com/energy-models/mathspec/pull/620))
- docs(pypsa): the pypsa spec is also 24 topic files that merge back to it, each component adding its share of a sum by name ([#736](https://github.com/energy-models/mathspec/pull/736))
- docs(pypsa): an efficiency, a rate or a phase shift may change from snapshot to snapshot ([#717](https://github.com/energy-models/mathspec/pull/717))
- docs: the composition how-to builds a component library from terms each file adds to a sum ([#762](https://github.com/energy-models/mathspec/pull/762))
- docs: the composition how-to shows a sum that one file defines and other files add terms to ([#800](https://github.com/energy-models/mathspec/pull/800))
- docs: a file restates a shared dimension as its dtype alone, and `merge` carries the one description written for it ([#743](https://github.com/energy-models/mathspec/pull/743))
- docs(language): a reported quotient is absent where its divisor is zero, whether a solve or the data gave that zero ([#765](https://github.com/energy-models/mathspec/pull/765))
- docs(notation): the notation page shows a named expression whose declared frame is wider than its body ([#756](https://github.com/energy-models/mathspec/pull/756))
- docs: code examples on the site are readable in light and dark mode, and a diagram shows what mathspec leaves to engines and other tools ([#730](https://github.com/energy-models/mathspec/pull/730))
- docs: the site follows the reader's light or dark setting, and a page shows where it sits in the navigation ([#727](https://github.com/energy-models/mathspec/pull/727))

## 0.2.0 (2026-09-25)

A file now states a **specification**, or **spec**. A **model** is a spec with
data attached, which an engine builds and a solver takes. mathspec holds specs
only. The API, the messages and the docs use the two words in these senses
([glossary](https://mathspec.readthedocs.io/en/latest/reference/glossary/)).

This release breaks three things:

- The first parameter of `to_spec`, `advice`, `typeset`, `typeset_declaration`,
  `to_latex`, `to_typst` and `to_markdown` is `spec`, not `model`. A call that
  passes `model=` by keyword fails. A positional call works as before.
- The module `mathspec.model` is now `mathspec.spec`. `from mathspec import Spec`
  works as before.
- Error and advice messages say "spec" where they said "model". A test that
  matches the old text fails.

The pull requests in this release:

- feat!: what a file states is called a spec, the functions that read one take it as spec, and model means a spec with data ([#721](https://github.com/energy-models/mathspec/pull/721))
- docs: the README and the docs home page say that spec is short for specification ([#724](https://github.com/energy-models/mathspec/pull/724))
- fix(docs): the Python API pages link every name a docstring cites, and show advice as the function it is ([#720](https://github.com/energy-models/mathspec/pull/720))

## 0.1.0 (2026-09-25)

🎉 mathspec is officially on PyPI!

```bash
pip install mathspec
```

## 0.1.0rc1 (2026-09-25)

The release candidate for 0.1.0, the first release on PyPI:
`pip install mathspec==0.1.0rc1`. The package installs, imports and runs as
`mathspec` since 0.0.0-alpha.127
([#702](https://github.com/energy-models/mathspec/pull/702)). The
`0.0.0-alpha.N` releases below were tags and GitHub releases only.

- docs: a page says how the package version and the language version of a model file relate ([#711](https://github.com/energy-models/mathspec/pull/711))
- docs: the installation page and the PyPI project page say `pip install mathspec`, and the README's links resolve on PyPI ([#707](https://github.com/energy-models/mathspec/pull/707))
- docs: every link to the documentation points at mathspec.readthedocs.io ([#706](https://github.com/energy-models/mathspec/pull/706))

## [0.0.0-alpha.127](https://github.com/energy-models/mathspec/compare/v0.0.0-alpha.126...v0.0.0-alpha.127) (2026-09-25)


### Refactoring

* the package installs, imports and runs as mathspec, rather than math-spec and math_spec ([#702](https://github.com/energy-models/mathspec/issues/702)) ([f9151af](https://github.com/energy-models/mathspec/commit/f9151af9d5977f8288fb64a12779b61597f12371))

## [0.0.0-alpha.126](https://github.com/energy-models/mathspec/compare/v0.0.0-alpha.125...v0.0.0-alpha.126) (2026-09-25)


### Documentation

* the site is built by zensical, and its API reference is the public surface rather than every module ([#568](https://github.com/energy-models/mathspec/issues/568)) ([64eb268](https://github.com/energy-models/mathspec/commit/64eb26894dcd5444f1cd65c7035abe4f5ccec252))

## [0.0.0-alpha.125](https://github.com/energy-models/mathspec/compare/v0.0.0-alpha.124...v0.0.0-alpha.125) (2026-09-25)


### Bug Fixes

* **language:** an unknown operator's refusal points at the limits page instead of an escape key that does not exist ([#676](https://github.com/energy-models/mathspec/issues/676)) ([5e4ef2b](https://github.com/energy-models/mathspec/commit/5e4ef2b8e6f397f71f9b09ab55685d6c02fe3a83))
* **language:** messages and docs say data is attached rather than bound, so a bound is only a variable's limit ([#694](https://github.com/energy-models/mathspec/issues/694)) ([cc8ba08](https://github.com/energy-models/mathspec/commit/cc8ba089ed50f746aae39d914ba3b7a8e700a267))


### Documentation

* a development section holds the PyPSA parity pages and the contributing guide ([#678](https://github.com/energy-models/mathspec/issues/678)) ([a399bdd](https://github.com/energy-models/mathspec/commit/a399bdd045500bf2cca5c5c386653188ef640361))
* a first tutorial writes the dispatch model one block at a time, checks it and prints it ([#680](https://github.com/energy-models/mathspec/issues/680)) ([48b60e8](https://github.com/energy-models/mathspec/commit/48b60e8507cbfd598471109a2813c48c2654cba5))
* a glossary defines each word the docs use in a fixed sense ([#675](https://github.com/energy-models/mathspec/issues/675)) ([2561ad8](https://github.com/energy-models/mathspec/commit/2561ad874cdf5d5300c1fb95bf520b09b59aa1b8))
* each page keeps only what its reader needs, and a fact stated twice keeps one home ([#686](https://github.com/energy-models/mathspec/issues/686)) ([ef8dcb9](https://github.com/energy-models/mathspec/commit/ef8dcb9c71845a1a64c471406bd3a47ec8bc45af))
* engine authors get a program api page rendered from math_spec.program, and the per-module pages and the file-and-program page are gone ([#697](https://github.com/energy-models/mathspec/issues/697)) ([784867a](https://github.com/energy-models/mathspec/commit/784867a5db6df556001d58559b46cb5acf916055))
* one Python API page documents every public name, including the typesetting functions ([#679](https://github.com/energy-models/mathspec/issues/679)) ([ee5ffdf](https://github.com/energy-models/mathspec/commit/ee5ffdf58ade9d803aedb48cdfbc5c47f5dd625c))
* the nav keeps tutorials, how-to guides, reference and about for model writers, and puts the rest under development ([#683](https://github.com/energy-models/mathspec/issues/683)) ([341ad2a](https://github.com/energy-models/mathspec/commit/341ad2a768aea4808d579627d39ab9321f05bd78))
* the notation page heads each section with the construct it shows ([#682](https://github.com/energy-models/mathspec/issues/682)) ([66faa7b](https://github.com/energy-models/mathspec/commit/66faa7b24863eae2d170355a70bc6f1216dbaaa0))
* the readme and home page lead with what a user gets, and name specsolve and linopy as engines ([#698](https://github.com/energy-models/mathspec/issues/698)) ([9fda1bc](https://github.com/energy-models/mathspec/commit/9fda1bc9f967246db2e7f27a9e6c6432b7ffd686))
* the readme drops the internals diagram and the repeated formats, and is a third shorter ([#699](https://github.com/energy-models/mathspec/issues/699)) ([234245b](https://github.com/energy-models/mathspec/commit/234245b82427d046eb79e15955dc6ad34e578114))
* what spec.expand() returns is documented on the model writer's python api page, and reading.md keeps only which program an engine reads ([#696](https://github.com/energy-models/mathspec/issues/696)) ([a9caeae](https://github.com/energy-models/mathspec/commit/a9caeae7cbc07e18cdf5685e2234f31980afd746))
* what spec.expand() returns is stated once, as a different model that binds the same data ([#677](https://github.com/energy-models/mathspec/issues/677)) ([413550e](https://github.com/energy-models/mathspec/commit/413550e884fc1a31639c5518bf3f869edee18548))

## [0.0.0-alpha.124](https://github.com/energy-models/mathspec/compare/v0.0.0-alpha.123...v0.0.0-alpha.124) (2026-09-24)


### Features

* **language:** a bound is null where it is open, never infinite, in the file and in the program ([#689](https://github.com/energy-models/mathspec/issues/689)) ([8df92d0](https://github.com/energy-models/mathspec/commit/8df92d08422bfbb973f604306419da05dd34e550))

## [0.0.0-alpha.123](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.122...v0.0.0-alpha.123) (2026-09-24)


### Documentation

* the engine these pages point at is called specsolve ([#673](https://github.com/energy-models/math-spec/issues/673)) ([647e351](https://github.com/energy-models/math-spec/commit/647e351066dc63750a63e43c0e15469daaf1f81a))

## [0.0.0-alpha.122](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.121...v0.0.0-alpha.122) (2026-09-24)


### Refactoring

* **program:** the program no longer exports fan_in, FanIn, quotients or divisor_parameters ([#633](https://github.com/energy-models/math-spec/issues/633)) ([352431b](https://github.com/energy-models/math-spec/commit/352431b121d5e517e3e1ed08c0553b3c33489ab7))

## [0.0.0-alpha.121](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.120...v0.0.0-alpha.121) (2026-09-24)


### Features

* **language:** a model's program is an attribute of the model, and the one door to both states is to_spec ([#656](https://github.com/energy-models/math-spec/issues/656)) ([91f0640](https://github.com/energy-models/math-spec/commit/91f064019c580fa1342ee1c4f2307829b32db3c5))
* **language:** nothing writes a formulation out unasked ([#661](https://github.com/energy-models/math-spec/issues/661)) ([b5241fd](https://github.com/energy-models/math-spec/commit/b5241fde3b04727f689e4b36142be5192462703f))


### Bug Fixes

* **language:** a name a curve writes is refused at load whatever declares it, and advice reads a named coefficient's sign ([#666](https://github.com/energy-models/math-spec/issues/666)) ([c1574ab](https://github.com/energy-models/math-spec/commit/c1574ab811e50bebcc6f69ae5d27a5a28828621d))


### Refactoring

* **language:** a model loads without writing its curves out, and the program owns the vocabulary the file declares in ([#653](https://github.com/energy-models/math-spec/issues/653)) ([7e93ecb](https://github.com/energy-models/math-spec/commit/7e93ecbafce83bcce9144877f306fafc566a3f28))
* **language:** every rule that reads across declarations runs in lowering, before any expression is read ([#651](https://github.com/energy-models/math-spec/issues/651)) ([6c1fb6b](https://github.com/energy-models/math-spec/commit/6c1fb6b68dedfba64db5154283d35e20f4b0b350))
* **language:** the top-level surface is the two states, the door, the errors, the advice and the typesetter ([#660](https://github.com/energy-models/math-spec/issues/660)) ([5c4f8be](https://github.com/energy-models/math-spec/commit/5c4f8be36044255518ee71105234546786aee111))
* **program:** a program carries the trees the typesetter prints, and every curve is written out before a model becomes one ([#649](https://github.com/energy-models/math-spec/issues/649)) ([762394d](https://github.com/energy-models/math-spec/commit/762394d01521323de919b8ae7cbc3598a28ea875))
* **program:** a program mirrors the file, descriptions and curves included, and the typesetter reads it alone ([#650](https://github.com/energy-models/math-spec/issues/650)) ([bfd628e](https://github.com/energy-models/math-spec/commit/bfd628e88e132639ce6569d5e0c9e3c8f0a05793))


### Documentation

* a page explains why a loaded model is a spec and a program, and which tool reads which ([#668](https://github.com/energy-models/math-spec/issues/668)) ([dc0d731](https://github.com/energy-models/math-spec/commit/dc0d731569355b823067bd58335449f081b017b8))

## [0.0.0-alpha.120](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.119...v0.0.0-alpha.120) (2026-09-23)


### Features

* **language:** a sos block says along, not over, for the dimension its set runs along ([#646](https://github.com/energy-models/math-spec/issues/646)) ([57062de](https://github.com/energy-models/math-spec/commit/57062de713c31faa42aaceb101f1ad3a2df37a1a))

## [0.0.0-alpha.119](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.118...v0.0.0-alpha.119) (2026-09-23)


### Bug Fixes

* **language:** a long chain of named expressions loads, a typo beside a formal is refused, and a fault in an entry hides no other ([#643](https://github.com/energy-models/math-spec/issues/643)) ([1e010ca](https://github.com/energy-models/math-spec/commit/1e010ca0f29994bd4b31099885d2696e3f7e979f))
* **language:** a macro template nothing calls is held to every rule a call site is ([#628](https://github.com/energy-models/math-spec/issues/628)) ([ffab0ff](https://github.com/energy-models/math-spec/commit/ffab0ffe2dbc1cf9a4711954c6ae3c5372f4b8b8))


### Refactoring

* **language:** an expression resolves straight into the program's own nodes ([#638](https://github.com/energy-models/math-spec/issues/638)) ([b3cee88](https://github.com/energy-models/math-spec/commit/b3cee8879dd38306fa86f0db93211ea88b437477))
* **language:** each named expression is resolved once, and every use reads that node ([#632](https://github.com/energy-models/math-spec/issues/632)) ([ceecf69](https://github.com/energy-models/math-spec/commit/ceecf694316a3af17cbb570b28c5c40585b6cc25))
* **program:** a comparison of expressions is one node before and after lowering ([#631](https://github.com/energy-models/math-spec/issues/631)) ([f723602](https://github.com/energy-models/math-spec/commit/f7236025a70ce0958512b326e3ae789b56eed986))

## [0.0.0-alpha.118](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.117...v0.0.0-alpha.118) (2026-09-23)


### Features

* **language:** a where may read a predicate through a relation with at() ([#634](https://github.com/energy-models/math-spec/issues/634)) ([6190cf4](https://github.com/energy-models/math-spec/commit/6190cf4e3dae0f07455cb5a7f10c9bdb572f1b9b))

## [0.0.0-alpha.117](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.116...v0.0.0-alpha.117) (2026-09-22)


### Documentation

* **limits:** a where cannot test a relation against its target dimension, and composition is a limit on the file ([#624](https://github.com/energy-models/math-spec/issues/624)) ([216208b](https://github.com/energy-models/math-spec/commit/216208b7dd548c99309ae409e34d264eb1b70421))

## [0.0.0-alpha.116](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.115...v0.0.0-alpha.116) (2026-09-22)


### Features

* **lowering:** a program is lowered from the model as it arrived, and a curve left as written is refused ([#618](https://github.com/energy-models/math-spec/issues/618)) ([b15c78a](https://github.com/energy-models/math-spec/commit/b15c78a4b8ef3614f46f3ea67c55080b71054716))

## [0.0.0-alpha.115](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.114...v0.0.0-alpha.115) (2026-09-22)


### Bug Fixes

* **typeset:** a set prints under the name its sos: block declares ([#615](https://github.com/energy-models/math-spec/issues/615)) ([f2c91e8](https://github.com/energy-models/math-spec/commit/f2c91e80f8de9df641ebe32ae6ac7c2982e75e5b))

## [0.0.0-alpha.114](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.113...v0.0.0-alpha.114) (2026-09-22)


### Documentation

* **expand:** every formulation expands to a hand-written file the suite compares whole ([#611](https://github.com/energy-models/math-spec/issues/611)) ([d7069b2](https://github.com/energy-models/math-spec/commit/d7069b2fcf3ce2ab9d44ffefed4e2e4e18865cd7))

## [0.0.0-alpha.113](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.112...v0.0.0-alpha.113) (2026-09-22)


### Bug Fixes

* **language:** a gap in points: is explained by the rows its method writes ([#612](https://github.com/energy-models/math-spec/issues/612)) ([e903272](https://github.com/energy-models/math-spec/commit/e903272606f6741050b319477ea85db76c6f0540))

## [0.0.0-alpha.112](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.111...v0.0.0-alpha.112) (2026-09-22)


### Bug Fixes

* **language:** an expanded curve declares only the parameters the file declared ([#609](https://github.com/energy-models/math-spec/issues/609)) ([423468e](https://github.com/energy-models/math-spec/commit/423468e2033e870343546a5c42994f6265efa362))

## [0.0.0-alpha.111](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.110...v0.0.0-alpha.111) (2026-09-22)


### Features

* **language:** a model declares what it assumes of its data ([#589](https://github.com/energy-models/math-spec/issues/589)) ([e1454cf](https://github.com/energy-models/math-spec/commit/e1454cf6fac8ef1b05b80532fcc0fe6a8a4e5372))
* **language:** a model writes its formulations out on request, and states what each assumes of its data ([#602](https://github.com/energy-models/math-spec/issues/602)) ([1e00c23](https://github.com/energy-models/math-spec/commit/1e00c23e227489d14790d85de5337b8edd584b10))
* **language:** a where counts the coordinates a predicate admits ([#592](https://github.com/energy-models/math-spec/issues/592)) ([5cc55d3](https://github.com/energy-models/math-spec/commit/5cc55d3c145a9139672029aa257ed4935da0d79f))
* **language:** a where may compare arithmetic over parameters ([#566](https://github.com/energy-models/math-spec/issues/566)) ([e9793bd](https://github.com/energy-models/math-spec/commit/e9793bde6e903b5783e517aeeaa1e29150d0c37c))

## [0.0.0-alpha.110](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.109...v0.0.0-alpha.110) (2026-09-21)


### Documentation

* **language:** the relations page states what decides a sum from a read ([#597](https://github.com/energy-models/math-spec/issues/597)) ([3f6b632](https://github.com/energy-models/math-spec/commit/3f6b6325ee6a89dbaec55482a6f0e126cadb664c))

## [0.0.0-alpha.109](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.108...v0.0.0-alpha.109) (2026-09-21)


### Bug Fixes

* **language:** a read that lands outside the key is refused ([#598](https://github.com/energy-models/math-spec/issues/598)) ([ce6359c](https://github.com/energy-models/math-spec/commit/ce6359cd7a5fbc66738cd746f704ab96a77f3d36))

## [0.0.0-alpha.108](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.107...v0.0.0-alpha.108) (2026-09-20)


### Refactoring

* **program:** a program names its nodes by the naming rule and its groups as the file does ([#585](https://github.com/energy-models/math-spec/issues/585)) ([3848821](https://github.com/energy-models/math-spec/commit/38488217d8f1fc23990c9bb4d933ccec1b1e0a42))

## [0.0.0-alpha.107](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.106...v0.0.0-alpha.107) (2026-09-20)


### Bug Fixes

* **language:** at refuses a read that consumes a column over the dimension it joins on, as sum does ([#562](https://github.com/energy-models/math-spec/issues/562)) ([c10c181](https://github.com/energy-models/math-spec/commit/c10c18164526efb774a881a5411a4df24f83ae7e))


### Refactoring

* **language:** a partition is its own class rather than a direction with nothing consumed or produced ([#559](https://github.com/energy-models/math-spec/issues/559)) ([6af0075](https://github.com/energy-models/math-spec/commit/6af0075729eb5132eb54234444572bb9df89c2c5))
* **language:** a relation is read in a direction rather than walked ([#494](https://github.com/energy-models/math-spec/issues/494)) ([bbc4344](https://github.com/energy-models/math-spec/commit/bbc43447bd4bf0f20978dbdd9fd212f26d5e866a))

## [0.0.0-alpha.106](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.105...v0.0.0-alpha.106) (2026-09-19)


### Refactoring

* no signature says Any, and a symbol table section that is not a mapping is refused ([#572](https://github.com/energy-models/math-spec/issues/572)) ([394599b](https://github.com/energy-models/math-spec/commit/394599b9e44adf0ee851074f59f498014b2b7d19))

## [0.0.0-alpha.105](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.104...v0.0.0-alpha.105) (2026-09-18)


### Documentation

* the README's folded document renders as math rather than as TeX ([#563](https://github.com/energy-models/math-spec/issues/563)) ([8c1d9ba](https://github.com/energy-models/math-spec/commit/8c1d9ba923eaa97352d6239703f09b0427ae6165))

## [0.0.0-alpha.104](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.103...v0.0.0-alpha.104) (2026-09-18)


### Bug Fixes

* **language:** a sum refused for walking to the key names an at() the language accepts ([#558](https://github.com/energy-models/math-spec/issues/558)) ([352fc7e](https://github.com/energy-models/math-spec/commit/352fc7e28cb15d17b30865fc1535d56b9a1cefbb))

## [0.0.0-alpha.103](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.102...v0.0.0-alpha.103) (2026-09-18)


### Documentation

* the contributing page points at the generated-pages table rather than a stale count ([#555](https://github.com/energy-models/math-spec/issues/555)) ([796ca8a](https://github.com/energy-models/math-spec/commit/796ca8af49b9808d8cd8c3f838daab37692b2c16))

## [0.0.0-alpha.102](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.101...v0.0.0-alpha.102) (2026-09-18)


### Documentation

* a rule states what is accepted and stops, rather than naming what it is not ([#552](https://github.com/energy-models/math-spec/issues/552)) ([1019b57](https://github.com/energy-models/math-spec/commit/1019b572a7be7695587b0a1a20bb32b1dbdc3781))
* every page says what a model author needs and drops rationale, history and internals ([#551](https://github.com/energy-models/math-spec/issues/551)) ([ba6ad9a](https://github.com/energy-models/math-spec/commit/ba6ad9a8815d65da909dea3021162c17802ab9c5))

## [0.0.0-alpha.101](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.100...v0.0.0-alpha.101) (2026-09-18)


### Documentation

* **language:** deciding what a column of data is declared as is a how-to, and the dimensions page keeps the axis ([#544](https://github.com/energy-models/math-spec/issues/544)) ([3540c5c](https://github.com/energy-models/math-spec/commit/3540c5c468f9421206aaea587e7b3daa41bacf48))
* **language:** named expressions, cases and macros get a page, and the reported page folds into it ([#545](https://github.com/energy-models/math-spec/issues/545)) ([4e49fc7](https://github.com/energy-models/math-spec/commit/4e49fc7ca33e7c6ff703a5dc0ec054e5ec0b7ecb))
* **language:** relations get a page of their own, and the operators page stops restating how a call reads one ([#543](https://github.com/energy-models/math-spec/issues/543)) ([7e9a572](https://github.com/energy-models/math-spec/commit/7e9a572798f73359be7731e84585fb9d90ea7c74))
* **language:** the reference pages state their rules and stop arguing for them ([#546](https://github.com/energy-models/math-spec/issues/546)) ([efc9404](https://github.com/energy-models/math-spec/commit/efc9404e40d45db4b022ffd316486b073e2b3dff))
* **language:** the relations page says what a relation is, how it is spelled, what its data owes, and how it is read, in that order ([#549](https://github.com/energy-models/math-spec/issues/549)) ([6f9e1a4](https://github.com/energy-models/math-spec/commit/6f9e1a45713578dc6d257ab30acb3b083db8aed3))
* **language:** the six rules every walk through a relation keeps ([#539](https://github.com/energy-models/math-spec/issues/539)) ([6e93995](https://github.com/energy-models/math-spec/commit/6e93995363dd59e9525018a4b9162d5c05f3fe9a))
* pinning a variable and writing a curve out by hand are how-tos ([#547](https://github.com/energy-models/math-spec/issues/547)) ([0bf0924](https://github.com/energy-models/math-spec/commit/0bf09243c822f7331faa238bdac7c8239d1a5d05))
* reading a loaded model sits beside the Python API rather than among the language pages ([#548](https://github.com/energy-models/math-spec/issues/548)) ([17d1e96](https://github.com/energy-models/math-spec/commit/17d1e96feaa4e5fde5ac9953e28e6e480ae8dc80))

## [0.0.0-alpha.100](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.99...v0.0.0-alpha.100) (2026-09-18)


### Features

* **language:** a partition names the value columns it groups by, so a relation may gain one without changing the call ([#540](https://github.com/energy-models/math-spec/issues/540)) ([0da7f50](https://github.com/energy-models/math-spec/commit/0da7f502732618f3e4766afc712ad8306e8f0f70)), closes [#538](https://github.com/energy-models/math-spec/issues/538)

## [0.0.0-alpha.99](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.98...v0.0.0-alpha.99) (2026-09-18)


### Features

* **language:** a call walks one relation, so by= names one rather than a list ([#533](https://github.com/energy-models/math-spec/issues/533)) ([b78135d](https://github.com/energy-models/math-spec/commit/b78135d7f55e8e5d5dad6eba1a37228283c4c635))
* **language:** a relation names the columns its key determines under values: ([#504](https://github.com/energy-models/math-spec/issues/504)) ([d9b0371](https://github.com/energy-models/math-spec/commit/d9b03712a58e0eda8d78fabf79ddce9eb81d4ece))
* **language:** a walk through a relation names both of its ends, and lands only on dimensions it brings ([#532](https://github.com/energy-models/math-spec/issues/532)) ([26f29b0](https://github.com/energy-models/math-spec/commit/26f29b00df45d6e18d4da4240af736d6a9c97999))

## [0.0.0-alpha.98](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.97...v0.0.0-alpha.98) (2026-09-18)


### Documentation

* **program:** linking rows and columns say when they are the whole border ([#527](https://github.com/energy-models/math-spec/issues/527)) ([7972ad0](https://github.com/energy-models/math-spec/commit/7972ad06ca68049b31faaf52480f0de4e92d7886))

## [0.0.0-alpha.97](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.96...v0.0.0-alpha.97) (2026-09-18)


### Features

* **program:** a walk that says which regions each node stands under ([#482](https://github.com/energy-models/math-spec/issues/482)) ([3f37cbe](https://github.com/energy-models/math-spec/commit/3f37cbeff7122733d3e5ff77d82bc980f4025c0d)), closes [#473](https://github.com/energy-models/math-spec/issues/473)
* **program:** every axis names its linking rows and linking columns ([#525](https://github.com/energy-models/math-spec/issues/525)) ([588142f](https://github.com/energy-models/math-spec/commit/588142f2dd5ef196078c83cf94ad07818409ff08))


### Bug Fixes

* **typesetting:** a grouped sum's domain carries every column its walk fixes ([#513](https://github.com/energy-models/math-spec/issues/513)) ([cd78ca5](https://github.com/energy-models/math-spec/commit/cd78ca5ab53d3c06ee66bb8f7d439ded10c69a4a))

## [0.0.0-alpha.96](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.95...v0.0.0-alpha.96) (2026-09-17)


### Bug Fixes

* **language:** an unknown keyword in an uncalled macro is refused by its signature ([#462](https://github.com/energy-models/math-spec/issues/462)) ([a1659da](https://github.com/energy-models/math-spec/commit/a1659daf8a6f2a9137dd9110f9d49d2003f2bd9f))
* **language:** an unknown keyword on an operator is refused once, by its signature ([#458](https://github.com/energy-models/math-spec/issues/458)) ([aa3e052](https://github.com/energy-models/math-spec/commit/aa3e05254844dc03bc8b655489ff371a18b1dfff))

## [0.0.0-alpha.95](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.94...v0.0.0-alpha.95) (2026-09-16)


### Features

* **language:** a relation declares key columns and value columns ([#501](https://github.com/energy-models/math-spec/issues/501)) ([4069792](https://github.com/energy-models/math-spec/commit/4069792247b9410aad02502b71bf0548c2679be2))

## [0.0.0-alpha.94](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.93...v0.0.0-alpha.94) (2026-09-16)


### Documentation

* **operators:** every relational call form prints beside its YAML, the ones that name their columns included ([#496](https://github.com/energy-models/math-spec/issues/496)) ([602c29e](https://github.com/energy-models/math-spec/commit/602c29e5feba2a4ad5baa4701544560b7aab67b9))

## [0.0.0-alpha.93](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.92...v0.0.0-alpha.93) (2026-09-16)


### Documentation

* **language:** a walk through a relation is stated once, in the three verbs the loader uses ([#490](https://github.com/energy-models/math-spec/issues/490)) ([ebc9b16](https://github.com/energy-models/math-spec/commit/ebc9b16b607d75dd40e72d62fdd9bf8487055fc7))

## [0.0.0-alpha.92](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.91...v0.0.0-alpha.92) (2026-09-16)


### Features

* **program:** a grouped sum and a pullback say which dimensions their walks join on ([#488](https://github.com/energy-models/math-spec/issues/488)) ([dd05088](https://github.com/energy-models/math-spec/commit/dd050883cd4aa79701bef1b175210526fd15b0ca))

## [0.0.0-alpha.91](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.90...v0.0.0-alpha.91) (2026-09-15)

Corrected: this release carries no change. [#474](https://github.com/energy-models/math-spec/pull/474)
was merged and then reverted by [#481](https://github.com/energy-models/math-spec/pull/481), both
before the tag was cut, and `revert` had no section in `changelog-sections`, so release-please kept
the feature and dropped the revert. The line it published was:

> * **program:** a walk that says which regions each node stands under ([#474](https://github.com/energy-models/math-spec/issues/474)) ([3986c6b](https://github.com/energy-models/math-spec/commit/3986c6bbe25261ec3720fbadf0005a6990fa5c16))

## [0.0.0-alpha.90](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.89...v0.0.0-alpha.90) (2026-09-15)


### Documentation

* the README shows the math a model prints, in all three formats ([#449](https://github.com/energy-models/math-spec/issues/449)) ([aad56d9](https://github.com/energy-models/math-spec/commit/aad56d9e4a6e8eade148cfadb74b5d9d0a3bfeb9))

## [0.0.0-alpha.89](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.88...v0.0.0-alpha.89) (2026-09-15)


### Features

* **language:** a relation between dimensions, walked in the direction each call names ([#437](https://github.com/energy-models/math-spec/issues/437)) ([3284926](https://github.com/energy-models/math-spec/commit/3284926ebe0d82da28cfd533448c68bbc2ba8fe4))

## [0.0.0-alpha.88](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.87...v0.0.0-alpha.88) (2026-09-15)


### Documentation

* **limits:** a whole-table operator is priced at a barrier rather than refused ([#468](https://github.com/energy-models/math-spec/issues/468)) ([835e4a4](https://github.com/energy-models/math-spec/commit/835e4a430a79a71ca0ee7f74e3c5fe5626719521))

## [0.0.0-alpha.87](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.86...v0.0.0-alpha.87) (2026-09-14)


### Features

* **language:** a variable, a constraint and a cased expression declare their shape as dims, as a parameter does ([#429](https://github.com/energy-models/math-spec/issues/429)) ([d8dfdb0](https://github.com/energy-models/math-spec/commit/d8dfdb01fcffdf2190a73875f73ed266635dc15a))

## [0.0.0-alpha.86](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.85...v0.0.0-alpha.86) (2026-09-11)


### Bug Fixes

* **language:** a where that mistypes a lookup name lists the lookups ([#455](https://github.com/energy-models/math-spec/issues/455)) ([46c48b2](https://github.com/energy-models/math-spec/commit/46c48b27241dc2569fed30911ab5b636e124becd))

## [0.0.0-alpha.85](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.84...v0.0.0-alpha.85) (2026-09-10)


### Documentation

* the pages read in plain English, arranged by what each is for ([#442](https://github.com/energy-models/math-spec/issues/442)) ([8dc4b60](https://github.com/energy-models/math-spec/commit/8dc4b602edaff106aa671f11346f8a07c813d3ce))

## [0.0.0-alpha.84](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.83...v0.0.0-alpha.84) (2026-09-10)


### Bug Fixes

* **typesetting:** Markdown math renders on GitHub as the file's own math ([#446](https://github.com/energy-models/math-spec/issues/446)) ([31ff1c3](https://github.com/energy-models/math-spec/commit/31ff1c375c5c8dd29f830d2c344ce3037463e1aa))

## [0.0.0-alpha.83](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.82...v0.0.0-alpha.83) (2026-09-09)


### Features

* **language:** a lookup always maps into a declared dimension ([#422](https://github.com/energy-models/math-spec/issues/422)) ([533665c](https://github.com/energy-models/math-spec/commit/533665cb15e5f03f37f261f276b1a2e920db5de7))


### Refactoring

* **program:** a variable's domain is called domain in the program, as the file calls it ([#427](https://github.com/energy-models/math-spec/issues/427)) ([62564a2](https://github.com/energy-models/math-spec/commit/62564a26e48ebba5a0fa34d0f2e889481db90b4c))

## [0.0.0-alpha.82](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.81...v0.0.0-alpha.82) (2026-09-09)


### Features

* **program:** a where predicate's operands are walked with where_children, as an expression's are with children ([#416](https://github.com/energy-models/math-spec/issues/416)) ([b653537](https://github.com/energy-models/math-spec/commit/b653537970f33ca01bcc56b524dc7cf8e3e70d4c))
* **typesetting:** a backticked name in a description sets in monospace in every format ([#421](https://github.com/energy-models/math-spec/issues/421)) ([a2dcee7](https://github.com/energy-models/math-spec/commit/a2dcee759adc5cbe7db884a09cfca45849325400))


### Bug Fixes

* **typesetting:** a Markdown description sets as text rather than as markup ([#420](https://github.com/energy-models/math-spec/issues/420)) ([a793961](https://github.com/energy-models/math-spec/commit/a7939613393aa4dbd2df926d934a99786562e7ce))


### Performance

* **validation:** a model's expressions and where strings are resolved once per load rather than once per reader ([#415](https://github.com/energy-models/math-spec/issues/415)) ([bd86867](https://github.com/energy-models/math-spec/commit/bd86867fef29b233dcf9016b1d22077152935907))

## [0.0.0-alpha.81](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.80...v0.0.0-alpha.81) (2026-09-09)


### Documentation

* the reading page says what a spec writes back out ([#414](https://github.com/energy-models/math-spec/issues/414)) ([3f4e5e0](https://github.com/energy-models/math-spec/commit/3f4e5e05a4f965d407e390d69667c073cf1d780d))

## [0.0.0-alpha.80](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.79...v0.0.0-alpha.80) (2026-09-09)


### Documentation

* the editor recipe and the naming rules live with the language ([#412](https://github.com/energy-models/math-spec/issues/412)) ([dac95bd](https://github.com/energy-models/math-spec/commit/dac95bdd3c8e6634592087c0571f1eeb4f8040a1))

## [0.0.0-alpha.79](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.78...v0.0.0-alpha.79) (2026-09-09)


### Bug Fixes

* **program:** two groups of a program merge with | as they did before the seal ([#410](https://github.com/energy-models/math-spec/issues/410)) ([e053e00](https://github.com/energy-models/math-spec/commit/e053e00dda028f3c5a957b5fe73c42b9feb782ff))

## [0.0.0-alpha.78](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.77...v0.0.0-alpha.78) (2026-09-09)


### Bug Fixes

* **program:** a lowered program pickles, and the model it came from with it ([#407](https://github.com/energy-models/math-spec/issues/407)) ([cd41ae4](https://github.com/energy-models/math-spec/commit/cd41ae4fb00839d3b553a994c987e3cc2c42e4cd))

## [0.0.0-alpha.77](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.76...v0.0.0-alpha.77) (2026-09-09)


### Features

* a model loads from its YAML text as well as from a file ([#406](https://github.com/energy-models/math-spec/issues/406)) ([e88a0ef](https://github.com/energy-models/math-spec/commit/e88a0ef7037375ef3da0351f5d156986b89a190f))

## [0.0.0-alpha.76](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.75...v0.0.0-alpha.76) (2026-09-08)


### Bug Fixes

* **program:** a parameter under a power is seen by every walk, so a divisor written as a power is named ([#404](https://github.com/energy-models/math-spec/issues/404)) ([1689a7a](https://github.com/energy-models/math-spec/commit/1689a7a38274a69e8cc0e67fe1e5889b2355fc63)), closes [#403](https://github.com/energy-models/math-spec/issues/403)

## [0.0.0-alpha.75](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.74...v0.0.0-alpha.75) (2026-09-08)


### Features

* **language:** an expression the math never reads may be nonlinear and may call dual() ([#395](https://github.com/energy-models/math-spec/issues/395)) ([18020f4](https://github.com/energy-models/math-spec/commit/18020f44b6b7095cac41ff2486cd05be959b409b))

## [0.0.0-alpha.74](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.73...v0.0.0-alpha.74) (2026-09-08)


### Features

* **typeset:** a named expression prints as a definition, and one declaration prints on its own by name ([#385](https://github.com/energy-models/math-spec/issues/385)) ([f66925e](https://github.com/energy-models/math-spec/commit/f66925e5565d21aee9023093bf315b38cfce7613))

## [0.0.0-alpha.73](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.72...v0.0.0-alpha.73) (2026-09-02)


### Documentation

* **about:** the test a function has to pass to be part of this package's surface ([#246](https://github.com/energy-models/math-spec/issues/246)) ([cc1414a](https://github.com/energy-models/math-spec/commit/cc1414a6d2df94d8b97d8ef5382ab48862671204))

## [0.0.0-alpha.72](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.71...v0.0.0-alpha.72) (2026-09-02)


### Features

* **program:** a model says whether an axis may be built a window at a time, and what each coordinate needs from its neighbours ([#374](https://github.com/energy-models/math-spec/issues/374)) ([1e029b4](https://github.com/energy-models/math-spec/commit/1e029b4637637e12a1dad12b7d5b6b127695cdc9))

## [0.0.0-alpha.71](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.70...v0.0.0-alpha.71) (2026-09-02)


### Bug Fixes

* an expression too deep to walk is refused rather than crashing ([#359](https://github.com/energy-models/math-spec/issues/359)) ([d6cee25](https://github.com/energy-models/math-spec/commit/d6cee25b37294993a6733723f256d28a140f63f2))

## [0.0.0-alpha.70](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.69...v0.0.0-alpha.70) (2026-09-02)


### Documentation

* **language:** only a dimension some declaration reaches needs a source ([#378](https://github.com/energy-models/math-spec/issues/378)) ([b3b9549](https://github.com/energy-models/math-spec/commit/b3b9549582a9976dafabd25ef203bc4353f4791c))

## [0.0.0-alpha.69](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.68...v0.0.0-alpha.69) (2026-09-02)


### Bug Fixes

* the docstrings no longer point a consumer at the package-private expression tree ([#351](https://github.com/energy-models/math-spec/issues/351)) ([15b1985](https://github.com/energy-models/math-spec/commit/15b1985e7660eadec0d5d6bfe1850fbb7b20733e))


### Refactoring

* the expression parser is package-private, and the parsed tree is named apart from the program's ([#342](https://github.com/energy-models/math-spec/issues/342)) ([55ff525](https://github.com/energy-models/math-spec/commit/55ff525f1dfacd7e93d6448adb0b377d09fa3e85))

## [0.0.0-alpha.68](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.67...v0.0.0-alpha.68) (2026-09-02)


### Documentation

* **language:** the rules binding obeys belong to the language, not to whichever engine reads the data ([#242](https://github.com/energy-models/math-spec/issues/242)) ([c05da6a](https://github.com/energy-models/math-spec/commit/c05da6a69d46ca0f595cfab4bd9e8eec827dfeb0))

## [0.0.0-alpha.67](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.66...v0.0.0-alpha.67) (2026-09-02)


### Refactoring

* a built-in's one positional argument is stated once, and a degree question names the tree it walks ([#364](https://github.com/energy-models/math-spec/issues/364)) ([556af30](https://github.com/energy-models/math-spec/commit/556af3053e0bb32ca8bf60e656b9455b98068981))
* every rule two passes shared has one home, and a docstring says what a caller needs rather than why ([#363](https://github.com/energy-models/math-spec/issues/363)) ([f24ddd3](https://github.com/energy-models/math-spec/commit/f24ddd3089da12aa75715560992822a5a3ee818b))
* **model:** each cross-declaration rule is one method, so a refusal names the rule that raised it ([#369](https://github.com/energy-models/math-spec/issues/369)) ([b25a602](https://github.com/energy-models/math-spec/commit/b25a602d21a6bb91d597f663f8bcf0b97f95aed8))
* **piecewise:** one block expands itself, holding its names, frame and mask once ([#367](https://github.com/energy-models/math-spec/issues/367)) ([537eadf](https://github.com/energy-models/math-spec/commit/537eadf76f52615c83235e0dfbbdd2af5fa70588))
* resolution is one method per node kind, and each operator's dim rule is one function ([#368](https://github.com/energy-models/math-spec/issues/368)) ([c7c2833](https://github.com/energy-models/math-spec/commit/c7c283347869fbd45e0ff851d0112bfcbc09f98c))
* **typesetting:** the legend reads what the equations returned rather than state left on the walk ([#366](https://github.com/energy-models/math-spec/issues/366)) ([db96a54](https://github.com/energy-models/math-spec/commit/db96a54d55996a9e4cc89a3f837303149475211b))

## [0.0.0-alpha.66](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.65...v0.0.0-alpha.66) (2026-09-01)


### Performance

* a model loads, lowers and typesets three to eight times faster ([#357](https://github.com/energy-models/math-spec/issues/357)) ([ea6fe79](https://github.com/energy-models/math-spec/commit/ea6fe798c85118750294b642463b16aa0935065f))

## [0.0.0-alpha.65](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.64...v0.0.0-alpha.65) (2026-09-01)


### Refactoring

* **language:** a translation policy and a bound's side name the values they can be, rather than being a string ([#354](https://github.com/energy-models/math-spec/issues/354)) ([d212157](https://github.com/energy-models/math-spec/commit/d2121572496bf7e624cfa5e38c348cfbed4b71ad))
* **typesetting:** a format spells the operators the language names, rather than any string a walk happens to ask for ([#352](https://github.com/energy-models/math-spec/issues/352)) ([12b4041](https://github.com/energy-models/math-spec/commit/12b404126dbe00e28ad16b4736dbe90dfda833d0))

## [0.0.0-alpha.64](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.63...v0.0.0-alpha.64) (2026-09-01)


### Features

* **parser:** a refused where string names the rewrite for pandas and C connective habits ([#346](https://github.com/energy-models/math-spec/issues/346)) ([3dbd9b2](https://github.com/energy-models/math-spec/commit/3dbd9b261dd82fc5cd52924ecdd03b18ddd88c14))

## [0.0.0-alpha.63](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.62...v0.0.0-alpha.63) (2026-09-01)


### Refactoring

* **language:** an operator, a declaration kind and a notation name the values they can be, rather than being a string ([#345](https://github.com/energy-models/math-spec/issues/345)) ([3f3f858](https://github.com/energy-models/math-spec/commit/3f3f8581baabc51882ad4e1d97fb774ae1944dc3))

## [0.0.0-alpha.62](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.61...v0.0.0-alpha.62) (2026-09-01)


### Bug Fixes

* **language:** a declaration named what no expression could write is refused, rather than loading unreferenceable ([#340](https://github.com/energy-models/math-spec/issues/340)) ([b865bc1](https://github.com/energy-models/math-spec/commit/b865bc15fde7e5a7714cdf809f5f0b9e6e6f44e5))

## [0.0.0-alpha.61](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.60...v0.0.0-alpha.61) (2026-09-01)


### Performance

* **program:** a mask walks its leaves once and every question reads that walk ([#338](https://github.com/energy-models/math-spec/issues/338)) ([337d169](https://github.com/energy-models/math-spec/commit/337d1697724980356c8d911bf21242a19a6f517a))

## [0.0.0-alpha.60](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.59...v0.0.0-alpha.60) (2026-09-01)


### Bug Fixes

* **language:** the language reference states which case arms are refused, and the refusal says what actually breaks ([#336](https://github.com/energy-models/math-spec/issues/336)) ([01920d1](https://github.com/energy-models/math-spec/commit/01920d1be4f6dbd6965f6f0e7e683543384cc744))

## [0.0.0-alpha.59](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.58...v0.0.0-alpha.59) (2026-09-01)


### Bug Fixes

* **parser:** a parsed expression cannot be rewritten under another pass ([#329](https://github.com/energy-models/math-spec/issues/329)) ([fcfb7b8](https://github.com/energy-models/math-spec/commit/fcfb7b8a3e2c66cd03da316994154b9c2dd493d0))

## [0.0.0-alpha.58](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.57...v0.0.0-alpha.58) (2026-09-01)


### Features

* **program:** a resolved where is a first-class Mask whose leaves carry their dims, and the where grammar is package-private ([#327](https://github.com/energy-models/math-spec/issues/327)) ([53cc352](https://github.com/energy-models/math-spec/commit/53cc3522e917a5849ce3150585c2c9e05a8ea162))

## [0.0.0-alpha.57](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.56...v0.0.0-alpha.57) (2026-09-01)


### Bug Fixes

* **program:** a program describes a mathematical program rather than being one, and claims neither linearity nor a storage format ([#315](https://github.com/energy-models/math-spec/issues/315)) ([5dfa6be](https://github.com/energy-models/math-spec/commit/5dfa6be817fb49999571b2fdc8b8b820371f80d0))

## [0.0.0-alpha.56](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.55...v0.0.0-alpha.56) (2026-09-01)


### Features

* **program:** the conjuncts of a where mask are the program's to give, not each consumer's to re-derive ([#313](https://github.com/energy-models/math-spec/issues/313)) ([db63d3c](https://github.com/energy-models/math-spec/commit/db63d3ca90079e4031a9339ea7749c0567b31be9))

## [0.0.0-alpha.55](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.54...v0.0.0-alpha.55) (2026-08-31)


### Documentation

* **ceiling:** load-time unit checking has its own refusal, where the data-prep row used to answer for it ([#272](https://github.com/energy-models/math-spec/issues/272)) ([8dfd17d](https://github.com/energy-models/math-spec/commit/8dfd17df17993f1209fe479734c3dee756fcc384))

## [0.0.0-alpha.54](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.53...v0.0.0-alpha.54) (2026-08-31)


### Documentation

* drop the effects row from the PyPSA-1.3.0 parity table, a feature that release does not have ([#305](https://github.com/energy-models/math-spec/issues/305)) ([92e5ed8](https://github.com/energy-models/math-spec/commit/92e5ed84c14c59e8068a7814722950f936e2925a))

## [0.0.0-alpha.53](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.52...v0.0.0-alpha.53) (2026-08-31)


### Documentation

* a link's delivery lags its flow, wrapping or losing what is in transit at the horizon's edge ([#300](https://github.com/energy-models/math-spec/issues/300)) ([1d4f10f](https://github.com/energy-models/math-spec/commit/1d4f10fce6ef9889400caddd0cf0436ab2b07c53))

## [0.0.0-alpha.52](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.51...v0.0.0-alpha.52) (2026-08-31)


### Documentation

* **examples:** the PyPSA file states a constraint once where PyPSA builds one row set, rather than a block per regime ([#257](https://github.com/energy-models/math-spec/issues/257)) ([#292](https://github.com/energy-models/math-spec/issues/292)) ([c35e637](https://github.com/energy-models/math-spec/commit/c35e637c8632e361d1d9565824e0497d3199bc16))

## [0.0.0-alpha.51](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.50...v0.0.0-alpha.51) (2026-08-31)


### Features

* a named expression may give a value per region, and no two regions may claim one coordinate ([#168](https://github.com/energy-models/math-spec/issues/168)) ([e12e7da](https://github.com/energy-models/math-spec/commit/e12e7da502e959191066ab220097edbb2ae566ee))

## [0.0.0-alpha.50](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.49...v0.0.0-alpha.50) (2026-08-31)


### Documentation

* **language:** a label space may group a position, though not a reduction or a walk ([#281](https://github.com/energy-models/math-spec/issues/281)) ([00be0cb](https://github.com/energy-models/math-spec/commit/00be0cb9bca7bc3f73860a50fe703d6eefff3be6))

## [0.0.0-alpha.49](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.48...v0.0.0-alpha.49) (2026-08-31)


### Features

* **examples:** a link delivers to as many buses as its data declares, not two ([#273](https://github.com/energy-models/math-spec/issues/273)) ([0ece0d8](https://github.com/energy-models/math-spec/commit/0ece0d86794a86664e2596428df25e319eb6b56e))


### Bug Fixes

* **examples:** a committable modular unit that is not extendable gets the rows PyPSA builds for it ([#271](https://github.com/energy-models/math-spec/issues/271)) ([5af0ac8](https://github.com/energy-models/math-spec/commit/5af0ac8cb15271c4b6982e4397604fe3dfb5cb10))

## [0.0.0-alpha.48](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.47...v0.0.0-alpha.48) (2026-08-31)


### Features

* **language:** which dims a mask reads is the language's answer, so two consumers cannot restrict one model differently ([#269](https://github.com/energy-models/math-spec/issues/269)) ([350b1ed](https://github.com/energy-models/math-spec/commit/350b1ed5b572146f8168297e6ded1a234c6fc619))

## [0.0.0-alpha.47](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.46...v0.0.0-alpha.47) (2026-08-28)


### Documentation

* the README's example of reading a loaded model runs as written ([#240](https://github.com/energy-models/math-spec/issues/240)) ([304a233](https://github.com/energy-models/math-spec/commit/304a233d408979aa54b7fa2b0a6b5f12469e8afd))

## [0.0.0-alpha.46](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.45...v0.0.0-alpha.46) (2026-08-28)


### Features

* **program:** a piecewise assumption names the data it is about, and a derived parameter says how it is filled ([#237](https://github.com/energy-models/math-spec/issues/237)) ([48431b1](https://github.com/energy-models/math-spec/commit/48431b1a72197570ab291103267212d269141936))

## [0.0.0-alpha.45](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.44...v0.0.0-alpha.45) (2026-08-28)


### Bug Fixes

* **language:** a negative edge fill prints, the sign of a literal amount being folded once at resolution ([#234](https://github.com/energy-models/math-spec/issues/234)) ([d9303db](https://github.com/energy-models/math-spec/commit/d9303dbd1e824f674331b7e9403dd5799444dd15))

## [0.0.0-alpha.44](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.43...v0.0.0-alpha.44) (2026-08-28)


### Bug Fixes

* **language:** a where mask is folded at resolution, so a typeset page and a program agree about it ([#232](https://github.com/energy-models/math-spec/issues/232)) ([553bda0](https://github.com/energy-models/math-spec/commit/553bda0239932b8a1225a6df0f9d008dff5e285d))

## [0.0.0-alpha.43](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.42...v0.0.0-alpha.43) (2026-08-28)


### Features

* **program:** a parameter says which piecewise block derived it, and a label space keeps its dtype ([#227](https://github.com/energy-models/math-spec/issues/227)) ([515dbd5](https://github.com/energy-models/math-spec/commit/515dbd5054dae8ae61fd8818be4d204e1d98950b))
* **program:** a piecewise block is kept as facts — its breakpoints, its mask, and what it assumes of the data ([#228](https://github.com/energy-models/math-spec/issues/228)) ([2fdbd6f](https://github.com/energy-models/math-spec/commit/2fdbd6f5760975132f0dc9db605b11f4d2cc7103))

## [0.0.0-alpha.42](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.41...v0.0.0-alpha.42) (2026-08-28)


### Bug Fixes

* **language:** a negative sum_back width is refused at load rather than asserting in lowering ([#223](https://github.com/energy-models/math-spec/issues/223)) ([62e52eb](https://github.com/energy-models/math-spec/commit/62e52eb6c7071f16e360055c5d11870e8a2ba1a0)), closes [#222](https://github.com/energy-models/math-spec/issues/222)

## [0.0.0-alpha.41](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.40...v0.0.0-alpha.41) (2026-08-28)


### Bug Fixes

* **language:** a boolean literal in a where is decided at load wherever it stands ([#216](https://github.com/energy-models/math-spec/issues/216)) ([fab308f](https://github.com/energy-models/math-spec/commit/fab308f61fddfad230fe8fb9d11e3961faa0a704)), closes [#214](https://github.com/energy-models/math-spec/issues/214)

## [0.0.0-alpha.40](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.39...v0.0.0-alpha.40) (2026-08-28)


### Refactoring

* **program:** the declaration vocabularies have one home, so a program cannot spell one differently from the file ([#219](https://github.com/energy-models/math-spec/issues/219)) ([f7596d7](https://github.com/energy-models/math-spec/commit/f7596d7bcf7ff61aff5a94807b34bf5516b29085)), closes [#209](https://github.com/energy-models/math-spec/issues/209)

## [0.0.0-alpha.39](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.38...v0.0.0-alpha.39) (2026-08-28)


### Bug Fixes

* **advice:** a model handed over as a program is advised of everything a file is ([#217](https://github.com/energy-models/math-spec/issues/217)) ([4fc50e6](https://github.com/energy-models/math-spec/commit/4fc50e60b7387c657a7571650a151054f564308b)), closes [#210](https://github.com/energy-models/math-spec/issues/210)

## [0.0.0-alpha.38](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.37...v0.0.0-alpha.38) (2026-08-28)


### Features

* **program:** a program says which of the language's constructs it uses ([#207](https://github.com/energy-models/math-spec/issues/207)) ([4e55a15](https://github.com/energy-models/math-spec/commit/4e55a15df57bef28364049ff16d449312d06aebd))


### Bug Fixes

* a file the language accepts is one every consumer can build, the edge rules being decided at load ([#211](https://github.com/energy-models/math-spec/issues/211)) ([a362ff0](https://github.com/energy-models/math-spec/commit/a362ff0e9bb582ffa11edadec69daf700f7cea3f))
* **program:** a where mask cannot be rewritten under another consumer ([#197](https://github.com/energy-models/math-spec/issues/197)) ([ce406b0](https://github.com/energy-models/math-spec/commit/ce406b045567ff82732f818e2a905bf7d302852b))
* **program:** an unknown dimension is refused rather than answered empty ([#199](https://github.com/energy-models/math-spec/issues/199)) ([96fdccf](https://github.com/energy-models/math-spec/commit/96fdccf105bf2ffc37d8cda078f3560e56bff9ec))
* **program:** every expression node answers fan_in ([#202](https://github.com/energy-models/math-spec/issues/202)) ([f5cc67d](https://github.com/energy-models/math-spec/commit/f5cc67d9320ab254771e2d5527bf41641a6ca648))


### Refactoring

* **program:** a program is built by keyword, so a new field cannot reorder an old call ([#203](https://github.com/energy-models/math-spec/issues/203)) ([214394a](https://github.com/energy-models/math-spec/commit/214394a0dc2499b5af8c8300b2306631e9592f98))
* **program:** a program's declarations are keyed by the name the file wrote ([#205](https://github.com/energy-models/math-spec/issues/205)) ([579264a](https://github.com/energy-models/math-spec/commit/579264a6b69557ab840edf38dace462e10b6715e))
* **program:** drop the two pieces of the program API nothing reaches ([#204](https://github.com/energy-models/math-spec/issues/204)) ([ca25fa5](https://github.com/energy-models/math-spec/commit/ca25fa5433540d45b73bc9fe307eeca78bc47376))
* **program:** expressions are the ones a row is built from, and the declared ones say so ([#206](https://github.com/energy-models/math-spec/issues/206)) ([81aaddd](https://github.com/energy-models/math-spec/commit/81aaddd655a8db6676f4f87c073908f6c0340a16))
* **program:** the program module says what it promises, rather than offering its whole namespace ([#208](https://github.com/energy-models/math-spec/issues/208)) ([08d2f64](https://github.com/energy-models/math-spec/commit/08d2f644f1975aca0a3eb4927e034c402e6d46eb))

## [0.0.0-alpha.37](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.36...v0.0.0-alpha.37) (2026-08-28)


### Features

* a model is checked from the shell, advice included, with no consumer installed ([#192](https://github.com/energy-models/math-spec/issues/192)) ([941126c](https://github.com/energy-models/math-spec/commit/941126cd95af7decb0d37538e93c4f7c4ad54935))
* advice carries which pass said it and which declaration it is about, so a consumer can filter rather than parse ([#195](https://github.com/energy-models/math-spec/issues/195)) ([89408f6](https://github.com/energy-models/math-spec/commit/89408f6fae500df661bda66cc2f0ef100b691636))


### Refactoring

* one call returns every note the language can give without data ([#191](https://github.com/energy-models/math-spec/issues/191)) ([2face7a](https://github.com/energy-models/math-spec/commit/2face7a39092e5f2fc1ddb705efee8a7d34dd343))

## [0.0.0-alpha.36](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.35...v0.0.0-alpha.36) (2026-08-28)


### Refactoring

* a program is trusted by construction, so the language's rules are checked once, on the spec ([#189](https://github.com/energy-models/math-spec/issues/189)) ([45931b1](https://github.com/energy-models/math-spec/commit/45931b1a975d80faa45ad47303fdbb30b1f12855))

## [0.0.0-alpha.35](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.34...v0.0.0-alpha.35) (2026-08-28)


### Documentation

* the style guide's front-door example is the function it quotes ([#187](https://github.com/energy-models/math-spec/issues/187)) ([5dbed70](https://github.com/energy-models/math-spec/commit/5dbed70024c1e59633ffcee0f4f6295abc69fd8c))

## [0.0.0-alpha.34](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.33...v0.0.0-alpha.34) (2026-08-28)


### Refactoring

* two public states and a conversion to each, where the surface was seventy-seven names ([#180](https://github.com/energy-models/math-spec/issues/180)) ([718e2de](https://github.com/energy-models/math-spec/commit/718e2dea7c6e05933c4880196279ae9fe015dd09))

## [0.0.0-alpha.33](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.32...v0.0.0-alpha.33) (2026-08-28)


### Features

* the notes a check prints are reachable, so a consumer surfaces them rather than re-deriving them ([#184](https://github.com/energy-models/math-spec/issues/184)) ([19ef814](https://github.com/energy-models/math-spec/commit/19ef81411b619ae187f7763338202e1e06401cf0))

## [0.0.0-alpha.32](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.31...v0.0.0-alpha.32) (2026-08-28)


### Features

* a program is the second public state, and one call reaches it ([#177](https://github.com/energy-models/math-spec/issues/177)) ([c9ee1ab](https://github.com/energy-models/math-spec/commit/c9ee1ab2607fce5618a4b3df56082d9ec1b2b3a5))

## [0.0.0-alpha.31](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.30...v0.0.0-alpha.31) (2026-08-28)


### Documentation

* **agents:** the cheap gates run here, and CI is reported rather than watched ([#175](https://github.com/energy-models/math-spec/issues/175)) ([78e3d80](https://github.com/energy-models/math-spec/commit/78e3d80e0705238296a90e9eed3ecf182f737e2c))

## [0.0.0-alpha.30](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.29...v0.0.0-alpha.30) (2026-08-28)


### Documentation

* the absence rules cover every operator, not the three they named ([#173](https://github.com/energy-models/math-spec/issues/173)) ([3266a5b](https://github.com/energy-models/math-spec/commit/3266a5bbfb5df657f4a1a417f8ce5206ee986227))

## [0.0.0-alpha.29](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.28...v0.0.0-alpha.29) (2026-08-27)


### Features

* **language:** dimension members and lookup maps come from the data, rather than from the file ([#169](https://github.com/energy-models/math-spec/issues/169)) ([f3c4e5f](https://github.com/energy-models/math-spec/commit/f3c4e5fa492ece1ae0af1ac27e7b0a36266a287a))

## [0.0.0-alpha.28](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.27...v0.0.0-alpha.28) (2026-08-27)


### Bug Fixes

* the ac-dc-meshed rung states its network, so the reference run needs no download ([#166](https://github.com/energy-models/math-spec/issues/166)) ([abf734c](https://github.com/energy-models/math-spec/commit/abf734c8cd294935907455048a39da585cca56e1))

## [0.0.0-alpha.27](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.26...v0.0.0-alpha.27) (2026-08-27)


### Bug Fixes

* the linearized rung states its three caps as rows and starts one unit cold, so every block it declares is built ([#162](https://github.com/energy-models/math-spec/issues/162)) ([cb4863f](https://github.com/energy-models/math-spec/commit/cb4863f35f71a97c44703390335121200273a4f6))

## [0.0.0-alpha.26](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.25...v0.0.0-alpha.26) (2026-08-27)


### Features

* a snapshot is a timestamp, in the file and in every rung's network ([#159](https://github.com/energy-models/math-spec/issues/159)) ([dd5122e](https://github.com/energy-models/math-spec/commit/dd5122ec2184bdaf3145e56949e42a6fa0612948))

## [0.0.0-alpha.25](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.24...v0.0.0-alpha.25) (2026-08-27)


### Features

* rung 11 — PyPSA's ac-dc-meshed example, whole ([#151](https://github.com/energy-models/math-spec/issues/151)) ([a133044](https://github.com/energy-models/math-spec/commit/a1330441ba7926aeedc086afa48f2efa8971fa10))
* rung 12 — linearized unit commitment, a file of its own ([#152](https://github.com/energy-models/math-spec/issues/152)) ([69b926e](https://github.com/energy-models/math-spec/commit/69b926e64b2431ad723b92e614b4c43523525253))
* rung 13 — transmission losses in tangent form, a file of its own ([#153](https://github.com/energy-models/math-spec/issues/153)) ([379ce23](https://github.com/energy-models/math-spec/commit/379ce2316b2146ca064bcc3bac0d3ea0bd995011))
* rung 14 — two-stage stochastic with CVaR, a file of its own ([#154](https://github.com/energy-models/math-spec/issues/154)) ([41b427d](https://github.com/energy-models/math-spec/commit/41b427daa7525f7fd6368488e005e0a42983f3fd))
* rung 15 — investment periods with a growth limit, a file of its own ([#155](https://github.com/energy-models/math-spec/issues/155)) ([285aac3](https://github.com/energy-models/math-spec/commit/285aac35bda2ee69a2872a6b20618f5827c3d19f))

## [0.0.0-alpha.24](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.23...v0.0.0-alpha.24) (2026-08-26)


### Features

* PyPSA in one file — every rung stated, shown beside its data, and solved to the same objective on both lanes ([#122](https://github.com/energy-models/math-spec/issues/122)) ([46544e3](https://github.com/energy-models/math-spec/commit/46544e3d405d8ed1f982053934c3d033e2ccbe19))

## [0.0.0-alpha.23](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.22...v0.0.0-alpha.23) (2026-08-26)


### Bug Fixes

* **docs:** the homepage feature cards render as cards rather than as loose rules and paragraphs ([#145](https://github.com/energy-models/math-spec/issues/145)) ([b88e5dc](https://github.com/energy-models/math-spec/commit/b88e5dc8883f0bc6bc0f5809c688139055715f57))

## [0.0.0-alpha.22](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.21...v0.0.0-alpha.22) (2026-08-26)


### Features

* a piecewise method answers which curvature it is exact for ([#135](https://github.com/energy-models/math-spec/issues/135)) ([6f0fff1](https://github.com/energy-models/math-spec/commit/6f0fff1bc29fe0a958999579b08a5d0ca4a42848))

## [0.0.0-alpha.21](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.20...v0.0.0-alpha.21) (2026-08-26)


### Documentation

* **language:** the absence page is half the length and shows each rule on a model ([#127](https://github.com/energy-models/math-spec/issues/127)) ([147788a](https://github.com/energy-models/math-spec/commit/147788af0d8f912ed3442e56392b3ef3e994a7ed))

## [0.0.0-alpha.20](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.19...v0.0.0-alpha.20) (2026-08-26)


### Documentation

* the language knows nothing about sinks ([#118](https://github.com/energy-models/math-spec/issues/118)) ([886a854](https://github.com/energy-models/math-spec/commit/886a85458a977706ee773f53d8dd75cfbbd7e125))

## [0.0.0-alpha.19](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.18...v0.0.0-alpha.19) (2026-08-26)


### Bug Fixes

* **typeset:** a string value in a where clause prints as a quoted label ([#114](https://github.com/energy-models/math-spec/issues/114)) ([9be22c1](https://github.com/energy-models/math-spec/commit/9be22c1f979c8d887e91cef302b2b63570fcbae0))

## [0.0.0-alpha.18](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.17...v0.0.0-alpha.18) (2026-08-26)


### Refactoring

* **parser:** one number rule, one amount table, and a namespace nothing builds by hand ([#106](https://github.com/energy-models/math-spec/issues/106)) ([f775a07](https://github.com/energy-models/math-spec/commit/f775a07cf8f5159dd8df973f995b8dad87fd01ef))
* **schema:** one wording for an undeclared dimension, and the front door validates once ([#105](https://github.com/energy-models/math-spec/issues/105)) ([69e42db](https://github.com/energy-models/math-spec/commit/69e42db6f453b9caff349ddf109ee77aed3617fa))
* the stack's own additions say less and repeat nothing ([#102](https://github.com/energy-models/math-spec/issues/102)) ([119e588](https://github.com/energy-models/math-spec/commit/119e5884a576264c38c8455c625908ee09d057c9))
* **typeset:** Markdown is LaTeX's math with its own document layer, and a step merges itself ([#107](https://github.com/energy-models/math-spec/issues/107)) ([1ca9178](https://github.com/energy-models/math-spec/commit/1ca9178b82f629bd39170e884b82265c7935b8de))

## [0.0.0-alpha.17](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.16...v0.0.0-alpha.17) (2026-08-25)


### Bug Fixes

* **language:** a link takes any affine expression, an uncalled template hides no typo, and degree is decided at load ([#91](https://github.com/energy-models/math-spec/issues/91)) ([a653056](https://github.com/energy-models/math-spec/commit/a6530562d59b4ac134ef4fd051ae1c9aea5f1b2c))
* **parser:** a negation is over a power, a keyword is given once, and an amount is a number or a name ([#88](https://github.com/energy-models/math-spec/issues/88)) ([4bf994c](https://github.com/energy-models/math-spec/commit/4bf994ce4700b634e970b49e8e10e705c479a65f))
* **schema:** every refusal of a malformed file is a SchemaError, and an empty declared map survives a round trip ([#89](https://github.com/energy-models/math-spec/issues/89)) ([ee07736](https://github.com/energy-models/math-spec/commit/ee07736babd79b2d0f5f99f6c9d7c25a2c98dc9f))
* **schema:** two literal bounds that cross are refused at load ([#97](https://github.com/energy-models/math-spec/issues/97)) ([30589ba](https://github.com/energy-models/math-spec/commit/30589ba4bf61e640c8f3778e34d5bd768e807e2c))
* **typeset:** a sum under its own dimension takes a fresh index, and prose escapes its markup ([#92](https://github.com/energy-models/math-spec/issues/92)) ([20c7076](https://github.com/energy-models/math-spec/commit/20c7076511c5a3ef74dc06fe0d11888f292f1b2d))


### Refactoring

* the tree describes this package, not the project it was cut from ([#94](https://github.com/energy-models/math-spec/issues/94)) ([9673f9a](https://github.com/energy-models/math-spec/commit/9673f9aef6bc7902439d7842c83a3fd95c29895e))

## [0.0.0-alpha.16](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.15...v0.0.0-alpha.16) (2026-08-25)


### Refactoring

* dead branches, an unused depth cap and prose about a parent project are gone ([#86](https://github.com/energy-models/math-spec/issues/86)) ([f31f3b0](https://github.com/energy-models/math-spec/commit/f31f3b00869131f587071a3ede24fa636cf175d7))

## [0.0.0-alpha.15](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.14...v0.0.0-alpha.15) (2026-08-25)


### Documentation

* the title rules are written for the changelog reader ([#79](https://github.com/energy-models/math-spec/issues/79)) ([fdb52e4](https://github.com/energy-models/math-spec/commit/fdb52e49dcd69be775e4be3e1860f4339a6283af))

## [0.0.0-alpha.14](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.13...v0.0.0-alpha.14) (2026-08-25)


### Documentation

* AGENTS.md says what a change here is held to ([#76](https://github.com/energy-models/math-spec/issues/76)) ([5e142f5](https://github.com/energy-models/math-spec/commit/5e142f5c9d41588bac44b9cce769995364f3a94a))

## [0.0.0-alpha.13](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.12...v0.0.0-alpha.13) (2026-08-25)


### Bug Fixes

* refuse a str or bool parameter where arithmetic wants a number ([#71](https://github.com/energy-models/math-spec/issues/71)) ([9b320fd](https://github.com/energy-models/math-spec/commit/9b320fd385d6300df3dadb14be4c9317a9241da0))

## [0.0.0-alpha.12](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.11...v0.0.0-alpha.12) (2026-08-25)


### Documentation

* a named offset needs no edge=, the limitation it named is gone ([#68](https://github.com/energy-models/math-spec/issues/68)) ([d91a0c3](https://github.com/energy-models/math-spec/commit/d91a0c37803906848808c49310356004740b8172)), closes [#64](https://github.com/energy-models/math-spec/issues/64)

## [0.0.0-alpha.11](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.10...v0.0.0-alpha.11) (2026-08-25)


### Bug Fixes

* enforce the two rules a named offset or width was always said to obey ([#61](https://github.com/energy-models/math-spec/issues/61)) ([5bd92dc](https://github.com/energy-models/math-spec/commit/5bd92dc47630d1fb8572d18e80060446c257727c)), closes [#58](https://github.com/energy-models/math-spec/issues/58)
* let sum_back stop at each group's edge, as its checks already assumed ([#65](https://github.com/energy-models/math-spec/issues/65)) ([cb58e88](https://github.com/energy-models/math-spec/commit/cb58e885221484f41804b33d47b1004874565ae4))
* refuse a negated named amount, and one read where there is no coordinate ([#63](https://github.com/energy-models/math-spec/issues/63)) ([15d9c25](https://github.com/energy-models/math-spec/commit/15d9c252e2126278f2547c9df399edf85bd44df3)), closes [#62](https://github.com/energy-models/math-spec/issues/62)

## [0.0.0-alpha.10](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.9...v0.0.0-alpha.10) (2026-08-24)


### Features

* pin the eight names that keep this package and its consumer in step ([#51](https://github.com/energy-models/math-spec/issues/51)) ([15a354b](https://github.com/energy-models/math-spec/commit/15a354b1173f105d85113db6abc2f4e5ac28a6e3))


### Refactoring

* name the groups a pass asks about, and spell each operator once ([#52](https://github.com/energy-models/math-spec/issues/52)) ([e35c46c](https://github.com/energy-models/math-spec/commit/e35c46c128a29a620c9ed562684cf1dd43a08274))
* the package is `typesetting`, the function stays `typeset` ([#54](https://github.com/energy-models/math-spec/issues/54)) ([a1d9599](https://github.com/energy-models/math-spec/commit/a1d95994333b25ac03f75f47eb2b376a03af6593))

## [0.0.0-alpha.9](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.8...v0.0.0-alpha.9) (2026-08-23)


### Features

* position(dim) replaces index(dim, i), converting on the left ([#31](https://github.com/energy-models/math-spec/issues/31)) ([8f78ac5](https://github.com/energy-models/math-spec/commit/8f78ac54f5ff6a790cff4d4b730bb2abd27bef7c))

## [0.0.0-alpha.8](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.7...v0.0.0-alpha.8) (2026-08-23)


### Features

* upright is what the model is given, italic is what the solver chooses ([#44](https://github.com/energy-models/math-spec/issues/44)) ([cbccc68](https://github.com/energy-models/math-spec/commit/cbccc68bef12cb4931f66a9447a71a9cb1174158))

## [0.0.0-alpha.7](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.6...v0.0.0-alpha.7) (2026-08-23)


### Bug Fixes

* the notation page is generated again, and something says so ([#41](https://github.com/energy-models/math-spec/issues/41)) ([3dad75e](https://github.com/energy-models/math-spec/commit/3dad75e136a91025c1d24cf1cdb13c4894c85c15))

## [0.0.0-alpha.6](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.5...v0.0.0-alpha.6) (2026-08-23)


### Documentation

* an Examples section, each model beside the math it prints ([#38](https://github.com/energy-models/math-spec/issues/38)) ([66bfae4](https://github.com/energy-models/math-spec/commit/66bfae482a0ae9b1010b02d26e5316cf72da17dd))

## [0.0.0-alpha.5](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.4...v0.0.0-alpha.5) (2026-08-22)


### Bug Fixes

* to_markdown printed TeX's em-dash ligature, not an em dash ([#34](https://github.com/energy-models/math-spec/issues/34)) ([226407a](https://github.com/energy-models/math-spec/commit/226407a9e0e08575041b32d388288ee456d231d3))

## [0.0.0-alpha.4](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.3...v0.0.0-alpha.4) (2026-08-21)


### Refactoring

* extract the language and typeset from lpspec ([#17](https://github.com/energy-models/math-spec/issues/17)) ([b997193](https://github.com/energy-models/math-spec/commit/b9971930a95a9b6c80938aaff0224d4a0f2e4ff3))

## [0.0.0-alpha.3](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.2...v0.0.0-alpha.3) (2026-08-21)


### Bug Fixes

* stop prettier rewriting what release-please generates ([#27](https://github.com/energy-models/math-spec/issues/27)) ([7486555](https://github.com/energy-models/math-spec/commit/7486555f199f105d1cb6d29a141bbbd3cfedead2))

## [0.0.0-alpha.2](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.1...v0.0.0-alpha.2) (2026-08-21)


### Bug Fixes

* the release notes landed inside an HTML comment ([#25](https://github.com/energy-models/math-spec/issues/25)) ([c33dc24](https://github.com/energy-models/math-spec/commit/c33dc241e12446f2433d600c7afc109063cd3656))

## [0.0.0-alpha.1](https://github.com/energy-models/math-spec/compare/v0.0.0-alpha.0...v0.0.0-alpha.1) (2026-08-21)

### Bug Fixes

- stop the release build silently shipping a 0.0.0 wheel ([#23](https://github.com/energy-models/math-spec/issues/23)) ([a801b00](https://github.com/energy-models/math-spec/commit/a801b00061d306661d31b455ed2980fd0dfbeda9))

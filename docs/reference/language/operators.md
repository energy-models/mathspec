<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Operators

This page describes the four operators of the expression grammar, `sum`, `at`,
`shift` and `sum_back`, and what mathspec refuses in each call.

An operator is a construct built into the language, such as `sum`
([operator](../glossary.md#operator)). The four operators below act on
arithmetic expressions, and `count`, `position` and the comparisons act in a
[condition](expressions.md#conditions).

A [reported expression](named.md#reported-expressions) may also call
[`dual`](named.md#dual), which reads the dual of a constraint after the solver
runs.

A file cannot add an operator, and only
[a change to mathspec](../../about/limits.md) adds one. A
[macro](named.md#macros) can combine the operators that exist.

| Operator                                                   | Result                                                                                                                                                        |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sum(array)`                                               | `sum` removes every [dimension](dimensions.md) of `array`. The result is a scalar                                                                              |
| `sum(array, over=dim)`                                     | `sum` removes `dim`                                                                                                                                           |
| `sum(array, over=[a, …])`                                  | `sum` removes each dimension in the list                                                                                                                      |
| `sum(array, over=dim, by=dimension[c])`                     | `sum` removes `dim`, and groups the result by the column `c` of the [dimension table](mappings.md#the-dimension-table) of `dimension`. The call joins on the other key columns, so `array` and the result are indexed over them |
| `sum(array, over=[dim, …], by=dimension[c, …])`             | The call does the same with several dimensions and several columns of one dimension table, joins on them together, and groups by their product                            |
| `at(array, by=dimension[c])`                                | The result is `array` read at the label in column `c` of the dimension table of `dimension`, once per label of `dimension`. The result gains `dimension`                                                |
| `at(array, by=dimension[c], missing=v)`                     | The result is the same, with the number `v` where the bare `at` is [absent](absence.md): where the dimension table has no row, or `array` has no value at the label |
| `shift(array, along=dim, offset=n)`                        | The result is the value `n` positions earlier along `dim`, and the vacated edge is [absent](absence.md)                                                                         |
| `shift(array, along=dim, offset=n, edge='wrap')`           | The result is the value `n` positions earlier, counted cyclically, so nothing is vacated                                                                                    |
| `shift(array, along=dim, offset=n, edge=v)`                | The result is the value `n` positions earlier, with the number `v` at the vacated edge                                                                                      |
| `shift(array, along=dim, offset=p, edge=…)`                | The result is the value `p` positions earlier, with `p` an integer parameter read per entity                                                                                |
| `shift(array, along=dim, offset=n, within=dimension[c])`    | The result is the value `n` positions earlier inside each group that column `c` of the dimension table of `dimension` makes. Neighbours, edges and a wrap all belong to that group                 |
| `sum_back(array, along=dim, window=n)`                     | The result is the sum of the last `n` positions along `dim`, ending at the position being written                                                                           |
| `sum_back(array, along=dim, window=p)`                     | The result is the sum of the last `p` positions, with `p` an integer parameter read per row                                                                                 |
| `sum_back(array, along=dim, window=p, edge='wrap')`        | Instead of stopping short at its start, the window reaches around the dimension                                                                               |
| `sum_back(array, along=dim, window=n, within=dimension[c])` | The window stays inside each group that column `c` of the dimension table of `dimension` makes                                                                                       |

`array` is any expression with the right dimensions, such as a parameter or a
variable. [Every operator as math](#every-operator-as-math) lists the typeset
form of each row of the table.

## `sum`

`sum` adds the values of an expression along one or more dimensions, and
removes those dimensions from the result. Each row of the result is the sum of
the values that share its coordinates, and no value moves between rows.
`array` must be indexed over each dimension in `over=`, and a list contains
each dimension once. `sum(x, over=[a, b])` is the same as
`sum(sum(x, over=a), over=b)`, and the [typesetter](../typeset.md) prints it as
one sum over both sets.

With `by=`, the sum adds up each group that a column of a
[dimension table](mappings.md#the-dimension-table) makes, such as a
[mapping](mappings.md), and the result is indexed over that column. The balance at each bus (a nodal balance) is one
`sum(by=)` per kind of component:

```yaml
dimensions:
  bus: { dtype: str }
  generator: { dtype: str }
  line: { dtype: str }
mappings:
  generator:
    bus: { dim: bus }
  line:
    bus0: { dim: bus }
    bus1: { dim: bus }
parameters:
  load: { dims: [bus] }
  cost: { dims: [generator] }
variables:
  p: { dims: [generator], bounds: { lower: 0 } }
  f: { dims: [line] }
constraints:
  nodal_balance:
    dims: [bus]
    expression: >-
      sum(p, over=generator, by=generator[bus])
      + sum(f, over=line, by=line[bus1])
      - sum(f, over=line, by=line[bus0])
      == load
objective: { sense: minimize, expression: "sum(p * cost, over=generator)" }
```

```math
\sum_{g \in \mathcal{G} \,:\, \mathrm{bus}(g) = b} p_{g} + \sum_{l \in \mathcal{L} \,:\, \mathrm{bus1}(l) = b} f_{l} - \left( \sum_{l \in \mathcal{L} \,:\, \mathrm{bus0}(l) = b} f_{l} \right) = \mathrm{load}_{b} \qquad \forall\, b \in \mathcal{B}
```

<figure class="diagram">
--8<-- "docs/static/operators-sum.svg"
</figure>

With the data in the figure, the sum by `generator[bus]` adds `p` of `wind`
and `gas` at bus `north`. The line `l1` leaves `north` and enters `south`. Each sum
removes `generator` or `line` and adds `bus`, so the constraint is indexed over
`bus` alone.

At load, mathspec refuses `sum(x)` over an expression that has no dimension. With a
parameter `total: { dims: [] }` added to the spec above, and the constraint
`r: { dims: [], expression: "sum(p) <= sum(total)" }`, mathspec prints:

```text
Constraint 'r': sum() has no over= or by=, and its operand has no dimensions to sum over. Remove the sum.
```

The scalar `total` has nothing to add up, so mathspec suggests the rewrite: no
sum.

!!! info "See also"

    - [How a dimension table is used](mappings.md#how-a-dimension-table-is-used), for
      the dimensions that a call through a dimension table joins on, and those its result
      has.

## `at`

`at` takes, for each label of a dimension, the value of an expression at the
label that a column of its [dimension table](mappings.md#the-dimension-table)
gives it. `at` adds nothing up (a [lookup](mappings.md#lookups)), and takes
one row for each label. Here `at` takes, for every line, the build decision of
its bus:

```yaml
dimensions:
  bus: { dtype: str }
  line: { dtype: str }
mappings:
  line:
    bus: { dim: bus }
parameters:
  cap: { dims: [line] }
variables:
  build: { dims: [bus], domain: binary }
  f: { dims: [line] }
constraints:
  flow_needs_build:
    dims: [line]
    expression: f <= cap * at(build, by=line[bus])
objective: { sense: minimize, expression: "sum(build, over=bus)" }
```

```math
f_{l} \le \mathrm{cap}_{l} \cdot \mathit{build}_{\mathrm{bus}(l)} \qquad \forall\, l \in \mathcal{L}
```

<figure class="diagram">
--8<-- "docs/static/operators-at.svg"
</figure>

`at` removes the dimension of the column in `by=`, `bus`, and adds the
subject, `line`, so `build` is read once per line.

### `at` by an alias

On an expression over an [alias](dimensions.md#alias), `at` by the
[column of the alias](dimensions.md#the-dimension-table-of-the-alias) renames
the alias onto its dimension. Each label goes to the same label, so `at`
changes no value and adds nothing up. Here `export` is over `from_region`, an
alias of `region`:

```yaml
dimensions:
  region: { dtype: str }
  from_region: { alias: region }
variables:
  export: { dims: [from_region] }
  import: { dims: [region] }
constraints:
  balance:
    dims: [region]
    expression: import == at(export, by=region[from_region])
```

```math
\mathit{import}_{r} = \mathit{export}_{r} \qquad \forall\, r \in \mathcal{R}
```

`at(export, by=region[from_region])` removes `from_region` and adds `region`,
so `export` prints with the index of `region`.
`sum(export, over=from_region, by=from_region[region])` has the same result,
with one term for each region, and the typesetter prints it as a sum.

### `at` by the members of a dimension

A dimension can list its [members](dimensions.md#over). On an expression over
such a dimension, `at` by every member spreads the expression onto the
members: the value of each tuple goes to the labels of its members. `at` adds
nothing up here either. The dimension goes, and each member arrives as its own
dimension:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  connection: { over: [unit, port], missing: absent }
variables:
  flow: { dims: [connection], bounds: { lower: 0 } }
  metered: { dims: [unit, port], bounds: { lower: 0 } }
constraints:
  meter:
    dims: [unit, port]
    expression: metered == at(flow, by=connection[unit, port])
objective: { sense: minimize, expression: sum(metered) }
```

```math
\mathit{metered}_{p,u} = \mathit{flow}_{\left( p,\ u \right)} \qquad \forall\, p \in \mathcal{P},\ u \in \mathcal{U}
```

<figure class="diagram">
--8<-- "docs/static/operators-at-members.svg"
</figure>

With three connections of data, the unit `u2` has no port `in`. The result
of `at` is [absent](absence.md#how-absence-travels) there, so `meter` has no
row for `u2` and `in`. The `sum` by the same columns has a row there, and its
value is `0`.

`by=` lists every member, in any order. With
`sum(metered, over=port) == at(flow, by=connection[unit])` over `[unit]`,
mathspec prints:

```text
Constraint 'meter': at(by=connection[unit]) lists ['unit'] of the members ['port', 'unit'] of 'connection', and the operand is over 'connection'. List every member to spread the operand onto them: at(flow, by=connection[port, unit]). To add up over ['port'], write sum(flow, over=connection, by=connection[unit]).
```

mathspec suggests both rewrites: the full list, or the sum to the one member.

A member arrives as its own dimension. A dimension that lists one set twice
lists an [alias](dimensions.md#alias) beside it, as
`trade: { over: [from_region, region] }`, so
`at(moved, by=trade[from_region, region])` is over `from_region` and `region`.

On an expression that is not over the dimension, `at` is a lookup, and the
expression sets which [view of the dimension table](dimensions.md#the-two-views-of-the-dimension-table)
the call reads:

| The expression is over…                      | `at` reads the view…   | The result is over… |
| -------------------------------------------- | ---------------------- | ------------------- |
| a member that `by=` does not name            | keyed by the members   | the members         |
| no member, or only members that `by=` names  | keyed by the dimension | the dimension       |

In the first row, `by=` names mappings only. The call joins on them and on
each member that the expression is over, and the other members arrive. With
`zoning: { over: [generator, snapshot] }`, a mapping `zone` of `zoning`, and
`zone_cap` over `[snapshot, zone]`:

| Call                                                           | The result is over      |
| -------------------------------------------------------------- | ----------------------- |
| `at(zone_cap, by=zoning[zone])`                                | `[generator, snapshot]` |
| `at(zone_cap, by=zoning[snapshot, zone])`                      | `[zoning]`              |
| `at(cap, by=zoning[zone])`, with `cap` over `[zone]`           | `[zoning]`              |
| `at(at(cap, by=zoning[zone]), by=zoning[generator, snapshot])` | `[generator, snapshot]` |

The first call reads `zone_cap` at the zone of each pair that `zoning` lists,
and at the snapshot of the pair. Its result is
[absent](absence.md#how-absence-travels) at a pair that `zoning` does not
list. The second call names the member, so it
[takes the value at the members of each tuple](dimensions.md#the-dimension-table-of-a-dimension-with-members).
`cap` is over no member, so the third call is over `zoning`, and the fourth
spreads it.

A call that names one member reads the expression at each tuple, so it names
every member that the expression is over. With `quota` over
`[generator, snapshot, zone]` and `at(quota, by=zoning[snapshot, zone])`,
mathspec prints:

```text
Named expression 'local': at(by=zoning[snapshot, zone]) is over 'zoning' and its member 'generator', so the expression would pair every zoning with every generator. Read 'generator' through 'zoning' too: at(quota, by=zoning[snapshot, zone, generator]).
```

### `missing=`

`missing=` sets a number for `at` where the lookup reads nothing, so the row
stays where the bare `at` is absent. A lookup reads nothing where the dimension
table has no row for the label, or where the expression has no value at the
label in that row. Where the lookup reads a value, `missing=` changes nothing.
With `missing=0`, the constraint `meter` from
[`at` by the members of a dimension](#at-by-the-members-of-a-dimension) is:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  connection: { over: [unit, port], missing: absent }
variables:
  flow: { dims: [connection], bounds: { lower: 0 } }
  metered: { dims: [unit, port], bounds: { lower: 0 } }
constraints:
  meter:
    dims: [unit, port]
    expression: metered == at(flow, by=connection[unit, port], missing=0)
objective: { sense: minimize, expression: sum(metered) }
```

```math
\mathit{metered}_{p,u} = \begin{cases} \mathit{flow}_{\left( p,\ u \right)} & \text{if } \mathit{flow}_{\left( p,\ u \right)} \text{ exists} \\ 0 & \text{otherwise} \end{cases} \qquad \forall\, p \in \mathcal{P},\ u \in \mathcal{U}
```

With three connections of data, `meter` has a row for `u2` and `in`,
`metered[u2, in] == 0`, which the `sum` by the same columns also has.

`missing=` takes a number, or `'absent'`, which is the same as leaving it out.
Over a variable it takes `0` only, as [`edge=`](#shift) does. With
`missing=1` in `meter`, mathspec prints:

```text
Constraint 'meter': at(missing=1) reads a variable, and over a variable only missing=0 is allowed. Write missing=0, and add the constant to the expression.
```

A lookup in a `where:` is false where it reads nothing, and takes no
`missing=`.

For a tool that builds the model (an [engine](../glossary.md#tool)) and cannot
fill a lookup, [`footprint.fills`](../reading.md#footprint) lists the dimension
tables that `at` with `missing=` reads through.

## `shift`

`shift` takes the value of an expression a number of positions earlier along
an [ordered](dimensions.md#ordered) dimension. `shift` counts positions in the
order of the dimension, not labels. Only the values move, and the result has
the [coordinates](../glossary.md#coordinate) of the expression. `edge=` sets
the value at a coordinate where nothing moved in. Here `edge='wrap'` makes a store cyclic, so the first
snapshot takes the value of the last:

```yaml
dimensions:
  snapshot: { dtype: int, ordered: true }
  storage: { dtype: str }
parameters:
  eta: { dims: [storage] }
variables:
  soc: { dims: [snapshot, storage], bounds: { lower: 0 } }
  charge: { dims: [snapshot, storage], bounds: { lower: 0 } }
  discharge: { dims: [snapshot, storage], bounds: { lower: 0 } }
constraints:
  storage_balance:
    dims: [snapshot, storage]
    expression: soc == shift(soc, along=snapshot, offset=1, edge='wrap') + charge * eta - discharge
objective: { sense: minimize, expression: sum(charge) }
```

```math
\mathit{soc}_{t,s} = \mathit{soc}_{t \ominus 1,s} + \mathit{charge}_{t,s} \cdot \mathrm{eta}_{s} - \mathit{discharge}_{t,s} \qquad \forall\, t \in \mathcal{T},\ s \in \mathcal{S}
```

<figure class="diagram">
--8<-- "docs/static/operators-shift.svg"
</figure>

With three snapshots of data, snapshot 0 of the storage `battery` takes the value of the last snapshot. Each later snapshot takes the value of the one before it. The legend of the typeset
document defines $`t \ominus k`$ as $`t-k`$, counted cyclically.

Without `edge=`, the vacated coordinate is absent, so a row that uses it is
also [absent](absence.md#how-absence-travels).

Over a variable, the only numeric edge of a `shift` is `0`. With the
constraint `r: soc >= shift(soc, along=snapshot, offset=1, edge=5)` over
`[snapshot, storage]` in the spec above, mathspec prints:

```text
Constraint 'r': shift(edge=5) reads a variable, and over a variable only edge=0 is allowed. Write edge=0, and add the constant to the expression.
```

mathspec suggests the rewrite: `edge=0`, with the constant `5` in the
expression.

At load, mathspec refuses a `shift` with no `edge=` over an expression with no
variable. With a parameter `inflow` over `[snapshot, storage]` added to the spec
above, and `r: soc >= shift(inflow, along=snapshot, offset=1)`, mathspec prints
three rewrites:

```text
Constraint 'r': shift() over an expression with no variable leaves the vacated positions with no value. Write which you mean:
  shift(x, along=d, offset=n, edge='wrap')   the dimension really is cyclic
  shift(x, along=d, offset=n, edge=0)        the vacated positions contribute zero
  ...and a where: excluding them        the vacated rows should not exist at all
A where: alone does not remove this refusal, and edge=0 alone keeps a row whose bound is that zero.
```

Each rewrite is one meaning of the vacated positions: a cyclic dimension, a
zero, or no row.

!!! info "See also"

    - [Absence and where](absence.md) for how an absent edge travels through the
      rest of an expression.
    - [State a rule that differs by case](../../howto/cases.md) for an initial
      condition written as an entry of its own.

### `within=`

`within=` takes a [partition](mappings.md#partitions), such as one into
seasons, and the neighbour of a coordinate is then the one before it in its own
group:

```yaml
dimensions:
  snapshot: { dtype: int, ordered: true }
  season: { dtype: str }
mappings:
  snapshot:
    season: { dim: season }
parameters:
  inflow: { dims: [snapshot] }
variables:
  soc: { dims: [snapshot], bounds: { lower: 0 } }
constraints:
  season_balance:
    dims: [snapshot]
    expression: soc == shift(soc, along=snapshot, offset=1, edge='wrap', within=snapshot[season]) + inflow
objective: { sense: minimize, expression: sum(soc) }
```

```math
\mathit{soc}_{t} = \mathit{soc}_{t \ominus^{\mathrm{season}(t)} 1} + \mathrm{inflow}_{t} \qquad \forall\, t \in \mathcal{T}
```

<figure class="diagram">
--8<-- "docs/static/operators-shift-within.svg"
</figure>

The first snapshot of each season takes the value of the last snapshot of the
same season. Every `edge=` setting applies one group at a time, and a
coordinate in no group is absent under every `edge=`.

### `offset=` from a parameter

A parameter as offset states a construction lead time, a transit time, or any
other delay that is a column of the data:

```yaml
dimensions:
  technology: { dtype: str }
  month: { dtype: int, ordered: true }
parameters:
  lead: { dims: [technology], dtype: int }
  demand: { dims: [technology, month] }
variables:
  order:
    dims: [technology, month]
    bounds: { lower: 0 }
constraints:
  arrives_after_its_lead:
    dims: [technology, month]
    expression: shift(order, along=month, offset=lead, edge=0) >= demand
objective: { sense: minimize, expression: sum(order) }
```

```math
\mathit{order}_{m \boxminus_{0} \mathrm{lead},t} \ge \mathrm{demand}_{m,t} \qquad \forall\, m \in \mathcal{M},\ t \in \mathcal{T}
```

<figure class="diagram">
--8<-- "docs/static/operators-shift-offset.svg"
</figure>

For each technology, the shift takes `order` `lead` months back, and
$`m \boxminus_{0} k`$ is $`m-k`$ with `0` past the edge.

mathspec refuses the
file at load for any of five faults of the parameter. With `lead` declared
`dtype: float`, mathspec prints:

```text
Constraint 'arrives_after_its_lead': shift(offset=lead) counts positions, but 'lead' is declared dtype: float. Declare it dtype: int.
```

An offset is a count of positions, so `lead` must be `dtype: int`.

The offset may not vary along the dimension that the shift moves along. With `lead`
declared over `[technology, month]`, mathspec prints:

```text
Constraint 'arrives_after_its_lead': shift(offset=lead) steps along 'month', and 'lead' is declared over ['month', 'technology']. Declare 'lead' over dims without 'month'.
```

`lead` then varies along `month`, the dimension that the shift moves along.

mathspec reads the offset over the dimensions of the shifted expression, and
over the dimension that a [`within=`](#within) column groups into. At load,
mathspec refuses an offset over any other dimension. With a dimension
`period`, a mapping `month: { period: { dim: period } }`, and `lead` declared
over `[period]`, the spec loads under `within=month[period]`, with one offset
per period. Without the `within=` on the shift, mathspec refuses the file and
prints:

```text
Constraint 'arrives_after_its_lead': shift(offset=lead): 'lead' varies over ['period'], which the expression does not carry (dims ['month', 'technology']). Declare 'lead' over dims the expression carries, or group by a mapping into one of ['period'].
```

`period` is neither a dimension of `order` nor a group of a `within=`.

mathspec also refuses an offset over a dimension that is both. With `order`
over `[technology, month, period]`, where `period` is when the contract was
signed, and `lead` over `[period]`, mathspec prints:

```text
Constraint 'arrives_after_its_lead': shift(offset=lead): 'lead' varies over ['period'], which the expression carries and within= groups into, so the row and its group can give different offsets. Use an alias of ['period'] in the expression or in the mapping, and declare 'lead' over the one you mean.
```

A row then has two periods: when the contract was signed, and the period that
the month is in. An [alias](dimensions.md#alias) gives each its own name. With
`contract_period: { alias: period }` and `order` over
`[technology, month, contract_period]`, `lead` over `[contract_period]` is the
offset of the contract, and `lead` over `[period]` is the offset of the month.

An offset may not negate the parameter, and with `offset=-lead` mathspec
prints:

```text
Constraint 'arrives_after_its_lead': shift(offset=-lead) negates a named offset. Negate the values of the parameter instead.
```

mathspec suggests the rewrite: the values of `lead`, negated in the data.

## `sum_back`

`sum_back` sums the last `window` positions along an
[ordered](dimensions.md#ordered) dimension, ending at the position being
written. `sum_back` states the hours a started unit stays on (a minimum up
time), a rolling budget or a delivery horizon. The dimension **stays** in the
result, and with a window of `1` the result is `array`.

```yaml
dimensions:
  unit: { dtype: str }
  hour: { dtype: int, ordered: true }
parameters:
  min_up: { dims: [unit], dtype: int }
variables:
  started: { dims: [unit, hour], domain: binary }
  on: { dims: [unit, hour], domain: binary }
constraints:
  stays_up_its_own_time:
    dims: [unit, hour]
    expression: sum_back(started, along=hour, window=min_up) <= on
objective: { sense: minimize, expression: sum(on) }
```

```math
\sum_{h' \in \mathcal{H} \,:\, 0 \le h - h' < \mathrm{min\_up}} \mathit{started}_{h',u} \le \mathit{on}_{h,u} \qquad \forall\, h \in \mathcal{H},\ u \in \mathcal{U}
```

<figure class="diagram">
--8<-- "docs/static/operators-sum-back.svg"
</figure>

A unit that started in any of the last `min_up` hours must be on, and each unit
has its own window length.

A window given as a parameter is `dtype: int`. It may vary along the dimension
being summed, and the position being written then sets the length. With `min_up`
declared over `[unit, hour]`, the window that ends at hour `h` has the length
`min_up` at `h`:

```math
\sum_{h' \in \mathcal{H} \,:\, 0 \le h - h' < \mathrm{min\_up}_{h,u}} \mathit{started}_{h',u} \le \mathit{on}_{h,u} \qquad \forall\, h \in \mathcal{H},\ u \in \mathcal{U}
```

With a [`within=`](#within), a width may also vary over the dimension that the
column groups into. If the expression has that dimension too, mathspec refuses
the width, as it does [an offset](#offset-from-a-parameter).

Without `edge=`, a window that reaches past the start of the dimension is
**short**, and no row is lost. `edge=` takes `'wrap'` or nothing, and `'wrap'` makes the window reach
around to the end. With `edge=0`, mathspec prints:

```text
Constraint 'stays_up_its_own_time': sum_back(edge=...) takes 'wrap' or nothing. To add a constant, write it in the expression.
```

mathspec suggests the rewrite: the constant, written in the expression.

As for [`shift`](#within), `within=` takes a
[partition](mappings.md#partitions), and the window then stays inside each
group.

## Every operator as math

The typesetter prints each form from the smallest spec that uses it.

<!-- Generated by tools/spec_math.py from examples/operators/. Regenerate with `pixi run python -m tools.spec_math`. -->

<!-- operator-math:begin -->
| Operator | Renders as |
|---|---|
| `sum(array)` | $`\sum_{g \in \mathcal{G},\ t \in \mathcal{T}} p_{g,t} \le \mathrm{budget}`$ |
| `sum(array, over=dim)` | $`\sum_{g \in \mathcal{G}} p_{g,t} \le \mathrm{limit}_{t} \qquad \forall\, t \in \mathcal{T}`$ |
| `sum(array, over=[a, …])` | $`\sum_{g \in \mathcal{G},\ t \in \mathcal{T}} p_{c,g,t} \le \mathrm{limit}_{c} \qquad \forall\, c \in \mathcal{C}`$ |
| `sum(array, over=dim, by=dimension[c])` | $`\sum_{g \in \mathcal{G} \,:\, \mathrm{bus}(g) = b} p_{g,t} \le \mathrm{limit}_{b,t} \qquad \forall\, b \in \mathcal{B},\ t \in \mathcal{T}`$ |
| `sum(array, over=dim, by=dimension[c]), joining on the rest of the key` | $`\sum_{g \in \mathcal{G} \,:\, \mathrm{zone}(g,\ e) = z} p_{g,e} \ge \mathrm{demand}_{e,z} \qquad \forall\, e \in \mathcal{E},\ z \in \mathcal{Z}`$ |
| `sum(array, over=[dim, …], by=dimension[c, …])` | $`\sum_{g \in \mathcal{G},\ e \in \mathcal{E} \,:\, \mathrm{bus}(g,\ e) = b \wedge \mathrm{technology}(g,\ e) = t} p_{g,e} \le \mathrm{cap}_{b,t} \qquad \forall\, b \in \mathcal{B},\ t \in \mathcal{T}`$ |
| `at(array, by=dimension[c])` | $`p_{t} \le \mathrm{cap}_{\mathrm{period}(t)} \qquad \forall\, t \in \mathcal{T}`$ |
| `at(array, by=dimension[c]), two columns over one dimension` | $`f_{l} \le \mathrm{cap}_{\mathrm{bus0}(l)} \qquad \forall\, l \in \mathcal{L}`$ |
| `at(array, by=dimension[c], missing=v)` | $`p_{t} \le \begin{cases} \mathrm{cap}_{\mathrm{period}(t)} & \text{if } \mathrm{cap}_{\mathrm{period}(t)} \text{ is defined} \\ 0 & \text{otherwise} \end{cases} \qquad \forall\, t \in \mathcal{T}`$ |
| `shift(array, along=dim, offset=n)` | $`p_{t} \le p_{t - 1} \qquad \forall\, t \in \mathcal{T}`$ |
| `shift(array, along=dim, offset=n, edge='wrap')` | $`p_{t} \le p_{t \ominus 1} \qquad \forall\, t \in \mathcal{T}`$ |
| `shift(array, along=dim, offset=n, edge=v)` | $`p_{t} \le p_{t \boxminus_{0} 1} \qquad \forall\, t \in \mathcal{T}`$ |
| `shift(array, along=dim, offset=p, edge=…)` | $`\mathit{order}_{m \boxminus_{0} \mathrm{lead},t} \ge \mathrm{demand}_{m,t} \qquad \forall\, m \in \mathcal{M},\ t \in \mathcal{T}`$ |
| `shift(array, along=dim, offset=n, within=dimension[c])` | $`p_{t} \le p_{t \ominus^{\mathrm{season}(t)} 1} \qquad \forall\, t \in \mathcal{T}`$ |
| `sum_back(array, along=dim, window=n)` | $`\sum_{h' \in \mathcal{H} \,:\, 0 \le h - h' < 3} \mathit{started}_{h',u} \le \mathit{on}_{h,u} \qquad \forall\, h \in \mathcal{H},\ u \in \mathcal{U}`$ |
| `sum_back(array, along=dim, window=p)` | $`\sum_{h' \in \mathcal{H} \,:\, 0 \le h - h' < \mathrm{min\_up}} \mathit{started}_{h',u} \le \mathit{on}_{h,u} \qquad \forall\, h \in \mathcal{H},\ u \in \mathcal{U}`$ |
| `sum_back(array, along=dim, window=p, edge='wrap')` | $`\sum_{h' \in \mathcal{H} \,:\, 0 \le h \ominus h' < \mathrm{min\_up}} \mathit{started}_{h',u} \le \mathit{on}_{h,u} \qquad \forall\, h \in \mathcal{H},\ u \in \mathcal{U}`$ |
| `sum_back(array, along=dim, window=n, within=dimension[c])` | $`\sum_{h' \in \mathcal{H} \,:\, 0 \le h -^{\mathrm{day}(h)} h' < 3} \mathit{started}_{h',u} \le \mathit{on}_{h,u} \qquad \forall\, h \in \mathcal{H},\ u \in \mathcal{U}`$ |
| `dual(constraint)` | $`\mathit{price}_{t} = \lambda_{\mathrm{balance},t} \qquad \forall\, t \in \mathcal{T}`$ |
<!-- operator-math:end -->

!!! info "See also"

    - [Absence and where](absence.md) for what each operator does with an absent
      input.
    - [Mappings](mappings.md#how-a-dimension-table-is-used) for the dimension table that `by=`
      and `within=` take.
    - [Macros](named.md#macros) for a composition of operators under one name.
    - [One construct per spec](../../examples/operators.md) for the smallest spec
      that uses each form.
    - [Typeset output](../typeset.md) for how the typesetter prints a spec.

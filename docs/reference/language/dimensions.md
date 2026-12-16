<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Dimensions

A **dimension** is a set of labels that entries are indexed over, such as the
hours in `snapshot` or the units in `generator`.
This page lists the keys a dimension accepts, the closed label lists of
`one_of`, the rule for the order of a dimension, and the members that a
dimension lists under `over`, with the two views of its dimension table.

## `dimensions`

Each key under `dimensions:` declares one dimension, and every dimension that
the file uses anywhere is declared here.

```yaml
dimensions:
  snapshot: { dtype: int, ordered: true }
  generator: { dtype: str }
parameters:
  load: { dims: [snapshot] }
variables:
  dispatch: { dims: [snapshot, generator] }
constraints:
  power_balance:
    dims: [snapshot]
    expression: sum(dispatch, over=generator) == load
```

`snapshot` has integer labels in a fixed order, and `generator` has string
labels in no order. `sum(dispatch, over=generator)` removes `generator`, so
`power_balance` has one row per snapshot.

The order of the keys under `dimensions:`, and the order of a `dims:` list,
change nothing. mathspec sorts both by name at load, and an entry is indexed
over its dimensions in that order. So `dispatch` above prints as
$`\mathit{dispatch}_{g,t}`$, and the legend lists `generator` first.

| Key           | What it sets                                                                | Default   |
| ------------- | --------------------------------------------------------------------------- | --------- |
| `dtype`       | the type of a label: `float`, `int`, `str` or `datetime`                    | `str`     |
| `one_of`      | [the labels a `str` dimension allows](#one_of)                              | `null`    |
| `ordered`     | whether the order of the labels is part of the spec ([`ordered`](#ordered)) | `false`   |
| `alias`       | [the dimension whose labels this one has](#alias)                           | `null`    |
| `over`        | [the dimensions whose labels a label combines](#over)                       | `null`    |
| `missing`     | [whether every combination of the members needs a label](#missing)          | `refused` |
| `description` | free text, which the typeset legend lists                                   | `null`    |

The file does not list the labels themselves. They arrive with the data, in
the order that the data lists them. With data attached, a piece of
software that reads a spec ([a tool](../glossary.md#tool)) matches every entry
indexed over the dimension to the labels.

mathspec loads a dimension that no entry uses, and for that dimension
`python -m mathspec check` prints a message that does not refuse the file
([advice](../glossary.md#advice)).

A [mapping](mappings.md), not a dimension, gives each label of one dimension a
label of another, such as the bus of each generator.

## `one_of`

`one_of` lists every label that a `str` dimension allows. With `one_of`
declared, mathspec checks at load the spelling of each label that a condition
compares against.

```yaml
dimensions:
  carrier: { dtype: str, one_of: [ccgt, ocgt, wind] }
  generator: { dtype: str }
mappings:
  generator:
    carrier: { dim: carrier }
variables:
  p: { dims: [generator], where: "generator[carrier] == 'wind'" }
```

`p` exists only at the generators whose carrier is `wind`. The mapping
`generator[carrier]` gives each generator one carrier, and `one_of` makes
`wind` one of three allowed labels.

A `one_of` list meets four rules:

- Each label is a string, so mathspec refuses a number such as `2030` and
  accepts the string `'2030'`.
- The list has at least one label, and each label once.
- The `dtype` is `str` by default, so `carrier: { one_of: [ccgt, ocgt, wind] }`
  declares the same dimension. mathspec refuses a `one_of` with any other
  `dtype`.
- In every other rule, the dimension is an ordinary `str` dimension.

The order of the list changes nothing. mathspec sorts it by name at load, so
`one_of: [wind, ccgt, ocgt]` declares the same dimension.

At load, mathspec refuses a [condition](expressions.md#conditions) that
compares the dimension, or a mapping into it, against a label that is not in
the list. With `'gnrtr'` in place of `'wind'` above, mathspec prints:

```text
Variable 'p': 'gnrtr' is not a label of 'carrier', which allows only ['ccgt', 'ocgt', 'wind']. Write one of them, or add 'gnrtr' to the one_of of 'carrier'.
```

mathspec lists the allowed labels and suggests two rewrites.

With data attached, a tool refuses a label
outside the list, in the data of the dimension and in every
[column](mappings.md#the-dimension-table) over it.

Only a dimension takes `one_of`, and a `one_of` key on a parameter is refused
as an unknown key.

## `ordered`

`ordered: true` makes the order of the labels part of the spec. Five
constructs use the order of a dimension, and each one requires `ordered: true`:

| Construct                                                                            | What it uses                     |
| ------------------------------------------------------------------------------------ | -------------------------------- |
| [`shift(x, along=d, offset=n)`](operators.md#shift), in an expression or a condition | the label `n` positions back     |
| [`sum_back(x, along=d, window=n)`](operators.md#sum_back)                            | the last `n` labels              |
| [`position(d)`](expressions.md#position)                                             | where a label sits along `d`     |
| [`piecewise:`](piecewise.md) with `along: d`                                         | which breakpoints are neighbours |
| a [special ordered set (`sos:`)](piecewise.md#sos) with `type: 2` and `along: d`     | which labels are consecutive     |

The ramp constraint below steps back one snapshot, and `snapshot` is not
declared ordered:

```yaml
dimensions:
  snapshot: { dtype: int }
  generator: { dtype: str }
parameters:
  ramp_limit: { dims: [generator] }
variables:
  p: { dims: [snapshot, generator] }
constraints:
  ramp:
    dims: [snapshot, generator]
    expression: p - shift(p, along=snapshot, offset=1) <= ramp_limit
```

```text
Constraint 'ramp': shift(along=snapshot) reads the order of 'snapshot', which is not declared ordered, so the order would come from the row order of the data. Declare 'snapshot: {ordered: true}' under dimensions:.
```

<figure class="diagram">
--8<-- "docs/static/dimensions-ordered.svg"
</figure>

The file loads once `snapshot` is declared `{ dtype: int, ordered: true }`.
With snapshots `1`, `2` and `3` attached, `shift` has a row at snapshots `2`
and `3` and none at `1`.

An `int` dimension is not ordered unless it declares `ordered: true`.

An `sos` entry of `type: 1` uses no order, so it needs no `ordered: true`.

mathspec refuses `ordered: true` on a dimension with [`over:`](#over).

[`edge='wrap'`](operators.md#shift) makes one `shift` cyclic, so that the first
label steps back to the last. `edge='wrap'` does not change the dimension, and
the dimension still needs `ordered: true`.

## `alias`

An entry is over each dimension once. An alias is the same labels under a
second name, so an entry can be over them twice, such as an efficiency for
each pair of regions that trade:

```yaml
dimensions:
  region: { dtype: str }
  from_region: { alias: region }
  trade: { over: [from_region, region], missing: absent }
parameters:
  ire_flo: { dims: [from_region, region], where: "trade[from_region, region]" }
variables:
  exp: { dims: [region] }
  imp: { dims: [region] }
constraints:
  eq_ire:
    dims: [region]
    expression: imp == sum(ire_flo * at(exp, by=from_region[region]), over=from_region)
```

`from_region` has the labels, the `dtype` and the order of `region`, so it
takes no `dtype:`, `one_of:` or `ordered:` of its own. `trade` lists the pairs
of regions that trade, and `ire_flo` is over the members of `trade`, so
`where: trade[from_region, region]` keeps its rows at those pairs
([an entry over the members](#an-entry-over-the-members)). The data of `ire_flo`
has the columns `from_region`, `region` and `value`, and the data has no table
for `from_region`. `at(exp, by=from_region[region])` reads `exp` at the region
a row comes from, through [the dimension table of the alias](#the-dimension-table-of-the-alias).
The typesetter prints the alias as the index of `region`, primed, over the
same set:

```math
\mathit{imp}_{r} = \sum_{r' \in \mathcal{R}} \mathrm{ire\_flo}_{r',r} \cdot \mathit{exp}_{r'} \qquad \forall\, r \in \mathcal{R}
```

An alias names a declared dimension that is no alias itself and has no
[members](#over). A second alias of `region` prints with two primes.

mathspec refuses an alias of a dimension with members, such as
`link: { alias: connection }`, and suggests a second dimension with the same
members:

```text
Dimension 'link': alias: 'connection' is a dimension with members. Declare 'link' with the same members instead: link: {over: [port, unit], missing: absent}.
```

`link` and `connection` then share their members, so the
[overlap rules](#two-dimensions-that-share-a-member) apply to an entry over
both.

### The dimension table of the alias

An alias has a [dimension table](mappings.md#the-dimension-table) of the same name,
with no data of its own. Its key is the alias, and its other columns are the
dimension it aliases and [each mapping of that dimension](#the-mappings-of-the-dimension).
It has a row for every label, and the column of the dimension sends a label to
the same label. The dimension table of `region` has the reverse column, one for
each alias of `region`: `region[from_region]` sends each region to the same
label of `from_region`. A call reads both columns as it reads a mapping:

| Written                                                | Result                                                          |
| ------------------------------------------------------ | --------------------------------------------------------------- |
| `at(exp, by=from_region[region])`                      | `exp`, a variable over `region`, at each label of `from_region` |
| `at(limit, by=region[from_region])`                    | `limit`, a parameter over `from_region`, at each `region`       |
| `sum(limit, over=from_region, by=from_region[region])` | `limit` added up to each `region`, one term each                |
| `where: "from_region[region] == 'north'"`              | the label `north` of `from_region`                              |

`at(limit, by=region[from_region])` renames `limit` onto `region` and adds
nothing up ([`at` by an alias](operators.md#at-by-an-alias)). In `within=`,
mathspec refuses either column, because each group has one label
([partitions](mappings.md#partitions)).

The two columns are the only link between the alias and its dimension. mathspec
aligns no operand over `region` with an entry over `from_region`. With
`exp <= limit` in an entry `cap` over `from_region`, mathspec prints:

```text
Constraint 'cap': the expression carries dims ['region'] that are not in its dims: ['from_region']. Add them to dims:, or sum them out.
```

### The mappings of the dimension

An alias reads every mapping of its dimension, under the same name. With a
mapping `zone` of `region`, `from_region[zone]` reads the zone of each label
of `from_region`, from the data of `region.zone`:

```yaml
dimensions:
  region: { dtype: str }
  zone: { dtype: str }
  from_region: { alias: region }
mappings:
  region:
    zone: { dim: zone }
parameters:
  cap: { dims: [zone] }
variables:
  export: { dims: [from_region] }
constraints:
  limit:
    dims: [from_region]
    expression: export <= at(cap, by=from_region[zone])
```

```math
\mathit{export}_{r'} \le \mathrm{cap}_{\mathrm{zone}(r')} \qquad \forall\, r' \in \mathcal{R}
```

`at(cap, by=from_region[zone])` reads what
`at(at(cap, by=region[zone]), by=from_region[region])` reads, in one step.
Where the mapping is under `missing: absent`, the column of the alias is too.

An alias takes no mappings of its own, but a mapping of another dimension can
point to it: `mappings: { generator: { home: { dim: from_region } } }` gives
each generator one label of `from_region`. With a mapping under
`mappings: { from_region: … }`, mathspec prints:

```text
mappings: 'from_region' is an alias of 'region', and an alias has no mappings of its own. Declare them on the dimension it is an alias of: mappings: region:.
```

`region[from_region]` is already the column of the alias, so mathspec refuses
a mapping of `region` with the name `from_region`. With
`mappings: { region: { from_region: { dim: from_region } } }`, mathspec
prints:

```text
Mapping 'region[from_region]' has the name of 'from_region', an alias of 'region', and region[from_region] is already the column of that alias. Give the mapping another name: region: {<name>: {dim: from_region}}.
```

A mapping of any other dimension can have the name of the alias, such as
`mappings: { generator: { from_region: { dim: from_region } } }`.

## `over`

`over` lists the dimensions (the **members**) whose labels a label of the
dimension combines. A label is then one tuple of member labels, such as the
unit `u1` with the port `out`.

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  bus: { dtype: str }
  snapshot: { dtype: int, ordered: true }
  connection: { over: [unit, port], missing: absent }
mappings:
  connection:
    bus: { dim: bus }
parameters:
  capacity: { dims: [unit] }
  load: { dims: [bus, snapshot] }
variables:
  flow: { dims: [connection, snapshot], bounds: { lower: 0 } }
constraints:
  limit:
    dims: [connection, snapshot]
    expression: flow <= at(capacity, by=connection[unit])
  balance:
    dims: [bus, snapshot]
    expression: sum(flow, over=connection, by=connection[bus]) == load
```

`flow` has one column per listed connection and snapshot, and none for a unit
and a port that the data does not list together. `limit` reads the capacity of
the unit of each connection, and `balance` adds each flow to the bus that the
[mapping](mappings.md) `connection[bus]` gives its connection. The legend
prints the dimension as
$`\mathcal{C} \subseteq \mathcal{P} \times \mathcal{U}`$, and `limit` prints as:

```math
\mathit{flow}_{c,t} \le \mathrm{capacity}_{\mathrm{unit}(c)} \qquad \forall\, c \in \mathcal{C},\ t \in \mathcal{T}
```

`over` takes a list of dimensions, and a member has the name of its
dimension. To list one dimension twice, list an [alias](#alias) of it beside
it:

```yaml
dimensions:
  region: { dtype: str }
  from_region: { alias: region }
  trade: { over: [from_region, region], missing: absent }
```

mathspec refuses a mapping under `over:`, and its message names this alias.
The order of the members changes nothing, because mathspec sorts them by name
at load.

### The dimension table of a dimension with members

A dimension with members has a [dimension table](mappings.md#the-dimension-table)
of the same name. Its key is the dimension, and it has one column per member
and one per [mapping](mappings.md) of the dimension. So `connection` above has
the columns `port`, `unit` and `bus`, and a call reads a member as it reads a
mapping:

| Written                                           | Result                                                      |
| ------------------------------------------------- | ----------------------------------------------------------- |
| `at(capacity, by=connection[unit])`               | the capacity of the unit of each connection                 |
| `at(rating, by=connection[unit, port])`           | `rating`, a parameter over `unit` and `port`, at each tuple |
| `at(flow, by=connection[unit, port])`             | `flow` at each unit and port that the dimension lists       |
| `sum(flow, over=connection, by=connection[port])` | the flows of each port, added over its connections          |
| `where: "connection[unit] == 'u1'"`               | the connections of the unit `u1`                            |
| `where: "at(active, by=connection[unit])"`        | the connections whose unit is in the condition `active`     |

In `at(flow, by=connection[unit, port])`, the operand is over `connection`, so
`at` spreads it onto the members: the dimension goes and its members arrive
([`at` by the members of a dimension](operators.md#at-by-the-members-of-a-dimension)).

A fact about a tuple that is not a member, such as the bus of a connection, is
a mapping of the dimension, as `bus` is above. mathspec refuses a mapping with
the name of a member, because the dimension table already has that column.

### The two views of the dimension table

mathspec reads the dimension table of a dimension with members in one of two views. The
operand of a call, or the entry of a condition, sets which:

| The operand or the entry is over…  | The view of the dimension table | Its key        |
| ---------------------------------- | ------------------------------- | -------------- |
| the dimension                      | keyed by the dimension          | `connection`   |
| the members, and not the dimension | keyed by the members            | `port`, `unit` |

Both views have the same rows and the same mappings. In the view keyed by the
members (the **flat view**), the members are the key, so a call or a condition
reads a mapping at a unit and a port. `sum(by=)`, `within=` and a condition
read the flat view of an operand or an entry over the members.

`at` reads the flat view of an operand over a member that `by=` does not
name, and the view keyed by the dimension of every other operand
([`at` by the members of a dimension](operators.md#at-by-the-members-of-a-dimension)).
With `cap` over `[bus]`, an operand over no member,
`at(cap, by=connection[bus])` is over `connection`. A second `at` by every
member spreads that result onto the members, as in
`at(at(cap, by=connection[bus]), by=connection[unit, port])`.

### An entry over the members

An entry over the members of a dimension, and not over the dimension itself,
reads the dimension table in the flat view. A condition that names every member of the
dimension, as `connection[port, unit]`, is true at the tuples that the
dimension lists. Here `flow` is over
`unit`, `port` and `snapshot`, and `balance` adds each flow to the bus of its
connection:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  bus: { dtype: str }
  snapshot: { dtype: int, ordered: true }
  connection: { over: [unit, port], missing: absent }
mappings:
  connection:
    bus: { dim: bus }
parameters:
  load: { dims: [bus, snapshot] }
variables:
  flow:
    dims: [unit, port, snapshot]
    where: connection[port, unit]
    bounds: { lower: 0 }
constraints:
  balance:
    dims: [bus, snapshot]
    expression: sum(flow, over=[unit, port], by=connection[bus]) == load
```

```math
\mathit{flow}_{p,t,u} \ge 0 \qquad \forall\, \left( p,\ u \right) \in \mathcal{C},\ t \in \mathcal{T}
```

```math
\sum_{p \in \mathcal{P},\ u \in \mathcal{U} \,:\, \mathrm{bus}(p,\ u) = b} \mathit{flow}_{p,t,u} = \mathrm{load}_{b,t} \qquad \forall\, b \in \mathcal{B},\ t \in \mathcal{T}
```

<figure class="diagram">
--8<-- "docs/static/dimensions-where-members.svg"
</figure>

At each snapshot, `flow` exists at the pairs that `connection` lists, and is
[absent](absence.md) at every other pair. The domain of `flow` ranges over the
pairs `(p, u)` in $`\mathcal{C}`$, and over every snapshot.

In an entry over the members, a condition, a `sum` and a `within=` read
`connection` keyed by `unit` and `port`:

| Written in an entry over `[unit, port]`                      | Result                                                                                |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------- |
| `where: connection[port, unit]`                              | true at the pairs that `connection` lists                                             |
| `where: "connection[bus] == 'north'"`                        | true at the pairs whose bus is `north`                                                |
| `sum(flow, over=[unit, port], by=connection[bus])`           | the flows of each bus, added over the pairs that it lists                             |
| `sum(flow, over=port, by=connection[bus])`                   | the flows of each unit and bus, added over the ports                                  |
| `at(tariff, by=connection[bus])`                             | `tariff`, a parameter over `[bus, unit]`, at the bus and the unit of each listed pair |
| `at(at(cap, by=connection[bus]), by=connection[unit, port])` | `cap`, a parameter over `bus`, at the bus of each listed pair                         |

At load, mathspec refuses five reads that mix the two views, and prints the
rewrite. A tuple is one label of the dimension, so the bare name of the
dimension tests no tuple in an entry over the members. With `where: connection`
on `flow`, mathspec prints:

```text
Variable 'flow': 'connection' is a dimension with members, and its bare name is one label of it. Test the tuples it lists by naming every member: where: "connection[port, unit]".
```

The test names every member and nothing else, in any order. A member is a key column in the flat view, so a comparison of it
reads the coordinate itself. With `where: "connection[unit] == 'u1'"` on
`flow`, mathspec prints:

```text
Variable 'flow': 'connection[unit]': 'unit' is a key column of 'connection' here, where the entry is over the members. Compare the coordinate itself, unit == <label>, or compare a mapping of 'connection'.
```

An entry over one member only does not reach every column of the key. With
`half: { dims: [unit], where: "connection[port, unit]" }`, mathspec prints:

```text
Variable 'half': 'connection[port, unit]' reads 'port', which the entry is not over. Add it to dims:, or test whether a tuple of 'connection' matches: count(connection[port, unit], over=port) >= 1.
```

Every coordinate of an entry over the dimension is a tuple it lists. With
`sent: { dims: [connection], where: "connection[port, unit]" }`, mathspec
prints:

```text
Variable 'sent': 'connection[port, unit]' is true at every coordinate of an entry over 'connection'. Remove it.
```

A lookup such as `at(cap, by=connection[bus])` lands on `connection`, not on
its members. In an entry over the members, a second `at` spreads it onto
them. With a parameter `cap` over `[bus]`, and a constraint `limit` over
`[unit, port, snapshot]` with the expression
`flow <= at(cap, by=connection[bus])`, mathspec prints:

```text
Constraint 'limit': flow is over 'port' and 'unit', the members of 'connection', and at(cap, by=connection[bus]) is over 'connection'. The entry is over the members, so write at(at(cap, by=connection[bus]), by=connection[port, unit]).
```

With the second `at` in place of the lookup, `limit` loads.

### One dimension in every operator

A dimension with members is one dimension wherever a `dims:` list or an
operator names it. mathspec does not align an entry over a member with an
entry over the dimension. Here `flow` is over `connection`, and `capacity` is
over its member `unit`:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  snapshot: { dtype: int, ordered: true }
  connection: { over: [unit, port], missing: absent }
parameters:
  capacity: { dims: [unit] }
variables:
  flow: { dims: [connection, snapshot], bounds: { lower: 0 } }
constraints:
  limit:
    dims: [connection, snapshot]
    expression: flow <= capacity
```

mathspec prints:

```text
Constraint 'limit': capacity is over 'unit', a member of 'connection', and flow is over 'connection'. The entry is over 'connection', so write at(capacity, by=connection[unit]).
```

With `dims: [unit, snapshot]` on `limit`, the rewrite is the sum of `flow` to
the member, `sum(flow, over=connection, by=connection[unit])`. The same
refusal applies wherever the two operands meet: in a product, in a sum, in a
`where:`, in the objective and in an [assumption](assumptions.md). The
objective and an assumption have no `dims:`, so mathspec prints both
rewrites. With the objective `sum(flow * capacity)`, mathspec prints:

```text
The objective: capacity is over 'unit', a member of 'connection', and flow is over 'connection'. If the entry is over 'unit', write sum(flow, over=connection, by=connection[unit]). If it is over 'connection', write at(capacity, by=connection[unit]).
```

A sum over a member is refused the same way. With
`sum(flow, over=unit) <= 1` in `limit` over `[port, snapshot]`, mathspec
prints:

```text
Constraint 'limit': sum(over=unit) but the expression has only the dims ['connection', 'snapshot']. 'unit' is a member of 'connection', which is one dimension here. Write sum(flow, over=connection, by=connection[port]).
```

mathspec suggests the sum over the dimension, grouped by the other member.

A `dims:` list is the domain of an entry, so a tool refuses a data row at a
tuple that the dimension does not list. A
[`where:`](absence.md#where) condition then removes rows of that domain.

At load, mathspec also refuses each of these, and prints the rewrite:

| Refused                                                                                                                            | What you write instead                                               |
| ---------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| a member that has members of its own                                                                                               | the members themselves, in one list                                  |
| a dimension twice, as in `over: [region, region]`, or a mapping under `over:`                                                      | an alias beside the dimension, as in `over: [from_region, region]`   |
| `ordered: true`, `dtype:` or `one_of:` beside `over:`                                                                              | the key on a member                                                  |
| `shift`, `sum_back`, `position`, `piecewise:` or `sos:` of `type: 2` along the dimension, or `within=` through its dimension table | the construct along an ordered member, as described below this table |
| a comparison of the dimension with a label, as in `connection == 'a'`                                                              | a comparison of a member, as in `connection[unit] == 'u1'`           |
| a call through the dimension table on an operand over both the dimension and a member                                              | the member summed out of the operand first                           |

mathspec orders no dimension with members, but a member can declare an order.
`shift` and `sum_back` step along an ordered member of an operand that
[`at` has spread onto the members](operators.md#at-by-the-members-of-a-dimension).
A second `at` looks the result up at each tuple. Here `assignment` lists the
periods in which each unit is active. In `carry`, the level of an assignment
is the level of the same unit one period earlier, plus the charge:

```yaml
dimensions:
  unit: { dtype: str }
  period: { dtype: int, ordered: true }
  assignment: { over: [unit, period], missing: absent }
variables:
  level: { dims: [assignment], bounds: { lower: 0 } }
  charge: { dims: [assignment], bounds: { lower: 0 } }
constraints:
  carry:
    dims: [assignment]
    expression: level == at(shift(at(level, by=assignment[unit, period]), along=period, offset=1), by=assignment[unit, period]) + charge
```

```math
\mathit{level}_{a} = \mathit{level}_{\left( \mathrm{period}(a) - 1,\ \mathrm{unit}(a) \right)} + \mathit{charge}_{a} \qquad \forall\, a \in \mathcal{A}
```

`carry` has no row for an assignment whose unit has no assignment one period
earlier, because the shifted level is
[absent](absence.md#how-absence-travels) there.

`position`, `piecewise:` and `sos:` take no operand that `at` can spread. An
entry that uses one of them along a member is over the members, and a
dimension such as `active: { over: [unit, period], missing: absent }` lists the tuples. Such an
entry uses it as `where: active[period, unit]`
([an entry over the members](#an-entry-over-the-members)), and an entry over
`connection` and `period` uses it as
`where: "at(active[period, unit], by=connection[unit])"`.

### Two dimensions that share a member

A dimension with members is opaque: an entry is over its tuples, and never over
the members inside them. An entry over two such dimensions is their cross
product, with one row for each pair of tuples. Where the two share a member, as
`connection` and `assignment` share `unit` below, the cross product also pairs
tuples of different units. A join on `unit` keeps only the pairs of one unit:

| `connection` | `assignment` | same unit | cross product | join on `unit`       |
| ------------ | ------------ | --------- | ------------- | -------------------- |
| `(u1, p1)`   | `(u1, t1)`   | yes       | kept          | kept: `(u1, p1, t1)` |
| `(u1, p1)`   | `(u3, t1)`   | no        | kept          | dropped              |
| `(u2, p1)`   | `(u1, t1)`   | no        | kept          | dropped              |
| `(u2, p1)`   | `(u3, t1)`   | no        | kept          | dropped              |

An entry over both usually means the join, and an opaque dimension has no
member to join on. So mathspec refuses an entry whose `dims:` lists two
dimensions that share a member, whatever its `where:`:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  period: { dtype: int, ordered: true }
  connection: { over: [unit, port], missing: absent }
  assignment: { over: [unit, period], missing: absent }
variables:
  sent: { dims: [connection] }
  busy: { dims: [assignment] }
constraints:
  exclusive: { dims: [connection, assignment], expression: sent + busy <= 1 }
```

```text
Constraint 'exclusive' lists 'assignment' and 'connection' in dims:, which share 'unit'. A dimension with members is opaque, so the entry would pair every assignment with every connection, whatever their unit. Write the entry over the members, dims: [period, port, unit], and spread each operand onto them: at(<operand>, by=assignment[period, unit]) and at(<operand>, by=connection[port, unit]). If every pair is meant, let connection list its own alias of the shared member: connection_unit: {alias: unit} and connection: {over: [connection_unit, port], missing: absent}.
```

Where every pair is meant, as when each supply ships to each demand of any
region, each side lists its own [alias](#alias) of the shared dimension. The
two then share no member, and the entry loads as their cross product:

```yaml
dimensions:
  region: {}
  plant: {}
  site: {}
  supply_region: { alias: region }
  demand_region: { alias: region }
  supply: { over: [supply_region, plant], missing: absent }
  demand: { over: [demand_region, site], missing: absent }
variables:
  x: { dims: [supply, demand] }
```

mathspec refuses an entry over a dimension and one of its own members, such as
`dims: [connection, unit]`, for the same reason: it pairs each connection with
every unit. The member is already in each tuple, so the rewrite reads it
there:

```text
Constraint 'cap' lists 'connection' and its member 'unit' in dims:, so the entry would pair every connection with every unit. Drop 'unit' from dims:, and read it at each connection as connection[unit], as in at(<operand>, by=connection[unit]).
```

mathspec refuses the same cross product where an expression forms it. Where two
operands over `connection` and `assignment` meet, as in the objective
`sum(sent * busy)`, mathspec prints:

```text
The objective: sent * busy is over 'assignment' and 'connection', which share 'unit'. A dimension with members is opaque, so the expression would pair every assignment with every connection, whatever their unit. Spread each operand onto its members: at(busy, by=assignment[period, unit]) and at(sent, by=connection[port, unit]). If every pair is meant, let connection list its own alias of the shared member: connection_unit: {alias: unit} and connection: {over: [connection_unit, port], missing: absent}.
```

A `sum(by=)` or an `at(by=)` is refused the same way where its dimension table adds
`unit` to an operand over `connection`. With a mapping `snapshot[unit]` that
gives each snapshot a unit, `sum(flow, over=snapshot, by=snapshot[unit])`
is such a sum. So is a curve over `assignment` that steps along its member
`period`. Where three dimensions share a member, one message
names all three.

Two dimensions that share no member, such as `connection` and a
`scenario_year` over `[scenario, year]`, share an entry: their cross product
pairs no two tuples that disagree.

### Joins

Every join of two dimensions can be written. The table lists each kind for
`connection` over `[unit, port]` and `assignment` over `[unit, period]`, which
share `unit`, with `sent` over `connection` and `busy` over `assignment`. The
entry is over `[unit, port, period]` unless the second column lists other
dimensions.

| Join               | Rows of the entry                                                                                           | Written as                                                                                                                                                            |
| ------------------ | ----------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Inner              | a connection and an assignment of the same unit                                                             | `at(sent, by=connection[port, unit]) + at(busy, by=assignment[period, unit])`                                                                                         |
| Left               | every connection at every period, with `busy` at 0 where the unit has no assignment in that period          | `at(sent, by=connection[port, unit]) + at(busy, by=assignment[period, unit], missing=0)`                                                                              |
| Right              | every assignment at every port, with `sent` at 0 where the unit has no connection at that port              | `at(sent, by=connection[port, unit], missing=0) + at(busy, by=assignment[period, unit])`                                                                              |
| Full               | the rows of the left and the right join                                                                     | `where: connection[port, unit] OR assignment[period, unit]`, with `at(sent, by=connection[port, unit], missing=0) + at(busy, by=assignment[period, unit], missing=0)` |
| Semi               | over `[unit, port]`, the pairs that `connection` lists                                                      | `where: connection[port, unit]`                                                                                                                                       |
| Anti               | over `[unit, port]`, the pairs that `connection` does not list                                              | `where: NOT connection[port, unit]`                                                                                                                                   |
| Semi on one member | over `[unit]`, the units with a connection                                                                  | `where: count(connection[port, unit], over=port) >= 1`                                                                                                                |
| Anti on one member | over `[unit]`, the units with no connection                                                                 | `where: count(connection[port, unit], over=port) == 0`                                                                                                                |
| Cross              | over two dimensions that share no member, such as `[connection, scenario_year]`, every pair of their tuples | `dims: [connection, scenario_year]`                                                                                                                                   |
| Self               | over `[unit, port, other_port]`, two ports of one unit, the same port included                              | `at(sent, by=connection[port, unit]) + at(at(sent, by=connection[port, unit]), by=other_port[port])`, with `other_port: { alias: port }`                              |
| On a comparison    | over `[unit, vintage, period]`, the pairs that a dimension lists, such as each period from a vintage on     | `where: vintyr[period, vintage]`, with `vintyr: { over: [vintage, period] }`                                                                                          |

mathspec compares no two dimensions, so a join on a comparison, such as
`vintage <= period`, has its pairs listed in the data
([what mathspec refuses](../../about/limits.md#what-mathspec-refuses)).

An entry over the members states a join of two dimensions that share one.
Each operand sets what happens at a coordinate where its dimension lists no
tuple. An `at` spreads its operand onto the members and is
[absent](absence.md#how-absence-travels) there, so the row is absent. An `at`
with `missing=0`, and a `sum` by the same columns, are 0 there, so the row
stays.

In `send_limit`, over `[unit, port]`, one `at` with `missing=0` spreads
`sent` onto the members of `connection`:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  connection: { over: [unit, port], missing: absent }
variables:
  sent: { dims: [connection], bounds: { lower: 0 } }
constraints:
  send_limit:
    dims: [unit, port]
    expression: at(sent, by=connection[port, unit], missing=0) <= 1
```

```math
\begin{cases} \mathit{sent}_{\left( p,\ u \right)} & \text{if } \mathit{sent}_{\left( p,\ u \right)} \text{ exists} \\ 0 & \text{otherwise} \end{cases} \le 1 \qquad \forall\, p \in \mathcal{P},\ u \in \mathcal{U}
```

With the data of the figure below, `connection` lists `u1, p1` and `u2, p1`,
and no pair of `u3`. The rows of `send_limit` are:

| `unit` | `port` | Without `missing=`                 | With `missing=0`    |
| ------ | ------ | ---------------------------------- | ------------------- |
| `u1`   | `p1`   | `sent[u1, p1] <= 1`                | `sent[u1, p1] <= 1` |
| `u2`   | `p1`   | `sent[u2, p1] <= 1`                | `sent[u2, p1] <= 1` |
| `u3`   | `p1`   | no row, because the `at` is absent | `0 <= 1`            |

Without `missing=`, the rows are the pairs that `connection` lists. With
`missing=0`, `send_limit` has a row at every unit and port, and the row at
`u3` has no variable.

With two spreads, the row of `exclusive` exists only where both exist, which
is the inner join on `unit`:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  period: { dtype: int, ordered: true }
  connection: { over: [unit, port], missing: absent }
  assignment: { over: [unit, period], missing: absent }
variables:
  sent: { dims: [connection] }
  busy: { dims: [assignment] }
constraints:
  exclusive:
    dims: [unit, port, period]
    expression: at(sent, by=connection[unit, port]) + at(busy, by=assignment[unit, period]) <= 1
```

```math
\mathit{sent}_{\left( o,\ u \right)} + \mathit{busy}_{\left( p,\ u \right)} \le 1 \qquad \forall\, p \in \mathcal{P},\ o \in \mathcal{O},\ u \in \mathcal{U}
```

Where the data lists the joined tuples, a third dimension declares them, as
`slot: { over: [unit, port, period] }`. In an entry over `slot`, two calls of
`at` take each operand to its tuple. The inner `at` spreads `sent` onto `unit`
and `port`, and the outer `at` looks the result up at the unit and port of
each slot:

```yaml
constraints:
  exclusive:
    dims: [slot]
    expression: at(at(sent, by=connection[unit, port]), by=slot[unit, port]) + at(at(busy, by=assignment[unit, period]), by=slot[unit, period]) <= 1
```

In an entry over `connection` and `period`, two calls of `at` take `busy` to
each row. The inner `at` spreads `busy` onto the members of `assignment`, and
the outer `at` looks the result up at the unit of each connection. The inner
`at` is [absent](absence.md#how-absence-travels) where `assignment` lists no
tuple, and a `sum` by the same columns is 0 there:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  period: { dtype: int, ordered: true }
  connection: { over: [unit, port], missing: absent }
  assignment: { over: [unit, period], missing: absent }
variables:
  sent: { dims: [connection, period], bounds: { lower: 0 } }
  busy: { dims: [assignment] }
constraints:
  only_when_busy:
    dims: [connection, period]
    expression: sent <= at(at(busy, by=assignment[unit, period]), by=connection[unit])
  idle_sends_nothing:
    dims: [connection, period]
    expression: sent <= at(sum(busy, over=assignment, by=assignment[unit, period]), by=connection[unit])
```

```math
\mathit{sent}_{c,p} \le \mathit{busy}_{\left( p,\ \mathrm{connection.unit}(c) \right)} \qquad \forall\, c \in \mathcal{C},\ p \in \mathcal{P}
```

```math
\mathit{sent}_{c,p} \le \sum_{a \in \mathcal{A} \,:\, \mathrm{assignment.period}(a) = p \wedge \mathrm{assignment.unit}(a) = \mathrm{connection.unit}(c)} \mathit{busy}_{a} \qquad \forall\, c \in \mathcal{C},\ p \in \mathcal{P}
```

Where the unit of a connection has no assignment in a period, `busy` is
absent in `only_when_busy`, and no sum encloses it. So `only_when_busy` has no
row there, and `sent` is free. Its rows are those of the inner join.
In `idle_sends_nothing`, the sum has no term there and is 0. That entry has a
row for every connection and period, which is the left join. Where nothing
matches, its row is `sent <= 0`, and the lower bound makes `sent` 0.

The full join keeps the tuples of either dimension, partner or not. In
`exclusive`, the `where:` keeps the coordinates that either dimension lists,
and [`missing=0`](operators.md#missing) sets each spread to 0 where its own
dimension lists no tuple:

```yaml
dimensions:
  unit: { dtype: str }
  port: { dtype: str }
  period: { dtype: int, ordered: true }
  connection: { over: [unit, port], missing: absent }
  assignment: { over: [unit, period], missing: absent }
variables:
  sent: { dims: [connection], bounds: { lower: 0 } }
  busy: { dims: [assignment], bounds: { lower: 0 } }
constraints:
  exclusive:
    dims: [unit, port, period]
    where: connection[port, unit] OR assignment[period, unit]
    expression: at(sent, by=connection[port, unit], missing=0) + at(busy, by=assignment[period, unit], missing=0) <= 1
objective:
  sense: minimize
  expression: sum(sent, over=connection) + sum(busy, over=assignment)
```

```math
\begin{cases} \mathit{sent}_{\left( o,\ u \right)} & \text{if } \mathit{sent}_{\left( o,\ u \right)} \text{ exists} \\ 0 & \text{otherwise} \end{cases} + \begin{cases} \mathit{busy}_{\left( p,\ u \right)} & \text{if } \mathit{busy}_{\left( p,\ u \right)} \text{ exists} \\ 0 & \text{otherwise} \end{cases} \le 1 \qquad \forall\, p \in \mathcal{P},\ o \in \mathcal{O},\ u \in \mathcal{U} \,:\, \left( o,\ u \right) \in \mathcal{C} \vee \left( p,\ u \right) \in \mathcal{A}
```

<figure class="diagram">
--8<-- "docs/static/dimensions-joins.svg"
</figure>

With the data in the figure, `u3` has an assignment and no connection. So the
full join has a row for `u3` at port `p1`, where `sent` is absent and its
`at` with `missing=0` is 0. Without the `where:`, both spreads are 0 at
every other coordinate too, and the entry has a row at every unit, port and
period.

A left, right or full join has no empty column. An entry has a label in
every column of its `dims:`, so the join has a row at every label of the
partner's dimension. The operand from that dimension is 0 where the partner
lists no tuple. A unit with a partner gets such rows too: `u1` has an
assignment at period 1 only. So the left join's row for `u1` and `p1` at
period 2 is `sent + 0`.

Without `missing=`, each spread is absent where its dimension lists no tuple,
and the row with it. A branch of the [`OR`](expressions.md#conditions) that
tests only the tuples of the other dimension then adds no row, and the `OR` is
the inner join. mathspec refuses that `where:` at load. A branch on labels or
data narrows the rows as a plain `where:` does, and loads. With the `where:`
above and the expression of the inner join, mathspec prints:

```text
Constraint 'exclusive': where: is an OR, and a branch of it does not test 'assignment[period, unit]', where at(busy, by=assignment[period, unit]) is absent and the row with it. That branch adds no row there. Keep those rows at 0 with at(busy, by=assignment[period, unit], missing=0), or test 'assignment[period, unit]' in every branch.
Constraint 'exclusive': where: is an OR, and a branch of it does not test 'connection[port, unit]', where at(sent, by=connection[port, unit]) is absent and the row with it. That branch adds no row there. Keep those rows at 0 with at(sent, by=connection[port, unit], missing=0), or test 'connection[port, unit]' in every branch.
```

### `missing`

`missing:` on a dimension with members sets whether every combination of
member labels needs a label.

| `missing:`            | Result                                                                                                 |
| --------------------- | ------------------------------------------------------------------------------------------------------ |
| `refused`, by default | a tool refuses data that leaves a combination out, so the dimension is the full product of its members |
| `absent`              | the data lists the tuples that exist, and a combination that it leaves out is not in the dimension     |

The default is the one of a [mapping](mappings.md#missing) and a
[parameter](absence.md#missing-on-a-parameter): a combination left out is
refused unless the file says what it means. A sparse set, such as the ports
each unit has, says `missing: absent`.

With `missing: refused`, the legend prints the dimension with $`=`$ in place of
$`\subseteq`$. mathspec refuses `missing:` on a dimension without `over:`.

### The data contract

With data attached, the labels of `connection` are the rows of the source
named after it, which has one column per member, named after the member, and
no column of its own name, because the tuple of its members is the label. Each
mapping of `connection` has [its own source](mappings.md#the-data-contract).
A tool requires three things of the tuples:

- Each tuple appears once.
- Every member is a label of its dimension.
- Under `missing: refused`, every combination of member labels appears.

mathspec declares no type for the tuple, so a tool may store the label in any
form that keeps the members.

!!! info "See also"

    - [Mappings](mappings.md), for the dimension table and the calls
      that read it.

    - [choose between a dimension, a mapping and a parameter](../../howto/declare-a-column.md)
      for a column of data.

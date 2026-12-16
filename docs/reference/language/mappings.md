<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Mappings

A **mapping** gives every label of one [dimension](dimensions.md), its
**subject**, one label of another dimension, such as the bus of each generator.
This page lists the keys of `mappings:`, the dimension table of a dimension
with mappings, the data that the dimension table expects, and how each
operator uses it.

## `mappings`

Each key under `mappings:` names a subject. Each key under the subject
declares one mapping, which gives every label of the subject one label of the
dimension that `dim:` names.

```yaml
dimensions:
  bus: { dtype: str }
  generator: { dtype: str }
  line: { dtype: str }
mappings:
  generator:
    bus: { dim: bus } # each generator is on one bus
  line:
    bus0: { dim: bus }
    bus1: { dim: bus, missing: absent } # a line may have an open end
```

A call reads a mapping as `subject[mapping]`, so `generator[bus]` is the bus
of a generator and `line[bus0]` is the first end of a line.

| Key           | What it sets                                                                        | Default   |
| ------------- | ----------------------------------------------------------------------------------- | --------- |
| `dim`         | required. The dimension whose label the mapping gives each label of the subject     |           |
| `missing`     | [`refused` or `absent`](#missing): whether every label of the subject needs a label | `refused` |
| `description` | free text                                                                           | `null`    |

A mapping always writes `dim:`, and has no shorter form. A mapping is named
after the dimension that `dim:` names, or after no dimension, so two mappings
into one dimension, such as `bus0` and `bus1`, each take a name of their own.
The typesetter prints a mapping as a function from its subject into its
dimension, so `generator[bus]` prints as
$`\mathrm{bus}: \mathcal{G} \to \mathcal{B}`$.

At load, mathspec refuses a mapping in five cases:

- The subject is no declared dimension.
- The subject is an [alias](dimensions.md#alias), which takes no mappings of
  its own. An alias can still be the `dim:` of a mapping.
- `dim:` names no declared dimension.
- The mapping is named after a dimension that `dim:` does not name.
- The mapping has the name of its subject, of one of its
  [members](dimensions.md#over) or of one of its
  [aliases](dimensions.md#the-dimension-table-of-the-alias), which are already
  columns of [its dimension table](#the-dimension-table).

With `generator: { period: { dim: zone } }`, mathspec prints:

```text
Mapping 'generator[period]' is named after dimension 'period', but its dim: is 'zone'. Rename the mapping after what it holds.
```

mathspec suggests one rewrite, which is to rename the mapping.

### Cardinalities

How many labels each label may have (the cardinality) sets how the file
states a fact. A fact with one label per label is a mapping. A fact that
pairs labels with any number of partners is a
[dimension with members](dimensions.md#over), which lists the combinations
that exist:

| What the file states                         | Written                                                                                                                               | Cardinality                     |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------- |
| each generator has one bus                   | `mappings: { generator: { bus: { dim: bus } } }`                                                                                      | many-to-one                     |
| a generator may connect to several buses     | `dimensions: { connection: { over: [generator, bus] } }`                                                                              | many-to-many                    |
| a generator has one zone in each period      | `dimensions: { gen_period: { over: [generator, period], missing: refused } }` and `mappings: { gen_period: { zone: { dim: zone } } }` | many-to-one, from a pair        |
| a snapshot has a month, a week and a weekday | `mappings: { snapshot: { month: { dim: month }, week: { dim: week }, weekday: { dim: weekday } } }`                                   | three mappings of one subject   |
| a line has two ends, both buses              | `mappings: { line: { bus0: { dim: bus }, bus1: { dim: bus } } }`                                                                      | two mappings into one dimension |
| a snapshot has a representative snapshot     | `mappings: { snapshot: { rep: { dim: snapshot } } }`                                                                                  | many-to-one, onto itself        |
| a snapshot has neighbours                    | `dimensions: { next_snapshot: { alias: snapshot }, neighbour: { over: [snapshot, next_snapshot] } }`                                  | many-to-many, onto itself       |

Two members over one dimension are an alias beside the dimension, as in the
last row, never two mappings.

## The dimension table

Each dimension with mappings or [members](dimensions.md#over), and each
[alias](dimensions.md#alias) and its dimension, has one **dimension table**,
named after the dimension.
A row is one label of the dimension, and the dimension table has these
columns:

- the column of the dimension itself, which is the key
- one column per member, one column of the dimension that the alias aliases,
  or one column per alias of the dimension, each named after its dimension
- one column per mapping, named after the mapping; an alias has one per
  mapping of its dimension

A call reads any column but the key as `subject[column]`. With
`connection: { over: [unit, port] }` and a mapping `bus` of `connection`, the
dimension table `connection` has the key `connection` and the columns `port`, `unit` and
`bus`:

| `connection` | `port` | `unit` | `bus`   |
| ------------ | ------ | ------ | ------- |
| `(out, u1)`  | `out`  | `u1`   | `north` |
| `(heat, u1)` | `heat` | `u1`   | `south` |
| `(out, u2)`  | `out`  | `u2`   | `south` |

`connection[unit]` reads a member, `connection[bus]` reads a mapping,
`from_region[region]` reads the dimension of the alias `from_region`, and
`region[from_region]` reads the alias. An entry over the members of `connection`, and not over `connection`, reads the same
dimension table keyed by `port` and `unit`
([the two views of the dimension table](dimensions.md#the-two-views-of-the-dimension-table)).

### The data contract

With data attached, a piece of software that reads a spec
([a tool](../glossary.md#tool)) assembles the dimension table from
sources of data. The source named after the dimension contains only its labels
([or its tuples](dimensions.md#the-data-contract)). An alias has no source, and
a tool builds the column between an alias and its dimension from the labels.
The column of an alias named after a mapping of its dimension reads the source
of that mapping: `from_region[zone]` reads `region.zone`.
Each mapping has its own source, named `subject.mapping`: its subject and its
name, joined by a dot. Its columns are the key of the subject, which is the column of the
dimension or one column per member, and one column named after the mapping.
So `line.bus1` has the columns `line` and `bus1`, and `connection.bus` has
the columns `port`, `unit` and `bus`. A tool requires four things of the
source of a mapping:

- Each label of the subject has one row at most, so a generator with two
  rows, on two buses, is refused.
- Every key is a label of the subject, and every value is a label of the
  dimension of the mapping. A value that matches no label is refused.
- A null is refused.
- The order of the rows has no meaning, because the order comes from the
  [dimension](dimensions.md#ordered).

A label of the subject with no row has no label, and [`missing:`](#missing)
sets what that means, so a gap is a row left out, as for a
[parameter](absence.md#missing-on-a-parameter).

A mapping has no `where:`, so its labels come from the data alone. A tool
therefore knows them before it evaluates any condition, such as the
[`where:` of a parameter](parameters-variables-constraints.md#where).

An [assumption](assumptions.md) can require the labels of a mapping. For
`line[bus1]` [above](#mappings), `{holds: "line[bus1]", where: "closed"}`
requires an end for every closed line, where `closed` is a `bool` parameter
over `line`.

## `missing`

`missing:` sets whether every label of the subject needs a label of the
mapping. For `generator[bus]` the subject is `generator`, so every generator
needs a bus.

```yaml
dimensions:
  bus: { dtype: str }
  line: { dtype: str }
mappings:
  line:
    bus0: { dim: bus } # refused: every line has a first end
    bus1: { dim: bus, missing: absent } # an open end is meant
```

<figure class="diagram">
--8<-- "docs/static/mappings-missing.svg"
</figure>

At `l3`, the data gives `line[bus1]` no label, so `line[bus1]` is absent
there.

| `missing:`            | Result                                                                                                                       |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `refused`, by default | a tool refuses the data when it is attached, and names the label of the subject with no label                                |
| `absent`              | a label of the subject with no label maps to nothing, so a line with no `bus1` ends at no bus, which is [absent](absence.md) |

Each mapping sets its own `missing:`, so `line[bus0]` above is `refused` and
`line[bus1]` is `absent`. No number can replace a missing label, so at load
mathspec refuses a value such as `missing: 0`:

```text
mappings.line.bus1.missing: missing: 0 on a mapping, which takes refused or absent. A label of the subject with no label here is refused, or has none.
```

mathspec lists the two values that a mapping takes.

The typeset legend lists `` `line[bus1]` is `absent` where the data gives no label ``
beside each dimension of the mapping, and nothing for `refused`.

## How a dimension table is used

A dimension table fixes no direction, so it can map generators to buses or
buses to generators. A call **joins** the expression it acts on (its operand)
to the dimension table on their shared columns. It then **groups** the rows that it has
joined. In a call, `subject[column]` names one column of the dimension table, and
`subject[column, …]` names several. The subject appears once, so one call uses
one dimension table.

| Kind              | What it does                                                                        | Written as                                         |
| ----------------- | ----------------------------------------------------------------------------------- | -------------------------------------------------- |
| join and group by | rows of the operand match rows of the dimension table, and each group is added up   | `sum(x, over=d, by=s[c])`                          |
| join              | each row of the operand matches one row of the dimension table, and takes its value | `at(x, by=s[c])`                                   |
| partition         | the dimensions stay, and the rows are grouped                                       | `shift`, `sum_back`, `position` with `within=s[c]` |
| test              | a coordinate stays where the mapping gives a label, or where a comparison holds     | `s[c]`, alone or in a comparison, in a condition   |

Four rules apply to every use of a dimension table in a call:

1. A call lists every column it uses.
2. A column that the call does not list is not used.
3. The key of a dimension table cannot change in a call.
4. A dimension that no column of the dimension table is over passes through to the
   result.

Under the first rule, mathspec refuses `at(x, by=generator)`, and the message
lists the columns of the dimension table:

```text
Constraint 'c': at(by=generator) names the dimension and none of its columns. Write by=generator[<column>], with a column of 'generator': ['bus'].
```

### Sums

`sum(x, over=d, by=s[c])` sums `x` over the columns in `over=`, grouped by the
columns in `by=`. As in `sum(x, over=d)`, `over=` lists what the result loses
and `by=` lists what it gains, and either one may be a list. A sum through a
dimension table adds each row of `x` only to the groups that the dimension
table lists for it. A row that the dimension table does not list is left out.

<figure class="diagram">
--8<-- "docs/static/mappings-sum-by.svg"
</figure>

`north` adds up `wind` and `gas`, and `south` is `solar` alone.

Each column of the dimension table is either **joined on** or not, and either
**grouped by** or not, and the call sets both:

| Column of the dimension table         | Joined on | Grouped by | In the result |
| ------------------------------------- | --------- | ---------- | ------------- |
| a column in `over=`                   | yes       | no         | removed       |
| a column in `by=`                     | no        | yes        | added         |
| a key column the call does not list   | yes       | yes        | kept          |
| another column the call does not list | no        | no         | not used      |

With `gen_period: { over: [generator, period], missing: refused }` and its
mapping `zone`, `connection: { over: [generator, bus] }`, and a variable `p`
over `[generator, period]`, three sums have three results. `p` is over the
members of each dimension, so each sum reads the dimension table keyed by the members:

| Call                                          | Joins on            | Groups by         | Result              |
| --------------------------------------------- | ------------------- | ----------------- | ------------------- |
| `sum(p, over=generator, by=gen_period[zone])` | `generator, period` | `zone, period`    | `[period, zone]`    |
| `sum(p, over=period, by=gen_period[zone])`    | `period, generator` | `zone, generator` | `[generator, zone]` |
| `sum(p, over=generator, by=connection[bus])`  | `generator`         | `bus`             | `[bus, period]`     |

Six more rules apply to a sum through a dimension table:

- The operand is over every column that the call joins on, and over none that
  it groups by. A column that the operand is over is joined on.
- A name in `over=` is a column of the dimension table, or else a dimension. With the
  mapping `rep` of `snapshot`, `sum(x, over=snapshot, by=snapshot[rep])` joins
  on the key column `snapshot` and groups by `rep`.
- Where two columns are over one dimension, the name in `by=` selects which
  one, so `sum(x, over=line, by=line[bus1])` groups each line by its second
  end.
- A name in both `over=` and `by=` is refused.
- A dimension in `over=` that no column is named after is summed away after
  the call groups the rows. So
  `sum(p, over=[generator, snapshot], by=generator[bus])` adds up each bus
  over every snapshot.
- A sum adds up several rows per group, and where the columns grouped by are
  the whole key, every group is one row. A sum whose groups are one row each
  is a join with no group-by, which is `at`.

The sum by every member of a dimension is the one such sum that loads. With
`assignment: { over: [unit, period] }`, every group of
`sum(y, over=assignment, by=assignment[unit, period])` has at most one row.
The sum is 0 at a unit and period that `assignment` does not list, and the
[spread `at(y, by=assignment[unit, period])`](operators.md#at-by-the-members-of-a-dimension)
is absent there. So in the first active period of a unit, this expression is 0:

```text
at(shift(sum(y, over=assignment, by=assignment[unit, period]), along=period, offset=1, edge=0), by=assignment[unit, period])
```

The same expression with the spread in place of the sum has no row there.

Under the first rule, with `load` over `[bus]`, mathspec refuses
`sum(load * p, over=generator, by=generator[bus])` and prints:

```text
Constraint 'c': sum(by=generator[bus]) groups by ['bus'], which the expression already carries.
Move the factor carrying ['bus'] outside the operator, or group by a column over another dimension.
```

`load * sum(p, over=generator, by=generator[bus])` is accepted, because the
sum no longer has `load` inside it.

Under the last rule, with `p` over `[generator, period, zone]`, mathspec
refuses `sum(p, over=zone, by=gen_period[generator, period])` and prints:

```text
Constraint 'cap': sum(by=gen_period[generator, period]): the columns this sum groups by, ['generator', 'period'], hold the whole key ['generator', 'period'], so every group is one row and the sum adds nothing. Write at(p, by=gen_period[generator, period, zone]), or group by another column of 'gen_period'.
```

mathspec suggests the rewrite: `at`, which takes one row per group.

### Lookups

`at(x, by=s[c])` takes the value of `x` at the label in column `c`, once for
every row of the dimension table. It joins `x` on the columns in `by=` and groups by the
key, so every group is one row. A lookup adds up nothing, and each row of the
result is the value of `x` at one coordinate. With a variable `build` over
`[bus]`, `at(build, by=line[bus0])` has one row per line:

<figure class="diagram">
--8<-- "docs/static/mappings-at.svg"
</figure>

Lines `l1` and `l2` both take the value of `build` at `north`, and `l3` takes
it at `south`.

Four rules apply to a lookup:

- A lookup reads only columns that are not the key, so a key column in `by=`
  is refused.
- The result gains the subject, unless the operand is already over it. A key
  column over a dimension that the operand is over is joined on too, unless a
  column in `by=` already matches that dimension. With a mapping `zone` of
  `generator` and `price` over `[zone, period]`,
  `at(price, by=generator[zone])` joins on `zone`, and its result is
  `[generator, period]`. `at(x, by=snapshot[rep])` joins on `rep` alone, so the
  result gains the key column `snapshot`.
- No two columns in `by=` are over one dimension, because the operand has one
  coordinate along each of its dimensions.
- A lookup through a dimension with members reads one of the two views of
  its dimension table
  ([`at` by the members of a dimension](operators.md#at-by-the-members-of-a-dimension)).
  With `price` over `[zone, period]`, `at(price, by=gen_period[zone])` joins on
  `zone` and `period`, and is over `[generator, period]`.
  `at(price, by=gen_period[zone, period])` names the member, and is over
  `gen_period`. On an operand over the dimension, `at` by every member spreads
  it onto the members instead.

With `at(build, by=line[line])`, mathspec prints:

```text
Constraint 'c': at(by=line[line]) names ['line'], a key column of 'line'. A lookup reads the other columns at the key. Name one of them, ['bus0', 'bus1'], or sum through the key column.
```

### Partitions

`shift(x, along=d, within=s[c])`, `sum_back(x, along=d, within=s[c])` and
`position(d, within=s[c])` step along the key column over `d`. They join on the
other key columns, and split the rows into groups by the columns in
`within=`. The dimensions of the result do not change. The result is absent at
a coordinate that the dimension table maps to [no group](operators.md#within). With the
mapping `season` of `snapshot`,
`shift(soc, along=snapshot, offset=1, edge='wrap', within=snapshot[season])`
steps back within each season:

<figure class="diagram">
--8<-- "docs/static/mappings-partition.svg"
</figure>

The first snapshot of each season takes the value of the last snapshot of the
same season, and no value crosses from winter to summer.

`within=` may list two columns over one dimension, but not a key column. A
dimension with members and no mapping makes no groups, so with
`sp: { over: [snapshot, period] }`, mathspec refuses `within=sp[period]`:

```text
Constraint 'd': shift(within=sp[period]): 'sp' has no mapping, so it makes no groups. Declare the mapping to group by under mappings: sp:.
```

mathspec suggests the rewrite: a mapping that names the group.

The column between a dimension and its [alias](dimensions.md#alias) sends each
label to itself, so each of its groups has one label. With
`from_region: { alias: region }`, mathspec refuses `within=region[from_region]`:

```text
Constraint 'd': shift(within=region[from_region]): region[from_region] sends each label to itself, so each group has one label and every shift lands at the edge. Delete within=, or group by a mapping of 'region'.
```

mathspec suggests the rewrite: no `within=`, or a mapping that names the group.

### Tests

A condition tests a dimension table at the coordinates of its own entry. It compares a
column, written `s[c]`, against a label, compares two columns, or tests that a
mapping gives a label. [Conditions](expressions.md#conditions) lists when two
columns may be compared. A comparison reads one column, so
`snapshot[month, weekday] == 'x'` is refused, and mathspec suggests the
rewrite:

```text
Variable 'x': 'snapshot[month, weekday]' names 2 columns, and a comparison reads one column of 'snapshot'. Compare each column on its own: snapshot[month] == … AND snapshot[weekday] == ….
```

mathspec suggests the rewrite: one comparison for each column, joined by `AND`.

A mapping alone in a condition, such as `line[bus1]`, is true where the
mapping gives the row a label:

```yaml
dimensions:
  bus: { dtype: str }
  line: { dtype: str }
mappings:
  line:
    bus0: { dim: bus }
    bus1: { dim: bus, missing: absent }
variables:
  f: { dims: [line], where: "line[bus1] AND line[bus0] != line[bus1]" }
```

```math
f_{l} \in \mathbb{R} \qquad \forall\, l \in \mathcal{L} \,:\, \mathrm{bus1}(l) \text{ is defined} \wedge \mathrm{bus0}(l) \neq \mathrm{bus1}(l)
```

`f` exists at each line with two ends on two different buses. A mapping under
`missing: refused` gives every label a label, so mathspec refuses it alone in
a condition. With `where: "line[bus0]"`, mathspec prints:

```text
Variable 'f': 'line[bus0]' is true at every coordinate, because every line has a label there. Remove it, or declare the mapping missing: absent under mappings: line:.
```

The name of a dimension with members alone in a condition is true at the
tuples that the dimension lists, in an entry over its members
([the flat use of a dimension](dimensions.md#an-entry-over-the-members)).

!!! info "See also"

    - [Dimensions](dimensions.md#over), for the members of a dimension and the
      two views of its dimension table.
    - [Dimension tables as linear maps](../../about/dimension-tables-as-linear-maps.md), for the
      same calls written as matrices.

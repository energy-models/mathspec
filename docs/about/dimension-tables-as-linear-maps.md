<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Dimension tables as linear maps

A [`sum`](../reference/language/operators.md#sum) or an
[`at`](../reference/language/operators.md#at) through a
[dimension table](../reference/language/mappings.md#the-dimension-table)
is the product of a matrix and a vector. The mappings page describes the same
sum in database words, "joined on" and "grouped by". The matrix form is the
sum in the form a paper uses.

Every formula below is over this spec:

```yaml
dimensions:
  snapshot: { dtype: int }
  generator: { dtype: str }
  zone: { dtype: str }
  placement: { over: [generator, snapshot], missing: absent }
mappings:
  placement:
    zone: { dim: zone }
parameters:
  zone_cap: { dims: [snapshot, zone] }
variables:
  p: { dims: [snapshot, generator] }
constraints:
  zonal:
    dims: [snapshot, zone]
    expression: sum(p, over=generator, by=placement[zone]) <= zone_cap
  looked_up:
    dims: [snapshot, generator]
    where: placement[generator, snapshot]
    expression: p <= at(zone_cap, by=placement[zone])
objective:
  sense: minimize
  expression: sum(p)
```

`placement` lists the pairs of a generator and a snapshot that exist, and its
mapping `zone` gives each pair one zone. `zonal` contains a sum of `p` through
the mapping `zone`, and `looked_up` a lookup of `zone_cap` through the
same mapping. The spec loads.

## The indicator of a dimension table

A dimension table with columns over the dimensions $`D_1, \dots, D_n`$ is a set of
rows, so it is a subset $`R \subseteq D_1 \times \dots \times D_n`$. Its
**indicator** $`\mathbf{1}_R`$ is $`1`$ at a row of the dimension table and $`0`$
everywhere else. The dimension table of `placement` has one row per pair that the
dimension lists, keyed by its members (a key tuple). A
[mapping](../reference/language/mappings.md#mappings) gives each key tuple one
label. So a dimension table with key $`K`$ and a mapping onto $`V`$ is the set of pairs
$`(k, f(k))`$ of a function $`f: K \to V`$ (its graph), and

```math
\mathbf{1}_R(k, v) = [\, f(k) = v \,].
```

The bracket is $`1`$ where $`f(k) = v`$ and $`0`$ elsewhere.

By default a mapping has a label at every row of the dimension table (it is total).
With data attached, the tool that builds the model
([an engine](../reference/glossary.md#tool)) checks for
[a label in every row](../reference/language/mappings.md#what-the-data-holds).
The engine refuses a row with no label. Under
[`missing: absent`](../reference/language/mappings.md#missing), the mapping
has no value at a row with no label (it is partial).

A dimension with members under `missing: absent` lists only the tuples that
exist, so its key tuples are a subset of the product of its members. With $`\mathcal{G}`$,
$`\mathcal{T}`$ and $`\mathcal{Z}`$ the sets of generators, snapshots and
zones, `placement` is a subset
$`\mathcal{L} \subseteq \mathcal{G} \times \mathcal{T}`$. Its mapping `zone` is total on $`\mathcal{L}`$, so it is the
graph of a function that is partial on $`\mathcal{G} \times \mathcal{T}`$:

```math
f: \mathcal{L} \to \mathcal{Z}, \qquad \mathcal{L} \subseteq \mathcal{G} \times \mathcal{T}.
```

A dimension with members and no mapping is a subset with no function behind
it. Its dimension table has only key columns, so it has no column for `at` to read.

## A join and group-by as a contraction

`sum(p, over=generator, by=placement[zone])` multiplies the indicator of
the dimension table of `placement` by `p`, and sums over the one index that they share and that the
call lists in `over=`:

```math
y_{t,z} = \sum_{g} \mathbf{1}_R(g, t, z) \cdot p_{g,t} = \sum_{g \,:\, f(g,\,t) = z} p_{g,t}
```

<figure class="diagram">
--8<-- "docs/static/linear-maps-join.svg"
</figure>

With the data in the figure, the join pairs each row of `p` with the row of
`placement` that has the same generator and snapshot. The group-by adds the two
pairs in zone `north` at snapshot `0`, so the result `y` has three rows.

The typesetter [prints](../reference/notation.md) the right-hand form. The left-hand form is a sum over an index that two factors share (a
**tensor contraction**). The mappings page describes each column of the
dimension table by two properties. Each pair of properties is a position that an
index can take in the formula:

| On the mappings page                                          | In the formula                                                       |
| ------------------------------------------------------------- | -------------------------------------------------------------------- |
| joined on, the column in `over=`                              | $`g`$ is on both factors and summed. It is not in the result.        |
| grouped by, the column in `by=`                               | $`z`$ is on the indicator alone and not summed. It is in the result. |
| joined on and grouped by, a key column the call does not name | $`t`$ is on both factors and not summed. It is in the result.        |
| neither, a mapping the call does not name                     | The column is not in the formula, and the sum does not use it.       |

The result has the **free indices**, which are the indices that are not
summed. They are the indices of the operand and of the indicator together,
less the summed one.

mathspec refuses a sum at load when the sum breaks one of two conditions, and the
formula needs each of them:

- The operand has every column joined on, including each key column that the
  call does not name. Without `snapshot`, $`t`$ would sit on the indicator
  alone, which is the grouped position, and a sum lists the columns it groups
  by in `by=`.
- The operand has no column grouped by. Otherwise $`z`$ would sit on both
  factors and not be summed. Then the product would match the two occurrences
  of $`z`$, and the result would gain no extra index (an axis) for $`z`$. You
  write that match outside the operator, as in
  `zone_cap * sum(p, over=generator, by=placement[zone])`.

At each $`t`$, the matrix $`M_t[z, g] = \mathbf{1}_R(g, t, z)`$ has one row
per zone and one column per generator, with entries of zero and one, and
$`y_t = M_t\, p_t`$. Over all snapshots, the key column that the call does not name makes the
matrix zero outside one block per snapshot (**block-diagonal**). A dimension table keyed by one dimension has one block.

## A lookup through a mapping

`at(zone_cap, by=placement[zone])` joins the same dimension table, and sums over the
other index. It joins on `zone` and on `snapshot`, which `zone_cap` is over,
so its result is over `generator` and `snapshot`, with one value per key
tuple $`(g, t) \in \mathcal{L}`$:

```math
w_{g,t} = \sum_{z} \mathbf{1}_R(g, t, z) \cdot \mathrm{zone\_cap}_{t,z} = \mathrm{zone\_cap}_{t,\, f(g,\,t)}
```

<figure class="diagram">
--8<-- "docs/static/linear-maps-at.svg"
</figure>

With the data in the figure, each row of `placement` takes the value of
`zone_cap` at its snapshot and zone. So at snapshot `0`, wind and gas both
take the value at `north`, and no row takes the value at `south`.

The indicator and the contraction are the same as for the sum, so the same
free-index rule sets the dimensions of the result. As a matrix, `at` is
$`M_t^{\mathsf{T}}`$. The key tuples where $`f`$ has a value are its domain. Because $`R`$ is the
graph of $`f`$, the sum over $`z`$ has exactly one term at each key tuple in
the domain.
It has no term elsewhere. So the contraction is the composition
$`\mathrm{zone\_cap} \circ f`$, which is a **pullback**: the value of
`zone_cap` at $`f(g, t)`$.

`zone_cap` is over `snapshot`, a member that the call does not name, so `at`
[reads the dimension table keyed by its members](../reference/language/operators.md#at-by-the-members-of-a-dimension).
The result is over `generator` and `snapshot`, as `looked_up` is. A pair of a
generator and a snapshot that `placement` does not list has no value. The
typesetter prints the lookup as
$`\mathrm{zone\_cap}_{t,\mathrm{zone}(g,\ t)}`$.

That one term is the difference between `at` and `sum`, and mathspec decides
the difference at load from the call alone. Where the columns a call groups by
include the whole key, every group is one row. An `at` is evaluated at the
whole key, so each of its groups is always one row. On an operand over a
dimension with members, `at` by every member groups by the members instead.
The members of a tuple identify it, so a group is at most one row. A `sum`
with one row per group adds up nothing, so mathspec refuses it, and the
message suggests `at`. The sum by every member loads, because it is 0 where
`at` is absent ([sums](../reference/language/mappings.md#sums)).

The two maps are **adjoint**. The sum of elementwise products (the inner
product) does not change when the matrix moves to the other side, flipped
over its diagonal (its transpose). With $`x`$ over generators and $`v`$ over
zones at one snapshot $`t`$,

```math
\langle M_t x, v \rangle = \sum_{z} v_z \sum_{g} \mathbf{1}_R(g, t, z)\, x_g = \sum_{g} x_g \sum_{z} \mathbf{1}_R(g, t, z)\, v_z = \langle x, M_t^{\mathsf{T}} v \rangle.
```

Both maps contract the same indicator. So the compiled spec
([the program](../reference/program.md)) has `at` as a `Join` node, and
`sum(by=)` as the same `Join` under a `Sum`.

## Why the language has no join operator

Two operators, `sum(by=)` and `at(by=)`, are better here than a `join` and a
`sum`. A separate `join` operator would return the product before the sum, with an
axis for the column grouped by, $`z`$. `sum(by=)` and `at(by=)` already add
that axis and remove it in one call, so a `join` would add nothing that a file
cannot state. mathspec refuses `join` as an unknown operator, and the message
lists the operators that exist.

## How an engine evaluates the product

The file states the formula, and an engine decides how to evaluate it. A
dimension table lists the **support** of $`\mathbf{1}_R`$, which is the set of rows
where $`\mathbf{1}_R`$ is $`1`$. An engine can multiply a matrix stored that
way by a vector in two steps:

1. The engine pairs each row of the dimension table with each row of the operand that
   agrees on every shared index, here $`g`$ and $`t`$. That is a join on the columns joined on that
   matches equal values (an inner equi-join). Each
   pair is one nonzero product $`1 \cdot p_{g,t}`$, and it takes the label of
   the column grouped by, $`z`$.
2. The engine adds the pairs that agree on the free indices, here $`(t, z)`$.
   That is a sum grouped by the dimensions of the result.

For `at`, an engine runs step 1 only, because with one row per group no two
pairs have the same coordinate. Where several $`(g, t)`$ share one $`z`$, the
engine gets several rows for that $`z`$. Those rows are a column of
$`M_t^{\mathsf{T}}`$ with several ones.

So the database steps and the matrix product are one computation. The join step has only the entries where $`\mathbf{1}_R`$ is $`1`$, and the group-by is the
$`\sum`$.

## Empty groups and missing values

At two kinds of position the matrix product has no term.

- An empty group is an empty sum. With data attached, a zone that no
  generator maps to at $`t`$ has $`y_{t,z} = 0`$, and the row is
  $`0 \le \mathrm{zone\_cap}_{t,z}`$. The row has no variable. It exists once the data is attached. At load,
  mathspec refuses only a constraint whose expression has no variable, and the
  expression of `zonal` has `p`.
- Outside the domain of $`f`$ there is no value.
  $`\mathrm{zone\_cap} \circ f`$ is undefined where $`f`$ is undefined, so
  `at` has no row there (it is [absent](../reference/glossary.md#absence)), and
  [absence spreads](../reference/language/absence.md#how-absence-travels) to
  the row. The domain is $`\mathcal{L}`$, the tuples that `placement` lists.
  With [`where: placement[generator, snapshot]`](../reference/language/absence.md#where),
  `looked_up` declares the domain of $`f`$ in the spec, so a reader sees which
  rows exist without opening the data.

<figure class="diagram">
--8<-- "docs/static/linear-maps-empty.svg"
</figure>

With the data in the figure, no generator maps to `south`, so both rows of
`zonal` at `south` are empty groups with no variable. `placement` lists no
pair of `gas` and snapshot `1`, so the lookup has no row there either.

## Partitions and tests

The other two uses of a dimension table, a
[partition](../reference/language/mappings.md#partitions) and a
[test](../reference/language/mappings.md#tests), are not matrix products. An
operator with `within=`, such as `shift`, works separately on each set of
members that $`f`$ sends to one value (a fibre). The dimensions of the result
do not change. With the mapping `snapshot[season]`,
`shift(soc, along=snapshot, offset=1, edge='wrap', within=snapshot[season])`
steps back within each season:

<figure class="diagram">
--8<-- "docs/static/mappings-partition.svg"
</figure>

Each season is one fibre of `snapshot[season]`, so no value crosses from
winter to summer.

A test is the indicator itself. In a `where`, the name of a dimension with
members is $`\mathbf{1}_R`$ at the coordinate of the entry, as `where:
placement` is in `looked_up`.

You can now judge the dimensions of a sum or an `at` through a mapping, and
why the language has no `join` operator.

!!! info "See also"

    - [mappings](../reference/language/mappings.md), for every key a mapping
      accepts
    - [how dimensions combine](../reference/language/expressions.md#how-dimensions-combine),
      for the rule that sets the free indices of every expression
    - [how absence travels](../reference/language/absence.md#how-absence-travels),
      for figures of the rows that absence removes
    - [sums](../reference/language/mappings.md#sums),
      for the message mathspec prints when it refuses a sum with one row per group
    - [constructs the language already has](limits.md#constructs-the-language-already-has),
      for the refused `join` operator and what you write instead
    - [the notation page](../reference/notation.md), for how the typesetter
      prints each use
    - [understanding a spec in SQL and dataframe terms](sql-and-dataframes.md),
      for the same operators as queries

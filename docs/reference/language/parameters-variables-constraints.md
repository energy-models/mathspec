<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Given, parameters, variables, objective and constraints

A spec declares its data under `parameters:` and its decisions under
`variables:`, and states its goal under `objective:` and its rules under
`constraints:`. It lists under `given:` what another file declares. This page
lists the keys of those five sections, in the order of the
[top-level keys](file.md#top-level-keys). Every entry in these sections
also takes `description:`, free text that the
[typeset](../typeset.md#descriptions) legend lists beside the entry.

## `given`

`given:` lists what this file uses and another file declares. It takes five keys: data under `parameters:`, named conditions under
`conditions:`, variables under `variables:`, named expressions under
`expressions:`, and families of rows under `constraints:`. A file with a
`given:` section loads and prints on its own, and
[`python -m mathspec check`](../cli.md#check) prints one line of
[advice](../glossary.md#advice) for each given entry.

[`merge`](../composition.md#merge) replaces each
[given entry](../composition.md#given-entries) with the entry that another file
of the composed spec ([a fragment](../glossary.md#fragment)) declares under the
same name.

mathspec refuses a name that a file declares both in a section and under the
same key of `given:`. For a parameter `cost`, the message is:

```text
Given parameter 'cost' collides with the parameter of the same name. Rename one of them.
```

For a variable, an expression or a condition, mathspec prints the same
message with the kind of entry changed. For a constraint `c`, mathspec prints a
different message, with one rewrite:

```text
Given constraint 'c' is also declared under 'constraints:'. Delete one of the two.
```

The typeset legend lists every given entry under _Given_.

### `given: parameters`

A given parameter is data that this file uses and another file declares.

```yaml
given:
  parameters:
    gen_cost: { dims: [generator], description: what one unit of output costs }
    gen_on: { dims: [generator], dtype: bool }
  variables:
    gen_p: { dims: [snapshot, generator] }
dimensions:
  snapshot: { dtype: int }
  generator: { dtype: str }
constraints:
  off_units_idle:
    dims: [snapshot, generator]
    where: not gen_on
    expression: gen_p <= 0
objective:
  sense: minimize
  expression: sum(gen_p * gen_cost)
```

`python -m mathspec check` loads the file and prints one line of advice for
each of the three given entries:

```text
parameter 'gen_cost' is read here and declared elsewhere: the model this one is layered onto provides it. A tool refuses the spec where that model does not, over the same dims. merge() replaces this entry with the one another file declares.
parameter 'gen_on' is read here and declared elsewhere: the model this one is layered onto provides it. A tool refuses the spec where that model does not, over the same dims. merge() replaces this entry with the one another file declares.
variable 'gen_p' is read here and declared elsewhere: the model this one is layered onto provides it. A tool refuses the spec where that model does not, over the same dims. merge() replaces this entry with the one another file declares.
```

Each line states that the entry must come from another file, over the same
dimensions.

| Key     | What it sets                                           | Default |
| ------- | ------------------------------------------------------ | ------- |
| `dims`  | required. The dimensions the parameter is indexed over |         |
| `dtype` | `float`, `int`, `bool` or `str`                        | `float` |

A given parameter may appear wherever a parameter may: in an expression, a
`where:` and a bound.

### `given: conditions`

A given condition is a [named condition](named.md#conditions) that this file
uses and another file defines.

```yaml
given:
  variables:
    p: { dims: [period, generator] }
  conditions:
    stands:
      dims: [period, generator]
      description: the generator stands in this period
dimensions:
  period: { dtype: int, ordered: true }
  generator: { dtype: str }
parameters:
  ramp: { dims: [generator] }
constraints:
  ramp_up:
    dims: [period, generator]
    where: stands AND shift(stands, along=period, offset=1)
    expression: p - shift(p, along=period, offset=1) <= ramp
```

`ramp_up` has a row only where the generator stands in this period and in the
period before.

| Key    | What it sets                                                          | Default |
| ------ | --------------------------------------------------------------------- | ------- |
| `dims` | required. The dimensions that the condition of the defining file uses |         |

A given condition has no body, because the file that defines it sets the
body. A condition in this file uses the name as data over its `dims`, true or
false at each coordinate. As for a named condition,
mathspec refuses the name in arithmetic. `merge`
[refuses](../composition.md#given-entries) a given condition whose `dims`
differ from the dimensions of the defining condition.

### `given: variables`

A given variable is a variable that this file uses and another file
declares.

```yaml
given:
  variables:
    flow:
      dims: [snapshot, port]
      description: what a port puts into its bus
dimensions:
  snapshot: { dtype: int }
  port: { dtype: str }
  generator: { dtype: str }
mappings:
  generator:
    port: { dim: port }
variables:
  gen_p: { dims: [snapshot, generator], bounds: { lower: 0 } }
constraints:
  gen_injects:
    dims: [snapshot, generator]
    expression: at(flow, by=generator[port]) == gen_p
```

`gen_injects` states that the flow at the port of each generator equals the
output of that generator.

| Key      | What it sets                                          | Default      |
| -------- | ----------------------------------------------------- | ------------ |
| `dims`   | required. The dimensions the variable is indexed over |              |
| `domain` | `continuous`, `integer` or `binary`                   | `continuous` |

A given variable takes no `bounds` and no `where`, because the file that
declares the variable sets both. mathspec prints no domain line for it.

`merge` [keeps](../composition.md#given-entries) the entry of the file that
declares the variable. Where no file of the composed spec declares the
variable, the given entry stays in the compiled form of the spec (its
[program](../glossary.md#program)). With data attached,
[the model that the spec is layered onto](../reading.md#what-a-program-does-not-build)
provides the variable.

### `given: expressions`

A given expression is a named expression that this file uses and another
file defines.

```yaml
given:
  expressions:
    injection:
      dims: [snapshot, bus]
      description: what the components put into a bus
dimensions:
  snapshot: { dtype: int }
  bus: { dtype: str }
constraints:
  balance:
    dims: [snapshot, bus]
    expression: injection == 0
```

`balance` states that what the components put into each bus adds up to zero.

| Key    | What it sets                                            | Default |
| ------ | ------------------------------------------------------- | ------- |
| `dims` | required. The dimensions the expression is indexed over |         |

A given expression has no body, but a named expression of this file may
[add a term](named.md#adds_to) to it. mathspec reads the name as it
reads a given variable: a quantity over its `dims`, of degree one.

mathspec refuses a comparison on a given expression in a condition, because a
condition is read before any variable exists. For `where: "injection > 0"` on
a variable `x`, the message is:

```text
Variable 'x': where references the given expression 'injection'. A given expression may hold a variable, and a condition is read before variables exist — it may test parameters and dimension coordinates only.
```

The bare name, `where: injection`, loads. `check` prints only the advice for
the given entry, and mathspec ends the typeset domain of `x` with the
condition "injection exists".

`merge` replaces a given expression with the definition of another fragment,
and [checks](../composition.md#given-entries) that body against the `dims` of
this file. `merge` accepts a body
over fewer dimensions. It refuses a row that would repeat the body across a
missing dimension where no other term is over that dimension. `merge` also holds the body to the rules of every place where this file uses it. So mathspec refuses a square of a given expression once the body is quadratic.

### `given: constraints`

A given constraint is a family of rows that another file declares, and whose
marginal value per row ([dual](named.md#dual)) this file uses.

```yaml
given:
  constraints:
    balance:
      dims: [snapshot, bus]
      description: another file clears each bus
dimensions:
  snapshot: { dtype: int }
  bus: { dtype: str }
expressions:
  price:
    expression: dual(balance)
```

`price` is the dual of each `balance` row: the marginal price at each bus and
snapshot.

| Key    | What it sets                                                | Default |
| ------ | ----------------------------------------------------------- | ------- |
| `dims` | required. The dimensions the family of rows is indexed over |         |

A given constraint takes no `expression`, because a file may use it only
inside [`dual(name)`](named.md#dual). `price`, a named expression computed
after the solver runs (a [reported expression](named.md#reported-expressions)),
takes its dimensions from the `dims` of the given entry.

## `parameters`

A **parameter** is a column of data that the spec uses, such as the load at
each snapshot or the cost of each generator. The entry declares the dimensions
of the column, and the numbers arrive with the data, which a tool matches to the
parameter by name.

```yaml
dimensions:
  snapshot: { dtype: int }
parameters:
  load:
    dims: [snapshot]
  discount_rate:
    dims: [] # a scalar
variables:
  p: { dims: [snapshot] }
constraints:
  meet:
    dims: [snapshot]
    expression: p * (1 + discount_rate) >= load
```

`load` has one value per snapshot, and `discount_rate` has one value only,
because `dims: []` declares a scalar.

| Key       | What it sets                                                     | Default   |
| --------- | ---------------------------------------------------------------- | --------- |
| `dims`    | required. The dimensions it is indexed over. `[]` means a scalar |           |
| `dtype`   | `float`, `int`, `bool` or `str`                                  | `float`   |
| `missing` | what a missing row of the data means ([`missing`](#missing))     | `refused` |
| `where`   | the condition that limits its coordinates ([`where`](#where))    | `null`    |

With data attached, a tool requires the column to match the `dtype`:

| `dtype` | The column                        | Note                                            |
| ------- | --------------------------------- | ----------------------------------------------- |
| `float` | a float column, or an integer one |                                                 |
| `int`   | an integer column                 |                                                 |
| `bool`  | a boolean column                  | a column of `1` and `0` is not a boolean column |
| `str`   | a string column                   |                                                 |

When the data is attached, a tool **refuses** a null value, a not-a-number
value (NaN), `inf` and `-inf`, so a coordinate with no value has no row. A
spec and its data contain no infinite value. Where a value would be infinite,
such as a cap that does not apply, the data has no row. Under
[`missing: absent`](#missing), that side of a bound is then open, and a
constraint has no row there.

Only a `float` or an `int` parameter is a number. A `str` parameter is a label
and a `bool` parameter is a condition, and each one selects rows in a
[`where:`](expressions.md#conditions). mathspec refuses either one at load as a
coefficient, a term or a divisor. For a `bool` parameter `flag` in
`p * flag >= 0`, the message is:

```text
Constraint 'c': 'flag' is declared dtype: bool, and an expression reads only float and int. Name it in a condition ("flag", "NOT flag"), or declare it dtype: int to multiply by 0 and 1.
```

mathspec suggests both rewrites.

A `str` parameter takes any label. A dimension with
[`one_of`](dimensions.md#one_of) has a fixed list of labels.

### `missing`

`missing:` sets the meaning of a coordinate of the `dims` at which the data has
no row. It takes `refused` (the default), `absent`, a value of the `dtype`
of the parameter, or [a reading per label](#a-reading-per-label). On a
parameter with a [`where:`](#where), `missing:` applies only where the
condition is true.

```yaml
dimensions:
  generator: { dtype: str }
parameters:
  cost: { dims: [generator] } # refused: every generator has a cost
  start_up_cost: { dims: [generator], missing: 0 } # no row means no cost
  p_set: { dims: [generator], missing: absent } # no row, no fixing row
  efficiency: { dims: [generator], missing: 1 }
  p_nom_max: { dims: [generator], missing: absent } # no row, no cap
  active: { dims: [generator], dtype: bool, missing: true }
variables:
  p: { dims: [generator], where: active, bounds: { lower: 0, upper: p_nom_max } }
  start: { dims: [generator], domain: binary }
constraints:
  fix:
    dims: [generator]
    expression: p == p_set
  eff:
    dims: [generator]
    where: efficiency <= 1
    expression: p * efficiency >= 0
objective:
  expression: sum(p * cost) + sum(start * start_up_cost)
```

`cost` takes the default, `refused`. `p_set` and `p_nom_max` take `absent`,
and `start_up_cost`, `efficiency` and `active` each take a value.
[`missing` on a parameter](absence.md#missing-on-a-parameter) lists what a
missing row means in each position of an expression. An
[assumption](absence.md#required-rows-in-an-absent-table) can require a row of
an `absent` parameter wherever its `where:` is true.

A condition treats a missing row in one of three ways:

- Whatever the `missing:`, a bare numeric name is true where the data has a
  row. So `where: p_nom_max` selects the rows that the data contains. Unless the
  parameter has a [`where:`](#where), mathspec refuses a bare name of any
  `dtype` but `bool` under `refused` at load, because the condition would be
  true everywhere.
- A comparison uses the value. So `where: efficiency <= 1` is true at a
  missing row of `efficiency` above, which is `1` there. Under `absent`, a
  comparison at a missing row is false.
- A bare `bool` name is its value. So `where: active` is true at a missing row
  of `active` above.

With `where: cost` in place of `where: active` on `p` above, mathspec prints:

```text
Variable 'p': 'cost' is declared dtype: float, and missing: refuses every missing row, so the bare name is true at every coordinate. Declare `missing: absent` or a value, or compare the value: where: "cost > 0".
```

mathspec suggests two rewrites: a `missing:` under which the data may leave a
row out, or a comparison of the value.

A value has the `dtype` of the parameter:

| `dtype` | A value                            |
| ------- | ---------------------------------- |
| `float` | a finite number                    |
| `int`   | an integer                         |
| `bool`  | `true` or `false`                  |
| `str`   | none. A label has no value to fill |

mathspec refuses `missing: .inf` and `-.inf` at load. For `p_nom_max` above
with `missing: .inf`, mathspec prints:

```text
parameters.p_nom_max.missing: missing is inf, and a parameter has no infinite value. Write absent, so that a bound is open and a constraint has no row where the data has none.
```

mathspec suggests the rewrite: `missing: absent`.

#### A reading per label

`missing:` also takes a YAML mapping that reads a missing row by the label
that a [mapping](mappings.md) gives its coordinate:

```yaml
dimensions:
  component:
    dtype: str
    one_of: [Generator, Link, Load, ShuntImpedance, StorageUnit]
  entity:
    dtype: str
mappings:
  entity:
    component: { dim: component }
parameters:
  sign:
    dims: [entity]
    missing:
      by: entity[component]
      fill:
        Load: -1
        ShuntImpedance: -1
      otherwise: 1
```

A missing row of `sign` reads `-1` at a load or a shunt impedance, and `1` at
every other entity.

| Key         | Value                                                                                                                                       | Default   |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------------------- | --------- |
| `by`        | `subject[column]`: one column of the dimension table of a dimension of the parameter, or of a dimension whose members the parameter is over | required  |
| `fill`      | a reading for each of one or more labels of that column                                                                                     | required  |
| `otherwise` | the reading at every other label, and at a coordinate that the column gives no label                                                        | `refused` |

Each reading is one that a plain `missing:` takes. `by:` reads the
[dimension tables](mappings.md#the-dimension-table) that
[`at(x, by=)`](mappings.md#lookups) reads: the dimension table of a dimension with
mappings, of an [alias](dimensions.md#the-dimension-table-of-the-alias) or of a
[dimension with members](dimensions.md#the-dimension-table-of-a-dimension-with-members). As in
`at`, `by:` names the column, so the dimension table may hold other columns. The column's dimension declares
[`one_of`](dimensions.md#one_of), so mathspec checks each `fill:` label at load.
In a flow mapping, quote it:
`missing: { by: "entity[component]", fill: { Load: -1 } }`.

mathspec refuses at load a `by:` that names a dimension and no column, a key
column, more than one column, a column the dimension table does not have, or a column
over a dimension with no `one_of`. A dimension with members, or of a dtype
other than `str`, takes no `one_of`, so `by:` names a column over a `str`
dimension. mathspec also refuses a `fill:` label that the `one_of` does not
list. For `by: entity`, it prints:

```text
Parameter 'sign': missing: by: entity names the dimension and none of its columns. Write by: entity[<column>], with a column of 'entity': ['component'].
```

mathspec refuses a NaN, a quoted number and `missing: null` at load, and in
each message mathspec suggests what to write. For `missing: null` it prints:

```text
parameters.v.missing: missing: null on a parameter names no reading. Write absent for a row that is not there, or leave the key out for refused.
```

mathspec suggests two rewrites, `absent` and `refused`.

A `given:` parameter has no `missing:` and no `where:`, because the file that
declares the parameter sets both.

A values parameter of a curve with a `where:` over its breakpoints must declare a
[`missing:` other than `refused`](piecewise.md#missing-breakpoints).

The typeset legend lists what a missing row means beside the parameter, such
as `` `0` where the data has no row ``. It lists nothing for `refused`. For a
reading per label, it lists each reading with its labels, then `otherwise`.

### `where`

`where:` limits a parameter to the coordinates where a
[condition](expressions.md#conditions) is true. The dimensions keep every
label, and only the parameter loses coordinates. In this example, `efficiency`
has a value only at the pairs of an entity and a bus that are wired:

```yaml
dimensions:
  entity: { dtype: str }
  bus: { dtype: str }
  snapshot: { dtype: int }
  connection: { over: [entity, bus], missing: absent }
parameters:
  efficiency: { dims: [entity, bus, snapshot], where: "connection[bus, entity]", missing: 1 }
variables:
  p: { dims: [entity, snapshot] }
constraints:
  balance:
    dims: [bus, snapshot]
    expression: sum(efficiency * p, over=entity) == 0
```

$$\sum_{e \in \mathcal{E}} \mathrm{efficiency}_{b,e,t} \cdot p_{e,t} = 0 \qquad \forall\, b \in \mathcal{B},\ t \in \mathcal{T}$$

<figure class="diagram">
--8<-- "docs/static/parameters-where.svg"
</figure>

`efficiency` is over the members of `connection`, so
`where: connection[bus, entity]` is
true at the pairs that `connection` lists
([an entry over the members](dimensions.md#an-entry-over-the-members)). With
the data in the figure, `efficiency` has rows only at those pairs. A tool drops the data row for `boiler` at `el`, and
`missing: 1` gives `chp` at `heat` the value `1`. In `balance`,
`efficiency * p` is absent at an entity that is not wired to the bus, so the
sum adds only the wired entities.

With data attached, a tool decides the coordinates of a parameter in two
steps:

1. Where the condition is false, the parameter is [absent](absence.md) in
   every expression that uses it, and the tool drops any row of the data
   there.
2. Where the condition is true, the tool uses each row of the data as it is.
   A missing row there is refused, absent or a value, as
   [`missing:`](#missing) sets.

Under `missing: refused`, a tool requires a row at each wired pair and
snapshot of the example, and drops every other row.

A tool drops a row of the data outside the condition without refusing the
data. An [assumption](assumptions.md) on the parameter does not test that row
either, because the parameter has no row there.

A tool evaluates the condition from the data alone, before it reads the
parameter. So the condition may contain [dimensions](dimensions.md),
[mappings](mappings.md) and parameters without a `where:`.

mathspec refuses four conditions at load:

- a condition that contains a variable
- a condition that contains the parameter itself
- a condition that contains a parameter with a `where:` of its own
- a condition over a dimension that the parameter does not have

For a `where:` on `efficiency` that contains the variable `p`, the message
is:

```text
Parameter 'efficiency': its `where:` contains variable 'p', and a tool evaluates the `where:` of a parameter from the data alone, before any variable has a value. Test a parameter or a mapping instead.
```

mathspec suggests a parameter or a mapping as the rewrite.

The typeset legend lists the condition beside the dimensions, after
`only where`. For `efficiency`, the legend entry ends in
`only where` $`\left( b,\ e \right) \in \mathcal{C}`$.

## `variables`

A **variable** is a quantity that the solver decides, with one value per
coordinate of its `dims`.

```yaml
dimensions:
  generator: { dtype: str }
parameters:
  capacity: { dims: [generator] }
variables:
  dispatch:
    dims: [generator]
    where: "capacity > 0"
    bounds:
      lower: 0
      upper: capacity
```

A [`where:`](absence.md#where) leaves `dispatch` only at the generators whose
capacity is above zero. The solver keeps each value between `0` and the
capacity of its generator.

| Key                             | What it sets                                                                                                                                        | Default      |
| ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | ------------ |
| `dims`                          | required. The dimensions it is indexed over                                                                                                         |              |
| `where`                         | which coordinates exist ([absence](absence.md))                                                                                                     | `null`       |
| `bounds.lower` / `bounds.upper` | a finite number, the name of a `float` or `int` parameter, or a [lookup](#a-bound-looked-up-through-a-mapping) of one. `null` leaves that side open | `null`       |
| `domain`                        | `continuous`, `integer` or `binary`. `binary` has fixed bounds of 0 and 1                                                                           | `continuous` |
| `missing`                       | `absent` or a finite number: what a coordinate outside the `where:` means ([absence](absence.md#missing-on-a-variable))                             | `absent`     |

A `where:` may name another variable, and is true where that variable
exists. mathspec refuses variables whose `where:` name each other in a cycle,
because no `where:` on it can be evaluated first. With `where: q` on `p` and
`where: p` on `q`, mathspec prints:

```text
Variable 'p': circular `where:` reference: p -> q -> p. Remove one reference.
```

The chain starts at its first name in sorted order and follows each `where:` to
the variable it names. A variable named through a
[named condition](named.md#conditions) is part of the chain too.

A bound is never infinite, so an open side is `null`. mathspec refuses `.inf`
and `-.inf` at load, and gives `null` as the rewrite:

```text
variables.p.bounds.upper: bounds.upper is inf. For an open side, write upper: null or leave it out.
```

A bound is a number, a parameter, or a parameter looked up through a
[dimension table](mappings.md#lookups), and not an expression. So `upper: capacity` is accepted, and
`lower: -rating` is refused:

```text
Variable 'p' bounds.lower: bounds take a number, a parameter name or at(parameter, by=dimension[column]), not an expression (got '-rating'). Precompute it as a parameter.
```

mathspec suggests the rewrite: a parameter whose value is `-rating`.

Equal
bounds pin a variable to one value
([fix a quantity](../../howto/pin-a-variable.md)), and a pinned variable is
still a variable.

### A bound looked up through a mapping

A bound may read a parameter through a [mapping](mappings.md) with
[`at`](operators.md#at), as `at(parameter, by=subject[mapping])`. Here each
unit takes the capacity of its technology:

```yaml
dimensions:
  snapshot: { dtype: int }
  unit: { dtype: str }
  technology: { dtype: str }
mappings:
  unit:
    technology: { dim: technology }
parameters:
  capacity: { dims: [technology] }
variables:
  dispatch:
    dims: [snapshot, unit]
    bounds: { lower: 0, upper: "at(capacity, by=unit[technology])" }
```

$$0 \le \mathit{dispatch}_{t,u} \le \mathrm{capacity}_{\mathrm{technology}(u)} \qquad \forall\, t \in \mathcal{T},\ u \in \mathcal{U}$$

The data has one capacity per technology, and the solver keeps the dispatch
of each unit at or below the capacity of its technology. The operand of `at`
is the name of a parameter, and mathspec refuses any other expression there.

Under [`missing: absent`](mappings.md#missing) on `unit[technology]`, a unit
that the data gives no technology has no upper bound. The result is the same as under
[`missing: absent`](absence.md#missing-on-a-parameter) on `capacity`.

A bound may also be a parameter over a dimension that lists its members,
[spread onto the members](operators.md#at-by-the-members-of-a-dimension), as
`at(rating, by=connection[unit, port])` on a variable over `unit` and `port`.
The variable has no bound on that side at a unit and a port that the dimension
does not list together.

A looked-up bound, like a parameter bound, is over the dimensions of the
variable or fewer. With `dims: [snapshot]` on `dispatch`, the lookup adds
`unit`, and mathspec prints:

```text
Variable 'dispatch': bounds.upper 'at(capacity, by=unit[technology])' has dims ['unit'] outside the variable's dims ['snapshot']. Look 'capacity' up through a mapping of a dimension of the variable.
```

mathspec suggests the rewrite: a mapping of a dimension of the variable.

## `objective`

The **objective** is the one number that the solver minimises or maximises.
It is a single entry with no name.

```yaml
dimensions:
  generator: { dtype: str }
parameters:
  cost: { dims: [generator] }
variables:
  dispatch: { dims: [generator] }
objective:
  sense: minimize
  expression: sum(dispatch * cost)
```

The solver minimises the total cost of dispatch over every generator.

| Key          | What it sets                             | Default    |
| ------------ | ---------------------------------------- | ---------- |
| `expression` | required. Arithmetic, with no comparison |            |
| `sense`      | `minimize` or `maximize`                 | `minimize` |

The expression must be **scalar**, and mathspec adds no sum for you. Without
the `sum`, the expression above is over `generator`:

```text
The objective: the expression carries dims ['generator'], and an objective is one number. Wrap each additive term in its own sum(): `sum(p * cost) + sum(p_nom * capex)`.
```

mathspec suggests the rewrite, with one sum per term.

`sum(x * a) + sum(y * b)` and `sum(x * a + y * b)` are both accepted, and they
state different objectives where `x` or `y` is
[absent](absence.md#how-absence-travels).

A spec has one objective entry, and that entry has one expression, so several
goals are weighted into that expression. A spec composed from several files
also has one objective, which one file sets, and
[`merge`](../composition.md#merge) refuses a second one. With
[`adds_to:`](named.md#adds_to), each other file adds its part to a sum that the
objective uses.

A file with no `objective` states a **feasibility problem**. The solver then
looks for any decisions that meet every constraint, and minimises nothing.

## `constraints`

A **constraint** is a rule that the decisions obey, with one row per
coordinate of its `dims`. Each key under `constraints:` declares one
constraint, named by the key.

```yaml
dimensions:
  snapshot: { dtype: int }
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

`power_balance` has one row per snapshot, and each row states that the
generators together meet the load.

| Key          | What it sets                                                  | Default |
| ------------ | ------------------------------------------------------------- | ------- |
| `dims`       | required. The dimensions of its rows                          |         |
| `expression` | required. A comparison with exactly one of `<=`, `>=` or `==` |         |
| `where`      | which rows exist ([absence](absence.md))                      | `null`  |

The dimensions of the expression
([how dimensions combine](expressions.md#how-dimensions-combine)) must
**equal** the `dims` of the constraint. With
`dispatch == load` as the expression above, `dispatch` is over `generator`,
which the `dims` do not list:

```text
Constraint 'power_balance': the expression carries dims ['generator'] that are not in its dims: ['snapshot']. Add them to dims:, or sum them out.
```

mathspec lists the extra dimension and the `dims`, and suggests two
rewrites.

At least one side of the comparison must have a variable, so at load mathspec refuses a comparison between numbers and parameters alone:

```text
Constraint 'enough': neither side of the comparison carries a variable, so the row decides nothing.
Got: 'load <= cap'
Name the variable it bounds, or state the fact under `assumptions:`.
```

mathspec repeats the refused comparison and suggests two rewrites.

`dims: []` declares one scalar row, for a rule such as a budget for the whole
system.

A [rule that differs by case](../../howto/cases.md) is two entries, each under
its own `where:`.

!!! info "See also"

    - [named expressions, conditions and macros](named.md) for `expressions:`,
      `conditions:` and `adds_to:`
    - [absence and `where`](absence.md) for the rows that a `where:` or a missing
      row removes
    - [composing specs](../composition.md) for what `merge` builds from given
      entries
    - [`missing` on a parameter](absence.md#missing-on-a-parameter) for the result
      of each value of `missing:`

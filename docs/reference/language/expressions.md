<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Expressions

An expression is a formula over numbers,
[parameters and variables](parameters-variables-constraints.md), such as
`p * cost` or `sum(p, over=generator) >= load`. This page defines the grammar
of an expression and of a condition, and lists what mathspec refuses in each at
load.

## The grammar

An expression and a [condition](#conditions) are each written as one line of
text, such as `dispatch * cost` or `capacity > 0`. Both follow one grammar: a set
of rules for the names, numbers and symbols a line may contain, and their
order. The grammar applies to every `expression:`, in a
[constraint](parameters-variables-constraints.md#constraints), the
[objective](parameters-variables-constraints.md#objective), a
[named expression](named.md#expressions) and a
[macro template](named.md#macros), and to every condition.

Where you leave out parentheses, mathspec groups the parts of a line as Python
does:

| You write                      | mathspec reads                     |
| ------------------------------ | ---------------------------------- |
| `fuel + heat_rate * dispatch`  | `fuel + (heat_rate * dispatch)`    |
| `-dispatch ** 2`               | `-(dispatch ** 2)`                 |
| `cost / 2 / hours`             | `(cost / 2) / hours`               |
| `base ** 2 ** 3`               | `base ** (2 ** 3)`                 |
| `capacity > 0 AND NOT retired` | `(capacity > 0) AND (NOT retired)` |
| `wind OR solar AND built`      | `wind OR (solar AND built)`        |

mathspec applies `**` first, then a leading `+` or `-`, then `*` and `/`, then
`+` and `-`. A comparison comes next, then `NOT`, then `AND`, and `OR` last.
Operators of one level apply from left to right, except `**`, which applies
from right to left.

The full grammar below is written in
[EBNF](https://www.w3.org/TR/xml/#sec-notation), a standard notation for
grammars. Each line defines one part of a line of text. The part is named on
the left of `::=`, and what it consists of is on the right. Read it from the
top: an `expression` is one or more `conjunction` parts joined by `OR`. Each
part is defined further down, until an `atom`, such as a name or a number.

| Notation         | Means                                                            |
| ---------------- | ---------------------------------------------------------------- |
| `"+"`            | the characters between the quotes, as you type them              |
| `a b`            | `a`, then `b`                                                    |
| `a \| b`         | `a` or `b`                                                       |
| `x?`             | `x`, or nothing                                                  |
| `x*`             | `x` any number of times, or not at all                           |
| `( … )`          | the notation inside it, as one unit                              |
| `[a-z]`          | one character from `a` to `z`                                    |
| `[^'#xA]`        | one character other than `'` and a line break (`#xA`)            |
| `NAME`, `NUMBER` | a name or a number written as one piece, defined below the rules |

<!-- grammar:begin -->

```text
expression  ::= conjunction ("OR" conjunction)*
conjunction ::= negation ("AND" negation)*
negation    ::= "NOT" comparison
              | comparison
comparison  ::= arithmetic (COMPARATOR arithmetic)?
arithmetic  ::= term (("+" | "-") term)*
term        ::= factor (("*" | "/") factor)*
factor      ::= ("+" | "-") factor
              | power
power       ::= atom ("**" factor)?
atom        ::= NUMBER
              | NAME
              | QUOTED
              | ("True" | "False")
              | NAME "[" names "]"
              | "[" names "]"
              | NAME "(" (argument ("," argument)*)? ")"
              | "(" expression ")"
argument    ::= NAME "=" expression
              | expression
names       ::= NAME ("," NAME)*
NAME       ::= [a-zA-Z_] [a-zA-Z0-9_]*
NUMBER     ::= ("0" | [1-9] [0-9]*) ("." [0-9]+)? ("e" [-+]? [0-9]+)?
QUOTED     ::= "'" ("\" [^#xA] | [^'#xA#xD#x5C])* "'" | '"' ("\" [^#xA] | [^"#xA#xD#x5C])* '"'
COMPARATOR ::= "<=" | ">=" | "==" | "!=" | "<" | ">"
/* In a where string, AND, OR, NOT, True and False match in any case, and NAME is none of them. In an expression, they are names. A NUMBER is not written against a NAME. */
```

<!-- grammar:end -->

In this grammar, `capacity > 0` is an `expression` with one `comparison`: the
name `capacity`, the `COMPARATOR` `>` and the number `0`.

Six rules complete the grammar:

- A number has digits on both sides of its point and a lower-case `e` before
  its exponent, as in `5`, `0.5`, `1e5` and `2.5e-3`. mathspec refuses other
  spellings, such as `.5`, `5.`, `1E5`, `010`, `1_000` and `0x1F`.
- A number is not written against a name, so `0AND` and `2x` are refused.
  Write `0 AND` and `2 * x`.
- The same keyword twice in one call is refused, and for
  `sum(p, over=g, over=g)` mathspec prints `The objective: sum(over=) is given twice. Delete one of them.`
- A quoted label is the text between its quotes. In a label, `\t`, `\n`,
  `\f` and `\r` are the whitespace character, and a backslash before any
  other character is that character. So `'it\'s'` is the label `it's`.
- Parentheses may group any term, such as `(p + q)` or `('wrap')`, and
  mathspec reads the term as if it had none.
- An expression and a `where:` string nest at most 100 levels deep.
  Parentheses add no level. Once mathspec substitutes every named
  expression, the limit is 300 levels.

A constraint takes one of `<=`, `>=` and `==`, because a solver has no row for
the other comparisons. For `p < cap` in the constraint `cap`, mathspec
prints:

```text
Constraint 'cap': '<' is not a constraint sense. Write '<=' instead.
Got: 'p < cap'
```

mathspec suggests the rewrite: `<=` in place of `<`.

A term that its place does not accept is refused at load, in a message that
has the name of the entry. For `p + (q >= 1) <= cap`,
mathspec prints:

```text
Constraint 'cap': 'q >= 1' is a condition, which is true or false, and not a number. Move it to a where:, or carry its value in a parameter.
```

mathspec suggests two rewrites: a `where:` with the condition, or a parameter
with its value.

## Where a product of two variables is allowed

The objective and the constraints accept the product of two variables, which
makes them quadratic, so a quadratic cost and a quadratic constraint both load:

```yaml
dimensions:
  g: { dtype: str }
parameters:
  wear: { dims: [g] }
  floor: { dims: [g] }
variables:
  p: { dims: [g], bounds: { lower: 0 } }
  q: { dims: [g], bounds: { lower: 0 } }
constraints:
  product: { dims: [g], expression: p * q >= floor }
objective:
  sense: minimize
  expression: sum(p * p * wear, over=g)
```

```math
\min \sum_{g \in \mathcal{G}} p_{g} \cdot p_{g} \cdot \mathrm{wear}_{g}
```

```math
p_{g} \cdot q_{g} \ge \mathrm{floor}_{g} \qquad \forall\, g \in \mathcal{G}
```

At each generator `g`, the cost multiplies `p` by itself, and the constraint
multiplies `p` by `q`. `x * x` is a square, and
[`**`](#division-and-powers) takes no variable.

Three rules limit a product. At most one factor of a product may be a sum of
more than one term. A product of two sums is refused, because it multiplies
every term of one sum by every term of the other:

```yaml
dimensions:
  g: { dtype: str }
variables:
  p: { dims: [g], bounds: { lower: 0 } }
  q: { dims: [g], bounds: { lower: 0 } }
objective:
  sense: minimize
  expression: sum(p, over=g) * sum(q, over=g)
```

```text
The objective: both factors of this product are sums of more than one term, which makes an outer product.
Multiply before you reduce: write ``sum(x * y, over=d)``, not ``sum(x, over=d) * sum(y, over=d)``.
```

mathspec suggests the rewrite, which multiplies before it sums.

Factors over different [dimensions](dimensions.md) are allowed, so
`x * y * link` with `x` over `a` and `y` over `b` loads. `link` has a value at
each pair of `a` and `b`.

The number of variables multiplied together (the degree) may be at most 2, so
a product of three variables is refused:

```yaml
dimensions:
  g: { dtype: str }
variables:
  p: { dims: [g], bounds: { lower: 0 } }
objective:
  sense: minimize
  expression: sum(p * p * p, over=g)
```

```text
The objective: this product is degree 3, and the limit is degree 2.
Multiply by a parameter instead, or declare a variable constrained to equal the inner product.
```

mathspec suggests two rewrites: a parameter in place of one variable, or a
new variable equal to the inner product.

A bound and a `piecewise:` link must stay a constant plus variables times
numbers (affine). A bound is one number per coordinate of the variable, so
it cannot be a product.

A [reported expression](named.md#reported-expressions) is not held to these
three rules, because no solver reads it.

## Division and powers

A divisor must have no variable, and a power must have no variable in its base
or its exponent. Within those limits, a divisor, a base and an exponent
accept any arithmetic over numbers and parameters. So a discount factor can
appear where it is used:

```yaml
dimensions:
  period: { dtype: int }
parameters:
  rate: { dims: [] }
  years: { dims: [period] }
  price: { dims: [period] }
variables:
  build: { dims: [period], bounds: { lower: 0 } }
constraints:
  enough: { dims: [], expression: "sum(build, over=period) >= 1" }
objective:
  sense: minimize
  expression: sum(build * price / (1 + rate) ** years, over=period)
```

```math
\min \sum_{p \in \mathcal{P}} \frac{\mathit{build}_{p} \cdot \mathrm{price}_{p}}{\left( 1 + \mathrm{rate} \right)^{\mathrm{years}_{p}}}
```

The discount factor uses the parameter `years`, which has one value per
period. The exponent cannot be the dimension `period` itself, because an
expression uses no [dimension](dimensions.md). mathspec prints this
message for `sum(build * 2 ** period, over=period)`:

```text
The objective: 'period' is a dimension, and a dimension is not a value. To use its coordinates as data, declare a parameter over it.
```

mathspec suggests the rewrite: a parameter over the dimension.

A variable in a divisor is refused in the same way, and mathspec prints this
message for `sum(cost / p, over=g)`:

```text
The objective: the divisor contains variables, which is not affine. Divide by a parameter, or precompute the reciprocal as one.
```

mathspec suggests two rewrites: a parameter as the divisor, or the
reciprocal as a parameter.

At load, mathspec refuses a divisor that a `shift` with `edge=0` can make `0`,
because the file itself sets that `0`. For
`p / shift(c, along=t, offset=1, edge=0)` it prints:

```text
Constraint 'cap': the divisor is 0 where shift(along=t, edge=0) vacates. Write edge='wrap', or an edge= value other than 0.
```

mathspec suggests two rewrites: `edge='wrap'`, or another `edge=` value.
Unlike a `0` from a [missing row](absence.md#a-guarded-divisor), this divisor
has no guard, so no `where:` and no case lets it load.

The check follows the shift into each of these parts of the divisor:

- a factor, a numerator or a base
- the operand of a negation
- a `sum`, a `sum_back`, another `shift` or an `at`
- a named expression, or a case

An addition is `0` only where every term can be, so
`shift(c, along=t, offset=1, edge=0) + 1` loads.

## Name resolution

Every name a spec declares is in one flat set of names (a namespace). That
namespace contains
the dimensions, parameters, variables, named
expressions, [named conditions](named.md#conditions),
[macros](named.md#macros) and the built-in operators. Two entries with one name are
refused at load, and mathspec names both, so no name hides another. For
a parameter and a variable both called `p`, mathspec prints:

```text
Variable 'p' collides with the parameter of the same name. Rename one of them.
```

mathspec suggests the rewrite: a new name for one of the two entries.

The operators are `sum`, `at`, `shift`, `sum_back`, `dual`, `count` and
`position`. For a macro called `count`, mathspec prints:

```text
Macro 'count' collides with the built-in operator 'count'. Rename the macro.
```

mathspec suggests the rewrite: a new name for the macro.

The name of an entry, of an argument of a macro and of a [mapping](mappings.md) is
one `NAME` of the grammar. So it is none of `and`, `or`, `not`, `true` and
`false`, in any case, which the language reserves. For a parameter called
`true`, mathspec prints:

```text
parameters: 'true' is not a name. Start it with a letter (a to z, either case) or an underscore, then use only those letters, the digits 0 to 9 or underscores. It may not be one of AND, OR, NOT, True and False, which the language reserves in any case.
```

mathspec suggests the rewrite: a name of the letters a to z, the digits 0 to 9 and underscores that
is none of the five.

The place of a name in a string sets which kinds of name it may be:

| Place                                  | Kinds of name it accepts                                                                                                                  |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| expression (`p * cost`)                | a variable, or a parameter whose values are numbers ([dtype](parameters-variables-constraints.md#parameters))                             |
| dimension argument (`over=`, `along=`) | a dimension, a list of them for `over=`, or with `by=` a column of the dimension table where one has that name                            |
| column argument (`by=`, `within=`)     | columns of the [dimension table](mappings.md#the-dimension-table) of one dimension, written `dimension[column]` or `dimension[column, …]` |
| condition                              | a parameter, variable, dimension, column of a dimension table or named condition ([conditions](#conditions))                              |
| `bounds.lower` / `bounds.upper`        | a parameter name, a number, or `at(parameter, by=dimension[column])`                                                                      |
| the `edge` key of `shift`              | `'wrap'` in quotes, or a bare number                                                                                                      |
| `dual` argument (`dual(c)`)            | a constraint, resolved against the constraints alone ([named expressions](named.md#dual))                                                 |

A bare word in the value of a keyword argument is a name, and mathspec looks
it up. The key of a keyword argument is never a name, so `over` in
`over=generator` collides with nothing.

Four sections sit outside the flat namespace: `constraints`, `assumptions`,
`sos` and `piecewise`. No expression uses an entry of these sections by a
bare name. So an entry in one of them may share its name with an entry in the
flat namespace. It may also share its name with an entry in one of the other
three sections. Only `dual()` uses a constraint, and it uses the constraint by
its name.

A named expression with [`adds_to:`](named.md#adds_to) (a
[term](../glossary.md#term)) always adds to the named expression it names,
and never to a constraint of the same name.

## How dimensions combine

Before any data is attached, [`to_spec`](../api.md#mathspec.to_spec) works out the
dimensions of every expression. Each part of an expression (a node) has a set of dimensions:

| Node                             | Dimensions of the result       | Refused when                                                                                           |
| -------------------------------- | ------------------------------ | ------------------------------------------------------------------------------------------------------ |
| number                           | `{}`                           |                                                                                                        |
| parameter / variable             | its `dims`                     |                                                                                                        |
| `-x`, `+x`                       | `dims(x)`                      |                                                                                                        |
| `a + b`, `a * b`, `a / b`        | `dims(a) ∪ dims(b)`            | one side carries a [member](dimensions.md#over) of a dimension the other carries without it            |
| `sum(x)`                         | `{}`                           | `dims(x)` is already empty                                                                             |
| `sum(x, over=d)`                 | `dims(x) − {d}`                | `d ∉ dims(x)`                                                                                          |
| `sum(x, over=d, by=s[c])`        | `(dims(x) − joined) ∪ grouped` | a refusal under [how a dimension table is used](mappings.md#how-a-dimension-table-is-used) applies     |
| `at(x, by=s[c])`                 | `(dims(x) − joined) ∪ grouped` | the same refusals apply                                                                                |
| `at(x, by=d[m, …])`              | `(dims(x) − {d}) ∪ members(d)` | `d ∈ dims(x)` lists [members](operators.md#at-by-the-members-of-a-dimension), and `by=` leaves one out |
| `shift(x, along=d, offset=n)`    | `dims(x)`                      | `d ∉ dims(x)`                                                                                          |
| `sum_back(x, along=d, window=n)` | `dims(x)`                      | `d ∉ dims(x)`                                                                                          |

mathspec refuses `sum(p, over=t)` with `p` over `g` alone, and prints:

```text
The objective: sum(over=t) but the expression has only the dims ['g']. Remove the sum, or correct the dimension.
```

mathspec suggests two rewrites: no sum, or the dimension that `p` is over.

The dimensions of an expression must agree with the dimensions of its entry
(its [frame](../glossary.md#frame)), and mathspec refuses the file at load in
three cases:

- A [constraint](parameters-variables-constraints.md#constraints) requires
  `dims(lhs) ∪ dims(rhs)` to **equal** its `dims`.
- An [objective](parameters-variables-constraints.md#objective) must be over
  **no dimensions**.
- A condition and a bound parameter must not **exceed** the frame they sit in.

## Conditions

A condition is a test that is true or false at each combination of labels (a
[coordinate](../glossary.md#coordinate)), such as `capacity > 0`. Four keys
take a condition: `where:`, `holds:`, a case [`when:`](named.md#cases) and an
entry under [`conditions:`](named.md#conditions). A `where:` narrows an entry
to the coordinates where the condition is true, and leaves the others
[absent](absence.md). A tool checks a [`holds:`](assumptions.md) condition
against the data.

<figure class="diagram">
--8<-- "docs/static/absence-where-variable.svg"
</figure>

With `where: capacity > 0` on the variable `dispatch`, `dispatch` has rows for
`wind` and `gas`, and no row for `old`.

All four keys take [the grammar](#the-grammar).

`AND`, `OR`, `NOT`, `True` and `False` are reserved in an expression and in a
`where:` string, in any case, so mathspec refuses a string that uses one as a
name ([name resolution](#name-resolution)).

A quoted label and a pair of parentheses follow the rules of
[the grammar](#the-grammar).

A name written alone is a bare name, and what it tests depends on the kind of
its entry.

| Written as                               | Kind of name                    | Meaning                                                                                                                                                                                                                                                                                                                                       |
| ---------------------------------------- | ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `name` (bare)                            | parameter                       | For a number, it is true where the data has a row. mathspec refuses it at load under `missing: refused`, where every coordinate has a row. For a `bool`, it is its value, and the `missing:` sets the value at a missing row ([`missing`](parameters-variables-constraints.md#missing)). `0.0` is a row, and `inflow != 0` tests for non-zero |
| `name` (bare)                            | variable                        | It is true where the variable exists                                                                                                                                                                                                                                                                                                          |
| `name` (bare)                            | dimension with members          | mathspec refuses it at load, because a tuple is one label of the dimension. The message names every member: `connection[port, unit]`                                                                                                                                                                                                          |
| `name[m, …]` (bare), every member once   | dimension with members          | It is true at the tuples that the dimension lists ([an entry over the members](dimensions.md#an-entry-over-the-members)). mathspec refuses it at load in an entry over the dimension, and in an entry short of a member, where it suggests a [`count`](#count)                                                                                |
| `name[col]` (bare)                       | mapping                         | It is true where the mapping gives the coordinate a label. mathspec refuses it at load for a mapping under `missing: refused` ([`missing`](mappings.md#missing))                                                                                                                                                                              |
| `name` (bare)                            | dimension without members       | mathspec refuses it at load                                                                                                                                                                                                                                                                                                                   |
| `name` (bare)                            | named condition                 | It tests the [named condition](named.md#conditions). A given condition is true or false at each coordinate, as a `bool` parameter is                                                                                                                                                                                                          |
| `name OP value`                          | parameter                       | It compares element by element. A missing row with no `missing:` value compares false                                                                                                                                                                                                                                                         |
| `name OP value`                          | dimension                       | It filters the frame's own coordinate column                                                                                                                                                                                                                                                                                                  |
| `name[col] OP value`                     | column of a dimension table     | It filters a member or a mapping, tested at the key of the dimension table. A comparison uses one column. Where the mapping gives no label, the comparison is false for every operator, `!=` included, so `NOT` of it is true there                                                                                                           |
| `name[a] OP name[b]`                     | two columns of dimension tables | mathspec accepts it where both dimension tables are keyed over the same dimensions and both columns are over one dimension. `line[bus0] != line[bus1]` excludes a self-loop. Where either column has no label, the comparison is false                                                                                                        |
| `expression OP expression`               | arithmetic over parameters      | It compares coordinate by coordinate, over every dimension either side is over ([arithmetic in a comparison](#arithmetic-in-a-comparison)). A side with no value at a coordinate compares false                                                                                                                                               |
| `position(name) OP i`                    | dimension                       | It tests where the row sits along the dimension's own order. `0` is first, and a negative number counts from the end                                                                                                                                                                                                                          |
| `position(name, within=d[c])`            | dimension                       | It tests the same, counted within each group that column `c` of the dimension table of `d` makes                                                                                                                                                                                                                                              |
| `count(condition, over=name) OP i`       | condition                       | It compares how many coordinates along the dimension the condition admits, or how many combinations along a list of dimensions ([`count`](#count))                                                                                                                                                                                            |
| `shift(condition, along=name, offset=i)` | condition                       | It is the condition `i` coordinates back, and false at the first `i` coordinates                                                                                                                                                                                                                                                              |
| `at(condition, by=d[c])`                 | condition                       | It is the condition through the dimension table of `d` ([`at` in a condition](#at-in-a-condition)), and false where the column has no label                                                                                                                                                                                                   |
| `AND` `OR` `NOT`                         |                                 | They are case-insensitive. `NOT` applies before `AND`, and `AND` before `OR`                                                                                                                                                                                                                                                                  |
| `True` / `False`                         |                                 | `True` is the same as no `where`. `False` leaves an entry with no rows                                                                                                                                                                                                                                                                        |

With a dimension `bp` declared, mathspec prints for `where: "bp"`:

```text
Variable 'p': 'bp' is a dimension, and a bare dimension name is true at every coordinate. Remove it, or compare it: where: "bp > 0".
```

mathspec suggests the rewrite: a comparison, `bp > 0`, which tests the label
of each coordinate.

mathspec also refuses a bare name that the spec does not declare. For the spec
under
[`count`](#count) below, mathspec lists the names that the place accepts:

```text
Variable 'p': 'undeclared_thing' not found.
  Parameters: ['bp_x', 'points']
  Dimensions: ['bp', 'generator']
Check the spelling, or declare 'undeclared_thing'.
```

mathspec ends the message with two rewrites: correct the spelling, or declare
the name.

### `count`

`count(<condition>, over=<dimension>)` returns how many coordinates along the
dimension make the condition true, and a count is compared with a whole number.
A count does not use the values of a parameter, only whether the condition is
true.
In the spec below, `p` exists only for a generator with at least two
[breakpoints](piecewise.md) where `points` is true (marked):

```yaml
dimensions:
  bp: { dtype: int, ordered: true }
  generator: { dtype: str }
parameters:
  bp_x: { dims: [generator, bp] }
  points: { dims: [generator, bp], dtype: bool }
variables:
  p:
    dims: [generator]
    where: "count(points, over=bp) >= 2"
    bounds: { lower: 0 }
constraints:
  cap:
    dims: [generator]
    expression: p <= 1
objective:
  sense: minimize
  expression: sum(p, over=generator)
```

```math
p_{g} \ge 0 \qquad \forall\, g \in \mathcal{G} \,:\, \lvert \{ b \in \mathcal{B} \,:\, \mathrm{points}_{b,g} \} \rvert \ge 2
```

<figure class="diagram">
--8<-- "docs/static/expressions-count.svg"
</figure>

With the data in the figure, `gas` has one marked breakpoint, so `p` has no row
for `gas`.

A count removes the dimension it counts over, as `sum(over=)` does. So the
condition above has one count per generator, and the condition is over
`generator` alone.

`over=` also takes a list of dimensions, as `sum(over=)` does. The count is
then the number of combinations of their labels, and it removes each dimension
in the list. In the spec below, `build` exists in each region with at least one
route, whatever its plant and site:

```yaml
dimensions:
  region: { dtype: str }
  plant: { dtype: str }
  site: { dtype: str }
  route: { over: [region, plant, site], missing: absent }
variables:
  build:
    dims: [region]
    where: "count(route[plant, region, site], over=[plant, site]) >= 1"
    bounds: { lower: 0 }
objective:
  sense: minimize
  expression: sum(build, over=region)
```

```math
\mathit{build}_{r} \ge 0 \qquad \forall\, r \in \mathcal{R} \,:\, \lvert \{ p \in \mathcal{P},\ s \in \mathcal{S} \,:\, \left( p,\ r,\ s \right) \in \mathcal{O} \} \rvert \ge 1
```

The test `route[plant, region, site]`
[lists every member](dimensions.md#an-entry-over-the-members) of `route`, and
the count removes the two dimensions that `build` is not over.

mathspec refuses a count along a dimension that the condition is not over.
With `p`
over `generator` and `site`, mathspec prints for `count(points, over=site)`:

```text
Variable 'p': count(<condition>, over='site') counts along a dimension the condition does not read. Count along one of 'bp' and 'generator'.
```

mathspec lists the dimensions that the condition is over.

A fraction or a parameter on the right-hand side is refused, because it must
be a literal whole number. mathspec prints this message for
`count(points, over=bp) >= 1.5`:

```text
Variable 'p': a count is compared against a value that is not a literal whole number. Write count(…, over=bp) >= <integer>.
```

mathspec suggests the rewrite: a whole number.

mathspec also refuses a comparison that a count can never fail, or never meet.
That
covers `>= 0`, `< 0` and any comparison with a negative number, and mathspec
prints this message for `count(points, over=bp) >= 0`:

```text
Variable 'p': count(…, over=bp) >= 0 holds at every coordinate, because a count is never negative. Delete the comparison, or write the bound it means.
```

mathspec suggests two rewrites: no comparison, or the bound that the
comparison means.

### `shift` in a condition

`shift(<condition>, along=<dimension>, offset=<integer>)` takes the value of
the condition `offset` coordinates back along an
[ordered](dimensions.md#ordered) dimension. It is
**false** at the first `offset` coordinates, which have no coordinate that far back, and a negative `offset` steps
forwards.

Together with `count`, a shift finds the start of a run. The `where:` below,
in the spec of the previous section, admits a generator whose marked
breakpoints form exactly one consecutive run:

```yaml
where: "count(points AND NOT shift(points, along=bp, offset=1), over=bp) == 1"
```

```math
p_{g} \ge 0 \qquad \forall\, g \in \mathcal{G} \,:\, \lvert \{ b \in \mathcal{B} \,:\, \mathrm{points}_{b,g} \wedge \neg \mathrm{points}_{b - 1,g} \} \rvert = 1
```

<figure class="diagram">
--8<-- "docs/static/expressions-shift-condition.svg"
</figure>

With the data of the previous figure, a run starts at breakpoint `0` of each
generator. The shift is false at breakpoint `0`, which has no breakpoint before
it, so a marked first breakpoint starts a run. Each generator has one start,
so `p` has a row for both.

This form of `shift` takes neither `within=` nor `edge=`, which only the
arithmetic `shift` takes.

!!! info "See also"

    - [`shift`](operators.md#shift), for `shift` in an expression.

### `at` in a condition

`at(<condition>, by=<dimension>[<column>])` reads a condition at the label
that a column of a [dimension table](mappings.md#the-dimension-table) gives each
label of its dimension, as `at` reads an expression. It is true where the
condition is true at that label. It is **false** where the column gives no
label. In the spec below, `rate` exists only for a flow whose converter has a
curve:

```yaml
dimensions:
  converter: { dtype: str }
  flow: { dtype: str }
mappings:
  flow:
    converter: { dim: converter }
parameters:
  has_curve: { dims: [converter], dtype: bool }
  cap: { dims: [flow] }
variables:
  rate:
    dims: [flow]
    where: "at(has_curve, by=flow[converter])"
    bounds: { lower: 0, upper: cap }
objective:
  sense: minimize
  expression: sum(rate, over=flow)
```

```math
0 \le \mathit{rate}_{f} \le \mathrm{cap}_{f} \qquad \forall\, f \in \mathcal{F} \,:\, \mathrm{has\_curve}_{\mathrm{converter}(f)}
```

<figure class="diagram">
--8<-- "docs/static/expressions-at-condition.svg"
</figure>

The converter of `f3` has no curve, so `rate` has no row for `f3`.

`at` removes the dimension of the column in `by=`, `converter`, and adds the
subject, `flow`. So the condition is over `flow` alone, which is the frame of
`rate`.

`by=` lists one column, or several as `flow[a, …]`, and every other rule of
[`at` in an expression](mappings.md#lookups) applies.

On a condition over a dimension that lists its members, `at` by every member
spreads the condition onto the members, as it
[spreads an expression](operators.md#at-by-the-members-of-a-dimension). With `connection: { over: [unit, port] }` and a boolean
parameter `open` over `[connection]`, `where: "at(open, by=connection[unit, port])"`
is over `unit` and `port`. It is **false** at a unit and a port that the
dimension does not list together.

!!! info "See also"

    - [`at`](operators.md#at), for `at` in an expression.

### The right-hand side of a comparison

An undeclared bare name on the right of a comparison is a label, so `generator == gas` tests for the label
`gas`. A declared
name on the right is refused at load.

A label must be quoted when it is not a [`NAME`](#the-grammar) of
the letters a to z, the digits 0 to 9 and underscores, such as `'combined-cycle'`. mathspec never
reads a quoted word as an entry. With `where: generator == combined-cycle` on
`p` in the spec under [`count`](#count), mathspec parses the right side as
arithmetic, `combined` minus `cycle`, and prints three refusals:

```text
Variable 'p': 'generator' is a dimension, and a dimension is not a value. To use its coordinates as data, declare a parameter over it.
Variable 'p': 'combined' not found.
  Variables: ['p']
  Parameters: ['bp_x', 'points']
Check the spelling, or declare 'combined'.
Variable 'p': 'cycle' not found.
  Variables: ['p']
  Parameters: ['bp_x', 'points']
Check the spelling, or declare 'cycle'.
```

The first line is about `generator` as a value in arithmetic, and the next
two are about the undeclared names `combined` and `cycle`.

mathspec checks each comparison against the `dtype` that the file declares. A `datetime`
dimension compares against a quoted date in the international standard form
(ISO 8601), such as `'2030-01-01'` or `'2030-01-01T06:00'`. mathspec refuses
a number compared against a `datetime`, and prints this for `snapshot >= 5`:

```text
Variable 'p': 'snapshot' is a datetime dimension, so comparing it to 5.0 compares against 1970-01-01. Quote an ISO date instead: snapshot >= '2030-01-01'.
```

mathspec suggests the rewrite: a quoted date.

Only a number or a `datetime` compares with `<`, `<=`, `>` and `>=`. A `str`
or a `bool` compares only with `==` and `!=`. A column of a dimension table has the
dtype of its dimension, so the rule also applies to a column. For the
condition `generator < 'b9'` on a `str` dimension, mathspec prints:

```text
Variable 'p': 'generator' has dtype 'str', on which < is not defined. Compare it with == or !=, or precompute the comparison as a boolean parameter.
```

mathspec suggests two rewrites: `==` or `!=`, or a boolean parameter.

With data attached, a label that no coordinate has compares equal to nothing. At load,
mathspec refuses a label outside the [`one_of`](dimensions.md#one_of) list of a
dimension.

mathspec refuses a comparison of two dimensions, and prints this message for
`generator == bp`:

```text
Variable 'p': 'generator == bp' compares against dimension 'bp', and two dimensions cannot be compared. If 'bp' is a coordinate, rename the dimension or the coordinate.
```

The rewrite that mathspec suggests is for a `bp` that is meant as a label. A test that
relates two dimensions is a `bool` parameter over both, which you compute in
data preparation.

### Arithmetic in a comparison

Either side of a comparison may be an expression over parameters, such as
`p_min <= 0.5 * p_max` or `p_max <= at(bus_cap, by=generator[bus])`. With
macros and named expressions included, mathspec reads such a side as it reads
an [expression](#the-grammar). A column of a dimension table and a quoted label
are compared on their own, and never take part in arithmetic.

A variable and a `dual()` are refused in a comparison, because a condition
depends on data alone. mathspec prints this message for `shed > ramp`, with
`shed` a variable:

```text
Constraint 'shed_when_load_jumps': a condition compares expressions, and one side names a variable. Test only parameters and dimension coordinates.
```

mathspec suggests the rewrite: test only parameters and coordinates.

In the spec below, the condition compares `load` with its value at the previous snapshot. The
`shift` has `edge=0`, and a `position()` test leaves out the first snapshot:

```yaml
dimensions:
  snapshot: { dtype: int, ordered: true }
parameters:
  load: { dims: [snapshot] }
  ramp: { dims: [] }
variables:
  shed: { dims: [snapshot], bounds: { lower: 0 } }
constraints:
  shed_when_load_jumps:
    dims: [snapshot]
    where: "load - shift(load, along=snapshot, offset=1, edge=0) > ramp AND position(snapshot) > 0"
    expression: shed >= load - ramp
```

```math
\mathit{shed}_{t} \ge \mathrm{load}_{t} - \mathrm{ramp} \qquad \forall\, t \in \mathcal{T} \,:\, \mathrm{load}_{t} - \mathrm{load}_{t \boxminus_{0} 1} > \mathrm{ramp} \wedge \mathrm{pos}(t) > 0
```

<figure class="diagram">
--8<-- "docs/static/expressions-arithmetic.svg"
</figure>

With the data in the figure, the shift with `edge=0` is `0` at the first
snapshot, so the left side has a value everywhere. The jump at snapshot
`1` is the whole load, and the `position()` test removes that row. The jump at
snapshot `3` is `5`, below `ramp`, so `shed_when_load_jumps` has one row, at
snapshot `2`.

A comparison with a number on both sides is refused everywhere, and mathspec
prints this message for `2 < 1`:

```text
Variable 'p': '2 < 1' compares two numbers. Name the parameter one side stands for, or remove the comparison.
```

mathspec suggests two rewrites: a parameter in place of one number, or no
comparison.

!!! info "See also"

    - [`cases`](named.md#cases), for where a case `when:` may compare two
      expressions.

### `position()`

`position(dim)` returns the place of a coordinate along the order that `shift`
steps along. It does not read the label, and counts places. So, whatever
its label, the first snapshot is `position(snapshot) == 0`, and not
`snapshot == 0`:

```yaml
dimensions:
  snapshot: { dtype: int, ordered: true }
parameters:
  soc_initial: { dims: [] }
variables:
  soc: { dims: [snapshot], bounds: { lower: 0 } }
constraints:
  soc_start:
    dims: [snapshot]
    where: "position(snapshot) == 0"
    expression: soc == soc_initial
```

```math
\mathit{soc}_{t} = \mathrm{soc}^{\mathrm{initial}} \qquad \forall\, t \in \mathcal{T} \,:\, \mathrm{pos}(t) = 0
```

The constraint has one row, at the first snapshot. When the data is
attached, a tool refuses a position that no coordinate occupies, such as
`position(snapshot) == 10` over five snapshots.

`within=` counts the position inside each group that a
[partition](mappings.md#partitions) makes. In the spec below, each period has
one starting row:

```yaml
dimensions:
  snapshot: { dtype: int, ordered: true }
  period: { dtype: int }
mappings:
  snapshot:
    period: { dim: period }
parameters:
  soc_initial: { dims: [period] }
variables:
  soc: { dims: [snapshot], bounds: { lower: 0 } }
constraints:
  soc_start:
    dims: [snapshot]
    where: "position(snapshot, within=snapshot[period]) == 0"
    expression: soc == at(soc_initial, by=snapshot[period])
```

```math
\mathit{soc}_{t} = \mathrm{soc}^{\mathrm{initial}}_{\mathrm{period}(t)} \qquad \forall\, t \in \mathcal{T} \,:\, \mathrm{pos}_{\mathrm{period}(t)}(t) = 0
```

<figure class="diagram">
--8<-- "docs/static/expressions-position.svg"
</figure>

With the data in the figure, `soc_start` has rows at snapshots `1` and `3`,
which are the first snapshots of the two periods. Through `snapshot[period]`,
each row uses the starting value of its period.

!!! info "See also"

    - [absence](absence.md) for what a `where:` leaves absent
    - [named conditions](named.md#conditions) for a condition you name once and
      use in several places
    - [`ordered`](dimensions.md#ordered) for the dimensions that `position()`,
      `shift` and `sum_back` need to be ordered

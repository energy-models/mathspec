<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Allow at most one of several options

Some decisions in a model pick one option out of several: a plant runs in one
of several modes, or a site builds one of several technologies. This guide
shows how to write such a choice, how to allow two consecutive options, and how
to allow more than two. You need a specification file
([spec](../reference/glossary.md#spec)) that already loads.

| The solver may pick, for each choice   | Write                                                                     |
| -------------------------------------- | ------------------------------------------------------------------------- |
| at most one option                     | [an `sos:` entry with `type: 1`](#let-each-site-choose-one-option)        |
| one option, or two consecutive ones    | [an `sos:` entry with `type: 2`](#allow-two-consecutive-options)          |
| up to a number of options that you set | [a binary variable and two constraints](#allow-up-to-a-number-of-options) |

## Put the options on one dimension

The examples on this page use an energy system with several sites. Each site
may build some technologies, and you want it to build at most one. The options
are the labels of a [dimension](../reference/language/dimensions.md),
`technology`, and the choice is made once per site. Write the choice as one
variable over both dimensions. In the spec below, `capacity` is how much of
each technology you build at each site, and a technology that you do not build
at a site has a capacity of zero:

```yaml
dimensions:
  site: { dtype: str }
  technology: { dtype: str }

parameters:
  max_capacity: { dims: [technology] }
  cost: { dims: [site, technology] }
  demand: { dims: [] }

variables:
  capacity:
    dims: [site, technology]
    bounds: { lower: 0, upper: max_capacity }

constraints:
  meet_demand:
    dims: []
    expression: sum(capacity) >= demand

objective:
  sense: minimize
  expression: sum(cost * capacity)
```

Give the variable a lower and an upper bound. mathspec refuses an `sos:` entry
over a variable without them, because it
[writes the set out](../reference/language/piecewise.md#what-a-set-is-written-out-as)
with them.

## Let each site choose one option

Add an [`sos:`](../reference/language/piecewise.md#sos) entry. `variable` is
what the solver chooses, `along` is the dimension of the options, and
`type: 1` allows one of them to be non-zero:

```yaml
sos:
  technology_choice:
    variable: capacity
    along: technology
    type: 1
```

```math
\left( \mathit{capacity}_{s,t} \right)_{t \in \mathcal{T}} \in \mathrm{SOS}1 \qquad \forall\, s \in \mathcal{S}
```

At each site, the solver can now build at most one technology.

## Allow two consecutive options

Some options come in steps that can run together, such as the stages of a heat
pump. If a site may run two stages, but only two that are next to each other,
write `type: 2`. Declare the dimension
[ordered](../reference/language/dimensions.md#ordered) too, so that the order
of its labels is part of the spec:

```yaml
dimensions:
  site: { dtype: str }
  technology: { dtype: str, ordered: true }

sos:
  technology_choice:
    variable: capacity
    along: technology
    type: 2
```

If your data lists the stages as `stage_1`, `stage_2`, `stage_3`, a site can
build `stage_1` and `stage_2` together, but not `stage_1` and `stage_3`. The
[reference](../reference/language/piecewise.md#sos) defines which options
count as consecutive.

## Allow up to a number of options

An `sos:` entry allows two options at most. If a site may build more, such as
up to three technologies, replace the `sos:` entry with a binary variable,
`built`, that is 1 where you build a technology and 0 where you do not:

```yaml
parameters:
  max_technologies: { dims: [site] }

variables:
  built:
    dims: [site, technology]
    domain: binary

constraints:
  capacity_if_built:
    dims: [site, technology]
    expression: capacity <= max_capacity * built
  few_technologies:
    dims: [site]
    expression: sum(built, over=technology) <= max_technologies
```

```math
\mathit{capacity}_{s,t} \le \mathrm{max\_capacity}_{t} \cdot \mathit{built}_{s,t} \qquad \forall\, s \in \mathcal{S},\ t \in \mathcal{T}
```

```math
\sum_{t \in \mathcal{T}} \mathit{built}_{s,t} \le \mathrm{max\_technologies}_{s} \qquad \forall\, s \in \mathcal{S}
```

The first constraint allows capacity only where you build a technology. The
second sets how many technologies you build at each site, at most
`max_technologies`.

## Check the spec

Put the fences of the first two steps in one file, `spec.yaml`, and check it:

=== "Command line"

    ```bash
    python -m mathspec check spec.yaml
    ```

=== "Python"

    ```python
    import mathspec as ms

    for note in ms.advice('spec.yaml'):
        print(note)
    ```

Both print nothing: mathspec accepts the spec and has no advice for it
([advice](../reference/glossary.md#advice)). Your spec now lets each site
build at most one technology.

!!! info "See also"

    - [`sos`](../reference/language/piecewise.md#sos), for every key of a set
      and the rows it is written out as.
    - [See what a piecewise curve or an SOS expands to](see-an-expansion.md),
      for the expansion of your own set.

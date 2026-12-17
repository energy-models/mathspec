<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# About

The pages in this section describe why mathspec is the way it is. They
describe the background, compare choices, and argue for the rules that the
reference pages only state. Read them away from a task, when you want to
understand a rule before you rely on it.

<div class="grid cards" markdown>

<!-- prettier-ignore -->
- **[Background and history](history.md)** describes where mathspec comes from,
    from the YAML math of the energy system framework
    [Calliope](https://github.com/calliope-project/calliope) to the releases of mathspec itself.
- **[How mathspec works](overview.md)** describes what
    mathspec decides about the specification of an optimisation model
    ([a spec](../reference/glossary.md#spec)) before any data exists.
- **[The limits of the language](limits.md)** describes which constructs can be
    added to the language, and which requests mathspec refuses and why.
- **[Versions](versions.md)** describes how the version of the package and the
    version of the language relate, why there are two, and what a release may
    break before 1.0.
- **[Dimension tables as linear maps](dimension-tables-as-linear-maps.md)** describes a
    sum through a dimension table
    ([a mapping](../reference/language/mappings.md)) as the product of a matrix and a vector.
- **[Understanding a spec in SQL and dataframe terms](sql-and-dataframes.md)**
    describes each declaration and operator of a spec as a table or a query, in
    SQL and in polars.
- **[What counts as language](what-counts-as-language.md)** describes what the
    language defines for every piece of software that reads a spec
    ([a tool](../reference/glossary.md#tool)), and what each tool decides.
- **[What counts as public API](what-counts-as-public-api.md)** describes the
    two parts of the application programming interface (API) of mathspec, the
    language with the Spec API and the Program API, when a function joins it,
    and why it stays small.

</div>

!!! info "See also"

    - the [tutorials](../tutorials/index.md), to learn by writing a spec
    - the [reference](../reference/index.md), for what each key accepts

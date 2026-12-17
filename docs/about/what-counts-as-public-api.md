<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# What counts as public API

The public application programming interface (API) of mathspec is what its
[version numbers](versions.md#what-a-release-may-break) cover. It has two
parts, for two readers:

- The language and the Spec API are for whoever writes a spec. The
  [language](../reference/language/index.md) defines what a spec file may
  contain. The Spec API is the file in Python. It is the functions in
  `mathspec`, such as [`to_spec`](../reference/api.md#mathspec.to_spec), the
  [`Spec`](../reference/spec.md) in `mathspec.spec`, and the errors in
  `mathspec.errors`.
- The [Program API](../reference/program.md) is for software that reads a
  spec ([a tool](../reference/glossary.md#tool)). `mathspec.program` contains
  what a file means, with names resolved and shapes fixed.

The Spec API changes with the language, because `mathspec.spec` has a class
for each section of the file. The Program API is separate because a tool
reads what a key means, not how the file spells it. Its node classes can
therefore stay in place when a key is renamed.

A function joins the public API when both of these are true:

1. The function returns the same result for the same specification of an
   optimisation model ([a spec](../reference/glossary.md#spec)).
   `to_spec('spec.yaml')` returns the same `Spec` today, tomorrow, and on a
   machine with no data and no solver. A function whose result depends on
   data, a solver, the network or the clock cannot join. The rule exists because software that reads a spec without data
   ([a checker](../reference/glossary.md#tool)) and software that builds the
   model ([an engine](../reference/glossary.md#tool)) must get one result.
2. Every rule that the function applies is on a page of the reference. So you
   could rewrite the function in another programming language from the pages
   alone, and get the same result. The rule exists because software that reads a spec
   ([a tool](../reference/glossary.md#tool)) may be written in another programming language. Such a tool has only the pages to go by.

The test file `tests/test_public_surface.py` lists the names that `mathspec`
exports and the four public modules: `mathspec`, `mathspec.spec`,
`mathspec.program` and `mathspec.errors`. So a name joins or leaves the top
level of the public API only with a change to that test. A public module, such
as `mathspec.spec`, has a name without a leading underscore only if the name is
in its `__all__`. The same test checks this, so the
[API pages](../reference/api.md) show only the names in `__all__`.

## A key or a function

Where a feature can be a key in the file, it is a key and not a function. A function argument, such as an option on `to_spec`, could set the feature
instead. A key is
better here, because a key shows up in a git diff. The [typesetter](../reference/typeset.md) prints the key, and an engine written in another programming
language reads it. An option on a function changes what the file means
without a trace in the file.

## The size of the public API

A small public API is better here than a public module for every helper,
because a small API follows from the second rule. Any release can change a private module, such as the one that computes the
dimensions of an expression. A tool that needs the
dimensions of an expression instead reads the `dims` of a node in the compiled
spec ([a `Program`](../reference/program.md)).

You can now judge which part of the public API a name is in, whether a
function belongs in it, and whether a feature belongs in the file as a key.

!!! info "See also"

    - [versions](versions.md), for what a release may change in each part of
      the public API
    - [the Python API](../reference/api.md), for the module of each public name
      and the [guarantees](../reference/api.md#guarantees) that every public
      function keeps
    - [the limits of the language](limits.md), for which operators and sections
      can be added to the language
    - [what each tool decides for itself](what-counts-as-language.md#what-each-tool-decides-for-itself),
      for the reasons a tool may refuse a spec

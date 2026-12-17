<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Versions

mathspec numbers its releases and its file format separately, because most
releases change the package and leave the file format alone.

## The package version and the language version

The **package version** numbers a release of mathspec, such as the latest,
`{{ mathspec.release }}`. The release workflow reads it from the
[git tag](https://github.com/energy-models/mathspec/blob/main/RELEASING.md#the-version).
So the tag, the changelog heading and the package file (wheel) on the Python
Package Index (PyPI) all have the same number.

The **language version** numbers the file format. A file states a
specification of an optimisation model ([a spec](../reference/glossary.md#spec))
and declares its language version in the top-level
[`version:` key](../reference/language/file.md#version). The language version
changes only when what the language accepts changes. Every file is version
`0` until mathspec 1.0, which releases language version 1.

## Why not one number

With one number, a file would declare
the release of mathspec it was written for. Suppose a release fixes how the
[typesetter](../reference/typeset.md) prints a sum, and changes nothing that a
file means. With one number, every file would have to declare the new
release, or mathspec would need a list of the releases that changed the
format. That list is the language version.

With two numbers, a file whose language version is 1 or above loads in every
release of mathspec that reads that version. You change the `version:` line of a file only when the
language version changes. At load, mathspec
[refuses a language version](../reference/language/file.md#version) that the
installed release does not read.

## What a release may break

A release that breaks the [public API](what-counts-as-public-api.md) raises
the minor version, such as `0.5.0` to `0.6.0`, and its changelog lists each
break. So a patch release never breaks the public API, and you can pin the
minor version. Before 1.0, a break comes with no deprecation cycle.

A release breaks the public API when it does one of these:

- It refuses a spec file that loaded before.
- It makes a tool refuse data that the tool accepted before.
- It renames or removes a public name, or changes what the reference says
  the name does or which error it raises.
- It changes what `Spec.to_yaml` writes for a spec.

Where a break changes what a file means, mathspec refuses the file at load,
or a tool must refuse its data. A file never loads with a new meaning
silently.

A patch release may add a construct, a public name, or a node, field or
table entry of [the program](../reference/program.md). It may report new
advice, drop a version of Python, or raise the lowest version of a
dependency. A fix that makes mathspec do what the reference says is a patch
too, and its changelog line says what changed.

No version covers the wording of a message, the text that the
[typesetter](../reference/typeset.md) prints, the text of the schema, or a
name outside the `__all__` of a public module. A pre-release, such as
`0.5.0a1`, may break anything.

You can now judge why a file declares the language version, what an upgrade
can break, and why you pin the minor version.

!!! info "See also"

    - [pin the version](../howto/installation.md#pin-the-version), for how a spec
      file and an environment each pin a number
    - [`version`](../reference/language/file.md#version), for what the key
      accepts and the message for a version that a release does not read
    - [the changelog](../reference/changelog.md), for what each release changed

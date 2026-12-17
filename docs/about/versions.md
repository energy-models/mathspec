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
changes only when what the language accepts changes. Language version `0`
has no compatibility promise, and every file is version `0` until a later
language version exists. No date is set for language version 1.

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

Before 1.0, mathspec makes no compatibility promise. Any release may rename,
move or remove a key, an operator or a name in the
[public API](what-counts-as-public-api.md), with no deprecation cycle. So
an environment that loads a spec pins one exact release, and you read the
[changelog](../reference/changelog.md) before you upgrade it.

The package version still signals whether a release breaks anything. A
release that breaks something raises the minor version, such as `0.5.0` to
`0.6.0`, and its changelog lists each break. Every other release raises the
patch version, new constructs included. A release breaks something when it
does one of these:

- It refuses a spec file that loaded before, or makes a tool refuse data that
  it took before.
- It renames or removes a name in the public API, or changes what the name
  does.

The signal describes how mathspec numbers its releases, and is not a
guarantee. A tool can rely on it to
[pin the minor version](../howto/installation.md#pin-the-version) and take
every patch release.

A pre-release, such as `0.5.0a1`, has no signal. It may break anything
against the pre-release before it and against the release it leads to.

A dependency is outside the signal too. Any release, a patch release
included, may drop a version of Python or raise the lowest version of a
dependency that mathspec accepts.

## How a break shows

One rule holds before 1.0 without exception: a release never gives a file
a new meaning silently. Where a release changes what a file means, either
mathspec refuses the file at load, or a tool must refuse data that it
accepted before. So a file that loads in two releases, with data that a tool
accepts in both, means the same in both.

## Additions to the program

A tool reads what a file means from the compiled spec
([the program](../reference/program.md)). Any release, a patch release
included, may add a node class, a field on a node, or an entry in one of the
program's tables. The program of a file that loaded before keeps every node
and field it had, with the same meaning. A new node class appears only in a file that uses a new construct.
So a tool that matches every node class needs a case for a class it does not
know, such as a refusal.

## What no version covers

No version number covers these, before 1.0 or after:

- the wording of an error, a refusal or advice. The class of an error is part
  of the public API.
- the text that the [typesetter](../reference/typeset.md) prints in LaTeX,
  Markdown and Typst. The math it prints is what the file means, which the
  rule above covers.
- the text of
  [`schema/mathspec.schema.json`](https://github.com/energy-models/mathspec/blob/v{{ mathspec.release }}/schema/mathspec.schema.json),
  apart from the files it accepts
- a module whose name starts with an underscore, and a name outside the
  `__all__` of a public module

You can now judge why a file declares the language version, what an upgrade
can break, and which version number to pin.

!!! info "See also"

    - [pin the version](../howto/installation.md#pin-the-version), for how a spec
      file, an environment and a tool each pin a number
    - [`version`](../reference/language/file.md#version), for what the key
      accepts and the message for a version that a release does not read
    - [the changelog](../reference/changelog.md), for what each release changed

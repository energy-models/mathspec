# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""What the language raises: the error tree, and the one wording a consumer's own refusals share."""

from __future__ import annotations

import difflib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from pydantic import ValidationError


__all__ = ['DimensionError', 'LanguageError', 'MathSpecError', 'SchemaError', 'did_you_mean']


class MathSpecError(ValueError):
    """Base class for every error this package raises on purpose."""


class LanguageError(MathSpecError):
    """The spec is not sayable in the language, or does not obey its rules."""


class SchemaError(LanguageError):
    """What a load refuses: an unknown key, a bad ``dtype``, a duplicate YAML key, an unparseable or unresolvable expression."""


class DimensionError(LanguageError):
    """A dim-set rule was violated. Raised at load time, before any data."""


def did_you_mean(name: str, known: Iterable[str], *, label: str = 'Declared', listing: bool = True) -> str:
    """The repair clause for an unrecognised name: the near miss, or the set, or nothing where *listing* is off."""
    candidates = sorted(known)
    near = difflib.get_close_matches(name, candidates, n=1, cutoff=0.6)
    if near:
        return f"Did you mean '{near[0]}'?"
    return f'{label}: {", ".join(candidates) or "nothing"}.' if listing else ''


def listed(items: Iterable[str], *, quoted: bool = True) -> str:
    """``'a'``, ``'a' and 'b'``, ``'a', 'b' and 'c'``: one rule, so every message reads the same.

    *quoted* off joins the items as written, as a message lists YAML to write.
    """
    words = [f"'{item}'" if quoted else item for item in items]
    if len(words) <= 1:
        return words[0] if words else 'nothing'
    return f'{", ".join(words[:-1])} and {words[-1]}'


def tuples_of(dimension: str, members: Iterable[str]) -> str:
    """``connection[port, unit]``: the condition true at the tuples *dimension* lists, which names every member."""
    return f'{dimension}[{", ".join(sorted(members))}]'


def unordered(
    context: str, construct: str, dimension: str, alias: str | None = None, members: Iterable[str] = ()
) -> str:
    """The refusal for *construct* reading the order of *dimension*, which is not declared ordered.

    *alias* is the dimension that *dimension* is an alias of, if any: an alias
    takes its order from that dimension and may not declare one, so the
    rewrite names that dimension. A dimension with *members* cannot be
    declared ordered, so its rewrite is the entry over the members.
    """
    if over := sorted(members):
        return (
            f"{context}: {construct} reads the order of '{dimension}', which lists its members, and mathspec "
            f'orders no dimension with members. Declare the entry over {over}, with '
            f'`where: "{tuples_of(dimension, over)}"`, and step along a member that is declared ordered.'
        )
    owner = alias or dimension
    named = f"'{dimension}', an alias of '{alias}'" if alias else f"'{dimension}'"
    return (
        f'{context}: {construct} reads the order of {named}, which is not declared ordered, so the '
        f'order would come from the row order of the data. Declare '
        f"'{owner}: {{ordered: true}}' under dimensions:."
    )


def schema_error(exc: ValidationError) -> LanguageError:
    """A pydantic ``ValidationError`` as one of ours.

    Returns the original [`LanguageError`][] subclass where exactly one
    error carries one, and a [`SchemaError`][] otherwise.
    """
    errors = exc.errors()
    lines = []
    for error in errors:
        message = error.get('msg', '').removeprefix('Value error, ')
        where = '.'.join(str(part) for part in error.get('loc', ()))
        lines.append(f'{where}: {message}' if where else message)
    text = '\n'.join(lines) or str(exc)

    if len(errors) == 1:
        original = errors[0].get('ctx', {}).get('error')
        if isinstance(original, LanguageError):
            return type(original)(text)
    return SchemaError(text)


def prefixed(context: str, e: ValueError) -> str:
    """*e* under *context*, once — an expansion error already carries it."""
    return str(e) if str(e).startswith(context) else f'{context}: {e}'


def case_context(name: str, label: str | None) -> str:
    """The context an error inside one arm of a cased expression is reported under.

    Args:
        name: The named expression the arm belongs to.
        label: The case's name, or ``None`` for the entry's ``otherwise:``.
    """
    where = 'otherwise' if label is None else f"case '{label}'"
    return f"Named expression '{name}', {where}"

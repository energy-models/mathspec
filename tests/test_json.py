# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""A spec saved as JSON with its program, and loaded back without a compile by the mathspec that saved it."""

from __future__ import annotations

import dataclasses
import datetime
import json
import re
from typing import TYPE_CHECKING

import pytest

from mathspec import _json, override, to_spec
from mathspec.errors import SchemaError
from tests.fixtures import EXAMPLES, SPECS

if TYPE_CHECKING:
    from pathlib import Path

    from mathspec.spec import Spec

SCALARS = """
dimensions:
  snapshot: {dtype: datetime, ordered: true}
variables:
  p:
    dims: [snapshot]
    where: snapshot >= '2030-01-01' AND snapshot < '2030-06-01T12:00'
    bounds: {lower: -0.0, upper: 0.0}
objective:
  sense: minimize
  expression: sum(shift(p, along=snapshot, offset=1) + 1)
"""


def _saved(spec: Spec, tmp_path: Path) -> Path:
    return _written(json.loads(spec.to_json()), tmp_path)


def _written(compiled: dict[str, object], tmp_path: Path) -> Path:
    path = tmp_path / 'spec.json'
    path.write_text(json.dumps(compiled), encoding='utf-8')
    return path


class _Label(str):
    __slots__ = ()


class _Stamp(datetime.datetime):
    pass


@pytest.mark.parametrize(
    'value',
    [
        pytest.param(_Label('generator'), id='a-str-subclass'),
        pytest.param(_Stamp(2030, 1, 1, 12), id='a-datetime-subclass'),
        pytest.param(True, id='a-bool-not-an-int'),
    ],
)
def test_a_scalar_of_a_subclass_is_saved_as_its_base_type(value):
    """A node tagged with the subclass's own name was one the reader refused (#1158)."""
    program = to_spec(EXAMPLES / 'dispatch.yaml').program
    nodes = _json._nodes_of(dataclasses.replace(program, description=value))
    back = _json._program_of(json.loads(json.dumps(nodes))).description
    assert back == value
    assert type(back) is next(base for base in (bool, str, datetime.datetime) if isinstance(value, base))


@pytest.mark.parametrize('expand', [pytest.param(False, id='as-written'), pytest.param(True, id='expanded')])
@pytest.mark.parametrize('path', SPECS, ids=lambda path: str(path.relative_to(EXAMPLES)))
def test_a_saved_example_loads_as_the_spec_and_program_it_was_saved_from(path, expand, tmp_path):
    spec = to_spec(path)
    if expand:
        spec = spec.expand()
    back = to_spec(_saved(spec, tmp_path))
    assert back == spec
    assert repr(back.program) == repr(spec.program), 'every value comes back as its own type'
    assert back.to_json() == spec.to_json(), 'a spec saved again is the same text'


def test_a_saved_program_keeps_dates_signed_zeros_and_the_type_of_each_number(tmp_path):
    """Python holds ``1 == 1.0 == True`` and ``0.0 == -0.0``, so a node shared by equality would change a value's type."""
    spec = to_spec(SCALARS)
    back = to_spec(_saved(spec, tmp_path))
    assert repr(back.program) == repr(spec.program), 'every value comes back as its own type'
    variable = back.program.variables['p']
    assert (repr(variable.lower), repr(variable.upper)) == (
        'Constant(value=-0.0, dims=())',
        'Constant(value=0.0, dims=())',
    )


@pytest.mark.parametrize(
    'load',
    [pytest.param(lambda path: to_spec(path), id='a-path'), pytest.param(lambda path: to_spec(str(path)), id='a-str')],
)
def test_a_compiled_spec_loads_from_a_json_path(load, tmp_path):
    spec = to_spec(EXAMPLES / 'dispatch.yaml')
    back = load(_saved(spec, tmp_path))
    assert back == spec
    assert back.program == spec.program


SMALL = """dimensions:
  t: {dtype: int}
variables:
  x: {dims: [t]}
objective: {sense: minimize, expression: sum(0.00001 * x)}
"""


@pytest.mark.parametrize(
    'load',
    [
        pytest.param(lambda text, tmp_path: to_spec(text + '\n'), id='its-text'),
        pytest.param(lambda text, tmp_path: to_spec(json.loads(text)), id='a-mapping'),
        pytest.param(lambda text, tmp_path: to_spec(_yaml_file(text, tmp_path)), id='a-yaml-file'),
    ],
)
def test_a_compiled_spec_loads_from_no_other_door(load, tmp_path):
    """Text and a .yaml file took the trusted path, and YAML read ``1e-05`` as a string (#1158)."""
    text = to_spec(SMALL).to_json()
    assert '1e-05' in text, 'the spec saves a float in exponent form'
    with pytest.raises(SchemaError, match=re.escape("unknown key 'mathspec' in the top level")):
        load(text, tmp_path)


def _yaml_file(text: str, tmp_path: Path) -> Path:
    path = tmp_path / 'spec.yaml'
    path.write_text(text, encoding='utf-8')
    return path


def test_yaml_text_that_ends_in_json_is_read_as_yaml():
    assert to_spec(SMALL + '# saved as spec.json') == to_spec(SMALL)


def test_a_json_patch_is_read_as_yaml(tmp_path):
    """A patch named .json was refused as a compiled spec that is not one (#1158)."""
    patch = tmp_path / 'patch.json'
    patch.write_text(json.dumps({'variables': {'y': {'dims': ['t']}}}), encoding='utf-8')
    assert set(override(SMALL, [patch]).variables) == {'x', 'y'}, 'the patch adds its variable'


def _emptied(spec: Spec) -> dict[str, object]:
    """The compiled spec of *spec* with no nodes, so only a compile can give it its program."""
    compiled = json.loads(spec.to_json())
    compiled['program'] = []
    return compiled


@pytest.mark.parametrize(
    'source',
    [
        pytest.param('other files', id='the-same-release-other-files'),
        pytest.param(None, id='no-digest'),
    ],
)
def test_a_compiled_spec_other_files_saved_is_compiled_again(source, tmp_path):
    """An editable install keeps the release it was installed at while its files change, so the release proves nothing."""
    spec = to_spec(EXAMPLES / 'dispatch.yaml')
    compiled = _emptied(spec)
    compiled['source'] = source
    assert to_spec(_written(compiled, tmp_path)).program == spec.program


def test_a_mathspec_without_its_source_compiles_every_compiled_spec(monkeypatch, tmp_path):
    """Two builds that ship no Python source would share a digest, so neither has one."""
    monkeypatch.setattr(_json, 'installed_digest', lambda: None)
    spec = to_spec(EXAMPLES / 'dispatch.yaml')
    assert to_spec(_written(_emptied(spec), tmp_path)).program == spec.program


def _package(root: Path, files: dict[str, str]) -> Path:
    """*root* with each file of *files*, keyed by its path relative to *root*."""
    for name, text in files.items():
        path = root / name
        assert path.resolve().is_relative_to(root.resolve()), f'{name} stays under the package root'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    return root


@pytest.mark.parametrize(
    ('before', 'after'),
    [
        pytest.param({'a.py': 'x = 1'}, {'a.py': 'x = 2'}, id='an-edit'),
        pytest.param({'a.py': 'x = 1'}, {'b.py': 'x = 1'}, id='a-rename'),
        pytest.param({'a.py.py': 'x'}, {'a.py': '.pyx'}, id='the-end-of-a-name-in-the-text'),
        pytest.param(
            {'a.py': 'x', 'bb.py': 'y'}, {'a.py': 'xb', 'b.py': 'y'}, id='the-start-of-the-next-name-in-the-text'
        ),
    ],
)
def test_a_change_to_the_files_of_mathspec_changes_its_digest(before, after, tmp_path):
    first = _json.digest(_package(tmp_path / 'before', before))
    assert first is not None
    assert first != _json.digest(_package(tmp_path / 'after', after))


def test_the_digest_leaves_out_what_running_mathspec_writes(tmp_path):
    root = _package(tmp_path, {'a.py': 'x = 1'})
    first = _json.digest(root)
    _package(root, {'__pycache__/a.cpython-314.pyc': 'compiled', 'sub/__pycache__/b.cpython-314.pyc': 'compiled'})
    assert (root / '__pycache__' / 'a.cpython-314.pyc').is_file(), 'the compiled file is under the package root'
    assert _json.digest(root) == first, '__pycache__ is not part of the digest'


def test_a_package_without_python_source_has_no_digest(tmp_path):
    assert _json.digest(_package(tmp_path, {'py.typed': '', 'README.md': 'notes'})) is None


def test_the_mathspec_that_saved_a_compiled_spec_takes_its_program_as_written(tmp_path):
    """The program is not compiled again, so a program saved beside another spec is the one that comes back."""
    compiled = json.loads(to_spec(EXAMPLES / 'dispatch.yaml').to_json())
    other = to_spec(EXAMPLES / 'sparse.yaml')
    compiled['program'] = json.loads(other.to_json())['program']
    assert to_spec(_written(compiled, tmp_path)).program == other.program


@pytest.mark.parametrize(
    'edit',
    [
        pytest.param(lambda nodes: [['Sum', [7]]], id='an-index-past-the-end'),
        pytest.param(lambda nodes: [*nodes, ['Sum', 7], nodes[-1]], id='a-node-of-another-shape'),
        pytest.param(lambda nodes: [*nodes, ['Total', [0]], nodes[-1]], id='an-unknown-tag'),
        pytest.param(lambda nodes: [*nodes, ['Program', [0]], nodes[-1]], id='a-class-short-of-a-field'),
        pytest.param(lambda nodes: [*nodes, ['Mapping', [0]], nodes[-1]], id='a-key-without-a-value'),
        pytest.param(lambda nodes: [*nodes, 'generator'], id='a-last-node-that-is-no-program'),
        pytest.param(lambda nodes: [], id='no-nodes'),
    ],
)
def test_a_saved_program_mathspec_does_not_write_is_refused(edit, tmp_path):
    compiled = json.loads(to_spec(EXAMPLES / 'dispatch.yaml').to_json())
    compiled['program'] = edit(compiled['program'])
    with pytest.raises(SchemaError, match=re.escape('not one that mathspec writes. Load the spec it was saved from')):
        to_spec(_written(compiled, tmp_path))


@pytest.mark.parametrize(
    ('text', 'message'),
    [
        pytest.param('{"variables": {"p": {"dims": []}}}', 'a .json file is a compiled spec', id='a-spec'),
        pytest.param('[1, 2]', 'a .json file is a compiled spec', id='a-list'),
        pytest.param(
            'variables: {p: {dims: []}}', ':1: Expecting value, so the file is not a compiled spec', id='yaml'
        ),
    ],
)
def test_a_json_file_that_is_not_a_compiled_spec_is_refused(text, message, tmp_path):
    """A spec file is YAML, so a .json file is only ever a compiled spec that to_json() saved."""
    path = tmp_path / 'spec.json'
    path.write_text(text, encoding='utf-8')
    with pytest.raises(SchemaError, match=re.escape(message)) as refused:
        to_spec(path)
    assert str(refused.value).endswith('Write a spec as YAML, in a file named .yaml.'), 'the refusal names the rewrite'

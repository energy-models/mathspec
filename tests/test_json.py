# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""A spec saved as JSON with its program, and loaded back without a compile by the mathspec that saved it."""

from __future__ import annotations

import datetime
import json
import re
from typing import TYPE_CHECKING

import pytest

import mathspec
from mathspec import _json, to_spec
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
    path = tmp_path / 'spec.json'
    path.write_text(spec.to_json(), encoding='utf-8')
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
    """A row tagged with the subclass's own name was one the reader refused (#1158)."""
    rows = _json._Rows()
    rows.add(value)
    back = _json._build(json.loads(json.dumps(rows.rows)))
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
    """Python holds ``1 == 1.0 == True`` and ``0.0 == -0.0``, so a row shared by equality would change a value's type."""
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
    [
        pytest.param(lambda text, path: to_spec(path), id='a-path'),
        pytest.param(lambda text, path: to_spec(str(path)), id='a-str-path'),
        pytest.param(lambda text, path: to_spec(text + '\n'), id='its-text'),
        pytest.param(lambda text, path: to_spec(json.loads(text)), id='a-mapping'),
    ],
)
def test_a_saved_document_loads_through_every_door_of_to_spec(load, tmp_path):
    spec = to_spec(EXAMPLES / 'dispatch.yaml')
    path = _saved(spec, tmp_path)
    back = load(path.read_text(encoding='utf-8'), path)
    assert back == spec
    assert back.program == spec.program


def _emptied(spec: Spec) -> dict[str, object]:
    """The saved document of *spec* with no rows, so only a compile can give it its program."""
    document = json.loads(spec.to_json())
    document['program']['rows'] = []
    return document


@pytest.mark.parametrize(
    'stamp',
    [
        pytest.param({'release': mathspec.__version__, 'source': 'other files'}, id='the-same-release-other-files'),
        pytest.param(mathspec.__version__, id='a-release-without-a-digest'),
    ],
)
def test_a_document_other_files_saved_is_compiled_from_its_spec(stamp):
    """An editable install keeps the release it was installed at while its files change, so the release proves nothing."""
    spec = to_spec(EXAMPLES / 'dispatch.yaml')
    document = _emptied(spec)
    document['mathspec'] = stamp
    assert to_spec(document).program == spec.program


def test_a_mathspec_without_its_source_compiles_every_document(monkeypatch):
    """Two builds that ship no Python source would share a digest, so neither has one."""
    monkeypatch.setattr(_json, 'source', lambda: None)
    spec = to_spec(EXAMPLES / 'dispatch.yaml')
    assert to_spec(_emptied(spec)).program == spec.program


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
        pytest.param({'a.py': 'x', 'b.py': 'y'}, {'a.py': 'xb.py\0y'}, id='one-file-whose-bytes-spell-two'),
        pytest.param({'a.py': 'x = 1'}, {'a.py': 'x = 1', 'README.md': 'notes'}, id='a-file-that-is-not-python'),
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


def test_the_mathspec_that_saved_a_document_takes_its_program_as_written():
    """The program is not compiled again, so a program saved beside another spec is the one that comes back."""
    document = json.loads(to_spec(EXAMPLES / 'dispatch.yaml').to_json())
    other = to_spec(EXAMPLES / 'sparse.yaml')
    document['program'] = json.loads(other.to_json())['program']
    assert to_spec(document).program == other.program


def test_a_saved_program_mathspec_does_not_write_is_refused():
    document = json.loads(to_spec(EXAMPLES / 'dispatch.yaml').to_json())
    document['program']['rows'] = [['Sum', 7]]
    with pytest.raises(SchemaError, match=re.escape('not one that mathspec writes. Load the spec it was saved from')):
        to_spec(document)


def test_a_spec_file_named_json_reads_a_number_as_json_writes_it(tmp_path):
    """YAML reads ``1e-05``, which ``json.dumps`` writes for 0.00001, as a string."""
    path = tmp_path / 'spec.json'
    path.write_text(json.dumps({'variables': {'p': {'dims': [], 'bounds': {'lower': 0.00001}}}}), encoding='utf-8')
    assert '1e-05' in path.read_text(encoding='utf-8'), 'the file writes the number in exponent form'
    assert to_spec(path).variables['p'].bounds.lower == 0.00001


@pytest.mark.parametrize(
    ('text', 'message'),
    [
        pytest.param(
            '{"variables": {"p": {}}, "variables": {}}', "duplicate key 'variables' in one object", id='a-key-twice'
        ),
        pytest.param('{"variables": {"p": {"bounds": {"lower": NaN}}}}', 'NaN is not a JSON number', id='nan'),
        pytest.param('{"variables": ', ':1: Expecting value. Write the file as JSON', id='not-json'),
        pytest.param('[1, 2]', 'the file holds a list, not a mapping of sections', id='a-list'),
    ],
)
def test_a_spec_file_named_json_is_refused_where_it_is_not_a_json_spec(text, message, tmp_path):
    path = tmp_path / 'spec.json'
    path.write_text(text, encoding='utf-8')
    with pytest.raises(SchemaError, match=re.escape(message)):
        to_spec(path)

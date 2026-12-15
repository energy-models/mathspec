# SPDX-FileCopyrightText: mathspec Contributors
#
# SPDX-License-Identifier: MIT

"""What the PyPSA references pin the spec files to, without any engine.

Everything here asserts over the committed spec files, reference scripts and
`references.json` alone.
"""

from __future__ import annotations

import importlib
import json
import math
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mathspec import override, to_spec
from mathspec._exclusivity import Special, Subject, _Cells, _holds_in, _subject_of
from mathspec._piecewise import _UNGATED, Emitted
from tools.gallery import PATCHED, _names_for, _stands_for

if TYPE_CHECKING:
    from mathspec.program import Mask
    from mathspec.spec import Spec

ROOT = Path(__file__).resolve().parent.parent
REFERENCES = ROOT / 'examples' / 'references' / 'pypsa'
RECORDED = json.loads((REFERENCES / 'references.json').read_text())
RUNGS = sorted(path.stem for path in REFERENCES.glob('rung_*.py'))
SCRIPT = REFERENCES / 'reference.py'
RUNG_TABLES = (REFERENCES / 'README.md').read_text()

BASE = to_spec(ROOT / 'examples' / 'pypsa.yaml')
SPECS = {'pypsa.yaml': BASE, **{page: override(base, [patch]) for page, (base, patch) in PATCHED.items()}}
MODELS = list(SPECS.values())
#: The linopy suffix of each row and column a `piecewise:` entry expands to, by the field of `Emitted` that names it.
LINOPY_SUFFIX = {
    'chord': 'chord',
    'domain_lo': 'domain_lo',
    'domain_hi': 'domain_hi',
    'delta': 'delta',
    'order': 'order_binary',
    'delta_bound': 'delta_bound',
    'fill_order': 'fill_order',
    'binary_order': 'binary_order',
    'active_bound': 'active_bound',
}


def _piecewise_names(model: Spec) -> tuple[set[str], set[str]]:
    """The rows and the columns the expansion of *model*'s `piecewise:` entries writes, by the names linopy gives them.

    linopy names them after PyPSA's auxiliary variable, the backticked opening
    of the entry's description. A pinned link's row is its `_link` and a
    bounded one's its `_output_link`, whether or not a gate reads the curve.
    """
    names = {}
    for name, entry in model.piecewise.items():
        aux = _stands_for(name, entry.description)
        curve = model.program.piecewise[name]
        emitted = Emitted.of(name, curve)
        names |= {getattr(emitted, field): f'{aux}_{suffix}' for field, suffix in LINOPY_SUFFIX.items()}
        for row, link in zip(emitted.links, curve.links, strict=True):
            names[row] = names[row + _UNGATED] = f'{aux}_{"link" if link.sign == "==" else "output_link"}'
    expanded = model.expand('piecewise')
    return (
        {linopy for name, linopy in names.items() if name in expanded.constraints},
        {linopy for name, linopy in names.items() if name in expanded.variables},
    )


PIECEWISE = [_piecewise_names(m) for m in MODELS]
ROWS_DECLARED = {
    *(n for m in MODELS for name, entry in m.constraints.items() for n in _names_for(name, entry.description)),
    *(n for rows, _ in PIECEWISE for n in rows),
}
COLUMNS_DECLARED = {
    *(n for m in MODELS for name, entry in m.variables.items() for n in _names_for(name, entry.description)),
    *(n for _, columns in PIECEWISE for n in columns),
}
#: The five GlobalConstraint formulas open with their *type* — PyPSA names
#: those rows after each row's own label, so they are matched through the
#: recorded type and sense instead of by name.
GC_TYPES = {name for name in ROWS_DECLARED if not name[0].isupper()}
#: A rung that records a PyPSA bug PyPSA raises on has no rows, columns or global constraints of its own.
BUILT = [record for record in RECORDED.values() if 'raises' not in record.get('diverges', {})]
RECORDED_ROWS: set[str] = set().union(*(record['rows'] for record in BUILT))
RECORDED_COLUMNS: set[str] = set().union(*(record['columns'] for record in BUILT))
GC_RECORDED: dict[str, dict] = {label: gc for record in BUILT for label, gc in record['global_constraints'].items()}
DIVERGED = {stem: record for stem, record in RECORDED.items() if 'diverges' in record}


@pytest.mark.parametrize('key', ['spine', *RUNGS])
def test_the_rung_tables_link_every_reference_script_once(key: str):
    assert RUNG_TABLES.count(f'({key}.py)') == 1, 'each script is linked under the one rung it solves'


@pytest.mark.parametrize('rung', RUNGS)
def test_every_rung_script_adds_to_the_spine(rung: str):
    text = (REFERENCES / f'{rung}.py').read_text()
    assert 'pypsa.Network()' in text or ('n = spine.build()' in text and 'n.add(' in text), (
        'a rung is the spine plus its own n.add calls, or a whole network of its own'
    )


@pytest.mark.parametrize('rung', RUNGS)
def test_no_rung_fetches_the_network_it_records(rung: str):
    """`reference.py` reads the model under review off the script, which needs the data in it.

    `pypsa.examples.*` downloads a netCDF instead: the network becomes a binary
    nobody reading this repository can see, the recorded objective becomes an
    oracle for whatever that host last served, and the reference run fails when
    it does not answer — which it did, with a 500, on 2026-08-27.
    """
    text = (REFERENCES / f'{rung}.py').read_text()
    assert 'pypsa.examples' not in text, (
        'a rung states its network rather than downloading one — write out the n.add calls that build it'
    )


def test_every_rung_script_has_a_recorded_solve():
    assert set(RUNGS) == set(RECORDED), (
        'a rung folder without a record, or a record without a folder — run reference.py, or delete the orphan'
    )


@pytest.mark.parametrize('stem', sorted(RECORDED), ids=sorted(RECORDED))
def test_the_record_is_from_the_pinned_pypsa(stem: str):
    pinned = re.search(r'"pypsa @ git\+https://github\.com/PyPSA/PyPSA@([0-9a-f]{40})"', SCRIPT.read_text())
    assert pinned is not None, 'reference.py pins pypsa to a commit in its PEP 723 block'
    built = re.search(r'\+g([0-9a-f]+)$', RECORDED[stem]['pypsa'])
    assert built is not None and pinned.group(1).startswith(built.group(1)), (
        'the recorded solve is from another pypsa than the script pins — re-run it in the pinned environment'
    )


@pytest.mark.parametrize('stem', sorted(RECORDED), ids=sorted(RECORDED))
def test_the_recorded_solve_is_usable_as_an_oracle(stem: str):
    recorded = RECORDED[stem]
    assert math.isfinite(recorded['objective']), 'an oracle needs a finite objective'
    if recorded in BUILT:
        assert recorded['rows'], 'an oracle needs the row counts an engine would compare'


@pytest.mark.parametrize('stem', sorted(DIVERGED), ids=sorted(DIVERGED))
def test_a_divergence_names_its_issue_and_what_pypsa_gives_instead(stem: str):
    recorded = RECORDED[stem]
    diverges = recorded['diverges']
    module = (REFERENCES / f'{stem}.py').read_text()
    assert f'ISSUE = {diverges["issue"]}' in module, 'the record names the issue its rung script names'
    assert f'PyPSA/PyPSA#{diverges["issue"]}' in RUNG_TABLES, 'the rung tables link the issue a rung records'
    assert 'raises' in diverges or not math.isclose(diverges['objective'], recorded['objective'], rel_tol=1e-9), (
        'a divergence records what PyPSA gives instead of the intended objective: an exception or another objective'
    )


def test_pypsa_builds_no_variable_the_files_do_not_declare():
    unmatched = RECORDED_COLUMNS - COLUMNS_DECLARED - {'objective_constant'}
    assert not unmatched, f'pypsa builds these and the files declare nothing that stands for them: {sorted(unmatched)}'


def test_every_declared_variable_is_built_by_some_reference():
    unbuilt = COLUMNS_DECLARED - RECORDED_COLUMNS
    assert not unbuilt, f'no reference network builds these declared variables — extend a fixture: {sorted(unbuilt)}'


def _stated(name: str, row: str) -> bool:
    """A declared name carries `{k}` or `{s}` where PyPSA names a family of rows, one per segment or scenario."""
    return re.fullmatch(re.sub(r'\\\{[a-z]\\\}', '.+', re.escape(name)), row) is not None


def _entries(spec: Spec, section: str) -> dict[str, Any]:
    """The entries of *section* by name, a mapping under ``subject[mapping]``."""
    if section != 'mappings':
        return dict(getattr(spec, section))
    return {
        f'{subject}[{name}]': entry for subject, mappings in spec.mappings.items() for name, entry in mappings.items()
    }


@pytest.mark.parametrize('page', sorted(PATCHED))
def test_a_patch_keeps_the_pypsa_name_of_what_it_changes(page: str):
    """A patch rewrites entries of the base; a rewritten name keeps its PyPSA name and its dtype, or it has drifted."""
    own = SPECS[page]
    drifted = []
    for section in ('parameters', 'mappings', 'variables', 'constraints'):
        theirs, ours = _entries(BASE, section), _entries(own, section)
        for name in set(theirs) & set(ours):
            if (theirs[name].description or '').split(' — ')[0] != (ours[name].description or '').split(' — ')[0]:
                drifted.append(f'{section}.{name}: description')
            if section == 'parameters' and theirs[name].dtype != ours[name].dtype:
                drifted.append(f'{section}.{name}: dtype')
    assert not drifted, f'{page} drifted from pypsa.yaml on {sorted(drifted)}'


def test_pypsa_builds_no_row_the_files_do_not_declare():
    named = {row for row in RECORDED_ROWS if not row.startswith('GlobalConstraint-')}
    unmatched = {row for row in named if not any(_stated(name, row) for name in ROWS_DECLARED)}
    assert not unmatched, f'pypsa builds these and the files declare nothing that stands for them: {sorted(unmatched)}'


def test_every_declared_row_is_built_by_some_reference():
    unbuilt = {name for name in ROWS_DECLARED - GC_TYPES if not any(_stated(name, row) for row in RECORDED_ROWS)}
    assert not unbuilt, f'no reference network builds these declared rows — extend a fixture: {sorted(unbuilt)}'


def _admits(mask: Mask, component: str, unit: dict[str, bool | float]) -> bool:
    """Whether a mask over one component's own parameters holds for a unit with those values, read by the exclusivity check."""
    cell = {Subject('param', f'{component}_{name}'): value for name, value in unit.items()}
    return _holds_in(mask.root, cell, _Cells({}, {((), id(atom)): _subject_of(atom) for atom in mask.atoms}, {}))


@pytest.mark.parametrize('component', ['Generator', 'Link', 'Process'])
def test_a_fixed_modular_committable_unit_gets_only_its_per_module_commitment_rows(component: str):
    """PyPSA/PyPSA#1901: the file built `com-p-*` and `maint-status-*` for rung 8's `array`, which PyPSA master does not.

    Those rows scale `p_nom` by a status that counts modules, which held rungs
    25 and 26 above PyPSA's objective.
    """
    unit = {'committable': True, 'p_nom_extendable': False, 'p_nom_mod': 5.0, 'maintainable': True, 'active': True}
    families = ('com_p_', 'com_mod_p_', 'maint_status_', 'maint_modstatus_')
    admitted = {
        name.removeprefix(f'{component}_')
        for name, entry in BASE.program.constraints.items()
        if name.removeprefix(f'{component}_').startswith(families) and _admits(entry.where, component, unit)
    }
    assert admitted == {
        'com_mod_p_lower',
        'com_mod_p_upper',
        'maint_modstatus_le_status',
        'maint_modstatus_le_maint',
        'maint_modstatus_lb',
    }, 'a fixed modular committable unit gets the per-module rows and no whole-unit ones'


@pytest.mark.parametrize(
    ('section', 'name'),
    [
        *(('variables', name) for name in ('CVaR_a', 'CVaR_theta', 'CVaR')),
        *(('constraints', name) for name in ('CVaR_excess', 'CVaR_def')),
        *(
            ('assumptions', f'{component}_marginal_cost_quadratic_without_risk_preference')
            for component in ('Generator', 'Link', 'Process', 'StorageUnit', 'Store')
        ),
    ],
)
def test_the_cvar_entries_stand_exactly_where_a_risk_preference_is_set(section: str, name: str):
    """PyPSA builds the CVaR columns and rows, and refuses a quadratic cost, under any risk preference (`optimize.py:497`, `:506-513`).

    The file built the columns always, and the rows and the refusal only where
    `omega > 0`, so a risk preference with `omega = 0` got neither. Rung 70.
    """
    mask = getattr(BASE.program, section)[name].where
    assert mask is not None, 'the entry stands only where a risk preference is set'
    grid = _Cells({}, {((), id(atom)): _subject_of(atom) for atom in mask.atoms}, {})
    stands = {
        omega: _holds_in(mask.root, {Subject('param', 'CVaR_omega'): omega}, grid) for omega in (Special.NULL, 0.0, 0.3)
    }
    assert stands == {Special.NULL: False, 0.0: True, 0.3: True}, (
        'the entry stands under a risk preference of any weight, zero included, and not without one'
    )


@pytest.mark.parametrize('component', ['Link', 'Process'])
def test_a_delayed_port_assumes_one_generators_weighting_over_the_horizon(component: str):
    """PyPSA lags a delayed port by elapsed time in `generators` weighting (`multiports.py:100-133`), the file by whole snapshots.

    The two agree only under one weighting value, and nothing refused another,
    so the file diverged from PyPSA without a word (#783).
    """
    assumed = BASE.assumptions[f'{component}_output_delay_under_uniform_weighting']
    mask = BASE.program.assumptions[f'{component}_output_delay_under_uniform_weighting'].where
    grid = _Cells({}, {((), id(atom)): _subject_of(atom) for atom in mask.atoms}, {})
    checked = {
        delay: _holds_in(mask.root, {Subject('param', f'{component}_output_delay'): delay}, grid) for delay in (0, 1)
    }
    assert checked == {0: False, 1: True}, (
        'the weighting is checked for a delayed port and not for one that delivers at once'
    )
    assert assumed.holds == (
        "snapshot_weightings_generators == shift(snapshot_weightings_generators, along=snapshot, offset=1, edge='wrap')"
    ), 'every snapshot weighs what the one before it weighs, the last against the first, so the weighting is one value'


@pytest.mark.parametrize(
    ('component', 'attr'),
    [
        ('Generator', 'p_nom'),
        ('Link', 'p_nom'),
        ('Process', 'p_nom'),
        ('Line', 's_nom'),
        ('Transformer', 's_nom'),
        ('StorageUnit', 'p_nom'),
        ('Store', 'e_nom'),
    ],
)
def test_a_build_stands_only_for_an_extendable_unit_that_is_active(component: str, attr: str):
    """PyPSA builds `{c}-{attr}`, `{c}-n_mod` and their rows over `c.extendables` and `c.active_assets` (`variables.py:359`, `:387`, `constraints.py:949`, `:1967`).

    `c.active_assets` is the `active` flag alone, without build year and
    lifetime. The file built the build column and its bound rows for a
    Generator, Link or Process that is not active (#883, rung 63), and it
    counted no modules for a unit that is active but stands in no snapshot.
    """
    entries = {
        'variables': [f'{component}_{attr}_ext', f'{component}_n_mod'],
        'constraints': [
            f'{component}_ext_{attr}_lower',
            f'{component}_ext_{attr}_upper',
            f'{component}_{attr}_set',
            f'{component}_{attr}_modularity',
        ],
    }
    unit = {f'{attr}_extendable': True, f'{attr}_mod': 20.0, f'{attr}_max': 50.0, f'{attr}_set': 10.0}
    stands = {
        (name, active): _admits(getattr(BASE.program, section)[name].where, component, {**unit, 'active_asset': active})
        for section, names in entries.items()
        for name in names
        for active in (True, False)
    }
    assert stands == {(name, active): active for name, active in stands}, (
        'the build, its module count and their rows stand for an extendable unit exactly where it is active'
    )


def test_the_spine_weightings_are_generic():
    """At weighting 1.0 a missing hours factor builds the identical matrix and passes every gate."""
    sys.path.insert(0, str(REFERENCES))
    weightings = importlib.import_module('spine').WEIGHTINGS
    for name, values in weightings.items():
        assert len(set(values)) > 1, f'{name} weightings are constant — a swapped or dropped factor cannot show'
        assert 1.0 not in values, f'{name} carries a 1.0 — the identity a missing factor hides behind'


@pytest.mark.parametrize('label', sorted(GC_RECORDED), ids=str)
def test_a_global_constraint_row_has_an_entry_of_its_recorded_type_and_sense(label: str):
    gc = GC_RECORDED[label]
    matching = [
        name
        for m in MODELS
        for name, entry in m.constraints.items()
        if _stands_for(name, entry.description) == gc['type'] and f"'{gc['sense']}'" in (entry.where or '')
    ]
    assert matching, f'no declared entry takes a {gc["type"]} row of sense {gc["sense"]}'

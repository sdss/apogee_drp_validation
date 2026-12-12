"""Tests for test suites: loading, case configs, evaluation against expectations, baselines."""
import json
import os

import pytest
import yaml

from apogee_drp_validation import config as cfgmod
from apogee_drp_validation import suite as sm

ENV = {'HOME': '/h', 'USER': 'u', 'APOGEE_REDUX': '/ref', 'APOGEE_DATA_N': '/raw/apo', 'APOGEE_DATA_S': '/raw/lco',
       'APOGEE_DRP_DIR': '/code', 'SDSSCORE_DIR': '/core', 'MWM_ROOT': '/mwm', 'APVAL_ROOT': '/scratch/apval'}


def test_packaged_suite_loads_and_every_case_config_is_valid(tmp_path):
    s = sm.Suite(None, env=ENV)
    assert s.name == 'night61381-apo' and s.root == '/scratch/apval/suite-night61381-apo'
    ids = [c['id'] for c in s.cases]
    assert len(ids) == len(set(ids)) >= 20
    stages = {st for c in s.cases for st in c['stages']}
    assert {'makecal', 'ap3d', 'ap2d', 'ap1dvisit', 'apred', 'rv'} <= stages
    s.root = str(tmp_path)                      # write the configs somewhere harmless
    for c, p in zip(s.cases, s.write_configs(s.cases)):
        cfg = cfgmod.load(p, env=ENV)
        assert cfg['name'] == c['id'] and cfg['root'] == os.path.join(str(tmp_path), 'runs')
        assert cfg['selection']['mjd'] == 61381 and cfg['force'] is True
        assert 'expect' not in cfg and 'tags' not in cfg


def test_select_by_tag_case_and_exclude():
    s = sm.Suite(None, env=ENV)
    smoke = s.select(tags=['smoke'])
    assert smoke and all('smoke' in c['tags'] for c in smoke)
    assert [c['id'] for c in s.select(ids=['rv-multi-2M19361261+1633118'])] == ['rv-multi-2M19361261+1633118']
    assert not any('heavy' in c['tags'] for c in s.select(exclude_tags=['heavy']))
    with pytest.raises(sm.SuiteError):
        s.select(ids=['no-such-case'])


# ------------------------------------------------------------------ evaluation on synthetic runs

def make_suite(tmp_path, expect):
    d = tmp_path / 'suite'
    (d / 'cases').mkdir(parents=True)
    (d / 'suite.yaml').write_text(yaml.safe_dump({'name': 't', 'root': str(tmp_path / 'root'),
                                                  'defaults': {'site': 'utah.yaml'}}))
    (d / 'cases' / 'a.yaml').write_text(yaml.safe_dump({'id': 'a', 'stages': ['apred'], 'tags': ['x'],
                                                         'expect': expect}))
    return sm.Suite(str(d))


def make_run(s, tasks_ok=True, checks=(), missing=(), guard=True, n_pairs=3):
    run = s.run_dir(s.cases[0])
    os.makedirs(os.path.join(run, 'logs'), exist_ok=True)
    glog = os.path.join(run, 'logs', 'guard.log')
    if guard:
        with open(glog, 'w') as fh:
            fh.write('2026-12-11T00:00:00 123 GUARD active\n')
    elif os.path.exists(glog):
        os.remove(glog)
    st = {'runs': [{'tasks': [{'unit': 'p', 'status': 'ok' if tasks_ok else 'traceback', 'wall': 60}],
                    'prodwatch': {'changes': []}}]}
    json.dump(st, open(os.path.join(run, 'stages.json'), 'w'))
    results = [{'file': 'daily/x/apPlate-a-1-2.fits', 'product': 'apPlate', 'checks': list(checks)}]
    json.dump({'n_pairs': n_pairs, 'missing_in_test': list(missing), 'results': results, 'counts': {}},
              open(os.path.join(run, 'compare.json'), 'w'))
    return run


FAIL_PH = {'ext': 'ERROR', 'check': 'placeholder_unmasked_extra', 'value': 8143, 'limit': '<= 0', 'verdict': 'FAIL'}
XF = {'id': 'dither-ph', 'product': 'apPlate-*', 'ext': 'ERROR', 'check': 'placeholder_unmasked_extra',
      'bound': {'max': 9000}, 'reason': 'dither combine bug'}


def test_clean_run_passes(tmp_path):
    s = make_suite(tmp_path, {})
    make_run(s)
    assert sm.evaluate(s, s.cases[0])['outcome'] == 'PASS'


def test_unexpected_failure_fails(tmp_path):
    s = make_suite(tmp_path, {})
    make_run(s, checks=[FAIL_PH])
    r = sm.evaluate(s, s.cases[0])
    assert r['outcome'] == 'FAIL' and r['unexpected'][0]['check'] == 'placeholder_unmasked_extra'


def test_expected_failure_within_bound_is_xfail(tmp_path):
    s = make_suite(tmp_path, {'failures': [XF]})
    make_run(s, checks=[FAIL_PH])
    r = sm.evaluate(s, s.cases[0])
    assert r['outcome'] == 'XFAIL' and r['xfail'] == {'dither-ph': 1}


def test_expected_failure_beyond_bound_fails(tmp_path):
    s = make_suite(tmp_path, {'failures': [XF]})
    make_run(s, checks=[dict(FAIL_PH, value=20000)])
    r = sm.evaluate(s, s.cases[0])
    assert r['outcome'] == 'FAIL' and 'beyond the bound' in r['unexpected'][0]['note']


def test_expected_failure_that_disappears_is_xpass(tmp_path):
    s = make_suite(tmp_path, {'failures': [XF]})
    make_run(s)
    r = sm.evaluate(s, s.cases[0])
    assert r['outcome'] == 'XPASS' and r['stale'] == ['dither-ph']


def test_missing_product_task_status_safety_and_coverage(tmp_path):
    s = make_suite(tmp_path, {'missing': ['*/apLSF-c-*'], 'min_pairs': 3})
    make_run(s, missing=['daily/cal/apogee-n/lsf/apLSF-c-1.fits'])
    assert sm.evaluate(s, s.cases[0])['outcome'] == 'PASS'          # declared as allowed
    make_run(s, missing=['daily/cal/apogee-n/lsf/apLSF-a-1.fits'])
    assert sm.evaluate(s, s.cases[0])['unexpected'][0]['kind'] == 'missing'
    make_run(s, tasks_ok=False)
    assert sm.evaluate(s, s.cases[0])['unexpected'][0]['kind'] == 'task'
    make_run(s, guard=False)
    assert sm.evaluate(s, s.cases[0])['unexpected'][0]['kind'] == 'safety'
    make_run(s, n_pairs=1)
    assert sm.evaluate(s, s.cases[0])['unexpected'][0]['kind'] == 'coverage'


def test_not_run_and_error(tmp_path):
    s = make_suite(tmp_path, {})
    assert sm.evaluate(s, s.cases[0])['outcome'] == 'NOT RUN'
    os.makedirs(s.run_dir(s.cases[0]))
    assert sm.evaluate(s, s.cases[0])['outcome'] == 'ERROR'


def test_report_written(tmp_path):
    s = make_suite(tmp_path, {})
    make_run(s, checks=[FAIL_PH])
    out = sm.write_report(s, s.cases)
    assert not out['ok'] and out['counts'] == {'FAIL': 1}
    text = open(out['path']).read()
    assert '**FAIL**' in text and 'placeholder_unmasked_extra' in text


# ------------------------------------------------------------------ baseline

def test_baseline_round_trip_keeps_reasons(tmp_path):
    s = make_suite(tmp_path, {})
    make_run(s, checks=[FAIL_PH], missing=['daily/cal/x/apLSF-c-1.fits'])
    sm.baseline(s, s.cases, write=True, log=lambda m: None)
    s2 = sm.Suite(s.dir)
    exp = s2.cases[0]['expect']
    f = exp['failures'][0]
    assert f['product'] == 'apPlate-*' and f['check'] == 'placeholder_unmasked_extra'
    assert f['bound']['max'] >= 8143 * 1.25 and f['reason'].startswith('TODO')
    assert exp['missing'] == ['daily/cal/x/apLSF-c-1.fits'] and exp['min_pairs'] == 3
    assert sm.evaluate(s2, s2.cases[0])['outcome'] == 'XFAIL'       # the baseline describes the run
    # a reviewer explains the failure; re-baselining keeps the explanation
    path = s2.case_files['a']
    d = yaml.safe_load(open(path))
    d['expect']['failures'][0]['reason'] = 'dither combine drops BADPIX'
    yaml.safe_dump(d, open(path, 'w'), sort_keys=False)
    sm.baseline(sm.Suite(s.dir), s2.cases and sm.Suite(s.dir).cases, write=True, log=lambda m: None)
    assert sm.Suite(s.dir).cases[0]['expect']['failures'][0]['reason'] == 'dither combine drops BADPIX'


def test_baseline_task_failure_keeps_its_reason(tmp_path):
    s = make_suite(tmp_path, {})
    make_run(s, tasks_ok=False)
    sm.baseline(s, s.cases, write=True, log=lambda m: None)
    exp = sm.Suite(s.dir).cases[0]['expect']
    assert exp['tasks'] == 'failed' and exp['tasks_reason'].startswith('TODO')
    assert sm.evaluate(sm.Suite(s.dir), sm.Suite(s.dir).cases[0])['outcome'] == 'XFAIL'
    path = s.case_files['a']
    d = yaml.safe_load(open(path))
    d['expect']['tasks_reason'] = 'rv.py visitcomb divides the string NaN'
    yaml.safe_dump(d, open(path, 'w'), sort_keys=False)
    sm.baseline(sm.Suite(s.dir), sm.Suite(s.dir).cases, write=True, log=lambda m: None)
    assert sm.Suite(s.dir).cases[0]['expect']['tasks_reason'] == 'rv.py visitcomb divides the string NaN'


def test_retire_run_only_touches_harness_runs(tmp_path):
    s = make_suite(tmp_path, {})
    run = make_run(s)
    with pytest.raises(sm.SuiteError):
        sm.retire_run(s, s.cases[0], log=lambda m: None)     # no config.yaml: not recognised as a run
    open(os.path.join(run, 'config.yaml'), 'w').close()
    prev = sm.retire_run(s, s.cases[0], log=lambda m: None)
    assert prev == run + '.prev' and os.path.isdir(prev) and not os.path.exists(run)


def test_site_override_applies_to_every_case(tmp_path):
    site = tmp_path / 'mysite.yaml'
    site.write_text('site:\n  reference: /ref\n')
    s = sm.Suite(None, env={'HOME': '/h', 'USER': 'u'}, site=str(site))
    assert all(s.case_config(c)['site'] == str(site) for c in s.cases)
    s2 = sm.Suite(None, env={'HOME': '/h', 'USER': 'u', 'APVAL_SITE': str(site)})
    assert s2.case_config(s2.cases[0])['site'] == str(site)
    assert sm.Suite(None, env={'HOME': '/h', 'USER': 'u'}).case_config(s2.cases[0])['site'] == 'utah.yaml'

import json
import os
import stat
import sys

import yaml

from apogee_drp_validation import config as cfgmod
from apogee_drp_validation import envsetup as es


def fake_code(tmp_path):
    code = tmp_path / 'apogee_drp'
    pkg = code / 'python' / 'apogee_drp'
    pkg.mkdir(parents=True)
    (pkg / '__init__.py').write_text('')
    (pkg / 'a.py').write_text(
        'import os, json\nimport numpy as np\nfrom yaml import safe_load\nimport not_a_real_pkg_xyz\n'
        'from . import b\nfrom apogee_drp.utils import c\n'
        "x = os.environ['APOGEE_REDUX']\ny = os.getenv('APOGEE_DATA_N')\nz = os.environ.get('MY_VAR', '')\n")
    (code / 'bin').mkdir()
    (code / 'bin' / 'tool').write_text('#!/usr/bin/env python\nimport scipy.stats\n')
    return str(code)


def test_scan_code_finds_third_party_imports_and_env_vars(tmp_path):
    imports, envvars = es.scan_code(fake_code(tmp_path))
    assert set(imports) == {'numpy', 'yaml', 'not_a_real_pkg_xyz', 'scipy'}      # no stdlib, no apogee_drp
    assert envvars == ['APOGEE_DATA_N', 'APOGEE_REDUX', 'MY_VAR']


def test_https_url():
    assert es.https_url('git@github.com:sdss/doppler.git') == 'https://github.com/sdss/doppler.git'
    assert es.https_url('ssh://git@github.com/sdss/x.git') == 'https://github.com/sdss/x.git'
    assert es.https_url('https://github.com/sdss/x.git') == 'https://github.com/sdss/x.git'


def test_capture_records_versions_and_missing(tmp_path):
    lock = es.capture(fake_code(tmp_path), name='t')
    dists = {e['dist'].lower(): e for e in lock['packages']}
    assert 'pyyaml' in dists and dists['pyyaml']['version'] == yaml.__version__
    assert lock['optional_imports'] == ['not_a_real_pkg_xyz']
    assert lock['python'] == '%d.%d.%d' % sys.version_info[:3]
    assert 'initdb' in lock['tools'] and lock['tools']['idl']['optional']
    p = tmp_path / 'lock.yaml'
    es.write_lock(lock, str(p))
    assert es.load_lock(str(p))['name'] == 't'


def _fake_conda(tmp_path):
    """A conda stand-in: 'create -p ENV' makes ENV/bin/python (this interpreter); everything else succeeds."""
    log = tmp_path / 'conda.log'
    exe = tmp_path / 'conda'
    exe.write_text('#!/bin/bash\necho "$@" >> %s\n'
                   'if [ "$1" = create ]; then while [ $# -gt 0 ]; do [ "$1" = -p ] && P=$2; shift; done; '
                   'mkdir -p $P/bin; ln -sf %s $P/bin/python; fi\n' % (log, sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe), log


def test_install_writes_activate_and_site_and_pins(tmp_path, monkeypatch):
    conda, log = _fake_conda(tmp_path)
    code = fake_code(tmp_path)
    lock = {'name': 't', 'python': '3.8.5', 'git': [], 'envvars': ['APOGEE_REDUX', 'OTHER_VAR'],
            'packages': [{'dist': 'numpy', 'version': '1.19.2', 'modules': ['numpy']}]}
    harness = tmp_path / 'no_harness'
    harness.mkdir()
    s = es.install(lock, str(tmp_path / 'pfx'), code=code, conda=conda, harness=str(harness),
                   site_values={'reference': '/ref/redux', 'slurm': {'account': 'acct'}}, log=lambda m: None)
    calls = log.read_text().splitlines()
    assert calls[0].startswith('create -y -p') and 'python=3.8' in calls[0] and 'postgresql' in calls[0] \
        and 'cfitsio' in calls[0]
    assert any(c.startswith('install') and 'numpy==1.19.2' in c for c in calls)
    act = open(s['activate']).read()
    assert "export APOGEE_REDUX=/ref/redux" in act and 'export APOGEE_DRP_DIR=%s' % code in act
    assert '# export APOGEE_DATA_N=' in act and 'OTHER_VAR' in act
    site = yaml.safe_load(open(s['site']))
    assert site['site']['setup'] == ['source %s' % s['activate']]
    assert site['site']['code'] == code and site['exec']['slurm']['account'] == 'acct'
    # the generated site file is a valid site for a run config
    cfg = cfgmod.load(text='name: x\nsite: %s\n' % s['site'], env={'APOGEE_REDUX': '/ref/redux', 'HOME': '/h'})
    assert cfg['site']['reference'] == '/ref/redux'
    # re-running is idempotent and keeps an edited site file
    open(s['site'], 'a').write('# edited\n')
    es.install(lock, str(tmp_path / 'pfx'), code=code, conda=conda, harness=str(harness), log=lambda m: None)
    assert open(s['site']).read().endswith('# edited\n')
    assert not any(c.startswith('create') for c in log.read_text().splitlines()[len(calls):])


def test_doctor_reports_missing_imports_tools_and_paths(tmp_path):
    lock = {'python': '%d.%d.%d' % sys.version_info[:3],
            'packages': [{'dist': 'PyYAML', 'version': yaml.__version__, 'modules': ['yaml']},
                         {'dist': 'nope', 'version': '1', 'modules': ['not_a_real_pkg_xyz']}],
            'git': [], 'envvars': ['APVAL_TEST_UNSET_VAR'],
            'tools': {'sh': {'optional': False}, 'no_such_tool_xyz': {'optional': False},
                      'idl_xyz': {'optional': True}}}
    cfg = {'site': {'reference': str(tmp_path), 'code': str(tmp_path / 'missing'), 'raw': {}, 'setup': []},
           'db': {'mode': 'stub'}, 'root': str(tmp_path)}
    ok, rows = es.doctor(cfg, lock)
    text = '\n'.join(rows)
    assert not ok
    assert 'OK    import yaml' in text and 'FAIL  import not_a_real_pkg_xyz' in text
    assert 'FAIL  tool no_such_tool_xyz' in text and 'WARN  tool idl_xyz' in text and 'OK    tool sh' in text
    assert 'FAIL  code' in text and 'OK    reference' in text and 'APVAL_TEST_UNSET_VAR' in text
    assert 'NOT READY: 3 blocking' in text


def test_missing_import_used_only_outside_stages_is_a_warning(tmp_path):
    assert es.is_stage_module('python/apogee_drp/apred/rv.py')
    assert not es.is_stage_module('python/apogee_drp/plan/runapogee.py')
    assert not es.is_stage_module('python/apogee_drp/apred/apquick_utah.py')
    lock = {'python': '%d.%d.%d' % sys.version_info[:3], 'envvars': [], 'tools': {},
            'packages': [],
            'git': [{'name': 'slurm', 'describe': 'x', 'modules': ['not_real_slurm_xyz'],
                     'used_by': {'not_real_slurm_xyz': ['python/apogee_drp/plan/runapogee.py']}},
                    {'name': 'dop', 'describe': 'x', 'modules': ['not_real_doppler_xyz'],
                     'used_by': {'not_real_doppler_xyz': ['python/apogee_drp/apred/rv.py']}}]}
    cfg = {'site': {'reference': str(tmp_path), 'code': str(tmp_path), 'raw': {}, 'setup': []},
           'db': {'mode': 'stub'}, 'root': str(tmp_path)}
    ok, rows = es.doctor(cfg, lock)
    text = '\n'.join(rows)
    assert 'WARN  import not_real_slurm_xyz' in text and 'runapogee.py' in text
    assert 'FAIL  import not_real_doppler_xyz' in text and 'NOT READY: 1 blocking' in text


def test_ssh_url():
    assert es.ssh_url('https://github.com/sdss/slurm.git') == 'git@github.com:sdss/slurm.git'


def test_doctor_survives_a_package_that_exits_on_import(tmp_path):
    pk = tmp_path / 'pk'
    pk.mkdir()
    (pk / 'exits_on_import_xyz.py').write_text('import sys\nprint("Please set FOO")\nsys.exit(1)\n')
    lock = {'python': '%d.%d.%d' % sys.version_info[:3], 'envvars': [], 'tools': {}, 'git': [],
            'packages': [{'dist': 'x', 'version': '1', 'modules': ['exits_on_import_xyz']}]}
    cfg = {'site': {'reference': str(tmp_path), 'code': str(tmp_path), 'raw': {},
                    'setup': ['export PYTHONPATH=%s' % pk]}, 'db': {'mode': 'stub'}, 'root': str(tmp_path)}
    ok, rows = es.doctor(cfg, lock)
    assert 'FAIL  import exits_on_import_xyz' in '\n'.join(rows) and 'SystemExit' in '\n'.join(rows)


def test_same_version():
    assert es.same_version('2.8.6 (dt dec pq3 ext lo64)', '2.8.6')
    assert es.same_version('1.0.0', '1.0') and es.same_version('2020.12.05', '2020.12.5')
    assert es.same_version('2.2.1', '0.0.0')
    assert not es.same_version('5.0.2', '5.0') and not es.same_version('0.2.93', '1.0.0')


def test_capture_sees_imports_of_the_checkouts_own_modules(tmp_path):
    """A package used only inside an apogee_drp module (here: json via a fake dependency) is recorded."""
    code = tmp_path / 'apogee_drp'
    pkg = code / 'python' / 'apogee_drp'
    pkg.mkdir(parents=True)
    (pkg / '__init__.py').write_text('')
    dep = tmp_path / 'deps'
    (dep / 'fakepkg_xyz').mkdir(parents=True)
    (dep / 'fakepkg_xyz' / '__init__.py').write_text('')
    (dep / 'fakepkg_xyz' / 'sub.py').write_text('import yaml\n')        # needed only by the submodule
    (pkg / 'a.py').write_text('import fakepkg_xyz.sub\n')
    sys.path.insert(0, str(dep))
    try:
        for m in [m for m in list(sys.modules) if m.startswith(('fakepkg_xyz', 'apogee_drp'))]:
            del sys.modules[m]
        assert 'fakepkg_xyz.sub' in es.scan_code(str(code), dotted=True)[0]
        assert 'apogee_drp.a' in es._package_modules(str(code))
    finally:
        sys.path.remove(str(dep))
        sys.path[:] = [p for p in sys.path if p != str(code / 'python')]
        for m in [m for m in list(sys.modules) if m.startswith(('fakepkg_xyz', 'apogee_drp.a'))]:
            del sys.modules[m]

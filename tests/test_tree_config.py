"""Config resolution, tree building (copy, never link) and stage task generation."""
import json
import os

import pytest
import yaml

from apogee_drp_validation import config as cfgmod
from apogee_drp_validation import stages as stmod
from apogee_drp_validation import tree as treemod

PLAN = """apogee_drp_ver: daily
telescope: apo25m
instrument: apogee-n
plateid: 28742
mjd: 61381
platetype: normal
fpi: '58190010'
detid: 13390003
bpmid: 53540002
darkid: 53540002
flatid: 53550017
littrowid: 13400052
persistid: 13400061
persistmodelid: 0
sparseid: 53550048
fiberid: 53920003
waveid: '61381'
lsfid: 53780015
psfid: 58190003
modelpsf: 53550048-53570003
fluxid: 58190015
responseid: 0
plotfile: {ref}/daily/visit/apo25m/100456/28742/61381/apDiag-28742-61381.ps
APEXP:
- {{plateid: 28742, mjd: 61381, flavor: object, name: 58190020}}
- {{plateid: 28742, mjd: 61381, flavor: object, name: 58190021}}
"""

CALFILES = ['detector/apDetector-a-13390003.fits', 'bpm/apBPM-a-53540002.fits', 'dark/apDark-a-53540002.fits',
            'flat/apFlat-a-53550017.fits', 'littrow/apLittrow-b-13400052.fits', 'persist/apPersist-a-13400061.fits',
            'psf/apEPSF-a-53550048.fits', 'psf/apPSFModel-a-53550048-53570003.fits', 'trace/apFiber-a-53920003.fits',
            'psf/apEPSF-a-58190003.fits', 'wave/apWave-a-61381.fits', 'wave/apWave-61381.dat',
            'wave/apWaveFPI-a-61381-58190010.fits', 'lsf/apLSF-a-53780015.fits', 'flux/apFlux-a-58190015.fits',
            'telluric/apTelluric-a-61381-53780015.fits']
NOT_WANTED = ['telluric/apTelluric-a-60965-53780015.fits', 'lsf/apLSF-53780015.lock',
              'psf/apEPSF-a-58190030.fits', 'wave/apWave-a-61380.fits']


@pytest.fixture
def ref(tmp_path):
    r = tmp_path / 'redux'
    cal = r / 'daily' / 'cal' / 'apogee-n'
    for f in CALFILES + NOT_WANTED:
        p = cal / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('x' * 10)
    pd = r / 'daily' / 'visit' / 'apo25m' / '100456' / '28742' / '61381'
    pd.mkdir(parents=True)
    (pd / 'apPlan-28742-61381.yaml').write_text(PLAN.format(ref=str(r)))
    ex = r / 'daily' / 'exposures' / 'apogee-n' / '61381'
    ex.mkdir(parents=True)
    for n in (58190020, 58190021):
        for c in 'abc':
            (ex / ('ap1D-%s-%08d.fits' % (c, n))).write_text('y')
    return r


def make_cfg(tmp_path, ref, **over):
    text = yaml.safe_dump({
        'name': 't1', 'root': str(tmp_path / 'runs'),
        'site': {'reference': str(ref), 'raw': {'apo': str(tmp_path / 'raw')}, 'code': str(tmp_path / 'code')},
        'db': {'mode': 'stub'},
        'selection': {'mjd': 61381, 'plans': ['apPlan-28742-61381']},
        'stages': over.pop('stages', ['apred'])})
    return cfgmod.load(text=text, overrides=['%s=%s' % kv for kv in over.items()])


def test_env_expansion():
    env = {'A': '/x', 'EMPTY': ''}
    assert cfgmod.expand('${A}/y', env) == '/x/y'
    assert cfgmod.expand('${B:-/d}', env) == '/d'
    assert cfgmod.expand('${EMPTY:-${A}}', env) == '/x'
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.expand('${NOPE}', env)


def test_overrides_and_policy(tmp_path, ref):
    cfg = make_cfg(tmp_path, ref, **{'exec.workers': 3, 'selection.stars': '[a, b]'})
    assert cfg['exec']['workers'] == 3 and cfg['selection']['stars'] == ['a', 'b']
    with pytest.raises(cfgmod.ConfigError):
        make_cfg(tmp_path, ref, **{'exec.slurm.account': 'sdss-np-fast'})
    with pytest.raises(cfgmod.ConfigError):
        make_cfg(tmp_path, ref, **{'exec.slurm.nodes': 8})


def test_site_file(tmp_path, monkeypatch):
    monkeypatch.setenv('APOGEE_REDUX', '/r')
    monkeypatch.setenv('APOGEE_DATA_N', '/n')
    monkeypatch.setenv('APOGEE_DATA_S', '/s')
    monkeypatch.setenv('APOGEE_DRP_DIR', '/d')
    monkeypatch.setenv('SDSSCORE_DIR', '/c')
    monkeypatch.setenv('MWM_ROOT', '/m')
    cfg = cfgmod.load(text='name: x\nroot: /tmp/apv\nsite: utah.yaml\n')
    assert cfg['site']['reference'] == '/r' and cfg['exec']['slurm']['account'] == 'sdss-np'
    assert '/d' in cfg['site']['protected']


def test_tree_copies_plan_inputs(tmp_path, ref):
    cfg = make_cfg(tmp_path, ref)
    run = treemod.prepare_run_dir(cfg)
    tb = treemod.TreeBuilder(cfg, run, log=lambda m: None)
    for pf in tb.find_plans():
        tb.add_plan(pf, ['apred'])
    tb.execute()
    calroot = os.path.join(run, 'redux', 'daily', 'cal', 'apogee-n')
    for f in CALFILES:
        p = os.path.join(calroot, f)
        assert os.path.isfile(p) and not os.path.islink(p), f
    for f in NOT_WANTED:
        assert not os.path.exists(os.path.join(calroot, f)), f
    assert os.path.isdir(os.path.join(run, 'redux', 'daily', 'log'))     # ap2d's writelog needs it
    # apred regenerates ap1D: nothing copied from exposures
    assert not os.path.exists(os.path.join(run, 'redux', 'daily', 'exposures'))
    plan = os.path.join(run, 'redux', 'daily', 'visit', 'apo25m', '100456', '28742', '61381', 'apPlan-28742-61381.yaml')
    text = open(plan).read()
    assert str(ref) not in text and os.path.join(run, 'redux') in text
    assert treemod.find_symlinks(os.path.join(run, 'redux')) == []
    man = json.load(open(os.path.join(run, 'manifest.json')))
    assert all(e['origin'] == 'reference' for e in man['entries'])


def test_ap1dvisit_alone_copies_ap1d(tmp_path, ref):
    cfg = make_cfg(tmp_path, ref, stages='[ap1dvisit]')
    run = treemod.prepare_run_dir(cfg)
    tb = treemod.TreeBuilder(cfg, run, log=lambda m: None)
    for pf in tb.find_plans():
        tb.add_plan(pf, ['ap1dvisit'])
    tb.execute()
    ex = os.path.join(run, 'redux', 'daily', 'exposures', 'apogee-n', '61381')
    assert len(os.listdir(ex)) == 6


def test_size_cap(tmp_path, ref):
    cfg = make_cfg(tmp_path, ref, **{'site.max_copy_gb': 1e-9})
    run = treemod.prepare_run_dir(cfg)
    tb = treemod.TreeBuilder(cfg, run, log=lambda m: None)
    for pf in tb.find_plans():
        tb.add_plan(pf, ['apred'])
    with pytest.raises(treemod.TreeError):
        tb.execute()


def test_run_inside_reference_refused(tmp_path, ref):
    cfg = make_cfg(tmp_path, ref, root=str(ref / 'daily'))
    with pytest.raises(treemod.TreeError):
        treemod.prepare_run_dir(cfg)


def test_stage_tasks_and_force(tmp_path, ref):
    cfg = make_cfg(tmp_path, ref, force='true', stages='[apred, rv]', **{'selection.stars': '[2M00000000+0000000]'})
    run = treemod.prepare_run_dir(cfg)
    tb = treemod.TreeBuilder(cfg, run, log=lambda m: None)
    plans = []
    for pf in tb.find_plans():
        tb.add_plan(pf, ['apred'])
        plans.append({'name': os.path.basename(pf)[:-5], 'source': pf, 'path': tb.dest(pf), 'kind': 'visit'})
    tb.execute()
    json.dump(plans, open(os.path.join(run, 'plans.json'), 'w'))
    ctx = stmod.Context(cfg, run)
    ctx._stardirs['2M00000000+0000000'] = 'daily/stars/apo25m/0/0'   # independent of apload being importable
    # a cached doppler pickle and an apVisitSum in the test tree must be removed by --force
    sd = os.path.join(run, 'redux', 'daily', 'stars', 'apo25m', '0', '0')
    os.makedirs(sd)
    pkl = os.path.join(sd, 'apStar-daily-apo25m-2M00000000+0000000-61381_doppler.pkl')
    open(pkl, 'w').close()
    vs = os.path.join(run, 'redux', 'daily', 'visit', 'apo25m', '100456', 'apVisitSum-28742-61381.fits')
    open(vs, 'w').close()
    t_apred = stmod.STAGES['apred'].tasks(ctx)[0]
    t_rv = stmod.STAGES['rv'].tasks(ctx)[0]
    assert '--clobber' in t_apred.cmd and t_apred.cmd[0] == 'apred'
    assert '-c' in t_rv.cmd and t_rv.cmd[:2] == ['rv', '2M00000000+0000000'] and '61381' in t_rv.cmd
    assert not os.path.exists(pkl) and not os.path.exists(vs)
    globs = stmod.STAGES['apred'].product_globs(ctx, ctx.plans[0])
    assert any('apVisit-daily-apo25m-28742-61381-???.fits' in g for g in globs)
    assert any(g.endswith('apVisitSum-28742-61381.fits') for g in globs)
    assert any('ap2D-?-58190020.fits' in g for g in globs)


def test_stage_order_and_unknown():
    assert stmod.ordered(['rv', 'apred', 'daily']) == ['daily', 'apred', 'rv']
    with pytest.raises(ValueError):
        stmod.ordered(['nope'])


def test_add_cal_copies_prerequisites_not_products(tmp_path, ref):
    cfg = make_cfg(tmp_path, ref, stages='[makecal]')
    run = treemod.prepare_run_dir(cfg)
    tb = treemod.TreeBuilder(cfg, run, log=lambda m: None)
    cal = 'daily/cal/apogee-n/'
    dep = [f for f in CALFILES if f.startswith('dark/')][0]
    rec = {'type': 'flat', 'id': '1', 'products': [cal + 'flat/apFlat-a-1.fits'], 'missing_in_reference': [],
           'deps': [{'type': 'dark', 'id': '2', 'files': [cal + dep], 'missing': []},
                    {'type': 'flat', 'id': '9', 'files': [cal + 'flat/apFlat-a-1.fits'], 'missing': []}]}
    n = tb.add_cal(rec, regenerated={cal + 'flat/apFlat-a-1.fits'})
    assert n == 1                                   # the regenerated product is never copied in
    tb.execute()
    p = os.path.join(run, 'redux', cal + dep)
    assert os.path.isfile(p) and not os.path.islink(p)
    assert not os.path.exists(os.path.join(run, 'redux', cal, 'flat', 'apFlat-a-1.fits'))


def test_seed_exposures_fetches_read_only_rows(tmp_path, monkeypatch):
    from apogee_drp_validation import runner, db as dbmod
    seen = {}
    def fake(cfg, sql, params=None):
        seen['sql'], seen['params'] = sql, params
        return ['pk', 'num', 'mjd', 'observatory'], [(1, 58190009, 61381, 'apo')]
    monkeypatch.setattr(dbmod, 'real_query', fake)
    cfg = {'db': {'mode': 'private'}, 'selection': {'telescope': 'apo25m'}}
    runner.seed_exposures(cfg, str(tmp_path), [61381], log=lambda m: None)
    assert seen['sql'].lstrip().lower().startswith('select') and seen['params'] == [[61381], 'apo']
    text = open(tmp_path / 'db' / 'seed' / 'exposure.csv').read().splitlines()
    assert text == ['num,mjd,observatory', '58190009,61381,apo']      # pk dropped
    assert 'exposure' in runner.SEED_TABLES

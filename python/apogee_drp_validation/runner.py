"""Orchestration: setup, run, compare (the steps behind the apvalidate subcommands)."""
import glob
import json
import os
import shlex
import sys
import time

from . import config as cfgmod
from . import db as dbmod
from . import prodwatch
from . import provenance
from . import tree as treemod
from .compare import aggregate, collect_pairs, compare_pairs, verdict_counts, Thresholds
from .executor import run_tasks
from .known import KnownDifferences
from .stages import STAGES, Context, ordered

class CodeError(Exception):
    pass


def code_dir(cfg):
    """The apogee_drp checkout under test (site.code, default $APVAL_CODE, else $APOGEE_DRP_DIR)."""
    c = cfg['site'].get('code')
    if not c:
        raise CodeError('no apogee_drp checkout under test: set APVAL_CODE or site.code')
    c = os.path.abspath(os.path.expanduser(c))
    if not os.path.isdir(os.path.join(c, 'python', 'apogee_drp')):
        raise CodeError('%s is not an apogee_drp checkout (no python/apogee_drp)' % c)
    return c


def activate_code(cfg):
    """Make this process import apogee_drp (apload, bitmask) from the checkout under test."""
    pydir = os.path.join(code_dir(cfg), 'python')
    if sys.path[:1] != [pydir]:
        sys.path.insert(0, pydir)
    for name in [m for m in sys.modules if m == 'apogee_drp' or m.startswith('apogee_drp.')]:
        f = getattr(sys.modules[name], '__file__', None) or ''
        if not f.startswith(pydir):
            del sys.modules[name]
    return pydir


def pipeline_env(cfg, run):
    env = dict(os.environ)
    env.update(treemod.write_env(cfg, run, code_dir(cfg)))
    return env


def _log(msg):
    print(msg, flush=True)


# ------------------------------------------------------------------------------ setup

def setup(cfg, dry_run=False, log=_log):
    activate_code(cfg)
    run = treemod.prepare_run_dir(cfg)
    cfgmod.dump(cfg, os.path.join(run, 'config.yaml'))
    stages = ordered(cfg.get('stages') or [])
    log('run directory: %s' % run)
    log('stages: %s' % (', '.join(stages) or '(none)'))
    tb = treemod.TreeBuilder(cfg, run, dry_run=dry_run, log=log)

    plans = []
    if cfg['selection'].get('plans'):
        for pf in tb.find_plans():
            tb.add_plan(pf, stages)
            kind = 'visit' if '/visit/' in pf else 'cal'
            name = os.path.basename(pf)[:-5]
            plans.append({'name': name, 'source': pf, 'path': tb.dest(pf), 'kind': kind})
        log('plans: %s' % ', '.join(p['name'] for p in plans))

    cals = []
    if cfg['selection'].get('cals'):
        cals = resolve_cals(cfg, tb, log=log)

    stars = list(cfg['selection'].get('stars') or [])
    if stars:
        regen = cfg['selection'].get('mjd') if any(s in stages for s in ('apred', 'ap1dvisit', 'daily')) else None
        visits = seed_star_visits(cfg, run, stars, log=log)
        n = tb.add_star_visits(visits, regenerated_mjd=regen)
        log('stars: %d, apVisit inputs: %d' % (len(stars), n))

    expmjds = [int(m) for m in cfg['selection'].get('seed_exposures') or []]
    if expmjds and not dry_run:
        seed_exposures(cfg, run, expmjds, log=log)

    extra = cfg['selection'].get('inputs') or []
    if extra:
        tb.add_globs(extra, 'extra')
    tb.execute()
    if dry_run:
        return run
    tb.manifest.add('read-only', 'raw data', source=';'.join(str(v) for v in (cfg['site'].get('raw') or {}).values()))
    for p in cfg['site'].get('protected') or []:
        tb.manifest.add('read-only', 'site tree', source=p)
    tb.manifest.save()
    with open(os.path.join(run, 'plans.json'), 'w') as fh:
        json.dump(plans, fh, indent=1)
    with open(os.path.join(run, 'cals.json'), 'w') as fh:
        json.dump(cals, fh, indent=1)

    gcopy = treemod.install_guard_copy(run)
    treemod.write_shim(run, gcopy)
    dbinfo = None
    if cfg['db']['mode'] in ('private', 'replay'):
        pdb = dbmod.PrivateDB(cfg, run)
        pdb.init(log=log)
        pdb.start(log=log)
        try:
            pdb.create(log=log)
            for table in SEED_TABLES:
                seed = os.path.join(run, 'db', 'seed', table + '.csv')
                if os.path.exists(seed) and not os.path.exists(seed + '.loaded'):
                    pdb.seed_csv(table, seed)
                    open(seed + '.loaded', 'w').close()
                    log('seeded apogee_drp.%s with %d rows' % (table, pdb.count(table)))
            dbinfo = pdb.info()
        finally:
            pdb.stop(log=log)
    treemod.write_guard_json(cfg, run, dbinfo)
    write_env_sh(cfg, run)
    links = treemod.find_symlinks(os.path.join(run, 'redux'))
    if links:
        raise treemod.TreeError('symlinks found in the tree: %s' % links[:5])
    log('setup done: %s' % run)
    return run


def resolve_cals(cfg, tb, log=_log):
    """Resolve the selected calibrations with the code under test and queue their prerequisites."""
    from . import calgraph
    sel = cfg['selection']['cals']
    try:
        recs = calgraph.resolve(cfg, code_dir(cfg), sel)
    except calgraph.CalGraphError as e:
        if cfg['selection'].get('inputs'):
            log('note: %s; using selection.inputs only' % e)
            return [{'type': str(c['type']), 'id': str(c['id'])} for c in sel]
        raise
    regen = {p for r in recs for p in r['products']}
    for r in recs:
        n = tb.add_cal(r, regenerated=regen)
        log('cal %s %s (MJD %s): %d product files (regenerated), %d input files from %s' % (
            r['type'], r['id'], r.get('mjd', '?'), len(r['products']), n,
            ', '.join('%s:%s%s' % (d['type'], d['id'], '' if d.get('why', 'prerequisite') == 'prerequisite' else '*')
                      for d in r['deps']) or 'none'))
        if r.get('note'):
            log('  note: %s' % r['note'])
        for p in r['missing_in_reference']:
            log('  note: %s is not in the reference (nothing to compare it with)' % p)
    return recs


SEED_TABLES = ('visit', 'exposure')


def seed_exposures(cfg, run, mjds, log=_log):
    """Exposure rows of the given MJDs (this observatory): from the real DB (read-only) or db.seed_dir."""
    path = os.path.join(dbmod.seed_dir(run), 'exposure.csv')
    given = cfg['db'].get('seed_dir')
    if given and os.path.exists(os.path.join(given, 'exposure.csv')):
        import shutil
        if os.path.abspath(os.path.join(given, 'exposure.csv')) != os.path.abspath(path):
            shutil.copy2(os.path.join(given, 'exposure.csv'), path)
        return
    if os.path.exists(path):
        return
    if cfg['db']['mode'] != 'private':
        raise RuntimeError('selection.seed_exposures needs db.mode private or a db.seed_dir with exposure.csv')
    cols, rows = dbmod.fetch_exposures(cfg, mjds)
    dbmod.write_csv(path, cols, rows)
    log('fetched %d exposure rows (read-only) for MJD %s' % (len(rows), ', '.join(map(str, mjds))))


def seed_star_visits(cfg, run, stars, log=_log):
    """Visit rows of the stars: from the real DB (read-only) or an existing seed CSV."""
    sdir = dbmod.seed_dir(run)
    path = os.path.join(sdir, 'visit.csv')
    given = cfg['db'].get('seed_dir')
    if given:
        src = os.path.join(given, 'visit.csv')
        if os.path.abspath(src) != os.path.abspath(path):
            import shutil
            shutil.copy2(src, path)
    if not os.path.exists(path):
        if cfg['db']['mode'] != 'private':
            raise RuntimeError('star selection needs visit rows: give db.seed_dir (a CSV from a private-mode run)')
        cols, rows = dbmod.fetch_star_visits(cfg, stars, cfg['selection'].get('mjd'))
        regen = cfg['selection'].get('mjd') if any(s in (cfg.get('stages') or []) for s in
                                                   ('apred', 'ap1dvisit', 'daily')) else None
        if regen is not None:
            im = cols.index('mjd')
            rows = [r for r in rows if int(r[im]) != int(regen)]
        dbmod.write_csv(path, cols, rows)
        log('fetched %d visit rows (read-only) for %d stars' % (len(rows), len(stars)))
    return dbmod.read_csv(path)


def write_env_sh(cfg, run):
    env = treemod.write_env(cfg, run, code_dir(cfg))
    lines = ['# source this to work by hand inside the sandbox (bash)'] + list(cfg['site'].get('batch_setup') or [])
    lines += ['export %s=%s' % (k, shlex.quote(v)) for k, v in sorted(env.items())]
    with open(os.path.join(run, 'env.sh'), 'w') as fh:
        fh.write('\n'.join(lines) + '\n')


# ------------------------------------------------------------------------------ run

def _load_json(path, default):
    if os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    return default


def run_stages(cfg, stages=None, log=_log):
    activate_code(cfg)
    run = cfgmod.run_dir(cfg)
    if not os.path.exists(os.path.join(run, 'guard.json')):
        raise RuntimeError('run not set up: %s (apvalidate setup first)' % run)
    links = treemod.find_symlinks(os.path.join(run, 'redux'))
    if links:
        raise treemod.TreeError('refusing to run: symlinks in the tree: %s' % links[:5])
    stages = ordered(stages or cfg.get('stages') or [])
    ctx = Context(cfg, run)
    env = pipeline_env(cfg, run)
    manifest = treemod.Manifest(os.path.join(run, 'manifest.json'))
    globs = []
    for s in stages:
        for u in STAGES[s].units(ctx):
            globs += STAGES[s].product_globs(ctx, u)
    sources = [e.get('source') for e in manifest.entries if e.get('origin') == 'reference']
    wfiles, wdirs = prodwatch.watch_paths(ctx, sources, globs)
    before = {'files': prodwatch.snapshot_files(wfiles, wdirs), 'db': prodwatch.snapshot_db(cfg, ctx)}
    log('production watch: %d files, %d directories' % (len(wfiles), len(wdirs)))

    pdb = None
    if cfg['db']['mode'] in ('private', 'replay'):
        pdb = dbmod.PrivateDB(cfg, run)
        pdb.start(log=log)
        treemod.write_guard_json(cfg, run, pdb.info())
    else:
        treemod.write_guard_json(cfg, run, None)
    record = _load_json(os.path.join(run, 'stages.json'), {'runs': []})
    t_start = time.time()
    entry = {'start': t_start, 'stages': stages, 'force': bool(cfg.get('force')), 'tasks': []}
    try:
        entry['provenance'] = provenance.collect(cfg, run, code_dir(cfg), env)
        for s in stages:
            tasks = STAGES[s].tasks(ctx)
            log('stage %s: %d task(s)' % (s, len(tasks)))
            if not tasks:
                continue
            invalidated = {t.name: t.result.get('invalidated', []) for t in tasks}
            t0 = time.time()
            results = run_tasks(tasks, env, cfg, log=log,
                                overrides=treemod.write_env(cfg, run, code_dir(cfg)))
            for r in results:
                r['invalidated'] = invalidated.get(r['task'], [])
            entry['tasks'] += results
            log('stage %s done in %.1fs: %s' % (s, time.time() - t0,
                                                 ', '.join('%s=%d' % (k, sum(1 for r in results if r['status'] == k))
                                                           for k in sorted({r['status'] for r in results}))))
            ctx.plans = ctx._load_plans()
    finally:
        if pdb is not None:
            try:
                pdb.dump(os.path.join(run, 'db', 'after.sql'))
                entry['db_rows'] = {t: pdb.count(t) for t in ('visit', 'star', 'rv_visit', 'exposure')}
            except Exception as e:
                entry['db_rows'] = {'error': str(e)}
            pdb.stop(log=log)
        entry['end'] = time.time()
        entry['created'] = created_files(os.path.join(run, 'redux'), t_start)
        after = {'files': prodwatch.snapshot_files(wfiles, wdirs), 'db': prodwatch.snapshot_db(cfg, ctx)}
        changes = prodwatch.attribute(
            prodwatch.diff(before, after), t_start, entry['end'],
            run_names=list(entry['created']) + sources, run_globs=globs)
        entry['prodwatch'] = {'n_files': len(wfiles), 'n_dirs': len(wdirs), 'changes': changes,
                              'db_before': before['db'], 'db_after': after['db']}
        sus = [c for c in changes if c.get('attribution') == 'suspect']
        if sus:
            log('PRODUCTION WATCH: %d CHANGE(S) in the reference that may be this run\'s! See stages.json' % len(sus))
        elif changes:
            log('production watch: %d change(s) in the reference by other processes (none to files this run '
                'reads or makes)' % len(changes))
        else:
            log('production watch: no changes')
        record['runs'].append(entry)
        with open(os.path.join(run, 'stages.json'), 'w') as fh:
            json.dump(record, fh, indent=1, default=str)
    return entry


def created_files(top, since):
    out = []
    for dp, dn, fn in os.walk(top):
        for f in fn:
            p = os.path.join(dp, f)
            try:
                if os.lstat(p).st_mtime >= since - 1:
                    out.append(p)
            except OSError:
                pass
    return sorted(out)


# ------------------------------------------------------------------------------ compare

def compare(cfg, log=_log):
    try:
        activate_code(cfg)        # bitmask names, apload; optional for a comparison
    except CodeError as e:
        log('note: %s; using generic bit names' % e)
    run = cfgmod.run_dir(cfg)
    ctx = Context(cfg, run)
    stages = ordered(cfg.get('stages') or [])
    globs = list(cfg['compare'].get('products') or [])
    for s in stages:
        for u in STAGES[s].units(ctx):
            globs += STAGES[s].product_globs(ctx, u)
    rec = _load_json(os.path.join(run, 'stages.json'), {'runs': []})
    created = sorted({f for r in rec['runs'] for f in r.get('created', [])})
    ref = cfg['site']['reference']
    pairs, ref_only, test_only = collect_pairs(ref, ctx.tree, globs, created)
    if cfg['compare'].get('max_files'):
        pairs = pairs[:int(cfg['compare']['max_files'])]
    log('compare: %d pairs, %d only in reference, %d only in test' % (len(pairs), len(ref_only), len(test_only)))
    known = KnownDifferences.load(cfg['compare'].get('known_differences'), cfg.get('_cfgdir'))
    th = Thresholds(cfg['compare'].get('thresholds') or {})
    results = compare_pairs(pairs, th.over, known, cfg['compare'].get('badval'),
                            cfg['compare'].get('ignore_cards') or [], cfg['compare'].get('ignore_columns') or [],
                            workers=int(cfg['compare'].get('workers', 4)))
    expected_missing = [r for r in ref_only if r.endswith('.fits')]
    out = {'reference': ref, 'test': ctx.tree, 'globs': globs, 'n_pairs': len(pairs),
           'ref_only': ref_only, 'test_only': test_only, 'missing_in_test': expected_missing,
           'results': results, 'groups': aggregate(results), 'counts': verdict_counts(results),
           'known': known.by_id()}
    if ctx.stars and cfg['db']['mode'] == 'private':
        out['db_checks'] = compare_star_rows(cfg, run, ctx, known)
    with open(os.path.join(run, 'compare.json'), 'w') as fh:
        json.dump(out, fh, indent=1, default=_json_default)
    log('compare: %s' % out['counts'])
    return out


def _json_default(o):
    try:
        import numpy as np
        if isinstance(o, np.generic):
            return o.item()
        if isinstance(o, np.ndarray):
            return o.tolist()
    except Exception:
        pass
    return str(o)


STAR_COLS = ('nvisits', 'ngoodvisits', 'ngoodrvs', 'snr', 'vrad', 'verr', 'vscatter', 'vmedian', 'chisq',
             'rv_teff', 'rv_logg', 'rv_feh', 'rv_alpha', 'rv_carb', 'starflag')


def compare_star_rows(cfg, run, ctx, known):
    """The private DB's star rows (written by rv) vs the real DB's, for the same starver. Read-only."""
    import numpy as np
    pdb = dbmod.PrivateDB(cfg, run)
    started = False
    out = {'rows': [], 'checks': []}
    try:
        if not pdb.running():
            pdb.start(log=lambda m: None)
            started = True
        import psycopg2
        pconn = psycopg2.connect(host=pdb.sockdir, port=pdb.port(), dbname=pdb.dbname)
        rconn = dbmod.real_connect(cfg)
        sql = ('select * from apogee_drp.star where apogee_id = any(%s) and apred_vers=%s and telescope=%s'
               + (' and starver=%s' if ctx.mjd else ''))
        params = [list(ctx.stars), ctx.apred, ctx.tel] + ([str(ctx.mjd)] if ctx.mjd else [])
        tabs = {}
        for name, conn in (('test', pconn), ('ref', rconn)):
            cur = conn.cursor()
            cur.execute(sql, params)
            cols = [c[0] for c in cur.description]
            tabs[name] = {r[cols.index('apogee_id')]: dict(zip(cols, r)) for r in cur.fetchall()}
            conn.close()
        for star in ctx.stars:
            t, r = tabs['test'].get(star), tabs['ref'].get(star)
            row = {'apogee_id': star, 'in_test': t is not None, 'in_ref': r is not None, 'values': {}}
            if t and r:
                for c in STAR_COLS:
                    if c in t and c in r:
                        row['values'][c] = [r[c], t[c]]
                for c in ('vrad', 'vscatter', 'verr'):
                    if c in t and c in r and r[c] is not None and t[c] is not None:
                        d = abs(float(t[c]) - float(r[c]))
                        lim = 0.05
                        out['checks'].append({'ext': 'db.star', 'check': 'star_abs', 'column': c.upper(),
                                              'file': star, 'value': d, 'limit': '<= %g' % lim,
                                              'verdict': 'PASS' if d <= lim else 'FAIL'})
            else:
                out['checks'].append({'ext': 'db.star', 'check': 'star_row_present', 'file': star,
                                      'value': 'test=%s ref=%s' % (t is not None, r is not None), 'limit': 'both',
                                      'verdict': 'FAIL'})
            out['rows'].append(row)
    except Exception as e:
        out['error'] = '%s: %s' % (type(e).__name__, e)
    finally:
        if started:
            pdb.stop(log=lambda m: None)
    return out

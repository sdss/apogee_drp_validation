"""apvalidate: run APOGEE DRP stages in a private sandbox and compare with a reference reduction.

See README.md and docs/HARNESS_DESIGN.md.
"""
import argparse
import os
import shlex
import subprocess
import sys
import tarfile
import time

from . import config as cfgmod


def _cfg(a):
    over = list(a.set or [])
    if getattr(a, 'force', False):
        over.append('force=true')
    return cfgmod.load(a.config, over)


def cmd_setup(a):
    from . import runner
    runner.setup(_cfg(a), dry_run=a.dry_run)


def cmd_run(a):
    from . import runner
    cfg = _cfg(a)
    e = runner.run_stages(cfg, a.stage or None)
    bad = [t for t in e['tasks'] if t['status'] != 'ok']
    return 1 if bad or e['prodwatch']['changes'] else 0


def cmd_compare(a):
    from . import runner
    out = runner.compare(_cfg(a))
    return 1 if out['counts'].get('FAIL') or out['counts'].get('ERROR') else 0


def cmd_report(a):
    from . import report
    print(report.build(_cfg(a)))


def cmd_all(a):
    from . import report, runner
    cfg = _cfg(a)
    if not a.skip_setup:
        runner.setup(cfg)
    e = runner.run_stages(cfg, a.stage or None)
    out = runner.compare(cfg) if cfg['compare'].get('enabled', True) else None
    path = report.build(cfg)
    print('report: %s' % path)
    bad = [t for t in e['tasks'] if t['status'] != 'ok']
    if e['prodwatch']['changes']:
        return 2
    return 1 if bad or (out and (out['counts'].get('FAIL') or out['counts'].get('ERROR'))) else 0


def cmd_db(a):
    from . import db as dbmod
    cfg = _cfg(a)
    run = cfgmod.run_dir(cfg)
    pdb = dbmod.PrivateDB(cfg, run)
    if a.action == 'start':
        pdb.start()
        from . import tree
        tree.write_guard_json(cfg, run, pdb.info())
    elif a.action == 'stop':
        pdb.stop()
    elif a.action == 'status':
        print('running on %s:%d' % (pdb.host(), pdb.port()) if pdb.running() else 'not running')
        if pdb.running():
            for t in ('visit', 'star', 'rv_visit', 'exposure'):
                print('  apogee_drp.%s: %d rows' % (t, pdb.count(t)))
    elif a.action == 'dump':
        out = os.path.join(run, 'db', 'dump_%s.sql' % time.strftime('%Y%m%d%H%M%S'))
        pdb.dump(out)
        print(out)
    elif a.action == 'psql':
        os.execvp(pdb.bin('psql'), [pdb.bin('psql'), '-h', pdb.sockdir, '-p', str(pdb.port()), '-d', pdb.dbname])


def cmd_diff(a):
    """Ad-hoc comparison of two trees, no config needed."""
    import json
    from .compare import collect_pairs, compare_pairs, aggregate, verdict_counts
    from .known import KnownDifferences
    known = KnownDifferences.load(a.known or ['default'])
    pairs, ref_only, test_only = collect_pairs(a.ref, a.test, a.globs)
    res = compare_pairs(pairs, {}, known, workers=a.workers)
    out = {'reference': a.ref, 'test': a.test, 'n_pairs': len(pairs), 'ref_only': ref_only, 'test_only': test_only,
           'missing_in_test': ref_only, 'results': res, 'groups': aggregate(res), 'counts': verdict_counts(res),
           'known': known.by_id()}
    from .report import compare_section
    text = '\n'.join(compare_section(out, None)) + '\n'
    if a.out:
        with open(a.out + '.json', 'w') as fh:
            json.dump(out, fh, indent=1, default=str)
        with open(a.out + '.md', 'w') as fh:
            fh.write(text)
    print(text)
    return 1 if out['counts'].get('FAIL') or out['counts'].get('ERROR') else 0


def cmd_submit(a):
    from . import batch
    cfg = _cfg(a)
    run = cfgmod.run_dir(cfg)
    os.makedirs(os.path.join(run, 'logs'), exist_ok=True)
    sub = a.subcommand or 'all'
    over = ' '.join('--set %s' % shlex.quote(o) for o in (a.set or []) + ['exec.backend=slurm'])
    stage = ' '.join('--stage %s' % x for x in (a.stage or []))
    lines = batch.header(cfg, 'apval-%s' % cfg['name'][:20], os.path.join(run, 'logs', 'slurm-%j.out'))
    lines += ['%s %s %s %s %s%s' % (batch.apvalidate_exe(), sub, shlex.quote(os.path.abspath(a.config)), over, stage,
                                    ' --force' if a.force else '')]
    path = batch.write(os.path.join(run, 'submit_%s.sbatch' % time.strftime('%Y%m%d%H%M%S')), lines)
    print(path)
    if a.dry_run:
        print(open(path).read())
        return 0
    try:
        print('submitted job %s' % batch.sbatch(path))
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def cmd_suite(a):
    from . import suite as sm
    try:
        s = sm.Suite(a.suite, site=a.site)
        cases = s.select(a.tag, a.case, a.exclude_tag)
        if not cases:
            print('no cases selected', file=sys.stderr)
            return 2
        if a.action == 'list':
            print('suite %s (%s): %d case(s); runs under %s' % (s.name, s.dir, len(cases), os.path.join(s.root, 'runs')))
            for c in cases:
                nf = len((c.get('expect') or {}).get('failures') or [])
                print('  %-34s %-22s %-28s %s%s' % (c['id'], ','.join(c.get('stages', [])), ','.join(c['tags']),
                                                   c.get('title', ''), ('  [%d expected failures]' % nf) if nf else ''))
            return 0
        if a.action == 'run':
            backend = a.backend or (s.meta.get('backend') or 'slurm')
            if backend == 'slurm':
                sm.submit(s, cases, a.set, dry_run=a.dry_run)
                return 0
            out = sm.run_local(s, cases, a.set)
        elif a.action == 'report':
            out = sm.write_report(s, cases)
        elif a.action == 'baseline':
            sm.baseline(s, cases, write=a.write)
            return 0
        print('suite %s: %s %s' % (s.name, 'OK' if out['ok'] else 'FAIL',
                                   ', '.join('%s %d' % kv for kv in sorted(out['counts'].items()))))
        print('report: %s' % out['path'])
        return 0 if out['ok'] else 1
    except sm.SuiteError as e:
        print('apvalidate suite: %s' % e, file=sys.stderr)
        return 2


def _site_env(setup):
    """The environment after running a site's setup lines (so ${VARS} that activate.sh sets resolve)."""
    if not setup:
        return dict(os.environ)
    p = subprocess.run(['bash', '-c', '; '.join(list(setup) + ['env -0'])], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise cfgmod.ConfigError('site setup lines failed: %s' % p.stderr.decode(errors='replace')[-500:])
    env = {}
    for item in p.stdout.split(b'\0'):
        if b'=' in item:
            k, v = item.split(b'=', 1)
            env[k.decode(errors='replace')] = v.decode(errors='replace')
    return env


def cmd_env(a):
    import yaml
    from . import envsetup
    if a.action == 'capture':
        from . import runner
        code = a.code or os.environ.get('APVAL_CODE') or os.environ.get('APOGEE_DRP_DIR')
        if not code:
            print('apvalidate env capture: give --code (an apogee_drp checkout)', file=sys.stderr)
            return 2
        lock = envsetup.capture(code, name=a.name)
        out = a.out or os.path.join(envsetup.LOCKDIR, '%s.yaml' % a.name)
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        envsetup.write_lock(lock, out)
        print('%d packages, %d git packages, %d optional imports not installed, %d env vars -> %s' % (
            len(lock['packages']), len(lock['git']), len(lock['optional_imports']), len(lock['envvars']), out))
        return 0
    lock = envsetup.load_lock(a.lock)
    if a.action == 'install':
        if not a.prefix:
            print('apvalidate env install: give --prefix (where to put env/, src/, activate.sh, site.yaml)',
                  file=sys.stderr)
            return 2
        vals = {k: getattr(a, k) for k in ('reference', 'raw_apo', 'raw_lco', 'sdsscore', 'platelist', 'sas_base', 'db_mode',
                                           'workers') if getattr(a, k, None)}
        sl = {k: getattr(a, 'slurm_' + k) for k in ('account', 'partition', 'qos') if getattr(a, 'slurm_' + k, None)}
        if sl:
            vals['slurm'] = sl
        s = envsetup.install(lock, a.prefix, code=a.code, code_ref=a.code_ref, conda=a.conda,
                             bootstrap=not a.no_bootstrap, loose=a.loose, site_values=vals)
        print('\ninstalled into %s' % s['prefix'])
        for d in s['deviations']:
            print('  version differs from the lock: %s' % d)
        for d in s['skipped']:
            print('  NOT installed: %s' % d)
        print('  code under test: %s\n  environment: source %s\n  site file: %s\n' % (
            s['code'], s['activate'], s['site']))
        site = s['site']
    else:
        site = a.site or os.environ.get('APVAL_SITE') or 'utah'
    sitefile = cfgmod._find_site(site, os.getcwd())
    with open(sitefile) as fh:
        raw = yaml.safe_load(fh) or {}
    setup = (raw.get('site', raw) or {}).get('setup') or []
    try:
        env = _site_env(setup)
        cfg = cfgmod.load(text='name: doctor\nsite: %s\n' % sitefile, env=env)
    except cfgmod.ConfigError as e:
        print('FAIL  site file %s: %s' % (sitefile, e))
        print('\nNOT READY: fix the site file (data roots: edit activate.sh or the site file)')
        return 1
    ok, rows = envsetup.doctor(cfg, lock, deep=a.deep)
    print('environment check: site %s, lock %s\n' % (sitefile, envsetup.find_lock(a.lock)))
    print('\n'.join(rows))
    return 0 if ok else 1


def cmd_bundle(a):
    """Pack what a replay run needs elsewhere: config, recorded DB results, seeds, copied inputs."""
    import json
    cfg = _cfg(a)
    run = cfgmod.run_dir(cfg)
    with open(os.path.join(run, 'manifest.json')) as fh:
        man = json.load(fh)
    with tarfile.open(a.out, 'w:gz' if a.out.endswith('gz') else 'w') as tar:
        for rel in ('config.yaml', 'manifest.json', 'plans.json', 'dbcache', os.path.join('db', 'seed')):
            p = os.path.join(run, rel)
            if os.path.exists(p):
                tar.add(p, arcname=os.path.join(cfg['name'], rel))
        for e in man['entries']:
            d = e.get('dest')
            if d and os.path.isfile(d):
                tar.add(d, arcname=os.path.join(cfg['name'], os.path.relpath(d, run)))
    print(a.out)


def main(argv=None):
    p = argparse.ArgumentParser(prog='apvalidate', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest='cmd')

    def common(x, stage=False):
        x.add_argument('config', help='run configuration YAML')
        x.add_argument('--set', action='append', metavar='KEY=VALUE', help='override a config value')
        if stage:
            x.add_argument('--stage', action='append', help='run only these stages (repeatable)')
            x.add_argument('--force', action='store_true', help='remove caches in the test tree and clobber')
        return x

    x = common(sp.add_parser('setup', help='build the sandbox tree, manifest and private DB'))
    x.add_argument('--dry-run', action='store_true')
    x.set_defaults(func=cmd_setup)
    common(sp.add_parser('run', help='run stages in the sandbox'), True).set_defaults(func=cmd_run)
    common(sp.add_parser('compare', help='compare products with the reference')).set_defaults(func=cmd_compare)
    common(sp.add_parser('report', help='write report.md/html')).set_defaults(func=cmd_report)
    x = common(sp.add_parser('all', help='setup + run + compare + report'), True)
    x.add_argument('--skip-setup', action='store_true')
    x.set_defaults(func=cmd_all)
    x = common(sp.add_parser('db', help='private DB control'))
    x.add_argument('action', choices=['start', 'stop', 'status', 'dump', 'psql'])
    x.set_defaults(func=cmd_db)
    x = sp.add_parser('diff', help='compare two trees ad hoc')
    x.add_argument('ref')
    x.add_argument('test')
    x.add_argument('globs', nargs='+', help='globs relative to both roots')
    x.add_argument('--known', action='append')
    x.add_argument('--workers', type=int, default=4)
    x.add_argument('--out', help='write OUT.md and OUT.json')
    x.set_defaults(func=cmd_diff)
    x = common(sp.add_parser('submit', help='run as one Slurm job (policy-checked)'), True)
    x.add_argument('--subcommand', choices=['all', 'run', 'setup', 'compare'], default='all')
    x.add_argument('--dry-run', action='store_true')
    x.set_defaults(func=cmd_submit)
    x = sp.add_parser('suite', help='run a test suite (cases with expected results) and report')
    x.add_argument('action', choices=['list', 'run', 'report', 'baseline'])
    x.add_argument('suite', nargs='?', default=None, help='suite directory or packaged name (default night61381-apo)')
    x.add_argument('--tag', action='append', help='only cases with this tag (repeatable: any)')
    x.add_argument('--exclude-tag', action='append', help='skip cases with this tag')
    x.add_argument('--case', action='append', help='only this case id (repeatable)')
    x.add_argument('--backend', choices=['local', 'slurm'], help='run: in this process, or one Slurm array')
    x.add_argument('--set', action='append', metavar='KEY=VALUE', help='override a value in every case config')
    x.add_argument('--dry-run', action='store_true', help='run --backend slurm: print the job scripts only')
    x.add_argument('--write', action='store_true', help='baseline: also rewrite the expect blocks of the case files')
    x.add_argument('--site', help='run every case with this site file (default: $APVAL_SITE, else the suite\'s)')
    x.set_defaults(func=cmd_suite)
    x = sp.add_parser('env', help='software environment: capture (lock file), install (new machine), doctor (check)')
    x.add_argument('action', choices=['capture', 'install', 'doctor'])
    x.add_argument('--lock', default='utah-daily', help='lock file (path or packaged name; default utah-daily)')
    x.add_argument('--name', default='utah-daily', help='capture: lock name')
    x.add_argument('--out', help='capture: write the lock here (default: the packaged environments/ dir)')
    x.add_argument('--code', help='capture: checkout to scan; install: use this checkout instead of cloning')
    x.add_argument('--code-ref', help='install: apogee_drp branch/tag/commit to clone (default: the lock\'s commit)')
    x.add_argument('--prefix', help='install: directory for env/, src/, activate.sh, site.yaml')
    x.add_argument('--conda', help='install: conda/mamba/micromamba executable (default: found on PATH, else bootstrapped)')
    x.add_argument('--no-bootstrap', action='store_true', help='install: never download micromamba')
    x.add_argument('--loose', action='store_true', help='install: latest versions instead of the lock\'s')
    for k, h in (('reference', 'read-only APOGEE_REDUX reference tree'), ('raw-apo', 'APO raw data'),
                 ('raw-lco', 'LCO raw data'), ('sdsscore', 'SDSSCORE_DIR'), ('platelist', 'PLATELIST_DIR'),
                 ('sas-base', 'SAS_BASE_DIR (root of a SAS mirror, for sdss_access paths)')):
        x.add_argument('--' + k, help='install: ' + h)
    x.add_argument('--db-mode', choices=['private', 'replay', 'stub'], help='install: site db.mode')
    x.add_argument('--workers', type=int, help='install: local parallel tasks')
    x.add_argument('--slurm-account')
    x.add_argument('--slurm-partition')
    x.add_argument('--slurm-qos')
    x.add_argument('--site', default=None, help='doctor: site file (default: $APVAL_SITE or utah)')
    x.add_argument('--deep', action='store_true', help='doctor/install: also start a throwaway Postgres')
    x.set_defaults(func=cmd_env)
    x = common(sp.add_parser('bundle', help='pack a replay bundle'))
    x.add_argument('out')
    x.set_defaults(func=cmd_bundle)
    a = p.parse_args(argv)
    if not getattr(a, 'func', None):
        p.print_help()
        return 2
    try:
        return a.func(a) or 0
    except (cfgmod.ConfigError,) as e:
        print('apvalidate: config error: %s' % e, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())

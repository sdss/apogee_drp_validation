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
    """Submit `apvalidate all` (or the given subcommand) as one Slurm job under the configured policy."""
    cfg = _cfg(a)
    s = cfg['exec']['slurm']
    cfgmod.check_slurm_policy(s, nodes=s.get('nodes', 1))
    run = cfgmod.run_dir(cfg)
    os.makedirs(os.path.join(run, 'logs'), exist_ok=True)
    sub = a.subcommand or 'all'
    over = ' '.join('--set %s' % shlex.quote(o) for o in (a.set or []) + ['exec.backend=slurm'])
    exe = os.path.abspath(sys.argv[0]) if os.path.basename(sys.argv[0]) == 'apvalidate' else 'apvalidate'
    stage = ' '.join('--stage %s' % x for x in (a.stage or []))
    lines = ['#!/bin/bash',
             '#SBATCH --account=%s' % s['account'], '#SBATCH --partition=%s' % s['partition'],
             '#SBATCH --qos=%s' % s['qos'], '#SBATCH --nodes=%d' % int(s.get('nodes', 1)),
             '#SBATCH --ntasks=%d' % int(s.get('ntasks', 8)), '#SBATCH --mem=%s' % s.get('mem', '48G'),
             '#SBATCH --time=%s' % s.get('walltime', '24:00:00'), '#SBATCH --job-name=apval-%s' % cfg['name'][:20],
             '#SBATCH --output=%s' % os.path.join(run, 'logs', 'slurm-%j.out')]
    lines += list(cfg['site'].get('batch_setup') or [])
    lines += ['export PYTHONPATH=%s:${PYTHONPATH:-}' % shlex.quote(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))]
    lines += ['%s %s %s %s %s%s' % (exe, sub, shlex.quote(os.path.abspath(a.config)), over, stage,
                                    ' --force' if a.force else '')]
    path = os.path.join(run, 'submit_%s.sbatch' % time.strftime('%Y%m%d%H%M%S'))
    with open(path, 'w') as fh:
        fh.write('\n'.join(lines) + '\n')
    print(path)
    if a.dry_run:
        print(open(path).read())
        return 0
    p = subprocess.run(['sbatch', path], stdout=subprocess.PIPE, universal_newlines=True)
    print(p.stdout.strip())
    return p.returncode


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

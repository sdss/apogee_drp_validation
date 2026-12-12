"""Test suites: a fixed set of cases (one stage or calibration product each) with expected results.

A suite is a directory::

    suite.yaml           name, root, defaults merged under every case, Slurm settings
    cases/*.yaml         one case each: id, title, tags, stages, selection, expect

``apvalidate suite run`` turns each case into an ordinary run config (``ROOT/configs/<id>.yaml``),
runs it (``ROOT/runs/<id>``) locally or as one throttled Slurm array, then evaluates every run
against its case's ``expect`` block and writes ``ROOT/suite_report.md`` / ``.html``.

``expect`` (all keys optional)::

    expect:
      tasks: ok                  # 'ok' (default) or 'failed' (the case documents a crash)
      min_pairs: 6               # at least this many product files compared (default 1)
      missing: [rel/path.fits]   # reference products the run may legitimately not produce
      failures:                  # FAIL checks that are expected (open bugs, accepted limitations)
        - id: dither-combine-placeholders
          product: "apPlate-*"   # same matching rules as known_differences.yaml
          ext: ERROR
          check: placeholder_unmasked_extra
          bound: {max: 9000}     # beyond this it counts as a new failure
          reason: dither combination drops BADPIX where it sets the 1e10 placeholder error
          issue: sdss/apogee_drp#NNN

Outcome of a case:

* PASS    everything as expected and no expected failure declared;
* XFAIL   every failing check is an expected failure (each within its bound);
* XPASS   as XFAIL, but some declared expected failures did not occur: update the expectations;
* FAIL    something unexpected: a new failing check, a bound exceeded, a missing product, a task
          status other than expected, or safety not OK;
* ERROR   the run did not complete (no stages.json / compare.json);
* NOT RUN no run directory.

Expected failures are different from known differences: a known difference is an intended,
permanent Python/IDL difference (reported KNOWN, never a FAIL); an expected failure is a real
problem that is tracked, so the suite stays green until it changes, in either direction.
"""
import glob
import json
import os
import re
import shutil
import time

import yaml

from . import config as cfgmod
from .known import KnownDifferences

DATADIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
SUITES_DIR = os.path.join(DATADIR, 'suites')
DEFAULT_SUITE = 'night61381-apo'
CASE_META = ('id', 'title', 'tags', 'expect', 'notes', 'order')
OK_OUTCOMES = ('PASS', 'XFAIL', 'XPASS')


class SuiteError(Exception):
    pass


def find_suite(name=None):
    """A suite directory: a path, or the name of a packaged suite."""
    name = name or DEFAULT_SUITE
    if os.path.isdir(name):
        return os.path.abspath(name)
    if os.path.isfile(name) and os.path.basename(name) == 'suite.yaml':
        return os.path.dirname(os.path.abspath(name))
    d = os.path.join(SUITES_DIR, name)
    if os.path.isdir(d):
        return d
    have = sorted(os.listdir(SUITES_DIR)) if os.path.isdir(SUITES_DIR) else []
    raise SuiteError('no suite %r (packaged suites: %s)' % (name, ', '.join(have) or 'none'))


class Suite(object):

    def __init__(self, path=None, env=None, site=None):
        self.dir = find_suite(path)
        with open(os.path.join(self.dir, 'suite.yaml')) as fh:
            self.meta = yaml.safe_load(fh) or {}
        self.name = self.meta.get('name') or os.path.basename(self.dir)
        self.root = os.path.abspath(cfgmod.expand(self.meta.get('root') or '${HOME}/apval/suite-%s' % self.name, env))
        self.defaults = self.meta.get('defaults') or {}
        site = site or (env if env is not None else os.environ).get('APVAL_SITE')
        if site:                                     # run every case on another site (e.g. env install's site.yaml)
            site = os.path.expanduser(site)
            self.defaults = dict(self.defaults, site=os.path.abspath(site) if os.path.exists(site) else site)
        self.cases = []
        self.case_files = {}
        for f in sorted(glob.glob(os.path.join(self.dir, 'cases', '*.yaml'))):
            with open(f) as fh:
                c = yaml.safe_load(fh) or {}
            if 'id' not in c:
                raise SuiteError('case without an id: %s' % f)
            if c['id'] in self.case_files:
                raise SuiteError('duplicate case id %s (%s, %s)' % (c['id'], self.case_files[c['id']], f))
            if not re.fullmatch(r'[A-Za-z0-9_.+-]+', str(c['id'])):
                raise SuiteError('case id may only use letters, digits and _.+-: %s' % c['id'])
            c.setdefault('tags', [])
            c.setdefault('expect', {})
            self.cases.append(c)
            self.case_files[c['id']] = f
        self.cases.sort(key=lambda c: (c.get('order', 100), c['id']))

    # ----------------------------------------------------------------- selection
    def select(self, tags=None, ids=None, exclude_tags=None):
        out = []
        for c in self.cases:
            if ids and c['id'] not in ids:
                continue
            if tags and not set(tags) & set(c['tags']):
                continue
            if exclude_tags and set(exclude_tags) & set(c['tags']):
                continue
            out.append(c)
        if ids:
            unknown = set(ids) - {c['id'] for c in self.cases}
            if unknown:
                raise SuiteError('unknown case id(s): %s' % ', '.join(sorted(unknown)))
        return out

    # ----------------------------------------------------------------- configs
    def case_config(self, case):
        """The run config (unexpanded) for one case."""
        body = {k: v for k, v in case.items() if k not in CASE_META}
        cfg = cfgmod.merge(json.loads(json.dumps(self.defaults)), body)
        cfg['name'] = case['id']
        cfg['root'] = os.path.join(self.root, 'runs')
        return cfg

    def config_path(self, case):
        return os.path.join(self.root, 'configs', '%s.yaml' % case['id'])

    def run_dir(self, case):
        return os.path.join(self.root, 'runs', case['id'])

    def write_configs(self, cases):
        os.makedirs(os.path.join(self.root, 'configs'), exist_ok=True)
        paths = []
        for c in cases:
            p = self.config_path(c)
            with open(p, 'w') as fh:
                fh.write('# generated by apvalidate suite from %s; edit the case file instead\n'
                         % self.case_files[c['id']])
                yaml.safe_dump(self.case_config(c), fh, sort_keys=False, default_flow_style=False)
            paths.append(p)
        return paths


# --------------------------------------------------------------------------- running

def _harness_run(path):
    return os.path.isfile(os.path.join(path, 'config.yaml')) or os.path.isfile(os.path.join(path, 'guard.json'))


def retire_run(suite, case, log=print):
    """Move an earlier run of the case to <id>.prev (removing an older .prev), inside the suite root only."""
    run = suite.run_dir(case)
    if not os.path.exists(run):
        return None
    runs = os.path.realpath(os.path.join(suite.root, 'runs')) + os.sep
    if not os.path.realpath(run).startswith(runs) or not _harness_run(run):
        raise SuiteError('refusing to move %s: not an apvalidate run under %s' % (run, runs))
    prev = run + '.prev'
    if os.path.exists(prev):
        if not _harness_run(prev):
            raise SuiteError('refusing to remove %s: not an apvalidate run' % prev)
        shutil.rmtree(prev)
    os.rename(run, prev)
    log('previous run of %s kept as %s' % (case['id'], prev))
    return prev


def run_local(suite, cases, overrides=None, log=print):
    """Run the cases one after another in this process."""
    from . import report, runner
    paths = suite.write_configs(cases)
    for c, p in zip(cases, paths):
        log('=== case %s' % c['id'])
        t0 = time.time()
        try:
            retire_run(suite, c, log=log)
            cfg = cfgmod.load(p, list(overrides or []))
            runner.setup(cfg, log=log)
            runner.run_stages(cfg, log=log)
            if cfg['compare'].get('enabled', True):
                runner.compare(cfg, log=log)
            report.build(cfg)
        except Exception as e:                       # one broken case must not stop the suite
            import traceback
            os.makedirs(suite.run_dir(c), exist_ok=True)
            with open(os.path.join(suite.run_dir(c), 'suite_error.txt'), 'w') as fh:
                fh.write(traceback.format_exc())
            log('case %s: %s: %s' % (c['id'], type(e).__name__, e))
        log('case %s done in %.1f min' % (c['id'], (time.time() - t0) / 60))
    return write_report(suite, cases)


def submit(suite, cases, overrides=None, dry_run=False, log=print):
    """One Slurm array (throttled to the node cap) for the cases + a report job after it."""
    import shlex
    from . import batch
    paths = suite.write_configs(cases)
    cfg0 = cfgmod.load(paths[0], list(overrides or []))
    s = dict(cfg0['exec']['slurm'])
    s.update(suite.meta.get('slurm') or {})
    nodes = int(s.get('nodes', 1))
    par = int(suite.meta.get('max_parallel', 4))
    par = max(1, min(par, int(s.get('max_nodes', 4)) // max(nodes, 1)))   # never more than max_nodes at once
    logs = os.path.join(suite.root, 'logs')
    os.makedirs(logs, exist_ok=True)
    if not dry_run:
        for c in cases:
            retire_run(suite, c, log=log)
    over = ' '.join('--set %s' % shlex.quote(o) for o in list(overrides or []) + ['exec.backend=slurm'])
    exe = batch.apvalidate_exe()
    ts = time.strftime('%Y%m%d%H%M%S')
    lines = batch.header(cfg0, 'apval-suite-%s' % suite.name, os.path.join(logs, 'case_%A_%a.out'),
                         array='0-%d%%%d' % (len(cases) - 1, par), slurm=s)
    lines += ['CFGS=(%s)' % ' '.join(shlex.quote(p) for p in paths),
              'CFG=${CFGS[$SLURM_ARRAY_TASK_ID]}',
              'echo "case config: $CFG"',
              '%s all "$CFG" %s' % (exe, over)]
    arr = batch.write(os.path.join(suite.root, 'suite_%s.sbatch' % ts), lines)
    rs = {'ntasks': 1, 'mem': '8G', 'walltime': '02:00:00', 'nodes': 1}
    rlines = batch.header(cfg0, 'apval-suite-report', os.path.join(logs, 'report_%j.out'), slurm=rs)
    rlines += ['%s suite report %s %s' % (exe, shlex.quote(suite.dir),
                                          ' '.join('--case %s' % c['id'] for c in cases))]
    rep = batch.write(os.path.join(suite.root, 'suite_%s_report.sbatch' % ts), rlines)
    info = {'time': ts, 'array_script': arr, 'report_script': rep, 'parallel': par,
            'cases': [{'index': i, 'id': c['id'], 'config': p} for i, (c, p) in enumerate(zip(cases, paths))]}
    if dry_run:
        log(open(arr).read())
        log(open(rep).read())
        return info
    info['array_job'] = batch.sbatch(arr)
    info['report_job'] = batch.sbatch(rep, dependency='afterany:%s' % info['array_job'])
    with open(os.path.join(suite.root, 'submitted_%s.json' % ts), 'w') as fh:
        json.dump(info, fh, indent=1)
    log('submitted array job %s (%d cases, at most %d at a time) and report job %s' % (
        info['array_job'], len(cases), par, info['report_job']))
    log('suite report will be %s' % os.path.join(suite.root, 'suite_report.md'))
    return info


# --------------------------------------------------------------------------- evaluation

def _load(path):
    if os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    return None


def _num(v):
    try:
        return abs(float(v))
    except (TypeError, ValueError):
        return None


def failing_checks(cmp):
    """Every FAIL check of a compare.json, flattened (product checks, file errors, DB checks)."""
    out = []
    for r in cmp.get('results', []):
        for ch in r.get('checks', []):
            if ch.get('verdict') == 'FAIL':
                out.append(dict(ch, file=r['file'], product=r.get('product', 'other')))
    for ch in (cmp.get('db_checks') or {}).get('checks', []):
        if ch.get('verdict') == 'FAIL':
            out.append(dict(ch, product='db.star'))
    if (cmp.get('db_checks') or {}).get('error'):
        out.append({'ext': 'db.star', 'check': 'db_compare_error', 'value': cmp['db_checks']['error'],
                    'file': 'db', 'product': 'db.star'})
    return out


def evaluate(suite, case):
    """Compare one case's run with its expectations."""
    from . import report
    run = suite.run_dir(case)
    exp = case.get('expect') or {}
    res = {'id': case['id'], 'title': case.get('title', ''), 'tags': case['tags'],
           'stages': case.get('stages', []), 'run': run, 'unexpected': [], 'xfail': {}, 'stale': [],
           'outcome': 'NOT RUN'}
    if not os.path.isdir(run):
        return res
    err = os.path.join(run, 'suite_error.txt')
    stages = _load(os.path.join(run, 'stages.json'))
    cmp = _load(os.path.join(run, 'compare.json'))
    res['report'] = os.path.join(run, 'report.md') if os.path.exists(os.path.join(run, 'report.md')) else None
    if not stages or not stages.get('runs'):
        res['outcome'] = 'ERROR'
        res['error'] = open(err).read()[-1500:] if os.path.exists(err) else 'no stages.json (setup or run failed)'
        return res
    last = stages['runs'][-1]
    res['wall_min'] = round(sum(t.get('wall', 0) for t in last['tasks']) / 60.0, 1)
    bad = [t for t in last['tasks'] if t['status'] != 'ok']
    res['tasks'] = 'all %d ok' % len(last['tasks']) if not bad else '%d of %d not ok (%s)' % (
        len(bad), len(last['tasks']), ', '.join('%s %s' % (t.get('unit', t.get('name')), t['status']) for t in bad))
    want = exp.get('tasks', 'ok')
    if (want == 'ok') != (not bad):
        res['unexpected'].append({'kind': 'task', 'note': 'tasks: expected %s, got %s' % (want, res['tasks'])})
    _, sstatus = report.safety_section(run, stages)
    res['safety'] = sstatus
    if sstatus not in ('OK', 'WARN'):          # WARN: production changed by others during the run (reported)
        res['unexpected'].append({'kind': 'safety', 'note': 'safety status %s' % sstatus})
    if exp.get('compare', True):
        if not cmp:
            res['outcome'] = 'ERROR'
            res['error'] = 'no compare.json'
            return res
        res['n_pairs'] = cmp.get('n_pairs', 0)
        res['counts'] = cmp.get('counts', {})
        if res['n_pairs'] < int(exp.get('min_pairs', 1)):
            res['unexpected'].append({'kind': 'coverage', 'note': '%d product files compared, expected >= %s' % (
                res['n_pairs'], exp.get('min_pairs', 1))})
        allowed = exp.get('missing') or []
        for rel in cmp.get('missing_in_test', []):
            if not any(rel == a or glob_match(rel, a) for a in allowed):
                res['unexpected'].append({'kind': 'missing', 'file': rel, 'note': 'reference product not produced'})
        entries = [dict(e) for e in exp.get('failures') or []]
        for e in entries:
            e.setdefault('reason', '(no reason given)')
        xf = KnownDifferences(entries)
        hits = {e['id']: 0 for e in entries}
        for ch in failing_checks(cmp):
            m = xf.match(ch['file'], ch.get('ext'), ch.get('check'), ch.get('column'), ch.get('card'), ch.get('value'))
            if m and m[1]:
                hits[m[0]] += 1
                continue
            rec = {'kind': 'check', 'product': ch['product'], 'file': ch['file'], 'ext': ch.get('ext'),
                   'check': ch.get('check'), 'column': ch.get('column'), 'card': ch.get('card'),
                   'value': ch.get('value'), 'limit': ch.get('limit')}
            if m:
                rec['note'] = 'beyond the bound of expected failure %s' % m[0]
            res['unexpected'].append(rec)
        res['xfail'] = {k: v for k, v in hits.items() if v}
        res['stale'] = [k for k, v in hits.items() if not v]
    if want != 'ok':                              # a declared task failure is an expected failure too
        if bad:
            res['xfail']['tasks'] = len(bad)
        else:
            res['stale'].append('tasks')
    if res['unexpected']:
        res['outcome'] = 'FAIL'
    elif res['stale']:
        res['outcome'] = 'XPASS'
    elif res['xfail']:
        res['outcome'] = 'XFAIL'
    else:
        res['outcome'] = 'PASS'
    return res


def glob_match(rel, pat):
    import fnmatch
    return fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(os.path.basename(rel), pat)


# --------------------------------------------------------------------------- report

def _code_of(results):
    for r in results:
        p = _load(os.path.join(r['run'], 'stages.json'))
        if p and p.get('runs'):
            prov = p['runs'][-1].get('provenance') or {}
            code = prov.get('code') or {}
            if code:
                return '`%s` %s (%s)%s' % (code.get('path', ''), (code.get('commit') or '')[:12], code.get('branch', ''),
                                           ' **dirty**' if code.get('dirty_files') else '')
    return 'unknown'


def _short(rec):
    if rec['kind'] != 'check':
        return '%s: %s%s' % (rec['kind'], rec.get('note', ''), (' `%s`' % rec['file']) if rec.get('file') else '')
    what = rec.get('check', '')
    if rec.get('column'):
        what += ':' + rec['column']
    if rec.get('card'):
        what += ':' + rec['card']
    v = rec.get('value')
    v = ('%.3g' % v) if isinstance(v, float) else v
    return '`%s` %s %s = %s (limit %s)%s' % (os.path.basename(rec['file']), rec.get('ext'), what, v, rec.get('limit'),
                                            (' — ' + rec['note']) if rec.get('note') else '')


def write_report(suite, cases):
    from .report import to_html
    results = [evaluate(suite, c) for c in cases]
    counts = {}
    for r in results:
        counts[r['outcome']] = counts.get(r['outcome'], 0) + 1
    ok = all(r['outcome'] in OK_OUTCOMES for r in results)
    md = ['# apvalidate suite: %s' % suite.name, '',
          suite.meta.get('description', '').strip(), '',
          '| | |', '|---|---|',
          '| **Suite** | **%s** |' % ('OK' if ok else 'FAIL'),
          '| Outcomes | %s |' % ', '.join('%s %d' % kv for kv in sorted(counts.items())),
          '| Code under test | %s |' % _code_of(results),
          '| Generated | %s |' % time.strftime('%Y-%m-%d %H:%M %Z'),
          '| Suite definition | `%s` |' % suite.dir,
          '| Runs | `%s` |' % os.path.join(suite.root, 'runs'), '',
          'PASS: as expected. XFAIL: fails only in the declared ways. XPASS: a declared failure no longer '
          'happens (update the case). FAIL: something unexpected. ERROR: the run did not complete.', '',
          '| case | stages | tags | outcome | unexpected | expected failures seen | not seen | tasks | safety | files compared | task time (min) |',
          '|---|---|---|---|---|---|---|---|---|---|---|']
    for r in results:
        md.append('| %s | %s | %s | **%s** | %d | %s | %s | %s | %s | %s | %s |' % (
            r['id'], ', '.join(r['stages']), ', '.join(r['tags']), r['outcome'], len(r['unexpected']),
            ', '.join('%s (%d)' % kv for kv in sorted(r['xfail'].items())) or '–', ', '.join(r['stale']) or '–',
            r.get('tasks', '–'), r.get('safety', '–'), r.get('n_pairs', '–'), r.get('wall_min', '–')))
    for r in results:
        if r['outcome'] in ('PASS', 'XFAIL', 'NOT RUN'):
            continue
        md += ['', '## %s: %s' % (r['id'], r['outcome']), '', r['title'], '']
        if r.get('report'):
            md.append('Run report: `%s`' % r['report'])
            md.append('')
        if r.get('error'):
            md += ['```', r['error'], '```']
        if r['unexpected']:
            md.append('Unexpected (%d; first 25):' % len(r['unexpected']))
            md.append('')
            md += ['- ' + _short(u) for u in r['unexpected'][:25]]
        if r['stale']:
            md += ['', 'Declared expected failures that did not occur (fixed? remove or update them): %s'
                   % ', '.join(r['stale'])]
    text = '\n'.join(md) + '\n'
    os.makedirs(suite.root, exist_ok=True)
    with open(os.path.join(suite.root, 'suite_report.md'), 'w') as fh:
        fh.write(text)
    with open(os.path.join(suite.root, 'suite_report.html'), 'w') as fh:
        fh.write(to_html(text, 'apvalidate suite: %s' % suite.name))
    with open(os.path.join(suite.root, 'suite_results.json'), 'w') as fh:
        json.dump(results, fh, indent=1, default=str)
    return {'ok': ok, 'counts': counts, 'results': results, 'path': os.path.join(suite.root, 'suite_report.md')}


# --------------------------------------------------------------------------- baseline

def _sig_up(x):
    """Round up to 2 significant figures (a bound a little above the observed value)."""
    import math
    if x <= 0:
        return 0.0
    e = math.floor(math.log10(x)) - 1
    return math.ceil(x / 10 ** e) * 10 ** e


def _slug(s):
    return re.sub(r'[^A-Za-z0-9]+', '-', str(s)).strip('-').lower()


def observed_expect(suite, case, previous=None):
    """An expect block describing what the case's run actually did (for review, then commit)."""
    run = suite.run_dir(case)
    stages = _load(os.path.join(run, 'stages.json'))
    cmp = _load(os.path.join(run, 'compare.json'))
    if not stages or not stages.get('runs'):
        raise SuiteError('%s: no completed run in %s' % (case['id'], run))
    prev = {e['id']: e for e in (previous or {}).get('failures') or []}
    last = stages['runs'][-1]
    out = {'tasks': 'ok' if all(t['status'] == 'ok' for t in last['tasks']) else 'failed'}
    if out['tasks'] != 'ok':
        old = str((previous or {}).get('tasks_reason') or '')
        out['tasks_reason'] = old if old and not old.startswith('TODO') else \
            'TODO explain the task failure (baseline %s)' % time.strftime('%Y-%m-%d')
    if not cmp:
        out['compare'] = False
        return out
    out['min_pairs'] = int(cmp.get('n_pairs', 0))
    if cmp.get('missing_in_test'):
        out['missing'] = list(cmp['missing_in_test'])
    groups = {}
    for ch in failing_checks(cmp):
        key = (ch['product'], str(ch.get('ext')), ch.get('check'), ch.get('column'), ch.get('card'))
        g = groups.setdefault(key, {'files': set(), 'max': None, 'numeric': True})
        g['files'].add(os.path.basename(ch['file']))
        v = _num(ch.get('value'))
        if v is None:
            g['numeric'] = False
        else:
            g['max'] = v if g['max'] is None else max(g['max'], v)
    stamp = time.strftime('%Y-%m-%d')
    fails = []
    for (prod, ext, check, col, card), g in sorted(groups.items(), key=lambda kv: [str(x) for x in kv[0]]):
        fid = _slug('-'.join(str(x) for x in (prod, ext, check, col, card) if x))
        files = sorted(g['files'])
        e = {'id': fid}
        e['product'] = ('%s-*' % prod) if prod not in ('other', 'db.star') and all(
            f.startswith(prod + '-') for f in files) else (files if len(files) > 1 else files[0])
        e['ext'] = ext
        e['check'] = check
        if col:
            e['column'] = col
        if card:
            e['card'] = card
        if g['numeric'] and g['max'] is not None:
            e['bound'] = {'max': float('%.6g' % _sig_up(g['max'] * 1.25))}
        old = prev.get(fid)
        if old and old.get('reason') and not str(old['reason']).startswith('TODO'):
            e['reason'] = old['reason']
            if old.get('issue'):
                e['issue'] = old['issue']
        else:
            e['reason'] = 'TODO explain (baseline %s: %d file(s), max %s)' % (
                stamp, len(files), ('%.4g' % g['max']) if g['max'] is not None else 'n/a')
        fails.append(e)
    if fails:
        out['failures'] = fails
    return out


def write_case_expect(path, expect):
    """Replace the case file's top-level ``expect:`` block with a new one at the end of the file.

    The rest of the file (other keys, comments) is kept as written.
    """
    with open(path) as fh:
        lines = fh.read().splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(r'^expect\s*:', l)), None)
    if start is not None:
        end = next((j for j in range(start + 1, len(lines))
                    if lines[j] and not lines[j].startswith((' ', '#', '-'))), len(lines))
        lines = lines[:start] + lines[end:]
    while lines and not lines[-1].strip():
        lines.pop()
    block = yaml.safe_dump({'expect': expect}, sort_keys=False, default_flow_style=False, width=110)
    with open(path, 'w') as fh:
        fh.write('\n'.join(lines) + '\n' + block)


def baseline(suite, cases, write=False, log=print):
    """Write observed expectations to ROOT/baseline/<id>.yaml; with write=True also into the case files."""
    bdir = os.path.join(suite.root, 'baseline')
    os.makedirs(bdir, exist_ok=True)
    done = []
    for c in cases:
        try:
            exp = observed_expect(suite, c, previous=c.get('expect'))
        except SuiteError as e:
            log('skip: %s' % e)
            continue
        p = os.path.join(bdir, '%s.yaml' % c['id'])
        with open(p, 'w') as fh:
            yaml.safe_dump({'expect': exp}, fh, sort_keys=False, default_flow_style=False, width=110)
        if write:
            write_case_expect(suite.case_files[c['id']], exp)
        todo = sum(1 for e in exp.get('failures', []) if str(e.get('reason', '')).startswith('TODO'))
        log('%s: tasks %s, %d expected failure(s) (%d need a reason), %d allowed missing -> %s%s' % (
            c['id'], exp['tasks'], len(exp.get('failures', [])), todo, len(exp.get('missing', [])), p,
            ' and the case file' if write else ''))
        done.append(c['id'])
    return done

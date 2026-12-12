"""Markdown + HTML report of a run."""
import html
import json
import os
import re
import time
from collections import Counter

from . import config as cfgmod


def _load(path, default=None):
    if os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    return default


def _fmt(v, nd=3):
    if v is None:
        return '–'
    if isinstance(v, float):
        if v == 0:
            return '0'
        if abs(v) >= 1e5 or abs(v) < 1e-3:
            return '%.2e' % v
        return ('%.' + str(nd) + 'g') % v
    if isinstance(v, (list, tuple)):
        return ', '.join(_fmt(x, nd) for x in v)
    return str(v)


def _table(header, rows):
    out = ['| ' + ' | '.join(header) + ' |', '|' + '|'.join('---' for _ in header) + '|']
    for r in rows:
        out.append('| ' + ' | '.join(str(x).replace('|', '\\|').replace('\n', ' ') for x in r) + ' |')
    return out


def _count_log(path, field=2):
    c = Counter()
    if os.path.exists(path):
        with open(path, errors='replace') as fh:
            for line in fh:
                parts = line.split(None, field + 1)
                if len(parts) > field:
                    c[parts[field]] += 1
    return c


def _lines(path, kinds, limit=20):
    out = []
    if os.path.exists(path):
        with open(path, errors='replace') as fh:
            for line in fh:
                parts = line.split(None, 3)
                if len(parts) > 2 and parts[2] in kinds:
                    out.append(line.rstrip())
                    if len(out) >= limit:
                        break
    return out


def safety_section(run, stages):
    logs = os.path.join(run, 'logs')
    guard = _count_log(os.path.join(logs, 'guard.log'))
    route = _count_log(os.path.join(logs, 'route.log'))
    email = _count_log(os.path.join(logs, 'email.log'))
    slurm = _count_log(os.path.join(logs, 'slurm.log'))
    last = (stages or {}).get('runs', [])
    pw = [r.get('prodwatch', {}) for r in last]
    changes = [c for p in pw for c in p.get('changes', [])]
    suspect = [c for c in changes if c.get('attribution', 'suspect') == 'suspect']
    other = [c for c in changes if c not in suspect]
    status = 'OK'
    problems = []
    if suspect:
        status = 'FAIL'
        problems.append('%d change(s) to reference/production files or rows that may be this run\'s' % len(suspect))
    if other:
        if status == 'OK':
            status = 'WARN'
        problems.append('%d production director%s changed by other processes during the run (no file this run '
                        'reads or makes)' % (len(other), 'y' if len(other) == 1 else 'ies'))
    if guard.get('DENY'):
        if status == 'WARN':
            status = 'FAIL'                  # something did try to write: don't call outside changes harmless
        problems.append('%d write/command(s) denied by the guard (the pipeline tried; nothing was written)'
                        % guard['DENY'])
    if guard.get('PATCH-FAILED'):
        status = 'FAIL'
        problems.append('a guard patch failed to install')
    if not guard.get('GUARD') and last:
        status = 'FAIL'
        problems.append('no pipeline process logged an active guard')
    real_writes = sum(v for k, v in route.items() if k in ('REAL-WRITE',))
    out = ['## Safety', '']
    out += _table(['check', 'result'], [
        ['production watch', ('**%d changes**' % len(changes)) if changes else
         'no change in %s files / %s directories watched' % (sum(p.get('n_files', 0) for p in pw),
                                                              sum(p.get('n_dirs', 0) for p in pw))],
        ['real DB rows (selection)', '; '.join('before %s, after %s' % (p.get('db_before'), p.get('db_after'))
                                                for p in pw) or '–'],
        ['real-DB connections', '%d, all forced read-only (`default_transaction_read_only=on`)'
         % route.get('CONNECT-REAL-RO', 0)],
        ['DB queries routed', ', '.join('%s %d' % kv for kv in sorted(route.items())) or 'none'],
        ['guard: processes', '%d guarded Python processes; %d IDL (unguarded) processes'
         % (guard.get('GUARD', 0), guard.get('UNGUARDED', 0))],
        ['guard: denied', str(guard.get('DENY', 0))],
        ['guard: writes outside run (allowed)', '%d directories' % guard.get('OUTSIDE', 0)],
        ['email', '%d captured, 0 sent' % email.get('EMAIL', 0)],
        ['Slurm', ', '.join('%s %d' % kv for kv in sorted(slurm.items())) or 'no submissions'],
    ])
    out.append('')
    out.append('**Safety status: %s**%s' % (status, (': ' + '; '.join(problems)) if problems else ''))
    if changes:
        lines = []
        for c in changes[:30]:
            lines.append('%s %s %s: %s -> %s' % (c.get('attribution', 'suspect').upper(), c['kind'], c['path'],
                                                  c['before'], c['after']))
            if c.get('modified') is not None:
                lines.append('    modified during the run: %d file(s)%s' % (
                    c.get('n_modified', 0), (': ' + ', '.join(c['modified'][:8])) if c['modified'] else ''))
            if c.get('matches_run'):
                lines.append('    same name as this run\'s files: ' + ', '.join(c['matches_run'][:8]))
        out += ['', '```'] + lines + ['```']
    den = _lines(os.path.join(logs, 'guard.log'), ('DENY',))
    if den:
        out += ['', 'Denied by the guard (first %d):' % len(den), '', '```'] + den + ['```']
    return out, status


def provenance_section(entry):
    p = (entry or {}).get('provenance') or {}
    if not p:
        return ['## Provenance', '', 'not recorded (no run yet)']
    code, harness, pipe = p.get('code', {}), p.get('harness', {}), p.get('pipeline', {})
    rows = [
        ['code under test', '`%s` %s (%s) "%s"%s' % (code.get('path'), code.get('commit', '')[:12], code.get('branch'),
                                                      code.get('subject', ''),
                                                      ('; **dirty**: %s (diff: `%s`)' % (', '.join(code['dirty_files'][:8]),
                                                                                       code.get('diff_file')))
                                                      if code.get('dirty_files') else '')],
        ['harness', '`%s` %s (%s)%s' % (harness.get('path'), (harness.get('commit') or '')[:12], harness.get('branch'),
                                        '; dirty' if harness.get('dirty_files') else '')],
        ['host', '%s (%s)' % (p.get('host'), p.get('platform'))],
        ['Slurm job', str(p.get('slurm_job'))],
        ['started', p.get('time')],
    ]
    for k in ('python', 'numpy', 'scipy', 'astropy', 'doppler', 'sdssdb', 'apogee_drp'):
        v = pipe.get(k)
        if isinstance(v, dict):
            extra = ''
            if k == 'doppler' and isinstance(v.get('git'), dict) and v['git'].get('commit'):
                extra = ' git %s' % v['git']['commit'][:12]
            rows.append([k, '%s `%s`%s' % (v.get('version') or '', v.get('path') or v.get('error', ''), extra)])
        elif v:
            rows.append([k, str(v)])
    mods = p.get('loaded_modules') or []
    if mods:
        rows.append(['modules', ', '.join(mods)])
    for k, v in (p.get('env') or {}).items():
        rows.append(['$' + k, '`%s`' % v])
    return ['## Provenance', ''] + _table(['item', 'value'], rows)


def inputs_section(run):
    m = _load(os.path.join(run, 'manifest.json'), {})
    if not m:
        return ['## Inputs', '', 'no manifest']
    kinds = Counter()
    size = Counter()
    for e in m.get('entries', []):
        kinds[(e['origin'], e['kind'])] += 1
        size[(e['origin'], e['kind'])] += e.get('size', 0)
    rows = [[o, k, n, '%.2f GB' % (size[(o, k)] / 1e9)] for (o, k), n in sorted(kinds.items())]
    out = ['## Inputs', '', 'Copied from the reference (never linked), or read in place (read-only, protected). '
           'Everything else in the tree was regenerated by this run. Full list: `manifest.json`.', '']
    return out + _table(['origin', 'kind', 'files', 'size'], rows)


def stages_section(stages):
    runs = (stages or {}).get('runs', [])
    if not runs:
        return ['## Stages', '', 'no stage has run']
    out = ['## Stages', '']
    for i, r in enumerate(runs):
        out.append('Run %d: %s, stages %s%s, %.1f min' % (
            i + 1, time.strftime('%Y-%m-%d %H:%M', time.localtime(r['start'])), ', '.join(r['stages']),
            ' (forced)' if r.get('force') else '', (r.get('end', r['start']) - r['start']) / 60.0))
        out.append('')
        rows = []
        for t in r.get('tasks', []):
            rows.append([t['task'], ('**%s**' % t['status']) if t['status'] != 'ok' else 'ok', t['returncode'],
                         '%.1f min' % (t['wall'] / 60.0), '%.1f GB' % (t['maxrss_bytes'] / 1e9), t['tracebacks'],
                         len(t.get('invalidated', [])), '`%s`' % os.path.relpath(t['log'], os.path.dirname(os.path.dirname(t['log'])))])
        out += _table(['task', 'status', 'rc', 'wall', 'peak RSS', 'tracebacks', 'cache files removed', 'log'], rows)
        miss = [(t['task'], t.get('missing_products')) for t in r.get('tasks', []) if t.get('missing_products')]
        for name, mp in miss:
            out.append('')
            out.append('%s: expected products missing: %s' % (name, ', '.join(mp[:5])))
        if r.get('db_rows'):
            out += ['', 'Private DB rows after the run: %s' % r['db_rows']]
        out.append('')
    return out


def _gm(g, key, stat='median'):
    v = g['metrics'].get(key)
    return _fmt(v.get(stat)) if v else '–'


def compare_section(cmp, run):
    if not cmp:
        return ['## Comparison', '', 'not run']
    c = cmp['counts']
    out = ['## Comparison', '',
           'Reference `%s` vs test `%s`: %d file pairs; %s.' % (cmp['reference'], cmp['test'], cmp['n_pairs'],
                                                              ', '.join('%s %d' % kv for kv in c.items() if kv[1])), '']
    if cmp.get('missing_in_test'):
        out += ['**Products in the reference but not made by the test (%d):** %s' % (
            len(cmp['missing_in_test']), ', '.join('`%s`' % os.path.basename(x) for x in cmp['missing_in_test'][:15])), '']
    if cmp.get('test_only'):
        out += ['Only in the test tree (%d): %s' % (len(cmp['test_only']), ', '.join(
            '`%s`' % os.path.basename(x) for x in cmp['test_only'][:10])), '']
    # per product/plate overview
    out += ['### Overview by product', '']
    rows = []
    for g in cmp['groups']:
        flux = [k for k in g['metrics'] if k.endswith('dsig_p99') and k.split()[0] == 'FLUX']
        errk = [k for k in g['metrics'] if k.endswith('err_ratio_p50') and k.split()[0] == 'ERROR']
        mk = [k for k in g['metrics'] if k.endswith(' identical') and k.split()[0] == 'MASK']
        ph_r = g['metrics'].get('ERROR placeholder_unmasked ref', {}).get('sum')
        ph_t = g['metrics'].get('ERROR placeholder_unmasked test', {}).get('sum')
        rows.append([g['product'], g['plate'] or '', g['n_files'], ('**%d**' % g['n_fail']) if g['n_fail'] else 0,
                     g['n_known'],
                     _gm(g, 'FLUX dsig_p50'), _gm(g, flux[0], 'max') if flux else '–',
                     _gm(g, errk[0]) if errk else '–', _gm(g, 'ERROR err_ratio_p99', 'max'),
                     '%s / %s' % (_fmt(ph_r), _fmt(ph_t)) if ph_r is not None else '–',
                     _gm(g, mk[0], 'min') if mk else '–'])
    out += _table(['product', 'plate', 'files', 'FAIL', 'KNOWN', 'flux \\|Δ\\|/σ p50 (median)',
                   'flux \\|Δ\\|/σ p99 (max)', 'err ratio p50 (median)', 'err ratio p99 (max)',
                   'unmasked err≥1e9 ref / test', 'mask identical (min)'], rows)
    # mask bits
    bitrows = []
    for g in cmp['groups']:
        for b in g['bits']:
            if b['ext'] != 'MASK':
                continue
            d = b['test'] - b['ref']
            if d == 0 and b['ref_only'] == 0 and b['test_only'] == 0:
                continue
            bitrows.append([g['product'], g['plate'] or '', b['bit'], b['ref'], b['test'],
                            '%+d (%+.1f%%)' % (d, 100.0 * d / max(b['ref'], 1)), b['ref_only'], b['test_only']])
    if bitrows:
        out += ['', '### Mask bits that differ (pixel counts, summed per group)', '']
        out += _table(['product', 'plate', 'bit', 'ref', 'test', 'test−ref', 'ref only', 'test only'], bitrows)
    # failures
    fails, knowns, infos = [], [], Counter()
    for r in cmp['results']:
        for ch in r.get('checks', []):
            if ch['verdict'] == 'FAIL':
                fails.append((r, ch))
            elif ch['verdict'] == 'KNOWN':
                knowns.append((r, ch))
            elif ch['verdict'] == 'INFO':
                infos[(r.get('product'), ch.get('ext'), ch['check'], ch.get('card') or ch.get('column') or '')] += 1
    out += ['', '### Failures (%d checks)' % len(fails), '']
    if fails:
        bycheck = Counter((r.get('product'), ch['ext'], ch['check'], ch.get('column') or ch.get('card') or '')
                          for r, ch in fails)
        out += _table(['product', 'ext', 'check', 'column/card', 'files failing'],
                      [list(k) + [n] for k, n in bycheck.most_common(60)])
        out += ['', 'Worst instances:', '']
        rows = []
        seen = Counter()
        for r, ch in sorted(fails, key=lambda x: -_num(x[1].get('value'))):
            k = (r.get('product'), ch['ext'], ch['check'], ch.get('column'))
            if seen[k] >= 3:
                continue
            seen[k] += 1
            rows.append([os.path.basename(r['file']), ch['ext'], ch['check'] + (':' + ch['column'] if ch.get('column') else ''),
                         _fmt(ch.get('value')), ch.get('limit', ''), _detail(ch.get('detail')) + (' ' + ch['note'] if ch.get('note') else '')])
            if len(rows) >= 60:
                break
        out += _table(['file', 'ext', 'check', 'value', 'limit', 'detail'], rows)
    errs = [r for r in cmp['results'] if r.get('verdict') == 'ERROR']
    for r in errs[:10]:
        out += ['', 'Comparison error in `%s`: %s' % (r['file'], r.get('error'))]
    out += ['', '### Known differences (%d checks)' % len(knowns), '']
    if knowns:
        byid = Counter(ch.get('known') for r, ch in knowns)
        kd = cmp.get('known', {})
        out += _table(['id', 'checks', 'reason'], [[k, n, (kd.get(k, {}).get('reason') or '').strip()[:200]]
                                                  for k, n in byid.most_common()])
    if infos:
        out += ['', '### Informational differences', '']
        out += _table(['product', 'ext', 'check', 'card/column', 'count'],
                      [list(k) + [n] for k, n in infos.most_common(40)])
    db = cmp.get('db_checks')
    if db:
        out += ['', '### RV summary: private-DB star rows vs real DB (read-only)', '']
        if db.get('error'):
            out.append('error: %s' % db['error'])
        rows = []
        for row in db.get('rows', []):
            vals = row.get('values', {})
            rows.append([row['apogee_id'], row['in_test'], row['in_ref']] +
                        ['%s → %s' % (_fmt(vals[c][0]), _fmt(vals[c][1])) if c in vals else '–'
                         for c in ('nvisits', 'vrad', 'vscatter', 'verr', 'rv_teff', 'rv_logg', 'rv_feh')])
        out += _table(['star', 'test row', 'ref row', 'nvisits', 'vrad', 'vscatter', 'verr', 'rv_teff', 'rv_logg',
                       'rv_feh'], rows)
        out += ['', 'Checks: ' + ', '.join('%s %s %s' % (c['column'] if 'column' in c else c['check'], _fmt(c['value']),
                                                         c['verdict']) for c in db.get('checks', []))]
    return out


def _num(v):
    try:
        return abs(float(v))
    except (TypeError, ValueError):
        return 0.0


def _detail(d):
    if not d:
        return ''
    if isinstance(d, dict):
        return ', '.join('%s=%s' % (k, _fmt(v)) for k, v in list(d.items())[:6])
    return str(d)


def build(cfg):
    run = cfgmod.run_dir(cfg)
    stages = _load(os.path.join(run, 'stages.json'), {'runs': []})
    cmp = _load(os.path.join(run, 'compare.json'))
    last = stages['runs'][-1] if stages['runs'] else None
    safety, sstatus = safety_section(run, stages)
    cstatus = 'not compared'
    if cmp:
        c = cmp['counts']
        cstatus = 'FAIL' if (c.get('FAIL') or c.get('ERROR') or cmp.get('missing_in_test')) else \
            ('PASS (with known differences)' if c.get('KNOWN') else 'PASS')
    tstatus = 'no tasks'
    if last:
        bad = [t for t in last['tasks'] if t['status'] != 'ok']
        tstatus = ('%d of %d tasks not ok' % (len(bad), len(last['tasks']))) if bad else 'all %d tasks ok' % len(last['tasks'])
    sel = cfg['selection']
    md = ['# apvalidate report: %s' % cfg['name'], '',
          'Generated %s. Run directory `%s`.' % (time.strftime('%Y-%m-%d %H:%M %Z'), run), '',
          '| | |', '|---|---|',
          '| **Comparison** | **%s** |' % cstatus,
          '| **Safety** | **%s** |' % sstatus,
          '| Tasks | %s |' % tstatus,
          '| Selection | apred %s, %s, MJD %s; plans: %s; stars: %s; cals: %s |' % (
              sel['apred'], sel['telescope'], sel.get('mjd'), ', '.join(map(str, sel.get('plans') or [])) or '–',
              ', '.join(sel.get('stars') or []) or '–', ', '.join('%s %s' % (c['type'], c['id']) for c in sel.get('cals') or []) or '–'),
          '| Stages | %s |' % ', '.join(cfg.get('stages') or []),
          '| DB mode | %s |' % cfg['db']['mode'],
          '| Backend | %s |' % cfg['exec']['backend'], '']
    md += safety + [''] + provenance_section(last) + [''] + inputs_section(run) + [''] + stages_section(stages) + \
        [''] + compare_section(cmp, run)
    text = '\n'.join(md) + '\n'
    with open(os.path.join(run, 'report.md'), 'w') as fh:
        fh.write(text)
    with open(os.path.join(run, 'report.html'), 'w') as fh:
        fh.write(to_html(text, 'apvalidate: %s' % cfg['name']))
    return os.path.join(run, 'report.md')


# ------------------------------------------------------------------------------ tiny markdown -> html

def _inline(s):
    s = html.escape(s, quote=False)
    s = re.sub(r'`([^`]+)`', r'<code>\1</code>', s)
    s = re.sub(r'\*\*([^*]+)\*\*', r'<b>\1</b>', s)
    return s.replace('\\|', '|')


def to_html(md, title):
    out = []
    lines = md.split('\n')
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith('```'):
            j = i + 1
            block = []
            while j < len(lines) and not lines[j].startswith('```'):
                block.append(html.escape(lines[j]))
                j += 1
            out.append('<pre>%s</pre>' % '\n'.join(block))
            i = j + 1
            continue
        if ln.startswith('|'):
            rows = []
            while i < len(lines) and lines[i].startswith('|'):
                rows.append(lines[i])
                i += 1
            cells = [re.split(r'(?<!\\)\|', r.strip())[1:-1] for r in rows]
            body = [c for k, c in enumerate(cells) if k != 1]
            t = ['<table>']
            for k, c in enumerate(body):
                tag = 'th' if k == 0 else 'td'
                t.append('<tr>' + ''.join('<%s>%s</%s>' % (tag, _inline(x.strip()), tag) for x in c) + '</tr>')
            t.append('</table>')
            out.append('\n'.join(t))
            continue
        m = re.match(r'^(#+) (.*)', ln)
        if m:
            n = len(m.group(1))
            out.append('<h%d>%s</h%d>' % (n, _inline(m.group(2)), n))
        elif ln.strip():
            out.append('<p>%s</p>' % _inline(ln))
        i += 1
    css = ('body{font-family:system-ui,sans-serif;margin:2em;max-width:1400px;color:#222}'
           'table{border-collapse:collapse;margin:.5em 0;font-size:13px}td,th{border:1px solid #ccc;padding:3px 6px;'
           'text-align:left;vertical-align:top}th{background:#f0f0f0}code,pre{background:#f6f6f6;font-size:12px}'
           'pre{padding:.5em;overflow-x:auto}h1{font-size:1.5em}h2{border-bottom:1px solid #ddd;margin-top:1.5em}')
    return ('<!DOCTYPE html><html><head><meta charset="utf-8"><title>%s</title><style>%s</style></head><body>\n%s\n'
            '</body></html>\n' % (html.escape(title), css, '\n'.join(out)))

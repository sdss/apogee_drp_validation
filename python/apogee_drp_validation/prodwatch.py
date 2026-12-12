"""Before/after snapshots of the reference (production) files and real-DB rows a run could touch.

The in-process guard cannot stop a non-Python writer (IDL, cfitsio opening files itself). This watch
detects, after the fact, any change to reference files a run reads or could write, and to the real
apogee_drp rows of the selection. It reads only.
"""
import glob
import json
import os


def watch_paths(ctx, manifest_sources, product_globs):
    ref = ctx.cfg['site']['reference']
    files, dirs = set(), set()
    for s in manifest_sources:
        if s and os.path.isfile(s):
            files.add(s)
            dirs.add(os.path.dirname(s))
    for g in product_globs:
        for f in glob.glob(os.path.join(ref, g)):
            files.add(f)
        d = os.path.dirname(os.path.join(ref, g))
        for dd in glob.glob(d):
            dirs.add(dd)
    a = os.path.join(ref, ctx.apred)
    if ctx.mjd:
        for d in [os.path.join(a, 'exposures', ctx.inst, str(ctx.mjd)), os.path.join(a, 'summary', str(ctx.mjd))] + \
                glob.glob(os.path.join(a, 'visit', ctx.tel, '*', '*', str(ctx.mjd))):
            if os.path.isdir(d):
                dirs.add(d)
    return sorted(files), sorted(dirs)


def snapshot_files(files, dirs):
    out = {'files': {}, 'dirs': {}}
    for f in files:
        try:
            st = os.stat(f)
            out['files'][f] = [st.st_size, st.st_mtime]
        except OSError:
            out['files'][f] = None
    for d in dirs:
        try:
            st = os.stat(d)
            out['dirs'][d] = [st.st_mtime, len(os.listdir(d))]
        except OSError:
            out['dirs'][d] = None
    return out


def snapshot_db(cfg, ctx):
    """Row counts / max(pk) of the real apogee_drp tables for the selection. Read-only."""
    from . import db as dbmod
    sel = cfg['selection']
    q = {}
    if ctx.mjd:
        q['visit'] = ("select count(*), max(pk) from apogee_drp.visit where mjd=%s and telescope=%s",
                      [int(ctx.mjd), ctx.tel])
        q['exposure'] = ("select count(*), max(pk) from apogee_drp.exposure where mjd=%s and observatory=%s",
                         [int(ctx.mjd), ctx.obs])
        q['daily_status'] = ("select count(*), max(pk) from apogee_drp.daily_status where mjd=%s and telescope=%s",
                             [int(ctx.mjd), ctx.tel])
    if ctx.stars:
        q['star'] = ("select count(*), max(pk) from apogee_drp.star where apogee_id = any(%s) and apred_vers=%s",
                     [list(ctx.stars), sel['apred']])
        q['rv_visit'] = ("select count(*), max(pk) from apogee_drp.rv_visit where apogee_id = any(%s) and "
                         "apred_vers=%s", [list(ctx.stars), sel['apred']])
    out = {}
    if cfg['db']['mode'] != 'private' or not q:
        return {'skipped': 'no real-DB access in db.mode=%s' % cfg['db']['mode'] if q else 'nothing selected'}
    try:
        conn = dbmod.real_connect(cfg)
    except Exception as e:
        return {'error': 'cannot connect read-only to the real DB: %s' % e}
    try:
        for name, (sql, params) in q.items():
            try:
                cur = conn.cursor()
                cur.execute(sql, params)
                out[name] = [None if x is None else int(x) for x in cur.fetchone()]
            except Exception as e:
                conn.rollback()
                out[name] = 'error: %s' % str(e).strip()[:200]
    finally:
        conn.close()
    return out


def diff(before, after):
    changes = []
    for f, b in before['files']['files'].items():
        a = after['files']['files'].get(f)
        if a != b:
            changes.append({'path': f, 'before': b, 'after': a, 'kind': 'file'})
    for d, b in before['files']['dirs'].items():
        a = after['files']['dirs'].get(d)
        if a != b:
            changes.append({'path': d, 'before': b, 'after': a, 'kind': 'dir'})
    dbb, dba = before.get('db', {}), after.get('db', {})
    for t in sorted(set(dbb) | set(dba)):
        if isinstance(dbb.get(t), list) and dbb.get(t) != dba.get(t):
            changes.append({'path': 'apogee_drp.%s' % t, 'before': dbb.get(t), 'after': dba.get(t), 'kind': 'db'})
    return changes


def attribute(changes, t_start, t_end, run_names=(), run_globs=(), slack=120):
    """Say, for each change, whether it can be this run's doing.

    A changed directory is opened up: the files in it modified during the run (``modified``). The change is
    ``external`` when none of them has the name of a file this run read or created or matches one of its
    product patterns (production's own processing of other data during a long run), ``touched`` when no
    file in it was modified at all (an entry created and removed again, e.g. a lock file), and ``suspect``
    otherwise. Changes to watched files the run reads and to the selection's DB rows stay ``suspect``.
    """
    import fnmatch
    names = {os.path.basename(n) for n in run_names if n}
    pats = [os.path.basename(g) for g in run_globs if g]
    for c in changes:
        if c['kind'] != 'dir' or not c.get('after'):
            c['attribution'] = 'suspect'
            continue
        mod = []
        try:
            for f in os.listdir(c['path']):
                try:
                    m = os.stat(os.path.join(c['path'], f)).st_mtime
                except OSError:
                    continue
                if t_start - slack <= m <= t_end + slack:
                    mod.append(f)
        except OSError:
            c['attribution'] = 'suspect'
            continue
        c['modified'] = sorted(mod)[:50]
        c['n_modified'] = len(mod)
        ours = [f for f in mod if f in names or any(fnmatch.fnmatch(f, p) for p in pats)]
        if ours:
            c['attribution'] = 'suspect'
            c['matches_run'] = ours[:20]
        else:
            c['attribution'] = 'external' if mod else 'touched'
    return changes


def save(path, obj):
    with open(path, 'w') as fh:
        json.dump(obj, fh, indent=1)

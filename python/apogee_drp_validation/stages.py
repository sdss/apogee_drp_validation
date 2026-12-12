"""Pipeline stages: what each one runs, what it writes, and how to force a rerun.

Cache/skip rules learned in the night-61381 validation:
* ``rv`` reuses ``<star>_doppler.pkl`` unless given ``-c``;
* ``runapred`` skips a plan whose apVisitSum exists or whose ``*_pbs.*.log`` ends with
  "apred completed successfully";
* ``ap1dvisit`` does not rewrite an existing apPlate without ``--clobber``;
* makecal skips a product that already exists.
``force`` removes those files *in the test tree only* and adds the clobber flags.
"""
import glob
import json
import os

import yaml

from .executor import Task
from .tree import INSTRUMENT, OBSERVATORY

MAKECAL_DIRS = {'psf': ('psf', 'trace'), 'flux': ('flux',), 'wave': ('wave',), 'dailywave': ('wave',),
                'fpi': ('wave', 'fpi'), 'telluric': ('telluric',), 'lsf': ('lsf',), 'dark': ('dark',),
                'flat': ('flat',), 'bpm': ('bpm',), 'det': ('detector',), 'littrow': ('littrow',),
                'persist': ('persist',), 'sparse': ('psf',), 'fiber': ('trace',), 'modelpsf': ('psf',),
                'multiwave': ('wave',), 'response': ('flux',)}


class Context(object):
    """Everything a stage needs to know about the run."""

    def __init__(self, cfg, run):
        self.cfg = cfg
        self.run = run
        self.tree = os.path.join(run, 'redux')
        sel = cfg['selection']
        self.apred = sel['apred']
        self.tel = sel['telescope']
        self.inst = INSTRUMENT[self.tel]
        self.obs = OBSERVATORY[self.tel]
        self.mjd = sel.get('mjd')
        self.stars = list(sel.get('stars') or [])
        self.cals = list(sel.get('cals') or [])
        self.force = bool(cfg.get('force'))
        self._stardirs = {}
        self.plans = self._load_plans()
        self.calinfo = self._load_cals()

    def _load_cals(self):
        f = os.path.join(self.run, 'cals.json')
        if not os.path.exists(f):
            return {}
        with open(f) as fh:
            return {(str(r['type']), str(r['id'])): r for r in json.load(fh)}

    def cal_record(self, c):
        from .calgraph import ALIASES
        t = ALIASES.get(str(c['type']), str(c['type']))
        return self.calinfo.get((t, str(c['id'])))

    def _load_plans(self):
        f = os.path.join(self.run, 'plans.json')
        if not os.path.exists(f):
            return []
        with open(f) as fh:
            plans = json.load(fh)
        for p in plans:
            with open(p['path']) as fh:
                p['planstr'] = yaml.safe_load(fh)
        return plans

    def apred_dir(self, root=None):
        return os.path.join(root or self.tree, self.apred)

    def log(self, stage, unit):
        safe = str(unit).replace('/', '_').replace('+', 'p')
        return os.path.join(self.run, 'logs', 'tasks', '%s_%s.log' % (stage, safe))

    def py(self, code):
        return ['python', '-c', code]

    # ------------------------------------------------------------------ products
    def plan_products(self, p, kinds):
        """Relative (to the redux root) globs of a plan's products."""
        ps = p['planstr']
        mjd = ps['mjd']
        exps = [int(e['name']) for e in (ps.get('APEXP') or [])]
        a = self.apred
        out = []
        expdir = '%s/exposures/%s/%s' % (a, self.inst, mjd)
        if 'ap2D' in kinds:
            out += ['%s/ap2D-?-%08d.fits' % (expdir, e) for e in exps]
        if 'ap1D' in kinds:
            out += ['%s/ap1D-?-%08d.fits' % (expdir, e) for e in exps]
        if p.get('kind') == 'visit':
            vdir = os.path.relpath(os.path.dirname(p['path']), self.tree)
            field_dir = os.path.dirname(os.path.dirname(vdir))
            plate = ps.get('plateid')
            if 'apCframe' in kinds:
                out += ['%s/apCframe-?-%08d.fits' % (vdir, e) for e in exps]
            if 'apPlate' in kinds:
                out += ['%s/apPlate-?-%s-%s.fits' % (vdir, plate, mjd)]
            if 'apVisit' in kinds:
                out += ['%s/apVisit-%s-%s-%s-%s-???.fits' % (vdir, a, self.tel, plate, mjd)]
            if 'apVisitSum' in kinds:
                out += ['%s/apVisitSum-%s-%s.fits' % (field_dir, plate, mjd)]
        return out

    def star_dir(self, star):
        """Relative star directory (stars/<tel>/<group>/<healpix>), via apload; never a glob over stars/."""
        if star in self._stardirs:
            return self._stardirs[star]
        rel = None
        try:
            from apogee_drp.utils import apload
            ref = self.cfg['site']['reference']
            old = os.environ.get('APOGEE_REDUX')
            os.environ['APOGEE_REDUX'] = ref
            try:
                f = apload.ApLoad(apred=self.apred, telescope=self.tel).filename('Star', obj=star)
            finally:
                if old is None:
                    del os.environ['APOGEE_REDUX']
                else:
                    os.environ['APOGEE_REDUX'] = old
            rel = os.path.relpath(os.path.dirname(f), ref)
        except Exception:
            hits = glob.glob(os.path.join(self.tree, self.apred, 'stars', self.tel, '*', '*', 'apStar-*%s*' % star))
            if hits:
                rel = os.path.relpath(os.path.dirname(hits[0]), self.tree)
        self._stardirs[star] = rel
        return rel

    def star_products(self, star):
        a = self.apred
        d = self.star_dir(star) or '%s/stars/%s/*/*' % (a, self.tel)
        return ['%s/apStar-%s-%s-%s-%s.fits' % (d, a, self.tel, star, self.mjd)]


class Stage(object):
    name = ''
    unit = 'plan'
    products = ()

    def units(self, ctx):
        if self.unit == 'plan':
            return [p for p in ctx.plans if self.plan_ok(p)]
        if self.unit == 'star':
            return ctx.stars
        if self.unit == 'cal':
            return ctx.cals
        return ['%s-%s' % (ctx.obs, ctx.mjd)]

    def plan_ok(self, p):
        return True

    def unit_name(self, u):
        if isinstance(u, dict) and 'name' in u:
            return u['name']
        if isinstance(u, dict):
            return '%s-%s' % (u.get('type'), u.get('id'))
        return str(u)

    def invalidate(self, ctx, u):
        return []

    def expected(self, ctx, u):
        return []

    def product_globs(self, ctx, u):
        return []

    def task(self, ctx, u):
        raise NotImplementedError

    def tasks(self, ctx):
        out = []
        for u in self.units(ctx):
            removed = self.invalidate(ctx, u) if ctx.force else []
            t = self.task(ctx, u)
            t.result = {'invalidated': removed}
            t.expect = [os.path.join(ctx.tree, g) for g in self.expected(ctx, u)]
            out.append(t)
        return out


def _rm(ctx, paths):
    """Remove files, but only inside the run's tree."""
    removed = []
    tree = os.path.realpath(ctx.tree) + os.sep
    for pat in paths:
        for f in glob.glob(pat):
            if os.path.realpath(f).startswith(tree) and os.path.isfile(f) and not os.path.islink(f):
                os.remove(f)
                removed.append(f)
    return removed


class Ap3d(Stage):
    name = 'ap3d'
    products = ('ap2D',)

    def task(self, ctx, p):
        cmd = ['ap3d', '--planfile', p['path']] + (['--clobber'] if ctx.force else [])
        return Task(self.name, p['name'], cmd, ctx.log(self.name, p['name']), cwd=os.path.dirname(p['path']))

    def expected(self, ctx, p):
        return ctx.plan_products(p, ('ap2D',))

    def product_globs(self, ctx, p):
        return ctx.plan_products(p, ('ap2D',))


class Ap2d(Stage):
    name = 'ap2d'
    products = ('ap1D',)

    def plan_ok(self, p):
        return p['planstr'].get('platetype') != 'dark'

    def task(self, ctx, p):
        cmd = ['ap2d', '--planfile', p['path'], '--clobber']
        return Task(self.name, p['name'], cmd, ctx.log(self.name, p['name']), cwd=os.path.dirname(p['path']))

    def product_globs(self, ctx, p):
        return ctx.plan_products(p, ('ap1D',))


VISIT_KINDS = ('apCframe', 'apPlate', 'apVisit', 'apVisitSum')


class Ap1dvisit(Stage):
    name = 'ap1dvisit'
    products = VISIT_KINDS

    def plan_ok(self, p):
        return p.get('kind') == 'visit'

    def invalidate(self, ctx, p):
        return _rm(ctx, [os.path.join(ctx.tree, g) for g in ctx.plan_products(p, ('apPlate', 'apVisitSum'))])

    def task(self, ctx, p):
        ingest = ctx.cfg['db']['mode'] != 'stub' and bool(ctx.cfg['db'].get('ingest', True))
        # apred.ap1dvisit is the driver since the Phase 2 refactor (393a7ce6);
        # older code has apred.visit.driver with a backend object.
        code = ('from apogee_drp.utils import plan as pu\n'
                'pf=%r\np=pu.load(pf,np=True)\n'
                'try:\n'
                '    from apogee_drp.apred.ap1dvisit import ap1dvisit\n'
                'except ImportError:\n'
                '    from apogee_drp.apred.visit.driver import ap1dvisit\n'
                '    from apogee_drp.apred.visit.apload_backend import ApLoadVisitBackend\n'
                '    b=ApLoadVisitBackend(apred=p["apred_vers"],telescope=p["telescope"],verbose=True,ingest=%r)\n'
                '    ap1dvisit(pf,b,apred=p["apred_vers"],telescope=p["telescope"],clobber=%r,verbose=True)\n'
                'else:\n'
                '    ap1dvisit(pf,apred=p["apred_vers"],telescope=p["telescope"],clobber=%r,verbose=True,ingest=%r)\n'
                'print("apred completed successfully")\n'
                % (p['path'], ingest, bool(ctx.force), bool(ctx.force), ingest))
        return Task(self.name, p['name'], ctx.py(code), ctx.log(self.name, p['name']),
                    cwd=os.path.dirname(p['path']))

    def expected(self, ctx, p):
        if p['planstr'].get('platetype') in ('sky', 'cal', 'dark'):
            return []
        return ctx.plan_products(p, ('apPlate', 'apVisitSum'))

    def product_globs(self, ctx, p):
        return ctx.plan_products(p, VISIT_KINDS)


class Apred(Ap1dvisit):
    """bin/apred: ap3d + ap2d + ap1dvisit on one plan (what runapred submits)."""
    name = 'apred'
    products = ('ap2D', 'ap1D') + VISIT_KINDS

    def plan_ok(self, p):
        return True

    def invalidate(self, ctx, p):
        removed = super(Apred, self).invalidate(ctx, p)
        removed += _rm(ctx, [p['path'].replace('.yaml', '_pbs.??????????????.log')])
        removed += _rm(ctx, [os.path.join(ctx.tree, g + '.lock') for g in ctx.plan_products(p, ('ap2D', 'ap1D'))])
        return removed

    def task(self, ctx, p):
        cmd = ['apred', p['path'], '--flag', str(ctx.cfg.get('apred_flag', '111'))]
        if ctx.force:
            cmd.append('--clobber')
        return Task(self.name, p['name'], cmd, ctx.log(self.name, p['name']), cwd=os.path.dirname(p['path']))

    def expected(self, ctx, p):
        if p.get('kind') != 'visit':
            return []
        return super(Apred, self).expected(ctx, p)

    def product_globs(self, ctx, p):
        return ctx.plan_products(p, self.products)


class Rv(Stage):
    name = 'rv'
    unit = 'star'
    products = ('apStar',)

    def invalidate(self, ctx, star):
        d = ctx.star_dir(star)
        d = os.path.join(ctx.tree, d) if d else os.path.join(ctx.apred_dir(), 'stars', ctx.tel, '*', '*')
        return _rm(ctx, [os.path.join(d, '*%s*_doppler.pkl' % star)])

    def task(self, ctx, star):
        cmd = ['rv', star, ctx.apred, ctx.tel, '-v']
        if ctx.mjd:
            cmd += ['-m', str(ctx.mjd)]
        if ctx.force:
            cmd.append('-c')
        return Task(self.name, star, cmd, ctx.log(self.name, star), cwd=ctx.run)

    def expected(self, ctx, star):
        return ctx.star_products(star) if ctx.mjd else []

    def product_globs(self, ctx, star):
        return ctx.star_products(star)


class Makecal(Stage):
    name = 'makecal'
    unit = 'cal'
    products = ('cal',)

    def _globs(self, ctx, c):
        rec = ctx.cal_record(c)
        if rec and rec.get('products'):
            return list(rec['products'])            # from the pipeline's own product registry
        cid = str(c['id'])
        if cid.isdigit() and len(cid) <= 8 and int(cid) >= 1000000:
            cid = '%08d' % int(cid)
        return ['%s/cal/%s/%s/*-%s*.fits' % (ctx.apred, ctx.inst, d, cid) for d in MAKECAL_DIRS.get(c['type'], (c['type'],))]

    def invalidate(self, ctx, c):
        return _rm(ctx, [os.path.join(ctx.tree, g) for g in self._globs(ctx, c)])

    def task(self, ctx, c):
        rec = ctx.cal_record(c) or {}
        ctype = rec.get('type', c['type'])
        cid = c['id']
        code = ('from apogee_drp.apred.cal.makecal import makecal\n'
                'makecal(%r, %r, apred=%r, telescope=%r, unlock=True, verbose=True)\n'
                'print("makecal completed successfully")\n' % (
                    ctype, int(cid) if str(cid).isdigit() else cid, ctx.apred, ctx.tel))
        return Task(self.name, self.unit_name(c), ctx.py(code), ctx.log(self.name, self.unit_name(c)), cwd=ctx.run)

    def product_globs(self, ctx, c):
        return self._globs(ctx, c)

    def expected(self, ctx, c):
        rec = ctx.cal_record(c)
        return list(rec['products']) if rec and rec.get('products') else []


def _slurm_dict(ctx):
    s = ctx.cfg['exec']['slurm']
    return ("{'nodes':%d,'alloc':%r,'ppn':%d,'cpus':%d,'qos':%r,'shared':True,'numpy_num_threads':2,"
            "'walltime':'23:00:00','notification':False}" % (
                int(s.get('nodes', 1)), s.get('account'), int(s.get('ntasks', 8)), int(s.get('ntasks', 8)),
                s.get('qos')))


class Summary(Stage):
    name = 'summary'
    unit = 'night'
    products = ('allVisit', 'allStar')

    def task(self, ctx, u):
        code = ('from apogee_drp.plan import apogeedrp\n'
                'apogeedrp.create_sumfiles(%r,%r,%d)\nprint("summary completed successfully")\n' % (
                    ctx.apred, ctx.tel, int(ctx.mjd)))
        return Task(self.name, u, ctx.py(code), ctx.log(self.name, u), cwd=ctx.run)

    def product_globs(self, ctx, u):
        a, t, m = ctx.apred, ctx.tel, ctx.mjd
        return ['%s/summary/%s/allVisitMJD-%s-%s-%s-%s.fits' % (a, m, a, t, t, m),
                '%s/summary/%s/allStarMJD-%s-%s-%s-%s.fits' % (a, m, a, t, t, m)]


class Qa(Stage):
    name = 'qa'
    unit = 'night'
    products = ('qa',)

    def task(self, ctx, u):
        code = ('from apogee_drp.plan import apogeedrp\nfrom apogee_drp.utils import apload\n'
                'load=apload.ApLoad(apred=%r,telescope=%r)\n'
                'apogeedrp.runqa(load,[%d],%s,clobber=%r)\nprint("qa completed successfully")\n' % (
                    ctx.apred, ctx.tel, int(ctx.mjd), _slurm_dict(ctx), bool(ctx.force)))
        return Task(self.name, u, ctx.py(code), ctx.log(self.name, u), cwd=ctx.run)


class Daily(Stage):
    name = 'daily'
    unit = 'night'
    products = ('ap2D', 'ap1D') + VISIT_KINDS + ('apStar', 'allVisit', 'allStar', 'cal')

    def invalidate(self, ctx, u):
        a = ctx.apred_dir()
        return _rm(ctx, [os.path.join(a, 'visit', ctx.tel, '*', 'apVisitSum-*-%s.fits' % ctx.mjd),
                         os.path.join(a, 'visit', ctx.tel, '*', '*', str(ctx.mjd), '*_pbs.??????????????.log')])

    def task(self, ctx, u):
        s = ctx.cfg['exec']['slurm']
        code = ('from apogee_drp.plan import runapogee\n'
                'runapogee.run_daily(%r,%d,apred=%r,alloc=%r,qos=%r,clobber=%r,debug=True)\n'
                'print("daily completed successfully")\n' % (
                    ctx.obs, int(ctx.mjd), ctx.apred, s.get('account'), s.get('qos'), bool(ctx.force)))
        return Task(self.name, u, ctx.py(code), ctx.log(self.name, u), cwd=ctx.run)

    def product_globs(self, ctx, u):
        a, t, m, i = ctx.apred, ctx.tel, ctx.mjd, ctx.inst
        return ['%s/exposures/%s/%s/ap2D-?-*.fits' % (a, i, m), '%s/exposures/%s/%s/ap1D-?-*.fits' % (a, i, m),
                '%s/visit/%s/*/*/%s/ap*.fits' % (a, t, m), '%s/visit/%s/*/apVisitSum-*-%s.fits' % (a, t, m),
                '%s/summary/%s/all*MJD-*.fits' % (a, m)]


STAGES = {s.name: s for s in (Ap3d(), Ap2d(), Ap1dvisit(), Apred(), Rv(), Makecal(), Summary(), Qa(), Daily())}
ORDER = ['daily', 'makecal', 'ap3d', 'ap2d', 'ap1dvisit', 'apred', 'rv', 'summary', 'qa']


def ordered(names):
    unknown = [n for n in names if n not in STAGES]
    if unknown:
        raise ValueError('unknown stage(s): %s (known: %s)' % (unknown, ', '.join(ORDER)))
    return [n for n in ORDER if n in names]

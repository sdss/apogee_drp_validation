"""Build the private APOGEE_REDUX tree for a run.

Rules (see docs/HARNESS_DESIGN.md section 4):
* inputs are always **copied** from the reference, never symlinked;
* raw data and other site trees are read in place and protected by the guard;
* inputs that a selected stage regenerates are not copied;
* every input is recorded in ``RUN/manifest.json`` with its origin.
"""
import glob
import json
import os
import re
import shutil
import time

import yaml

from . import config as cfgmod

INSTRUMENT = {'apo25m': 'apogee-n', 'apo1m': 'apogee-n', 'lco25m': 'apogee-s'}
OBSERVATORY = {'apo25m': 'apo', 'apo1m': 'apo', 'lco25m': 'lco'}

# plan key -> (cal subdirectories to search). MJD-named and telluric IDs are handled separately.
CALKEYS = {
    'detid': ('detector',), 'bpmid': ('bpm',), 'darkid': ('dark',), 'flatid': ('flat',),
    'littrowid': ('littrow',), 'persistid': ('persist',), 'persistmodelid': ('persist',),
    'sparseid': ('psf',), 'fiberid': ('trace', 'psf'), 'psfid': ('psf', 'trace'), 'modelpsf': ('psf',),
    'waveid': ('wave',), 'lsfid': ('lsf',), 'fluxid': ('flux',), 'responseid': ('flux',),
}
SKIP_FILES = re.compile(r'(\.lock$|_pbs\.\d+\.(log|err)$|\.sav$)')


class TreeError(Exception):
    pass


def instrument(cfg):
    return INSTRUMENT[cfg['selection']['telescope']]


def observatory(cfg):
    return OBSERVATORY[cfg['selection']['telescope']]


def protected_roots(cfg):
    site = cfg['site']
    roots = [site['reference']]
    raw = site.get('raw') or {}
    roots += list(raw.values()) if isinstance(raw, dict) else list(raw)
    roots += list(site.get('protected') or [])
    return [r for r in roots if r]


def _inside(path, root):
    p = os.path.realpath(path)
    r = os.path.realpath(root)
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def check_run_location(cfg, run):
    for root in protected_roots(cfg):
        if _inside(run, root) or _inside(root, run):
            raise TreeError('run directory %s overlaps protected root %s' % (run, root))
    code = cfg['site'].get('code')
    if code and _inside(run, code):
        raise TreeError('run directory %s is inside the code checkout %s' % (run, code))


def find_symlinks(top):
    out = []
    for dp, dn, fn in os.walk(top):
        for name in dn + fn:
            p = os.path.join(dp, name)
            if os.path.islink(p):
                out.append(p)
    return out


class Manifest(object):
    """Record of every input placed in (or read by) the tree."""

    def __init__(self, path):
        self.path = path
        self.entries = []
        if os.path.exists(path):
            with open(path) as fh:
                self.entries = json.load(fh).get('entries', [])
        self._dst = {e['dest'] for e in self.entries if e.get('dest')}

    def add(self, origin, kind, source=None, dest=None, note=''):
        if dest and dest in self._dst:
            return
        e = {'origin': origin, 'kind': kind, 'source': source, 'dest': dest, 'note': note}
        p = dest or source
        if p and os.path.isfile(p):
            st = os.stat(p)
            e['size'] = st.st_size
            e['mtime'] = st.st_mtime
        self.entries.append(e)
        if dest:
            self._dst.add(dest)

    def save(self):
        tot = {}
        for e in self.entries:
            k = e['origin']
            n, b = tot.get(k, (0, 0))
            tot[k] = (n + 1, b + e.get('size', 0))
        with open(self.path, 'w') as fh:
            json.dump({'created': time.strftime('%Y-%m-%dT%H:%M:%S'), 'totals': tot,
                       'entries': self.entries}, fh, indent=1)

    def dests(self):
        return set(self._dst)


class TreeBuilder(object):
    """Collect, size-check and copy the inputs of a selection."""

    def __init__(self, cfg, run, dry_run=False, log=print):
        self.cfg = cfg
        self.run = run
        self.ref = cfg['site']['reference'].rstrip('/')
        self.refreal = os.path.realpath(self.ref)
        self.tree = os.path.join(run, 'redux')
        self.sel = cfg['selection']
        self.apred = self.sel['apred']
        self.tel = self.sel['telescope']
        self.inst = instrument(cfg)
        self.dry = dry_run
        self.log = log
        self.copies = []           # (src, dst, kind)
        self.plans = []            # (src plan path in reference, dst path)
        self.manifest = Manifest(os.path.join(run, 'manifest.json'))

    # ----------------------------------------------------------------- paths
    def rel(self, path):
        rp = os.path.realpath(path)
        if rp.startswith(self.refreal + os.sep):
            return os.path.relpath(rp, self.refreal)
        return os.path.relpath(os.path.abspath(path), self.ref)

    def dest(self, path):
        return os.path.join(self.tree, self.rel(path))

    def apred_dir(self):
        return os.path.join(self.ref, self.apred)

    # ----------------------------------------------------------------- plans
    def find_plans(self):
        names = self.sel.get('plans') or []
        mjd = self.sel.get('mjd')
        base = self.apred_dir()
        out = []
        if names == 'all' or names == ['all']:
            if mjd is None:
                raise TreeError("plans: all needs selection.mjd")
            out += glob.glob(os.path.join(base, 'visit', self.tel, '*', '*', str(mjd), 'apPlan-*-%s*.yaml' % mjd))
            out += glob.glob(os.path.join(base, 'cal', self.inst, 'plans', str(mjd), 'ap*Plan-*%s*.yaml' % mjd))
            return sorted(set(out))
        for n in names:
            if os.path.isabs(n) and os.path.isfile(n):
                out.append(n)
                continue
            stem = n[:-5] if n.endswith('.yaml') else n
            pats = [os.path.join(base, 'visit', self.tel, '*', '*', '*', stem + '.yaml'),
                    os.path.join(base, 'cal', self.inst, 'plans', '*', stem + '.yaml')]
            m = re.match(r'apPlan-(\d+)-(\d+)', stem)
            if m:     # fast path: visit/<tel>/<field>/<plate>/<mjd>/
                pats.insert(0, os.path.join(base, 'visit', self.tel, '*', m.group(1), m.group(2), stem + '.yaml'))
            found = []
            for p in pats:
                found = glob.glob(p)
                if found:
                    break
            if not found:
                raise TreeError('plan not found in reference: %s' % n)
            out.append(sorted(found)[0])
        return out

    # ----------------------------------------------------------------- cals
    def _id_regex(self, cid):
        return re.compile(r'[-_]%s([._-]|$)' % re.escape(cid))

    def cal_files(self, planstr):
        """Files under cal/<inst>/ that a plan's calibration IDs name."""
        caldir = os.path.join(self.apred_dir(), 'cal', self.inst)
        mjd = planstr.get('mjd')
        files = set()
        missing = []
        for key, subdirs in CALKEYS.items():
            vals = planstr.get(key)
            if vals in (None, '', 0, '0', 'None'):
                continue
            for v in (vals if isinstance(vals, list) else [vals]):
                v = str(v).strip()
                if not v or v == '0':
                    continue
                cid = '%08d' % int(v) if v.isdigit() and len(v) <= 8 and int(v) >= 1000000 else v
                rx = self._id_regex(cid)
                found = 0
                for sd in subdirs:
                    for f in glob.glob(os.path.join(caldir, sd, '*%s*' % cid)):
                        if os.path.isfile(f) and rx.search(os.path.basename(f)) and not SKIP_FILES.search(f):
                            files.add(f)
                            found += 1
                if not found:
                    missing.append('%s=%s' % (key, v))
        fpi = planstr.get('fpi')
        if fpi not in (None, '', 0, '0') and mjd is not None:
            for f in glob.glob(os.path.join(caldir, 'wave', 'apWaveFPI-?-%s-%08d.fits' % (mjd, int(fpi)))):
                files.add(f)
            for f in glob.glob(os.path.join(caldir, 'fpi', 'apFPILines-%08d.fits' % int(fpi))):
                files.add(f)
        lsf = planstr.get('lsfid')
        if lsf not in (None, '', 0, '0') and mjd is not None:       # only this night's telluric
            for f in glob.glob(os.path.join(caldir, 'telluric', 'apTelluric*-%s-%08d*' % (mjd, int(lsf)))):
                if not SKIP_FILES.search(f):
                    files.add(f)
        return sorted(files), missing

    # ----------------------------------------------------------------- exposures
    def exposure_files(self, planstr, prefixes):
        mjd = planstr.get('mjd')
        d = os.path.join(self.apred_dir(), 'exposures', self.inst, str(mjd))
        files = []
        for ex in planstr.get('APEXP') or []:
            num = int(ex['name'])
            for pre in prefixes:
                files += glob.glob(os.path.join(d, '%s-?-%08d.fits' % (pre, num)))
        return sorted(files)

    # ----------------------------------------------------------------- plan setup
    def add_plan(self, planfile, stages):
        with open(planfile) as fh:
            text = fh.read()
        planstr = yaml.safe_load(text)
        dst = self.dest(planfile)
        self.plans.append((planfile, dst, text))
        cals, missing = self.cal_files(planstr)
        for m in missing:
            self.log('  WARNING %s: no reference files for %s' % (os.path.basename(planfile), m))
        for f in cals:
            self.copies.append((f, self.dest(f), 'cal'))
        produces = set()
        for s in stages:
            produces |= set(STAGE_PRODUCTS.get(s, ()))
        need = []
        if 'ap2D' not in produces and ('ap2d' in stages):
            need.append('ap2D')
        if 'ap1D' not in produces and ('ap1dvisit' in stages):
            need.append('ap1D')
        for f in self.exposure_files(planstr, need):
            self.copies.append((f, self.dest(f), 'exposure'))
        if 'ap2d' in stages or 'apred' in stages:
            # model-PSF extraction (psf.extractwing) also reads the PSF exposure's own ap2D as trace frame
            for f in self.psf_exposure_files(planstr):
                self.copies.append((f, self.dest(f), 'exposure (PSF trace frame)'))
        return planstr

    def psf_exposure_files(self, planstr):
        psfid = planstr.get('psfid')
        if psfid in (None, '', 0, '0'):
            return []
        num = int(psfid)
        mjd = num // 10000 + 55562          # APOGEE frame number -> MJD
        d = os.path.join(self.apred_dir(), 'exposures', self.inst, str(mjd))
        files = sorted(glob.glob(os.path.join(d, 'ap2D-?-%08d.fits' % num)))
        if not files:
            self.log('  WARNING no reference ap2D for PSF exposure %08d in %s' % (num, d))
        return files

    # ----------------------------------------------------------------- stars
    def add_star_visits(self, visits, regenerated_mjd=None):
        """visits: rows with field, plate, mjd, file (numpy structured, dicts...)."""
        n = 0
        for v in visits:
            mjd = int(v['mjd'])
            if regenerated_mjd is not None and mjd == int(regenerated_mjd):
                continue
            f = os.path.join(self.apred_dir(), 'visit', self.tel, str(v['field']).strip(),
                             str(v['plate']).strip(), str(mjd), str(v['file']).strip())
            if os.path.exists(f):
                self.copies.append((f, self.dest(f), 'apVisit'))
                n += 1
            else:
                self.log('  WARNING missing reference apVisit %s' % f)
        return n

    # ----------------------------------------------------------------- cals (makecal)
    def add_cal(self, rec, regenerated=()):
        """Copy the direct prerequisites of one resolved calibration (see calgraph.resolve).

        ``regenerated``: relative paths this run makes itself (other selected cals); not copied.
        Returns the number of files added.
        """
        n = 0
        regen = set(regenerated)
        for d in rec.get('deps', []):
            for rel in d.get('files', []):
                if rel in regen:
                    continue
                src = os.path.join(self.ref, rel)
                if SKIP_FILES.search(rel) or not os.path.isfile(src):
                    continue
                self.copies.append((src, os.path.join(self.tree, rel), 'cal input (%s, %s)' % (
                    d['type'], d.get('why', 'prerequisite'))))
                n += 1
            for rel in d.get('missing', []):
                self.log('  WARNING prerequisite %s %s: %s not in the reference' % (d['type'], d['id'], rel))
        return n

    # ----------------------------------------------------------------- extra
    def add_globs(self, globs, kind='extra'):
        for g in globs:
            for f in glob.glob(os.path.join(self.ref, g)):
                if os.path.isfile(f):
                    self.copies.append((f, self.dest(f), kind))

    # ----------------------------------------------------------------- execute
    def total_bytes(self):
        seen = set()
        tot = 0
        for src, dst, kind in self.copies:
            if dst in seen:
                continue
            seen.add(dst)
            tot += os.path.getsize(src)
        return tot

    def execute(self):
        maxgb = float(self.cfg['site'].get('max_copy_gb', 60))
        need = self.total_bytes()
        uniq = {d: (s, k) for s, d, k in self.copies}
        self.log('inputs: %d files to copy, %.2f GB; %d plans' % (len(uniq), need / 1e9, len(self.plans)))
        if need > maxgb * 1e9:
            raise TreeError('refusing: inputs need %.1f GB > site.max_copy_gb %.1f' % (need / 1e9, maxgb))
        if self.dry:
            return
        # directories production has and the pipeline assumes exist (ap2d's writelog does not create log/)
        apred = (self.cfg.get('selection') or {}).get('apred') or 'daily'
        for d in ('log', os.path.join('log', 'apo'), os.path.join('log', 'lco')):
            os.makedirs(os.path.join(self.tree, apred, d), exist_ok=True)
        for dst, (src, kind) in sorted(uniq.items()):
            if not os.path.realpath(dst).startswith(os.path.realpath(self.tree) + os.sep):
                raise TreeError('destination outside the tree: %s' % dst)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.islink(dst):
                raise TreeError('refusing: %s is a symlink' % dst)
            if not os.path.exists(dst):
                shutil.copy2(src, dst)               # copy, never link
            self.manifest.add('reference', kind, src, dst)
        for src, dst, text in self.plans:
            new = text.replace(self.ref, self.tree)
            if self.refreal != self.ref:
                new = new.replace(self.refreal, self.tree)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, 'w') as fh:
                fh.write(new)
            self.manifest.add('reference', 'plan (paths rewritten)', src, dst)
        self.manifest.save()


# product types each stage writes (used to decide what is regenerated vs copied)
STAGE_PRODUCTS = {
    'ap3d': ('ap2D',),
    'ap2d': ('ap1D',),
    'apred': ('ap2D', 'ap1D', 'apCframe', 'apPlate', 'apVisit', 'apVisitSum'),
    'ap1dvisit': ('apCframe', 'apPlate', 'apVisit', 'apVisitSum'),
    'rv': ('apStar',),
    'summary': ('allVisit', 'allStar'),
    'daily': ('ap2D', 'ap1D', 'apCframe', 'apPlate', 'apVisit', 'apVisitSum', 'apStar', 'allVisit', 'allStar',
              'cal'),
    'makecal': ('cal',),
    'qa': ('qa',),
}


def write_env(cfg, run, code):
    """Environment for pipeline processes, as a dict of overrides."""
    tree = os.path.join(run, 'redux')
    env = {
        'APOGEE_REDUX': tree,
        'APOGEE_DRP_DIR': code,
        'APVAL_RUN': run,
        'MPLBACKEND': 'Agg',
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONPATH': os.pathsep.join([os.path.join(run, 'shim'), os.path.join(code, 'python')] +
                                      ([os.environ['PYTHONPATH']] if os.environ.get('PYTHONPATH') else [])),
        'PATH': os.pathsep.join([os.path.join(code, 'bin'), os.environ.get('PATH', '')]),
    }
    for k, v in (cfg['site'].get('env') or {}).items():
        env[str(k)] = str(v)
    return env


SHIM = '''"""apvalidate shim: installs the run's guard in every Python process (generated; do not edit)."""
import os as _os, sys as _sys
_RUN = _os.environ.get('APVAL_RUN')
if _RUN:
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location('_apvalidate_guard', %(guard)r)
    _g = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_g)
    _sys.modules['_apvalidate_guard'] = _g
    _g.install(_RUN)
# chain to the next sitecustomize on the path, if any
_here = _os.path.dirname(_os.path.abspath(__file__))
for _p in list(_sys.path):
    if not _p or _os.path.abspath(_p) == _here:
        continue
    _f = _os.path.join(_p, 'sitecustomize.py')
    if _os.path.isfile(_f):
        with open(_f) as _fh:
            exec(compile(_fh.read(), _f, 'exec'), {'__name__': 'sitecustomize', '__file__': _f})
        break
'''


def write_shim(run, guard_copy):
    d = os.path.join(run, 'shim')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, 'sitecustomize.py'), 'w') as fh:
        fh.write(SHIM % {'guard': guard_copy})


def install_guard_copy(run):
    """Copy guard.py into the run so the shim never depends on the code checkout's state."""
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'guard.py')
    dst = os.path.join(run, 'shim', '_apvalidate_guard.py')
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def guard_config(cfg, run, dbinfo=None):
    s = cfg['exec']['slurm']
    g = {
        'run': run,
        'logdir': os.path.join(run, 'logs'),
        'protected': [os.path.abspath(p) for p in protected_roots(cfg)],
        'backend': cfg['exec']['backend'],
        'workers': int(cfg['exec'].get('workers', 4)),
        'slurm': {k: s.get(k) for k in ('account', 'partition', 'qos', 'max_nodes', 'forbid')},
        'dbcache': os.path.join(run, 'dbcache'),
        'db': dict(dbinfo or {'mode': cfg['db']['mode']}),
    }
    g['db'].setdefault('real', {'host': cfg['db']['real_host'], 'port': cfg['db']['real_port'],
                                'user': cfg['db']['real_user'], 'dbname': cfg['db']['real_dbname']})
    return g


def write_guard_json(cfg, run, dbinfo=None):
    with open(os.path.join(run, 'guard.json'), 'w') as fh:
        json.dump(guard_config(cfg, run, dbinfo), fh, indent=1)


def prepare_run_dir(cfg):
    run = cfgmod.run_dir(cfg)
    check_run_location(cfg, run)
    for d in ('redux', 'logs', 'shim', 'db', 'dbcache', 'slurm', 'tasks'):
        os.makedirs(os.path.join(run, d), exist_ok=True)
    return run

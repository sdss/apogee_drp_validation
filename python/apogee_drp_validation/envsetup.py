"""Software environment for a validation machine: capture it where it works, install it where it doesn't.

* ``capture``: run at a working site (Utah, inside ``module load apogee_drp/daily``). Scans the code under
  test for the third-party packages it imports and the environment variables it reads, and records the
  Python version, each package's version (or, for a git checkout, its URL and commit), and the external
  tools the stages call. The result is a lock file (YAML) kept in this repository.
* ``install``: run on a new machine. Builds a conda environment from a lock file (Python, Postgres server,
  cfitsio, the packages at the recorded versions), clones the git packages and ``apogee_drp`` at their
  recorded commits, installs this harness, and writes ``PREFIX/activate.sh`` and ``PREFIX/site.yaml``.
  Every step is idempotent: re-running it finishes an interrupted install.
* ``doctor``: checks an environment against a site file and a lock file, *inside* the site's setup lines
  (the environment the stages will actually run in), and says what is missing.
"""
import ast
import datetime
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

import yaml

from . import config as cfgmod

LOCKDIR = os.path.join(cfgmod.DATADIR, 'environments')

# import name -> distribution name, where they differ (used when the metadata can't tell us)
IMPORT_TO_DIST = {
    'yaml': 'PyYAML', 'sklearn': 'scikit-learn', 'skimage': 'scikit-image', 'IPython': 'ipython',
    'prometheus': 'theprometheus', 'psycopg2': 'psycopg2', 'PIL': 'Pillow',
}
# installed with conda (compiled, or better built by conda-forge); everything else with pip
CONDA_FIRST = {
    'numpy', 'scipy', 'astropy', 'matplotlib', 'psycopg2', 'healpy', 'fitsio', 'esutil', 'numba',
    'scikit-learn', 'scikit-image', 'pandas', 'statsmodels', 'pyyaml', 'ipython', 'pytest', 'psutil',
    'pygments', 'six', 'luigi', 'astroquery', 'astroplan',
}
# recorded by capture but not installed: the installer's own tooling, GUI bindings, conda-internal packages
NO_INSTALL = {'setuptools', 'pip', 'wheel', 'sip', 'PyQt5_sip', 'PyQt5', 'brotlipy'}
# programs the stages call; conda package that provides them
TOOLS = {'funpack': 'cfitsio', 'fpack': 'cfitsio', 'initdb': 'postgresql', 'pg_ctl': 'postgresql',
         'psql': 'postgresql', 'git': 'git'}
OPTIONAL_TOOLS = ('idl',)
ENV_RE = re.compile(r'''(?:os\.environ\s*\[\s*|os\.environ\.get\(\s*|os\.getenv\(\s*|getenv\(\s*)['"]([A-Z][A-Z0-9_]+)['"]''')


class EnvError(RuntimeError):
    pass


def _log(msg):
    print('[apvalidate env] %s' % msg, flush=True)


# ------------------------------------------------------------------------------------------- scanning

def _stdlib():
    names = set(getattr(sys, 'stdlib_module_names', ()) or ())
    if names:
        return names
    # Python < 3.10: everything importable from the standard library directory or built in
    import sysconfig
    std = sysconfig.get_paths()['stdlib']
    names = set(sys.builtin_module_names)
    for f in os.listdir(std):
        if f.endswith('.py'):
            names.add(f[:-3])
        elif os.path.isdir(os.path.join(std, f)) and f.isidentifier():
            names.add(f)
    lib = os.path.join(std, 'lib-dynload')
    if os.path.isdir(lib):
        names.update(f.split('.')[0] for f in os.listdir(lib))
    return names


def _try_import(mod):
    import importlib
    import io
    import contextlib
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            importlib.import_module(mod)
    except BaseException:                       # ImportError, SystemExit from packages that need env vars...
        pass


def _package_modules(code):
    """Dotted names of the checkout's own modules (python/apogee_drp/**.py), importable with code/python on the path."""
    top = os.path.join(code, 'python')
    if top not in sys.path:
        sys.path.insert(0, top)
    out = []
    for dp, dn, fn in os.walk(os.path.join(top, 'apogee_drp')):
        dn[:] = [d for d in dn if not d.startswith('.') and d not in ('__pycache__', 'tests')]
        for f in fn:
            if f.endswith('.py'):
                rel = os.path.relpath(os.path.join(dp, f), top)[:-3].replace(os.sep, '.')
                out.append(rel[:-9] if rel.endswith('.__init__') else rel)
    return sorted(out)


def scan_code(code, dotted=False):
    """Third-party top-level imports and environment-variable names used by a checkout.

    Returns ``(imports, envvars)``: ``imports`` maps a module name to the files (relative to the checkout)
    that import it.
    """
    std = _stdlib()
    imports, envvars = {}, set()
    for sub in ('python', 'bin'):
        top = os.path.join(code, sub)
        for dp, dn, fn in os.walk(top):
            dn[:] = [d for d in dn if not d.startswith('.') and d != '__pycache__']
            for f in fn:
                p = os.path.join(dp, f)
                if not (f.endswith('.py') or sub == 'bin'):
                    continue
                try:
                    with open(p, errors='ignore') as fh:
                        text = fh.read()
                    tree = ast.parse(text)
                except (SyntaxError, ValueError, OSError):
                    continue
                envvars.update(ENV_RE.findall(text))
                seen = set()
                for n in ast.walk(tree):
                    if isinstance(n, ast.Import):
                        seen.update(a.name if dotted else a.name.split('.')[0] for a in n.names)
                    elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                        seen.add(n.module if dotted else n.module.split('.')[0])
                for m in seen:
                    if m.split('.')[0] in std or m.split('.')[0] in ('apogee_drp', '__future__'):
                        continue
                    imports.setdefault(m, []).append(os.path.relpath(p, code))
    return imports, sorted(envvars)


# ------------------------------------------------------------------------------------------- capture

def _git(path, *args):
    p = subprocess.run(['git', '-c', 'safe.directory=*', '-C', path] + list(args),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return p.stdout.strip() if p.returncode == 0 else None


def https_url(url):
    """git@github.com:org/repo.git -> https://github.com/org/repo.git (anonymous clone)."""
    if not url:
        return url
    m = re.match(r'^git@([^:]+):(.+)$', url)
    if m:
        url = 'https://%s/%s' % (m.group(1), m.group(2))
    m = re.match(r'^ssh://git@([^/]+)/(.+)$', url)
    if m:
        url = 'https://%s/%s' % (m.group(1), m.group(2))
    return url


def _git_root(path, levels=6):
    d = os.path.dirname(os.path.abspath(path))
    for _ in range(levels):
        if os.path.exists(os.path.join(d, '.git')):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return None


def _dist_index():
    """top-level import name -> (distribution name, version), from the installed metadata."""
    try:
        from importlib import metadata
    except ImportError:                                # Python < 3.8
        import importlib_metadata as metadata
    idx = {}
    for d in metadata.distributions():
        name = d.metadata.get('Name')
        if not name:
            continue
        tops = []
        try:
            t = d.read_text('top_level.txt')
            tops = [x.strip() for x in (t or '').split() if x.strip()]
        except Exception:
            pass
        if not tops:
            for f in d.files or []:
                parts = str(f).split('/')
                if parts and parts[0] and not parts[0].endswith(('.dist-info', '.egg-info')) and parts[0] != '..':
                    tops.append(parts[0][:-3] if parts[0].endswith('.py') else parts[0])
        for t in set(tops):
            idx.setdefault(t, (name, d.version))
    return idx


def _tool_version(name):
    exe = shutil.which(name)
    if not exe:
        return None, None
    for flag in ('--version', '-V'):
        try:
            p = subprocess.run([exe, flag], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               universal_newlines=True, timeout=20)
            first = (p.stdout or '').strip().splitlines()
            if p.returncode == 0 and first:
                return exe, first[0][:120]
        except Exception:
            pass
    return exe, ''


def capture(code, name=None):
    """Describe the environment this process runs in, for the packages ``code`` imports."""
    import importlib
    import importlib.util
    code = os.path.abspath(code)
    imports, envvars = scan_code(code)
    dotted = scan_code(code, dotted=True)[0]
    std = _stdlib()
    missing, direct = [], []
    for mod in sorted(imports):
        try:
            spec = importlib.util.find_spec(mod)
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            missing.append(mod)
        else:
            direct.append(mod)
    # import them, so that what they import in turn (sdss_access -> tree, sdsstools...) is recorded too
    # and import the checkout's own modules, so submodule imports (gausspy.gp -> lmfit) are seen as well
    # (in a scratch directory: some modules write files when imported, e.g. apred/shift.py -> dither.dat)
    before = set(sys.modules)
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory(prefix='apval-capture-') as scratch:
        os.chdir(scratch)
        try:
            for mod in direct + sorted(m for m in dotted if m.split('.')[0] in direct):
                _try_import(mod)
            for mod in _package_modules(code):
                _try_import(mod)
        finally:
            os.chdir(cwd)
    loaded = {m.split('.')[0] for m in set(sys.modules) - before}
    transitive = sorted(m for m in loaded if m not in imports and m not in std and not m.startswith('_')
                        and m not in ('apogee_drp', 'apogee_drp_validation') and m.isidentifier())
    idx = _dist_index()
    pkgs, gits = {}, {}
    for mod in direct + transitive:
        try:
            spec = importlib.util.find_spec(mod)
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            continue
        origin = spec.origin if spec.origin not in (None, 'built-in', 'namespace') else \
            (list(spec.submodule_search_locations or [None])[0])
        root = _git_root(origin) if origin else None
        if root:
            g = gits.setdefault(root, {'name': os.path.basename(root) if os.path.basename(root) not in
                                       ('main', 'master', 'trunk') and not re.match(r'^v?\d', os.path.basename(root))
                                       else os.path.basename(os.path.dirname(root)),
                                       'url': https_url(_git(root, 'remote', 'get-url', 'origin')),
                                       'commit': _git(root, 'rev-parse', 'HEAD'),
                                       'describe': _git(root, 'describe', '--tags', '--always'),
                                       'python_dir': None, 'modules': []})
            g['modules'].append(mod)
            if mod in imports:
                g.setdefault('used_by', {})[mod] = sorted(imports[mod])[:8]
            if mod in transitive:
                g.setdefault('transitive', []).append(mod)
            rel = os.path.relpath(origin, root).split(os.sep)
            if 'python' in rel[:-1]:
                g['python_dir'] = 'python'
            continue
        if mod in transitive and not (origin and 'site-packages' in origin) and mod not in idx:
            continue                                   # a transitive module that isn't an installed package
        dist, ver = idx.get(mod, (IMPORT_TO_DIST.get(mod, mod), None))
        if ver is None:
            m = sys.modules.get(mod)
            ver = getattr(m, '__version__', None)
        e = pkgs.setdefault(dist, {'dist': dist, 'version': ver, 'modules': []})
        e['modules'].append(mod)
        if mod in imports:
            e.setdefault('used_by', {})[mod] = sorted(imports[mod])[:8]
        if mod in transitive:
            e['transitive'] = True if e.get('transitive', True) else False
        else:
            e['transitive'] = False
    tools = {}
    for t in list(TOOLS) + list(OPTIONAL_TOOLS):
        exe, ver = _tool_version(t)
        tools[t] = {'found': bool(exe), 'version': ver, 'optional': t in OPTIONAL_TOOLS}
    lock = {
        'name': name or 'captured',
        'captured': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'host': platform.node().split('.')[0],
        'platform': '%s-%s' % (platform.system().lower(), platform.machine()),
        'code': {'path': code, 'url': https_url(_git(code, 'remote', 'get-url', 'origin')),
                 'commit': _git(code, 'rev-parse', 'HEAD'),
                 'branch': _git(code, 'rev-parse', '--abbrev-ref', 'HEAD')},
        'python': '%d.%d.%d' % sys.version_info[:3],
        'packages': sorted(pkgs.values(), key=lambda e: e['dist'].lower()),
        'git': sorted(gits.values(), key=lambda e: e['name']),
        'optional_imports': missing,
        'tools': tools,
        'envvars': envvars,
        # non-path settings the SDSS modules make (TREE_VER selects sdss_access's path definitions)
        'env': {k: os.environ[k] for k in sorted(set(envvars) | {'TREE_VER'})
                if k.endswith('_VER') and os.environ.get(k)},
    }
    return lock


def write_lock(lock, path):
    with open(path, 'w') as fh:
        fh.write('# Software environment captured by `apvalidate env capture` on %s (%s).\n'
                 '# `apvalidate env install --lock %s` rebuilds it; `apvalidate env doctor` checks it.\n'
                 % (lock.get('host'), lock.get('captured'), os.path.basename(path)))
        yaml.safe_dump(lock, fh, sort_keys=False, default_flow_style=False, width=110)


def find_lock(name):
    for cand in (name, os.path.join(LOCKDIR, name), os.path.join(LOCKDIR, name + '.yaml')):
        if cand and os.path.isfile(cand):
            return cand
    raise EnvError('lock file %s not found (packaged: %s)' % (
        name, ', '.join(sorted(f[:-5] for f in os.listdir(LOCKDIR) if f.endswith('.yaml'))) if os.path.isdir(LOCKDIR) else '-'))


def load_lock(name):
    with open(find_lock(name)) as fh:
        return yaml.safe_load(fh)


# ------------------------------------------------------------------------------------------- install

def _run(cmd, log=_log, check=True, env=None, cwd=None):
    log('$ ' + ' '.join(shlex.quote(str(c)) for c in cmd))
    p = subprocess.run([str(c) for c in cmd], env=env, cwd=cwd)
    if check and p.returncode != 0:
        raise EnvError('command failed (%d): %s' % (p.returncode, ' '.join(map(str, cmd))))
    return p.returncode


def micromamba_platform():
    s, m = platform.system().lower(), platform.machine().lower()
    if s == 'linux':
        return 'linux-aarch64' if m in ('aarch64', 'arm64') else 'linux-64'
    if s == 'darwin':
        return 'osx-arm64' if m in ('arm64', 'aarch64') else 'osx-64'
    raise EnvError('no micromamba build for %s %s; install conda/mamba and pass --conda' % (s, m))


def find_conda(prefix, conda=None, bootstrap=True, log=_log):
    """A conda-compatible solver: --conda, then mamba/micromamba/conda on PATH, then a bootstrapped micromamba."""
    if conda:
        return conda
    for name in ('micromamba', 'mamba', 'conda'):
        exe = shutil.which(name)
        if exe:
            return exe
    mm = os.path.join(prefix, 'bin', 'micromamba')
    if os.path.exists(mm):
        return mm
    if not bootstrap:
        raise EnvError('no conda, mamba or micromamba found; install one or drop --no-bootstrap')
    os.makedirs(os.path.dirname(mm), exist_ok=True)
    url = 'https://micro.mamba.pm/api/micromamba/%s/latest' % micromamba_platform()
    log('bootstrapping micromamba from %s' % url)
    import tarfile
    import urllib.request
    with tempfile.TemporaryDirectory() as td:
        tb = os.path.join(td, 'mm.tar.bz2')
        urllib.request.urlretrieve(url, tb)
        with tarfile.open(tb, 'r:bz2') as tar:
            member = tar.getmember('bin/micromamba')
            member.name = 'micromamba'
            tar.extract(member, os.path.dirname(mm))
    os.chmod(mm, 0o755)
    return mm


def _conda_env(conda, prefix):
    env = dict(os.environ)
    if os.path.basename(conda) == 'micromamba':
        env.setdefault('MAMBA_ROOT_PREFIX', os.path.join(prefix, 'mamba'))
    env.pop('PYTHONPATH', None)                       # a site's PYTHONPATH must not leak into the build
    return env


def _pin(name, version, op):
    return '%s%s%s' % (name, op, version) if version else name


def install(lock, prefix, code=None, code_ref=None, conda=None, bootstrap=True, loose=False,
            harness=None, site_values=None, log=_log):
    """Build PREFIX/env, PREFIX/src/*, PREFIX/activate.sh and PREFIX/site.yaml from a lock. Returns a summary."""
    prefix = os.path.abspath(os.path.expanduser(prefix))
    os.makedirs(prefix, exist_ok=True)
    envdir = os.path.join(prefix, 'env')
    srcdir = os.path.join(prefix, 'src')
    os.makedirs(srcdir, exist_ok=True)
    summary = {'prefix': prefix, 'deviations': [], 'skipped': []}
    conda = find_conda(prefix, conda, bootstrap, log=log)
    cenv = _conda_env(conda, prefix)
    pyver = '.'.join(str(lock.get('python', '3.8')).split('.')[:2])

    # 1. the environment: Python, Postgres server, cfitsio (funpack), git, pip
    py = os.path.join(envdir, 'bin', 'python')
    if not os.path.exists(py):
        base = ['python=%s' % pyver, 'pip', 'git', 'postgresql', 'cfitsio', 'pyyaml']
        _run([conda, 'create', '-y', '-p', envdir, '-c', 'conda-forge', '--override-channels'] + base,
             log=log, env=cenv)
    else:
        log('environment exists: %s' % envdir)

    # 2. packages: conda for the compiled ones, pip for the rest, at the recorded versions
    pk = lock.get('packages') or []
    conda_specs, pip_specs = [], []
    for e in pk:
        d, v = e['dist'], (None if loose else e.get('version'))
        if d in NO_INSTALL:
            continue
        if str(v) in ('None', '0.0.0', ''):
            v = None
        (conda_specs if d.lower() in CONDA_FIRST else pip_specs).append((d, v))
    if conda_specs:
        cinstall = [conda, 'install', '-y', '-p', envdir, '-c', 'conda-forge', '--override-channels']
        # conda: '==1.2.3' is exact, '=1.2' is any 1.2.x
        levels = [('exact', lambda v: v, '=='), ('major.minor', lambda v: '.'.join(str(v).split('.')[:2]), '='),
                  ('any', lambda v: None, '=')]
        for label, f, op in levels:
            specs = [_pin(d.lower(), f(v) if v else None, op) for d, v in conda_specs]
            if _run(cinstall + specs, log=log, env=cenv, check=False) == 0:
                if label != 'exact':
                    log('conda packages installed with %s versions; doctor lists the differences' % label)
                    summary['deviations'].append('conda packages pinned to %s versions only' % label)
                break
            log('conda install with %s versions failed' % label)
        else:
            raise EnvError('conda could not install: %s' % ', '.join(d for d, v in conda_specs))
    pipenv = dict(cenv, PIP_DISABLE_PIP_VERSION_CHECK='1')
    for d, v in pip_specs:
        if _run([py, '-m', 'pip', 'install', _pin(d, v, '==')], log=log, env=pipenv, check=False) != 0:
            if v and _run([py, '-m', 'pip', 'install', d], log=log, env=pipenv, check=False) == 0:
                summary['deviations'].append('%s (pip, unpinned; %s not available)' % (d, v))
            else:
                summary['skipped'].append('%s (pip install failed)' % d)

    # 3. git packages at their recorded commits (python/ goes on PYTHONPATH, bin/ on PATH, as the modules do)
    pypaths, binpaths, pkgdirs = [], [], {}
    for g in lock.get('git') or []:
        dest = os.path.join(srcdir, g['name'])
        if not g.get('url'):
            summary['skipped'].append('%s (no git URL recorded)' % g['name'])
            continue
        try:
            _clone(g['url'], g.get('commit'), dest, log=log)
        except EnvError as e:
            summary['skipped'].append('%s (%s)' % (g['name'], e))
            continue
        pkgdirs[g['name']] = dest
        if os.path.isdir(os.path.join(dest, 'python')):
            pypaths.append(os.path.join(dest, 'python'))
        else:
            _run([py, '-m', 'pip', 'install', '--no-deps', '-e', dest], log=log, env=pipenv)
        if os.path.isdir(os.path.join(dest, 'bin')):
            binpaths.append(os.path.join(dest, 'bin'))

    # 4. the code under test
    if code:
        code = os.path.abspath(os.path.expanduser(code))
    else:
        c = lock.get('code') or {}
        code = os.path.join(srcdir, 'apogee_drp')
        # the recorded commit (a local branch name at the capture site need not exist on GitHub)
        _clone(c.get('url') or 'https://github.com/sdss/apogee_drp.git', code_ref or c.get('commit') or 'daily',
               code, log=log)
    summary['code'] = code

    # 5. this harness
    harness = harness or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if os.path.exists(os.path.join(harness, 'setup.py')) or os.path.exists(os.path.join(harness, 'pyproject.toml')):
        _run([py, '-m', 'pip', 'install', '--no-deps', '-e', harness], log=log, env=pipenv)
    summary['harness'] = harness

    # 6. activate.sh and site.yaml
    os.makedirs(os.path.join(prefix, 'runs'), exist_ok=True)
    act = write_activate(prefix, envdir, code, pypaths, binpaths, lock, site_values or {}, pkgdirs)
    site = write_site(prefix, code, act, site_values or {})
    summary.update({'activate': act, 'site': site})
    with open(os.path.join(prefix, 'install.json'), 'w') as fh:
        json.dump(dict(summary, lock=lock.get('name'), python=pyver, conda=conda,
                       when=datetime.datetime.now().strftime('%Y-%m-%d %H:%M')), fh, indent=1)
    return summary


def ssh_url(url):
    """https://github.com/org/repo -> git@github.com:org/repo (for repositories that need an account)."""
    m = re.match(r'^https://([^/]+)/(.+)$', url or '')
    return 'git@%s:%s' % (m.group(1), m.group(2)) if m else url


def _clone(url, ref, dest, log=_log):
    """Clone anonymously over https; if that is refused (a private repository), over ssh with your key."""
    if not os.path.isdir(os.path.join(dest, '.git')):
        env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
        if _run(['git', 'clone', '--quiet', url, dest], log=log, check=False, env=env) != 0:
            shutil.rmtree(dest, ignore_errors=True)
            alt = ssh_url(url)
            if alt == url or _run(['git', 'clone', '--quiet', alt, dest], log=log, check=False,
                                  env=dict(env, GIT_SSH_COMMAND='ssh -o BatchMode=yes')) != 0:
                shutil.rmtree(dest, ignore_errors=True)
                raise EnvError('cannot clone %s (private repository? needs a GitHub account with access, '
                               'and an ssh key for %s)' % (url, alt))
    if ref:
        if _run(['git', '-C', dest, 'checkout', '--quiet', ref], log=log, check=False) != 0:
            _run(['git', '-C', dest, 'fetch', '--quiet', 'origin', ref], log=log)
            _run(['git', '-C', dest, 'checkout', '--quiet', 'FETCH_HEAD'], log=log)


# environment variables the site file and the pipeline need, and where install takes them from
DATA_VARS = [
    ('APOGEE_REDUX', 'reference', 'read-only APOGEE_REDUX tree: inputs and the comparison reference'),
    ('APOGEE_DATA_N', 'raw_apo', 'raw APO data (apR-*.apz)'),
    ('APOGEE_DATA_S', 'raw_lco', 'raw LCO data'),
    ('SDSSCORE_DIR', 'sdsscore', 'sdsscore checkout (FPS configuration summaries)'),
    ('PLATELIST_DIR', 'platelist', 'platelist checkout (plate-era plans and plugmaps)'),
]


def write_activate(prefix, envdir, code, pypaths, binpaths, lock, values, pkgdirs=None):
    path = os.path.join(prefix, 'activate.sh')
    lines = ['# Generated by `apvalidate env install`; source it (bash/zsh) to use this environment.',
             'export APVAL_PREFIX=%s' % shlex.quote(prefix),
             'export CONDA_PREFIX=%s' % shlex.quote(envdir),
             'export PATH=%s:$PATH' % ':'.join(shlex.quote(p) for p in
                                               [os.path.join(envdir, 'bin'), os.path.join(code, 'bin')] + binpaths),
             'export PYTHONPATH=%s${PYTHONPATH:+:$PYTHONPATH}' % ':'.join(
                 shlex.quote(p) for p in [os.path.join(code, 'python')] + pypaths),
             'export APOGEE_DRP_DIR=%s' % shlex.quote(code),
             'export APVAL_CODE=%s' % shlex.quote(code),
             'export APVAL_SITE=%s' % shlex.quote(os.path.join(prefix, 'site.yaml')),
             'export APVAL_ROOT=${APVAL_ROOT:-%s}' % shlex.quote(os.path.join(prefix, 'runs')),
             '', '# what the SDSS modules set: <PACKAGE>_DIR for each package, and version settings']
    for name, d in sorted((pkgdirs or {}).items()):
        lines.append('export %s_DIR=%s' % (re.sub(r'[^A-Za-z0-9]', '_', name).upper(), shlex.quote(d)))
    for k, v in sorted((lock.get('env') or {}).items()):
        lines.append('export %s=${%s:-%s}' % (k, k, shlex.quote(str(v))))
    lines += ['export SLURM_SCRATCH_DIR=${SLURM_SCRATCH_DIR:-%s}' % shlex.quote(os.path.join(prefix, 'slurm-scratch'))]
    sas = values.get('sas_base')
    lines.append(('export SAS_BASE_DIR=%s' % shlex.quote(sas)) if sas else
                 '# export SAS_BASE_DIR=/path/to/sas    # root of a SAS mirror (sdss_access paths)')
    lines += ['', '# data roots: edit these, or re-run install with --reference/--raw-apo/... to fill them in']
    for var, key, what in DATA_VARS:
        v = values.get(key) or os.environ.get(var)
        lines.append(('export %s=%s' % (var, shlex.quote(v))) if v else
                     '# export %s=/path/to/...    # %s' % (var, what))
    known = {v for v, _, _ in DATA_VARS} | {'APOGEE_DRP_DIR', 'PYTHONPATH', 'PATH'}
    other = [v for v in lock.get('envvars') or [] if v not in known]
    if other:
        lines += ['', '# other variables the code reads (set them if your stages need them):',
                  '#   ' + ' '.join(other)]
    with open(path, 'w') as fh:
        fh.write('\n'.join(lines) + '\n')
    return path


def write_site(prefix, code, activate, values):
    path = os.path.join(prefix, 'site.yaml')
    if os.path.exists(path):
        return path                                       # never overwrite a site file someone has edited
    s = values.get('slurm') or {}
    site = {
        'site': {
            'reference': '${APOGEE_REDUX}',
            'code': code,
            'raw': {'apo': '${APOGEE_DATA_N:-/nonexistent/apo}', 'lco': '${APOGEE_DATA_S:-/nonexistent/lco}'},
            'protected': ['${APOGEE_REDUX}', '${APOGEE_DATA_N:-/nonexistent/apo}', '${APOGEE_DATA_S:-/nonexistent/lco}',
                          '${SDSSCORE_DIR:-/nonexistent}', '${PLATELIST_DIR:-/nonexistent}'],
            'setup': ['source %s' % activate],
            'batch_setup': ['source %s' % activate],
            'max_copy_gb': 60,
        },
        'db': {'mode': values.get('db_mode') or 'private'},
        'exec': {'backend': 'local', 'workers': int(values.get('workers') or 8)},
    }
    if s:
        site['exec']['slurm'] = dict({'nodes': 1, 'ntasks': 8, 'mem': '48G', 'max_nodes': 4, 'forbid': ['fast']}, **s)
    with open(path, 'w') as fh:
        fh.write('# Site file written by `apvalidate env install`. Use it as `site: %s` in a run config.\n'
                 '# db.mode: private needs the SDSS database (pipelines.sdss.org) for reads; without it use\n'
                 '# replay (with a dbcache/seed from a site that has it) or stub.\n' % path)
        yaml.safe_dump(site, fh, sort_keys=False, default_flow_style=False, width=110)
    return path


# ------------------------------------------------------------------------------------------- doctor

def same_version(have, want):
    """'2.8.6 (dt dec pq3)' == '2.8.6', '1.0.0' == '1.0', '2020.12.05' == '2020.12.5'; '0.0.0' matches anything."""
    def norm(v):
        parts = [p.lstrip('0') or '0' for p in re.split(r'[.+-]', str(v).split()[0]) if p]
        while len(parts) > 1 and parts[-1] == '0':
            parts.pop()
        return parts
    if str(want) in ('0.0.0', 'None', ''):
        return True
    return norm(have) == norm(want)


STAGE_DIRS = ('python/apogee_drp/apred/', 'python/apogee_drp/utils/', 'python/apogee_drp/database/', 'bin/')
NON_STAGE = ('python/apogee_drp/apred/apquick', 'bin/pbsstat')


def is_stage_module(rel):
    """Is this file (relative to the checkout) part of what the validation stages run?"""
    rel = rel.replace(os.sep, '/')
    return rel.startswith(STAGE_DIRS) and not rel.startswith(NON_STAGE)


_CHECK = r'''
import importlib, json, os, shutil, subprocess, sys, tempfile
lock = json.loads(sys.argv[1]); paths = json.loads(sys.argv[2]); deep = sys.argv[3] == '1'
out = {'python': '%d.%d.%d' % sys.version_info[:3], 'imports': {}, 'tools': {}, 'envvars': {}, 'paths': {}}
want = {}
skip = set(lock.get('no_install', []))
for e in lock.get('packages', []):
    if e.get('dist') in skip: continue
    for m in e.get('modules', []): want[m] = e.get('version')
for g in lock.get('git', []):
    for m in g.get('modules', []): want[m] = {'commit': g.get('commit')}
def _head(f):
    d = os.path.dirname(os.path.abspath(f or '.'))
    for _ in range(8):
        if os.path.exists(os.path.join(d, '.git')):
            r = subprocess.run(['git', '-c', 'safe.directory=*', '-C', d, 'rev-parse', 'HEAD'],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True)
            return r.stdout.strip() or None
        d = os.path.dirname(d)
    return None
for m in sorted(want):
    try:
        mod = importlib.import_module(m)
        f = getattr(mod, '__file__', None) or (list(getattr(mod, '__path__', []) or [None])[0])
        w = want[m]
        if isinstance(w, dict):
            out['imports'][m] = {'ok': True, 'version': (_head(f) or '')[:12], 'want': (w.get('commit') or '')[:12],
                                 'file': f}
        else:
            out['imports'][m] = {'ok': True, 'version': str(getattr(mod, '__version__', '') or ''), 'want': w,
                                 'file': f}
    except BaseException as e:            # some packages sys.exit() on import when an env var is missing
        out['imports'][m] = {'ok': False, 'error': '%s: %s' % (type(e).__name__, str(e)[:200]), 'want': want[m]}
for t, info in lock.get('tools', {}).items():
    out['tools'][t] = {'path': shutil.which(t), 'optional': info.get('optional', False)}
for v in lock.get('envvars', []):
    out['envvars'][v] = os.environ.get(v)
for k, p in paths.items():
    out['paths'][k] = {'path': p, 'exists': bool(p) and os.path.exists(p), 'readable': bool(p) and os.access(p, os.R_OK),
                       'writable': bool(p) and os.access(p, os.W_OK)}
if deep and shutil.which('initdb') and shutil.which('pg_ctl'):
    d = tempfile.mkdtemp(prefix='apval-doctor-')
    try:
        r = subprocess.run(['initdb', '-D', d + '/data', '-U', 'apval', '--auth=trust'], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, universal_newlines=True)
        ok = r.returncode == 0
        if ok:
            import socket
            so = socket.socket(); so.bind(('127.0.0.1', 0)); port = so.getsockname()[1]; so.close()
            r = subprocess.run(['pg_ctl', '-D', d + '/data', '-o', '-p %d -k %s -c listen_addresses=' % (port, d), '-w',
                                '-l', d + '/log', 'start'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               universal_newlines=True)
            ok = r.returncode == 0
            subprocess.run(['pg_ctl', '-D', d + '/data', '-m', 'fast', 'stop'], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        out['postgres'] = {'ok': ok, 'detail': '' if ok else r.stdout[-400:]}
    finally:
        shutil.rmtree(d, ignore_errors=True)
print('APVAL-DOCTOR ' + json.dumps(out))
'''


def doctor(cfg, lock, deep=False, log=print):
    """Check the site's task environment against a lock. Returns (ok, report_lines)."""
    site = cfg['site']
    setup = list(site.get('setup') or [])
    paths = {'reference': site.get('reference'), 'code': site.get('code') or os.environ.get('APVAL_CODE'),
             'root': cfg.get('root')}
    for k, v in (site.get('raw') or {}).items():
        paths['raw.%s' % k] = v
    script = '; '.join(setup + ['exec python -c %s %s %s %s' % (
        shlex.quote(_CHECK), shlex.quote(json.dumps(lock)), shlex.quote(json.dumps(paths)), '1' if deep else '0')])
    p = subprocess.run(['bash', '-c', script], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True)
    line = [l for l in p.stdout.splitlines() if l.startswith('APVAL-DOCTOR ')]
    if not line:
        return False, ['FAIL could not run Python in the site environment (setup: %s)' % setup,
                       (p.stderr or p.stdout)[-1500:]]
    r = json.loads(line[-1][len('APVAL-DOCTOR '):])
    r['imports'] = {m: i for m, i in r['imports'].items()
                    if not any(m in e.get('modules', []) for e in lock.get('packages') or [] if e.get('dist') in NO_INSTALL)}
    rows, blockers = [], 0

    def row(status, what, detail=''):
        rows.append('%-5s %-28s %s' % (status, what, detail))

    major = tuple(int(x) for x in r['python'].split('.')[:2])
    want = '.'.join(str(lock.get('python', '')).split('.')[:2])
    if major < (3, 8):
        row('FAIL', 'python %s' % r['python'], 'the write guard needs Python >= 3.8 (audit hooks)')
        blockers += 1
    else:
        row('OK' if r['python'].startswith(want) else 'WARN', 'python %s' % r['python'],
            '' if r['python'].startswith(want) else 'reference site runs %s' % lock.get('python'))
    used = {}
    for e in (lock.get('packages') or []) + (lock.get('git') or []):
        for m, files in (e.get('used_by') or {}).items():
            used[m] = files
    for m, i in sorted(r['imports'].items()):
        if not i['ok']:
            files = used.get(m)
            if files is not None and not any(is_stage_module(f) for f in files):
                row('WARN', 'import %s' % m, '%s; only imported by %s (not used by the validation stages)'
                    % (i['error'], ', '.join(files)))
            else:
                row('FAIL', 'import %s' % m, i['error'] + ('' if not files else ' (imported by %s)' % ', '.join(files[:4])))
                blockers += 1
        elif i.get('want') and i.get('version') and not same_version(i['version'], i['want']):
            row('WARN', 'import %s' % m, '%s %s, reference site has %s' % (
                'commit' if len(str(i['want'])) == 12 and re.fullmatch('[0-9a-f]+', str(i['want'])) else 'version',
                i['version'], i['want']))
        else:
            row('OK', 'import %s' % m, i.get('version') or '')
    for t, i in sorted(r['tools'].items()):
        if i['path']:
            row('OK', 'tool %s' % t, i['path'])
        else:
            row('WARN' if i['optional'] else 'FAIL', 'tool %s' % t, 'not on PATH' + (
                ' (only IDL stages need it)' if i['optional'] else ''))
            blockers += 0 if i['optional'] else 1
    for k, i in sorted(r['paths'].items()):
        if not i['path']:
            row('WARN' if k in ('root',) or k.startswith('raw.') else 'FAIL', k, 'not set')
            blockers += 0 if k in ('root',) or k.startswith('raw.') else 1
        elif not i['exists'] or not i['readable']:
            bad = k in ('reference', 'code')
            row('FAIL' if bad else 'WARN', k, '%s %s' % (i['path'], 'missing' if not i['exists'] else 'not readable'))
            blockers += 1 if bad else 0
        else:
            row('OK', k, i['path'])
    unset = [v for v, val in sorted(r['envvars'].items()) if not val]
    if unset:
        row('INFO', 'env vars not set', ' '.join(unset))
    if 'postgres' in r:
        row('OK' if r['postgres']['ok'] else 'FAIL', 'postgres initdb/start', r['postgres'].get('detail', ''))
        blockers += 0 if r['postgres']['ok'] else 1
    if cfg.get('db', {}).get('mode') == 'private':
        row('INFO', 'db.mode private', 'stages read catalogdb/targetdb from %s (read-only); without access use replay'
            % (cfg['db'].get('real_host') or 'the SDSS database'))
    rows.append('')
    rows.append('%s: %d blocking problem(s)' % ('READY' if not blockers else 'NOT READY', blockers))
    return blockers == 0, rows

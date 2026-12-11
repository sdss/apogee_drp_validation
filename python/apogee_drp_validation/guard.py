"""Runtime guard installed in every pipeline process of an apvalidate run.

Loaded by ``RUN/shim/sitecustomize.py`` *by file path* (so that importing it does not import the
``apogee_drp`` package before the patches are in place). Standard library only at import time.

What it does, when ``APVAL_RUN`` is set and ``$APVAL_RUN/guard.json`` exists:

* **Writes**: a ``sys.addaudithook`` hook refuses (``PermissionError``) any write, delete, rename,
  mkdir, chmod, link... whose real path is under a protected root (production redux, raw data,
  production code). Writes outside the run and outside protected roots are logged once per directory.
* **Subprocesses**: logged; ``mail``/``sendmail`` refused; ``sbatch``/``srun``/``salloc`` refused with
  the local backend; ``idl`` logged as unguarded.
* **Email**: ``smtplib.SMTP``/``SMTP_SSL`` and ``apogee_drp.utils.email.send`` write to ``email.log``.
* **Database**: every ``psycopg2.connect`` that is not to the private DB is forced read-only;
  ``apogee_drp.database.apogeedb.DBSession`` uses the private DB for the ``apogee_drp`` schema and the
  real DB (read-only, recorded) or a replay cache for other schemas; ``stub`` mode needs no DB at all.
* **Slurm**: ``apogee_drp.utils.slurm.SLURMDIR`` is moved into the run; ``submit`` is policy-checked
  (no ``*fast*`` account/qos, node cap) or, with the local backend, runs the task table locally.
"""
import hashlib
import json
import os
import sys
import threading
import time

_STATE = {'installed': False}
_TLS = threading.local()
_CFG = {}
_PROTECTED = ()
_RUN = ''
_LOGDIR = ''
_OUTSIDE_SEEN = set()

_O_WRITE = 0
for _f in ('O_WRONLY', 'O_RDWR', 'O_CREAT', 'O_TRUNC', 'O_APPEND'):
    _O_WRITE |= getattr(os, _f, 0)

_PATH_EVENTS = {          # event -> indices of path arguments that are written
    'os.remove': (0,), 'os.rmdir': (0,), 'os.mkdir': (0,), 'os.chmod': (0,), 'os.chown': (0,),
    'os.truncate': (0,), 'os.utime': (0,), 'os.rename': (0, 1), 'os.symlink': (1,),
    'os.link': (0, 1), 'shutil.copyfile': (1,), 'shutil.copytree': (1,), 'shutil.rmtree': (0,),
    'shutil.move': (0, 1), 'shutil.chown': (0,), 'os.removexattr': (0,), 'os.setxattr': (0,),
}
_PROC_EVENTS = ('subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn', 'os.spawn')
_MAILERS = ('mail', 'mailx', 'sendmail', 'mutt', 'msmtp')
_SLURM_CMDS = ('sbatch', 'srun', 'salloc')


class GuardError(PermissionError):
    pass


# --------------------------------------------------------------------------------------------
# logging

def _log(name, kind, text):
    """Append one line to RUN/logs/<name>. Never raises; re-entrancy safe."""
    if getattr(_TLS, 'busy', False) or not _LOGDIR:
        return
    _TLS.busy = True
    try:
        with open(os.path.join(_LOGDIR, name), 'a') as fh:
            fh.write('%s %d %s %s\n' % (time.strftime('%Y-%m-%dT%H:%M:%S'), os.getpid(), kind,
                                         ' '.join(str(text).split())[:400]))
    except Exception:
        pass
    finally:
        _TLS.busy = False


# --------------------------------------------------------------------------------------------
# path checks

def _norm(p):
    if isinstance(p, int) or p is None:
        return None
    try:
        p = os.fspath(p)
    except TypeError:
        return None
    if isinstance(p, bytes):
        p = p.decode('utf-8', 'surrogateescape')
    return os.path.realpath(os.path.abspath(p))


def is_protected(path, protected=None):
    rp = _norm(path)
    if rp is None:
        return False
    for root in (_PROTECTED if protected is None else protected):
        if rp == root or rp.startswith(root.rstrip(os.sep) + os.sep):
            return True
    return False


def _inside(rp, root):
    return rp == root or rp.startswith(root.rstrip(os.sep) + os.sep)


def _check_write(event, path):
    rp = _norm(path)
    if rp is None:
        return
    for root in _PROTECTED:
        if _inside(rp, root):
            _log('guard.log', 'DENY', '%s %s (protected root %s)' % (event, rp, root))
            raise GuardError('apvalidate guard: %s on protected path %s' % (event, rp))
    if _RUN and _inside(rp, _RUN):
        return
    d = os.path.dirname(rp)
    if d not in _OUTSIDE_SEEN:
        _OUTSIDE_SEEN.add(d)
        _log('guard.log', 'OUTSIDE', '%s %s' % (event, rp))


_SHELLS = ('sh', 'bash', 'dash', 'zsh', 'ksh', 'csh', 'tcsh')


def _script_commands(text):
    """Command names at command positions of a shell script string (first word, after ; | & ( ` etc.)."""
    import re
    names = []
    for seg in re.split(r'[;|&()`\n]+|\$\(', text):
        words = seg.split()
        while words and '=' in words[0] and not words[0].startswith('='):
            words = words[1:]                 # VAR=value prefixes
        if words and words[0] in ('exec', 'nohup', 'env', 'time', 'command', 'nice'):
            words = words[1:]
        if words:
            names.append(os.path.basename(words[0]))
    return names


def _command_names(cmd, exe=None):
    if isinstance(cmd, (str, bytes)):
        text = os.fsdecode(cmd)
        return text, _script_commands(text)
    parts = [os.fsdecode(c) if isinstance(c, bytes) else str(c) for c in cmd]
    text = ' '.join(parts)
    names = [os.path.basename(parts[0])] if parts else []
    if names and names[0] in _SHELLS and '-c' in parts[1:]:
        i = parts.index('-c', 1)
        if i + 1 < len(parts):
            names += _script_commands(parts[i + 1])
    if exe:
        names.append(os.path.basename(os.fsdecode(exe) if isinstance(exe, bytes) else str(exe)))
    return text, names


def _check_proc(event, args):
    if event == 'os.system':
        text, names = _command_names(args[0])
    else:
        cmd = args[1] if len(args) > 1 else args[0]
        text, names = _command_names(cmd, args[0] if event != 'os.system' else None)
    first = names[0] if names else ''
    _log('guard.log', 'PROC', text)
    if any(n in _MAILERS for n in names):
        _log('guard.log', 'DENY', 'mail command: ' + text)
        raise GuardError('apvalidate guard: sending mail is not allowed (%s)' % text[:80])
    if _CFG.get('backend') == 'local' and any(n in _SLURM_CMDS for n in names):
        _log('guard.log', 'DENY', 'slurm command with local backend: ' + text)
        raise GuardError('apvalidate guard: %s is not allowed with the local backend' % text[:80])
    if any(n in ('idl', 'idlde') for n in names):
        _log('guard.log', 'UNGUARDED', 'IDL process (writes not checked in-process): ' + text)


def _audit(event, args):
    if getattr(_TLS, 'busy', False):
        return
    if event == 'open':
        if len(args) >= 3 and isinstance(args[2], int) and (args[2] & _O_WRITE):
            _check_write('open', args[0])
        elif len(args) >= 2 and isinstance(args[1], str) and any(c in args[1] for c in 'wax+'):
            _check_write('open', args[0])
        return
    idx = _PATH_EVENTS.get(event)
    if idx is not None:
        if event == 'os.link':
            # a hard link to a protected file would let a later write modify production
            if is_protected(args[0]):
                _log('guard.log', 'DENY', 'os.link from protected %s' % (args[0],))
                raise GuardError('apvalidate guard: hard link to protected path %s' % (args[0],))
            _check_write(event, args[1])
            return
        for i in idx:
            if i < len(args):
                _check_write(event, args[i])
        return
    if event in _PROC_EVENTS:
        _check_proc(event, args)


# --------------------------------------------------------------------------------------------
# email

class _FakeSMTP(object):
    def __init__(self, host='', port=0, *a, **k):
        self.host = host
        _log('email.log', 'SMTP-CONNECT', '%s:%s (captured, no connection made)' % (host, port))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __getattr__(self, name):          # ehlo, starttls, login, set_debuglevel...
        return lambda *a, **k: (250, b'apvalidate')

    def sendmail(self, from_addr, to_addrs, msg, *a, **k):
        _record_email(to_addrs, '(raw smtp)', msg if isinstance(msg, str) else repr(msg)[:2000], from_addr)
        return {}

    def send_message(self, msg, from_addr=None, to_addrs=None, *a, **k):
        _record_email(to_addrs or msg.get('To'), msg.get('Subject'), str(msg)[:2000], from_addr)
        return {}

    def quit(self):
        return (221, b'bye')

    def close(self):
        pass


def _record_email(to, subject, message, sender=None, files=None):
    _log('email.log', 'EMAIL', 'to=%s subject=%s' % (to, subject))
    if getattr(_TLS, 'busy', False):
        return
    _TLS.busy = True
    try:
        with open(os.path.join(_LOGDIR, 'email_messages.log'), 'a') as fh:
            fh.write('=== %s pid=%d from=%s to=%s subject=%s files=%s\n%s\n' % (
                time.ctime(), os.getpid(), sender, to, subject, files, message))
    except Exception:
        pass
    finally:
        _TLS.busy = False


def _patch_smtplib():
    try:
        import smtplib
    except Exception:
        return
    smtplib.SMTP = _FakeSMTP
    smtplib.SMTP_SSL = _FakeSMTP
    smtplib.LMTP = _FakeSMTP


def _patch_email(mod):
    def send(send_to, subject='', message='', msgtype='html', files=None, send_from=None, **kw):
        _record_email(send_to, subject, message, send_from, files)
    mod.send = send


# --------------------------------------------------------------------------------------------
# database

def _private_params():
    db = _CFG.get('db', {})
    pw = ''
    pwf = db.get('password_file')
    if pwf and os.path.exists(pwf):
        with open(pwf) as fh:
            pw = fh.read().strip()
    host = db.get('host')
    hostfile = db.get('host_file')
    if hostfile and os.path.exists(hostfile):
        with open(hostfile) as fh:
            host = fh.read().strip() or host
    return dict(host=host, port=int(db.get('port', 0)), user=db.get('user'), password=pw,
                dbname=db.get('dbname', 'sdss5db'))


def _is_private(params):
    db = _CFG.get('db', {})
    if db.get('mode') not in ('private', 'replay'):
        return False
    try:
        port = int(params.get('port') or 5432)
    except ValueError:
        return False
    hosts = set(db.get('hosts', []))
    hf = db.get('host_file')
    if hf and os.path.exists(hf):
        with open(hf) as fh:
            hosts.add(fh.read().strip())
    return port == int(db.get('port', -1)) and params.get('host') in hosts


def _patch_psycopg2(mod):
    real_connect = mod.connect
    _STATE['real_connect'] = real_connect

    def connect(dsn=None, connection_factory=None, cursor_factory=None, **kwargs):
        try:
            from psycopg2.extensions import make_dsn, parse_dsn
            params = parse_dsn(make_dsn(dsn, **kwargs))
        except Exception:
            params = dict(kwargs)
        if _is_private(params):
            _log('route.log', 'CONNECT-PRIVATE', '%s:%s' % (params.get('host'), params.get('port')))
        else:
            opts = params.get('options', '')
            if 'default_transaction_read_only' not in opts:
                params['options'] = (opts + ' -c default_transaction_read_only=on').strip()
            _log('route.log', 'CONNECT-REAL-RO', '%s:%s/%s' % (params.get('host'), params.get('port'),
                                                              params.get('dbname')))
        kw = {}
        if connection_factory is not None:
            kw['connection_factory'] = connection_factory
        if cursor_factory is not None:
            kw['cursor_factory'] = cursor_factory
        return real_connect(**dict(params, **kw))
    mod.connect = connect


_EXT_SCHEMAS = ('catalogdb', 'targetdb', 'sdss_id', 'minidb', 'opsdb', 'vizdb', 'sandbox', 'astra',
                'mos_target', 'public')


def classify_query(sql=None, table=None, cols=None):
    """Return 'external' (only non-apogee_drp schemas), 'private' or 'mixed'."""
    import re
    text = ' '.join(str(x) for x in (sql, table, cols) if x)
    low = text.lower()
    ext = bool(re.search(r'\b(%s)\w*\.' % '|'.join(_EXT_SCHEMAS), low))
    if table is not None and '.' in str(table) and not str(table).lower().startswith('apogee_drp.'):
        ext = True
    local = ('apogee_drp.' in low) or (table is not None and '.' not in str(table))
    if ext and not local:
        return 'external'
    if ext and local:
        return 'mixed'
    return 'private'


def _cache_key(sql, table, cols, where, groupby, fmt):
    blob = json.dumps([sql, table, cols, where, groupby, fmt], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()


def _cache_get(key):
    import pickle
    f = os.path.join(_CFG.get('dbcache', ''), key + '.pkl')
    if os.path.exists(f):
        with open(f, 'rb') as fh:
            return True, pickle.load(fh)
    return False, None


def _cache_put(key, text, value):
    import pickle
    d = _CFG.get('dbcache')
    if not d:
        return
    try:
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, '%s.%d.tmp' % (key, os.getpid()))
        with open(tmp, 'wb') as fh:
            pickle.dump(value, fh, protocol=2)
        os.replace(tmp, os.path.join(d, key + '.pkl'))
        with open(os.path.join(d, 'index.jsonl'), 'a') as fh:
            fh.write(json.dumps({'key': key, 'query': text[:2000]}) + '\n')
    except Exception as e:
        _log('route.log', 'CACHE-ERROR', '%s %s' % (key, e))


def _patch_apogeedb(mod):
    DB = mod.DBSession
    mode = _CFG.get('db', {}).get('mode', 'private')
    oquery = DB.query
    oclose = DB.close
    real = _CFG.get('db', {}).get('real', {})

    def open_(self):
        self._apval_real = None
        if mode == 'stub':
            self.connection = None
            return
        rc = _STATE.get('real_connect')
        if rc is None:
            import psycopg2
            rc = _STATE.get('real_connect', psycopg2.connect)
        self.connection = rc(**_private_params())

    def realconn(self):
        if getattr(self, '_apval_real', None) is None:
            import psycopg2
            self._apval_real = psycopg2.connect(host=real.get('host', self.dbhost),
                                                port=str(real.get('port', 5432)),
                                                user=real.get('user', self.dbuser) or '',
                                                password='', dbname=real.get('dbname', self.database))
        return self._apval_real

    def query(self, table=None, cols='*', where=None, groupby=None, sql=None, fmt='numpy', verbose=False):
        kind = classify_query(sql, table, cols)
        text = sql or 'SELECT %s FROM %s WHERE %s' % (cols, table, where)
        kw = dict(table=table, cols=cols, where=where, groupby=groupby, sql=sql, fmt=fmt, verbose=verbose)
        if kind == 'external':
            key = _cache_key(sql, table, cols, where, groupby, fmt)
            if mode in ('replay', 'stub'):
                hit, val = _cache_get(key)
                if hit:
                    _log('route.log', 'REPLAY', text)
                    return val
                if mode == 'replay':
                    _log('route.log', 'REPLAY-MISS', text)
                    raise RuntimeError('apvalidate replay: no recorded result for query: ' + text[:300])
                _log('route.log', 'STUB-EMPTY', text)
                import numpy as np
                return np.array([])
            _log('route.log', 'REAL-RO', text)
            local = self.connection
            self.connection = realconn(self)
            try:
                val = oquery(self, **kw)
            finally:
                self.connection = local
            _cache_put(key, text, val)
            return val
        if mode == 'stub':
            _log('route.log', 'STUB-EMPTY', text)
            import numpy as np
            return np.array([])
        _log('route.log', 'MIXED-LOCAL' if kind == 'mixed' else 'LOCAL', text)
        return oquery(self, **kw)

    def close(self):
        r = getattr(self, '_apval_real', None)
        if r is not None:
            try:
                r.close()
            except Exception:
                pass
            self._apval_real = None
        if self.connection is None:
            return
        return oclose(self)

    def wrap(name):
        orig = getattr(DB, name, None)
        if orig is None:
            return

        def f(self, table, cat, *a, **k):
            n = len(cat) if hasattr(cat, '__len__') else '?'
            _log('route.log', name.upper(), '%s n=%s' % (table, n))
            if mode == 'stub':
                try:
                    cols = list(getattr(getattr(cat, 'dtype', None), 'names', None) or [])
                except Exception:
                    cols = []
                _log('db_stub.jsonl', 'WRITE', json.dumps({'op': name, 'table': table, 'n': n, 'cols': cols}))
                return None
            return orig(self, table, cat, *a, **k)
        setattr(DB, name, f)

    for name in ('ingest', 'update', 'delete'):
        wrap(name)
    DB.open, DB.query, DB.close = open_, query, close


# --------------------------------------------------------------------------------------------
# slurm

def _policy_fix(kw, label):
    s = _CFG.get('slurm', {})
    forbid = [f.lower() for f in s.get('forbid', ['fast'])]
    changes = []
    for key, default in (('alloc', s.get('account', 'sdss-np')), ('qos', s.get('qos', 'sdss')),
                         ('partition', s.get('partition', 'sdss-np')), ('account', s.get('account', 'sdss-np'))):
        if key in kw and any(f and f in str(kw[key]).lower() for f in forbid):
            changes.append('%s %s->%s' % (key, kw[key], default))
            kw[key] = default
    if 'qos' not in kw:
        kw['qos'] = s.get('qos', 'sdss')          # utils.slurm.submit defaults to sdss-fast
        changes.append('qos (default sdss-fast)->%s' % kw['qos'])
    maxn = int(s.get('max_nodes', 4))
    if int(kw.get('nodes', 1) or 1) > maxn:
        changes.append('nodes %s->%d' % (kw.get('nodes'), maxn))
        kw['nodes'] = maxn
    _log('slurm.log', 'POLICY', '%s %s' % (label, '; '.join(changes) or 'ok'))
    return kw


def run_tasks_locally(tasks, label, workers=4):
    """Run a utils.slurm task table (cmd, outfile, errfile, dir) with a local process pool."""
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    cols = getattr(tasks, 'colnames', None) or list(getattr(getattr(tasks, 'dtype', None), 'names', []) or [])
    rows = []
    for i in range(len(tasks)):
        t = tasks[i]
        get = (lambda k: t[k] if k in cols else None)
        rows.append((str(get('cmd')), get('outfile'), get('errfile'), get('dir')))

    def one(i_row):
        i, (cmd, out, err, d) = i_row
        t0 = time.time()
        fo = open(str(out), 'w') if out else subprocess.DEVNULL
        fe = open(str(err), 'w') if err else subprocess.DEVNULL
        try:
            rc = subprocess.call(cmd, shell=True, stdout=fo, stderr=fe,
                                 cwd=str(d) if d and str(d).strip() and os.path.isdir(str(d)) else None)
        finally:
            for f in (fo, fe):
                if hasattr(f, 'close'):
                    f.close()
        _log('slurm.log', 'TASK', '%s #%d rc=%d %.0fs %s' % (label, i, rc, time.time() - t0, cmd))
        return rc
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
        rcs = list(ex.map(one, enumerate(rows)))
    return rcs


def _patch_slurm(mod):
    mod.SLURMDIR = os.path.join(_RUN, 'slurm') + os.sep
    osubmit = mod.submit
    oqueue_wait = getattr(mod, 'queue_wait', None)
    backend = _CFG.get('backend', 'local')

    def submit(tasks, label, *a, **kw):
        kw = _policy_fix(kw, label)
        if backend == 'local':
            key = 'local%d' % int(time.time() * 1000)
            _log('slurm.log', 'SUBMIT-LOCAL', '%s ntasks=%d key=%s' % (label, len(tasks), key))
            rcs = run_tasks_locally(tasks, label, workers=_CFG.get('workers', 4))
            _log('slurm.log', 'DONE-LOCAL', '%s failed=%d' % (label, sum(1 for r in rcs if r != 0)))
            return key, key
        _log('slurm.log', 'SUBMIT', '%s ntasks=%d %s' % (label, len(tasks), kw))
        return osubmit(tasks, label, *a, **kw)

    def queue_wait(label, key, jobid, *a, **kw):
        if str(jobid).startswith('local'):
            return None
        return oqueue_wait(label, key, jobid, *a, **kw)
    mod.submit = submit
    if oqueue_wait is not None:
        mod.queue_wait = queue_wait


def _patch_extslurm(mod):
    """The external ``slurm`` package (``from slurm import queue``): police it the same way."""
    q = getattr(mod, 'queue', None)
    if q is None:
        return
    oinit = q.__init__

    def init(self, *a, **kw):
        kw = _policy_fix(kw, 'slurm.queue')
        return oinit(self, *a, **kw)
    q.__init__ = init
    if _CFG.get('backend') == 'local' and hasattr(q, 'commit'):
        def commit(self, *a, **kw):
            _log('slurm.log', 'DENY', 'slurm.queue.commit with local backend')
            raise GuardError('apvalidate guard: slurm.queue submission with the local backend')
        q.commit = commit


# --------------------------------------------------------------------------------------------
# import hook

_PATCHES = {
    'psycopg2': _patch_psycopg2,
    'apogee_drp.database.apogeedb': _patch_apogeedb,
    'apogee_drp.utils.email': _patch_email,
    'apogee_drp.utils.slurm': _patch_slurm,
    'slurm': _patch_extslurm,
}


class _Hook(object):
    """Meta-path finder that runs a patch function right after a target module executes."""

    def find_spec(self, name, path=None, target=None):
        if name not in _PATCHES:
            return None
        import importlib.util
        sys.meta_path.remove(self)
        try:
            spec = importlib.util.find_spec(name)
        finally:
            sys.meta_path.insert(0, self)
        if spec is None or spec.loader is None or not hasattr(spec.loader, 'exec_module'):
            return spec
        oexec = spec.loader.exec_module
        patch = _PATCHES[name]

        def exec_module(module, _o=oexec, _p=patch, _n=name):
            _o(module)
            try:
                _p(module)
                _log('guard.log', 'PATCHED', _n)
            except Exception as e:      # a failed patch must stop the process, not run unguarded
                _log('guard.log', 'PATCH-FAILED', '%s %r' % (_n, e))
                raise
        spec.loader.exec_module = exec_module
        return spec

    def find_module(self, name, path=None):   # py<3.4 protocol, unused
        return None


def load_config(run):
    with open(os.path.join(run, 'guard.json')) as fh:
        return json.load(fh)


def install(run=None, cfg=None):
    """Install the guard in this process. Idempotent."""
    global _CFG, _PROTECTED, _RUN, _LOGDIR
    if _STATE['installed']:
        return True
    run = run or os.environ.get('APVAL_RUN')
    if not run:
        return False
    _CFG = cfg if cfg is not None else load_config(run)
    _RUN = os.path.realpath(_CFG.get('run', run))
    _LOGDIR = _CFG.get('logdir') or os.path.join(_RUN, 'logs')
    roots = set()
    for p in _CFG.get('protected', []):
        if p:
            roots.add(os.path.realpath(os.path.abspath(p)))
            roots.add(os.path.abspath(p).rstrip(os.sep))
    # never protect the run itself (setup refuses overlapping configs; this is a second check)
    _PROTECTED = tuple(sorted(r for r in roots if not _inside(_RUN, r) or r == ''))
    if len(_PROTECTED) != len(roots):
        _log('guard.log', 'WARN', 'run directory lies inside a protected root; that root is ignored')
    _patch_smtplib()
    if 'psycopg2' in sys.modules:
        _patch_psycopg2(sys.modules['psycopg2'])
    for name in ('apogee_drp.database.apogeedb', 'apogee_drp.utils.email', 'apogee_drp.utils.slurm'):
        if name in sys.modules:
            _PATCHES[name](sys.modules[name])
    sys.meta_path.insert(0, _Hook())
    sys.addaudithook(_audit)
    _STATE['installed'] = True
    _log('guard.log', 'GUARD', 'pid=%d argv=%s' % (os.getpid(), ' '.join(sys.argv)[:300]))
    return True


def installed():
    return _STATE['installed']

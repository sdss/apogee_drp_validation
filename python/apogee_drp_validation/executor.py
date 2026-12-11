"""Run task commands locally (process pool) or as srun steps inside a Slurm allocation."""
import os
import re
import shlex
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

TRACEBACK = re.compile(r'^Traceback \(most recent call last\):', re.M)


class Task(object):
    def __init__(self, stage, unit, cmd, log, cwd=None, expect=None):
        self.stage = stage
        self.unit = str(unit)
        self.cmd = cmd                  # list of args
        self.log = log
        self.cwd = cwd
        self.expect = expect or []      # absolute paths/globs that must exist afterwards
        self.result = {}

    @property
    def name(self):
        return '%s:%s' % (self.stage, self.unit)


def _wrap(cmd, setup, overrides=None):
    """Run site setup lines first, then re-apply the sandbox env (a module load must not undo it)."""
    if not setup:
        return cmd
    exports = ['export %s=%s' % (k, shlex.quote(v)) for k, v in sorted((overrides or {}).items())]
    script = '; '.join(list(setup) + exports) + '; exec "$@"'
    return ['bash', '-c', script, 'apvalidate-task'] + list(cmd)


def _srun(cmd, cfg):
    return ['srun', '--nodes=1', '--ntasks=1', '--exclusive', '--kill-on-bad-exit=1'] + list(cmd)


def run_one(task, env, cfg, lock=None, log=print, overrides=None):
    import glob
    setup = cfg['site'].get('setup') or []
    cmd = _wrap(task.cmd, setup, overrides)
    if cfg['exec']['backend'] == 'slurm' and os.environ.get('SLURM_JOB_ID') and \
            int(cfg['exec']['slurm'].get('nodes', 1)) > 1:
        cmd = _srun(cmd, cfg)
    os.makedirs(os.path.dirname(task.log), exist_ok=True)
    t0 = time.time()
    timeout = float(cfg['exec'].get('timeout') or 0)
    with open(task.log, 'w') as fh:
        fh.write('# apvalidate task %s\n# cmd: %s\n# cwd: %s\n# start: %s\n' % (
            task.name, ' '.join(shlex.quote(c) for c in cmd), task.cwd or os.getcwd(), time.ctime(t0)))
        fh.flush()
        p = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, env=env, cwd=task.cwd)
        killed = False
        if timeout > 0:
            def _kill():
                nonlocal killed
                killed = True
                p.kill()
            timer = threading.Timer(timeout, _kill)
            timer.start()
        _, status, ru = os.wait4(p.pid, 0)
        p.returncode = os.waitstatus_to_exitcode(status) if hasattr(os, 'waitstatus_to_exitcode') else \
            (status >> 8 if os.WIFEXITED(status) else -os.WTERMSIG(status))
        if timeout > 0:
            timer.cancel()
    wall = time.time() - t0
    with open(task.log, errors='replace') as fh:
        text = fh.read()
    tracebacks = len(TRACEBACK.findall(text))
    missing = [e for e in task.expect if not glob.glob(e)]
    status = 'ok'
    if p.returncode != 0:
        status = 'failed'
    elif killed:
        status = 'timeout'
    elif missing:
        status = 'failed'
    elif tracebacks:
        status = 'traceback'
    maxrss = ru.ru_maxrss * (1 if os.uname().sysname == 'Darwin' else 1024)
    task.result = {'task': task.name, 'stage': task.stage, 'unit': task.unit, 'cmd': cmd, 'log': task.log,
                   'start': t0, 'wall': wall, 'returncode': p.returncode, 'status': status,
                   'cpu_user': ru.ru_utime, 'cpu_sys': ru.ru_stime, 'maxrss_bytes': maxrss,
                   'tracebacks': tracebacks, 'missing_products': missing[:20]}
    if lock:
        with lock:
            log('  %-45s %-9s %7.1fs  rss %.1f GB' % (task.name[:45], status, wall, maxrss / 1e9))
    return task.result


def run_tasks(tasks, env, cfg, log=print, overrides=None):
    workers = int(cfg['exec'].get('workers', 4))
    if cfg['exec']['backend'] == 'slurm' and os.environ.get('SLURM_NTASKS'):
        workers = min(workers, int(os.environ['SLURM_NTASKS'])) if workers else int(os.environ['SLURM_NTASKS'])
    lock = threading.Lock()
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        return list(ex.map(lambda t: run_one(t, env, cfg, lock, log, overrides), tasks))

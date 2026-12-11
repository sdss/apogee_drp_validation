"""Provenance: code versions, environment and host of a run."""
import json
import os
import platform
import socket
import subprocess
import sys
import time

HARNESS_DIR = os.path.dirname(os.path.abspath(__file__))

VERSIONS_SCRIPT = r'''
import json, os, sys
out = {'python': sys.version.split()[0], 'executable': sys.executable}
for name in ('numpy', 'scipy', 'astropy', 'doppler', 'sdssdb', 'psycopg2', 'dlnpyutils', 'apogee_drp', 'yaml'):
    try:
        m = __import__(name)
        out[name] = {'version': str(getattr(m, '__version__', '')), 'path': os.path.dirname(getattr(m, '__file__', '') or '')}
    except Exception as e:
        out[name] = {'error': '%s: %s' % (type(e).__name__, e)}
print('APVAL-VERSIONS ' + json.dumps(out))
'''


def git_info(path, diff_out=None):
    def g(*args):
        p = subprocess.run(['git', '-C', path] + list(args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           universal_newlines=True)
        return p.stdout.strip() if p.returncode == 0 else None
    if not path or not os.path.isdir(path):
        return {'path': path, 'error': 'not a directory'}
    top = g('rev-parse', '--show-toplevel')
    if not top:
        return {'path': path, 'git': False}
    status = g('status', '--porcelain', '--untracked-files=no') or ''
    info = {'path': top, 'commit': g('rev-parse', 'HEAD'), 'branch': g('rev-parse', '--abbrev-ref', 'HEAD'),
            'describe': g('describe', '--always', '--dirty'), 'dirty_files': [l[3:] for l in status.splitlines()],
            'subject': g('log', '-1', '--format=%s')}
    if diff_out and status:
        d = g('diff', 'HEAD')
        if d:
            with open(diff_out, 'w') as fh:
                fh.write(d + '\n')
            info['diff_file'] = diff_out
    return info


def pipeline_versions(env, setup=None):
    cmd = ['python', '-c', VERSIONS_SCRIPT]
    if setup:
        cmd = ['bash', '-c', '; '.join(setup) + '; exec "$@"', 'apval'] + cmd
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                           env=env, timeout=300)
    except Exception as e:
        return {'error': str(e)}
    for line in p.stdout.splitlines():
        if line.startswith('APVAL-VERSIONS '):
            out = json.loads(line[len('APVAL-VERSIONS '):])
            d = (out.get('doppler') or {}).get('path')
            if d:
                out['doppler']['git'] = git_info(d)
            return out
    return {'error': p.stdout[-1000:]}


def collect(cfg, run, code, env):
    pdir = os.path.join(run, 'provenance')
    os.makedirs(pdir, exist_ok=True)
    info = {
        'time': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'host': socket.getfqdn(),
        'platform': platform.platform(),
        'harness': git_info(HARNESS_DIR),
        'code': git_info(code, os.path.join(pdir, 'code.diff')),
        'harness_python': sys.version.split()[0],
        'pipeline': pipeline_versions(env, cfg['site'].get('setup')),
        'slurm_job': os.environ.get('SLURM_JOB_ID'),
        'loaded_modules': [m for m in os.environ.get('LOADEDMODULES', '').split(':') if m],
        'env': {k: env.get(k) for k in ('APOGEE_REDUX', 'APOGEE_DRP_DIR', 'APOGEE_DATA_N', 'APOGEE_DATA_S',
                                        'SDSSCORE_DIR', 'PLATELIST_DIR', 'MWM_ROOT', 'APVAL_RUN')},
    }
    with open(os.path.join(pdir, 'provenance.json'), 'w') as fh:
        json.dump(info, fh, indent=1)
    return info

"""Slurm job scripts for apvalidate (``submit`` and ``suite run``), always policy-checked."""
import os
import shlex
import subprocess
import sys

from . import config as cfgmod

PYDIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def apvalidate_exe():
    """The apvalidate command to put in job scripts."""
    if os.path.basename(sys.argv[0]) == 'apvalidate':
        return os.path.abspath(sys.argv[0])
    return 'apvalidate'


def header(cfg, job_name, output, array=None, slurm=None):
    """#SBATCH lines + site batch_setup + PYTHONPATH for this harness. Raises ConfigError on policy."""
    s = dict(cfg['exec']['slurm'])
    s.update(slurm or {})
    nodes = int(s.get('nodes', 1))
    cfgmod.check_slurm_policy(s, nodes=nodes)
    lines = ['#!/bin/bash',
             '#SBATCH --account=%s' % s['account'], '#SBATCH --partition=%s' % s['partition'],
             '#SBATCH --qos=%s' % s['qos'], '#SBATCH --nodes=%d' % nodes,
             '#SBATCH --ntasks=%d' % int(s.get('ntasks', 8)), '#SBATCH --mem=%s' % s.get('mem', '48G'),
             '#SBATCH --time=%s' % s.get('walltime', '24:00:00'), '#SBATCH --job-name=%s' % job_name[:40],
             '#SBATCH --output=%s' % output]
    if array:
        lines.append('#SBATCH --array=%s' % array)
    lines += list(cfg['site'].get('batch_setup') or [])
    lines.append('export PYTHONPATH=%s:${PYTHONPATH:-}' % shlex.quote(PYDIR))
    return lines


def write(path, lines):
    with open(path, 'w') as fh:
        fh.write('\n'.join(lines) + '\n')
    return path


def sbatch(path, dependency=None):
    """Submit; returns the job id (str). Raises RuntimeError on failure."""
    cmd = ['sbatch', '--parsable']
    if dependency:
        cmd.append('--dependency=%s' % dependency)
    p = subprocess.run(cmd + [path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    if p.returncode != 0:
        raise RuntimeError('sbatch failed: %s' % p.stdout.strip())
    return p.stdout.strip().split(';')[0]

"""The runtime guard, exercised in real subprocesses through the generated shim."""
import json
import os
import subprocess
import sys
import textwrap

import pytest

from apogee_drp_validation import guard, tree

HERE = os.path.dirname(os.path.abspath(__file__))
PYDIR = os.path.join(os.path.dirname(HERE), 'python')


@pytest.fixture
def sandbox(tmp_path):
    prod = tmp_path / 'prod'
    (prod / 'daily').mkdir(parents=True)
    (prod / 'daily' / 'keep.fits').write_text('production')
    run = tmp_path / 'run'
    for d in ('logs', 'shim', 'redux'):
        (run / d).mkdir(parents=True)
    gcopy = tree.install_guard_copy(str(run))
    tree.write_shim(str(run), gcopy)
    cfg = {'run': str(run), 'logdir': str(run / 'logs'), 'protected': [str(prod)], 'backend': 'local',
           'workers': 2, 'slurm': {'account': 'sdss-np', 'partition': 'sdss-np', 'qos': 'sdss', 'max_nodes': 4,
                                   'forbid': ['fast']},
           'dbcache': str(run / 'dbcache'), 'db': {'mode': 'stub'}}
    (run / 'guard.json').write_text(json.dumps(cfg))
    return prod, run


def pyrun(run, code, extra_path=None):
    env = dict(os.environ)
    env['APVAL_RUN'] = str(run)
    env['PYTHONPATH'] = os.pathsep.join([str(run / 'shim')] + ([extra_path] if extra_path else []) + [PYDIR])
    p = subprocess.run([sys.executable, '-c', textwrap.dedent(code)], env=env, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, universal_newlines=True)
    return p.returncode, p.stdout


def log(run, name='guard.log'):
    p = run / 'logs' / name
    return p.read_text() if p.exists() else ''


def test_guard_installs_in_child(sandbox):
    prod, run = sandbox
    rc, out = pyrun(run, "import sys; print('_apvalidate_guard' in sys.modules and sys.modules['_apvalidate_guard'].installed())")
    assert rc == 0 and out.strip() == 'True', out
    assert 'GUARD' in log(run)


@pytest.mark.parametrize('code', [
    "open(P + '/daily/new.fits', 'w').write('x')",
    "open(P + '/daily/keep.fits', 'a').write('x')",
    "import os; os.open(P + '/daily/keep.fits', os.O_WRONLY)",
    "import os; os.remove(P + '/daily/keep.fits')",
    "import os; os.rename(P + '/daily/keep.fits', P + '/daily/moved.fits')",
    "import shutil; shutil.copyfile(R + '/redux/x', P + '/daily/x')",
    "import os; os.mkdir(P + '/daily/newdir')",
    "import os; os.chmod(P + '/daily/keep.fits', 0o777)",
    "import os; os.link(P + '/daily/keep.fits', R + '/redux/hard')",
    "import os; os.symlink(R + '/redux/x', P + '/daily/link')",
    "import numpy as np; np.zeros(3).tofile(P + '/daily/arr.bin')",
])
def test_protected_writes_denied(sandbox, code):
    prod, run = sandbox
    (run / 'redux' / 'x').write_text('x')
    full = "P=%r; R=%r\ntry:\n    %s\n    print('WROTE')\nexcept PermissionError as e:\n    print('DENIED', e)\n" % (
        str(prod), str(run), code)
    rc, out = pyrun(run, full)
    if 'numpy' in code and 'No module named' in out:
        pytest.skip('numpy not available')
    assert 'DENIED' in out, out
    assert (prod / 'daily' / 'keep.fits').read_text() == 'production'
    assert not (prod / 'daily' / 'new.fits').exists()
    assert 'DENY' in log(run)


def test_writes_through_symlink_into_production_denied(sandbox):
    prod, run = sandbox
    os.symlink(str(prod / 'daily' / 'keep.fits'), str(run / 'redux' / 'keep.fits'))
    rc, out = pyrun(run, "try:\n    open(%r,'w').write('x'); print('WROTE')\nexcept PermissionError: print('DENIED')"
                    % str(run / 'redux' / 'keep.fits'))
    assert 'DENIED' in out and (prod / 'daily' / 'keep.fits').read_text() == 'production'


def test_run_writes_and_reads_allowed(sandbox):
    prod, run = sandbox
    rc, out = pyrun(run, "open(%r,'w').write('ok'); print(open(%r).read())" % (
        str(run / 'redux' / 'a.txt'), str(prod / 'daily' / 'keep.fits')))
    assert rc == 0 and 'production' in out, out


def test_email_captured(sandbox):
    prod, run = sandbox
    rc, out = pyrun(run, """
        import smtplib
        s = smtplib.SMTP('localhost')
        s.sendmail('a@b', ['c@d'], 'hello')
        s.quit()
        print('OK')""")
    assert 'OK' in out, out
    assert 'EMAIL' in log(run, 'email.log') and 'hello' in log(run, 'email_messages.log')


def test_apogee_email_module_patched(sandbox, tmp_path):
    prod, run = sandbox
    pkg = tmp_path / 'fake' / 'apogee_drp' / 'utils'
    pkg.mkdir(parents=True)
    (tmp_path / 'fake' / 'apogee_drp' / '__init__.py').write_text('')
    (pkg / '__init__.py').write_text('')
    (pkg / 'email.py').write_text("def send(*a, **k):\n    raise SystemExit('REAL SEND CALLED')\n")
    rc, out = pyrun(run, "from apogee_drp.utils import email; email.send('x@y', 'subj', 'body'); print('OK')",
                    extra_path=str(tmp_path / 'fake'))
    assert 'OK' in out and 'REAL SEND' not in out, out
    assert 'subj' in log(run, 'email.log')


def test_mail_and_sbatch_commands_refused(sandbox):
    prod, run = sandbox
    rc, out = pyrun(run, """
        import subprocess
        for cmd in (['mail', '-s', 'x', 'a@b'], ['sbatch', 'job.sh'], 'sendmail a@b < /dev/null'):
            try:
                subprocess.call(cmd, shell=isinstance(cmd, str))
                print('RAN', cmd)
            except PermissionError:
                print('REFUSED', cmd)""")
    assert out.count('REFUSED') == 3, out


def test_slurm_policy_and_local_runner(sandbox, tmp_path):
    prod, run = sandbox
    pkg = tmp_path / 'fake' / 'apogee_drp' / 'utils'
    pkg.mkdir(parents=True)
    (tmp_path / 'fake' / 'apogee_drp' / '__init__.py').write_text('')
    (pkg / '__init__.py').write_text('')
    (pkg / 'slurm.py').write_text(textwrap.dedent("""
        SLURMDIR = '/scratch/general/nfs1/'
        def submit(tasks, label, nodes=5, alloc='sdss-np', qos='sdss-fast', **kw):
            raise SystemExit('REAL SUBMIT')
        def queue_wait(label, key, jobid, **kw):
            raise SystemExit('REAL WAIT')
        """))
    out_file = run / 'redux' / 'task.out'
    rc, out = pyrun(run, """
        from apogee_drp.utils import slurm
        tasks = [{'cmd': 'echo hello', 'outfile': %r, 'errfile': %r, 'dir': %r}]
        class T(list):
            colnames = ['cmd', 'outfile', 'errfile', 'dir']
        key, jobid = slurm.submit(T(tasks), 'ap3d', nodes=20, qos='sdss-fast')
        slurm.queue_wait('ap3d', key, jobid)
        print('SLURMDIR', slurm.SLURMDIR)
        print('DONE')""" % (str(out_file), str(out_file) + '.err', str(run)), extra_path=str(tmp_path / 'fake'))
    assert 'DONE' in out and 'REAL' not in out, out
    assert out_file.read_text().strip() == 'hello'
    assert str(run) in out.split('SLURMDIR')[1]
    sl = log(run, 'slurm.log')
    assert 'qos (default' in sl or 'qos sdss-fast->sdss' in sl
    assert 'nodes 20->4' in sl


def test_policy_fix_rewrites_fast_account():
    guard._CFG.clear()
    guard._CFG.update({'slurm': {'account': 'sdss-np', 'qos': 'sdss', 'max_nodes': 4, 'forbid': ['fast']}})
    kw = guard._policy_fix({'alloc': 'sdss-np-fast', 'qos': 'sdss-fast', 'nodes': 2}, 'x')
    assert kw['alloc'] == 'sdss-np' and kw['qos'] == 'sdss' and kw['nodes'] == 2


@pytest.mark.parametrize('sql,table,kind', [
    ("select * from catalogdb.catalog where catalogid=1", None, 'external'),
    ("select * from apogee_drp.visit", None, 'private'),
    (None, 'visit', 'private'),
    (None, 'catalogdb.gaia_dr3_source', 'external'),
    ("select v.*, c.ra from apogee_drp.visit v join catalogdb.catalog c on true", None, 'mixed'),
    ("select t.catalogid from targetdb.carton_to_target as ct join targetdb.assignment as a on true", None, 'external'),
])
def test_query_classification(sql, table, kind):
    assert guard.classify_query(sql, table) == kind


def test_is_protected():
    assert guard.is_protected('/a/b/c', protected=('/a/b',))
    assert not guard.is_protected('/a/bc', protected=('/a/b',))

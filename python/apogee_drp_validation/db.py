"""Private, throwaway Postgres for an apvalidate run, plus read-only access to the real DB.

The private server lives in ``RUN/db/data``. It listens on this node's hostname (so Slurm tasks on
other nodes can reach it) with a password generated for this server only (``RUN/db/.pw``, mode 600).
Unix-socket connections from this node are trusted.
"""
import csv
import getpass
import json
import os
import secrets
import shutil
import socket
import subprocess
import time

from . import config as cfgmod

DATADIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
RO_OPTION = '-c default_transaction_read_only=on'


class DBError(Exception):
    pass


def real_connect(cfg):
    """A read-only connection to the real DB (the harness's own reads: seeding, prodwatch)."""
    import psycopg2
    d = cfg['db']
    return psycopg2.connect(host=d['real_host'], port=str(d['real_port']), user=d['real_user'] or '',
                            password='', dbname=d['real_dbname'], options=RO_OPTION, connect_timeout=20)


def real_query(cfg, sql, params=None):
    conn = real_connect(cfg)
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        rows = cur.fetchall()
        return cols, rows
    finally:
        conn.close()


def free_port():
    s = socket.socket()
    s.bind(('', 0))
    port = s.getsockname()[1]
    s.close()
    return port


class PrivateDB(object):

    def __init__(self, cfg, run):
        self.cfg = cfg
        self.run = run
        self.dir = os.path.join(run, 'db')
        self.data = os.path.join(self.dir, 'data')
        self.pwfile = os.path.join(self.dir, '.pw')
        self.hostfile = os.path.join(self.dir, 'host')
        self.portfile = os.path.join(self.dir, 'port')
        self.logfile = os.path.join(self.dir, 'postgres.log')
        self.user = getpass.getuser()
        self.dbname = cfg['db'].get('dbname', 'sdss5db')
        # unix socket paths are limited to ~107 bytes: keep the socket in /tmp
        tag = str(abs(hash(os.path.realpath(run))) % 10 ** 8)
        self.sockdir = os.path.join('/tmp', 'apval_%s_%s' % (self.user, tag))
        pgbin = cfg['db'].get('pg_bin') or ''
        self.bin = lambda name: os.path.join(pgbin, name) if pgbin else (shutil.which(name) or name)

    # ------------------------------------------------------------------ helpers
    def _run(self, args, check=True, **kw):
        p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, **kw)
        if check and p.returncode != 0:
            raise DBError('%s failed (%d): %s' % (' '.join(args[:3]), p.returncode, p.stdout[-2000:]))
        return p

    def port(self):
        if os.path.exists(self.portfile):
            with open(self.portfile) as fh:
                return int(fh.read().strip())
        return int(self.cfg['db'].get('port') or 0)

    def host(self):
        if os.path.exists(self.hostfile):
            with open(self.hostfile) as fh:
                return fh.read().strip()
        return socket.getfqdn()

    def exists(self):
        return os.path.exists(os.path.join(self.data, 'PG_VERSION'))

    def running(self):
        if not self.exists():
            return False
        p = self._run([self.bin('pg_ctl'), '-D', self.data, 'status'], check=False)
        return p.returncode == 0

    def psql(self, sql=None, file=None, check=True):
        args = [self.bin('psql'), '-h', self.sockdir, '-p', str(self.port()), '-d', self.dbname,
                '-v', 'ON_ERROR_STOP=1', '-X', '-q']
        args += ['-c', sql] if sql is not None else ['-f', file]
        return self._run(args, check=check)

    # ------------------------------------------------------------------ lifecycle
    def init(self, log=print):
        if self.exists():
            log('private DB already initialised: %s' % self.data)
            return
        os.makedirs(self.dir, exist_ok=True)
        pw = secrets.token_hex(16)
        fd = os.open(self.pwfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as fh:
            fh.write(pw + '\n')
        self._run([self.bin('initdb'), '-D', self.data, '-U', self.user, '--auth-local=trust',
                   '--auth-host=scram-sha-256', '--pwfile=' + self.pwfile, '-E', 'UTF8'])
        with open(os.path.join(self.data, 'postgresql.conf'), 'a') as fh:
            fh.write("\n# apvalidate\nlisten_addresses = '*'\nfsync = off\nsynchronous_commit = off\n"
                     "max_connections = 300\nshared_buffers = 256MB\n")
        with open(os.path.join(self.data, 'pg_hba.conf'), 'a') as fh:
            fh.write('\n# apvalidate: password access from any node (throwaway server)\n'
                     'host all %s 0.0.0.0/0 scram-sha-256\nhost all %s ::/0 scram-sha-256\n' % (self.user, self.user))
        log('private DB initialised in %s' % self.data)

    def start(self, log=print):
        if not self.exists():
            raise DBError('private DB not initialised (run apvalidate setup)')
        if self.running():
            log('private DB already running on %s:%d' % (self.host(), self.port()))
            return
        os.makedirs(self.sockdir, mode=0o700, exist_ok=True)
        port = int(self.cfg['db'].get('port') or 0) or free_port()
        self._run([self.bin('pg_ctl'), '-D', self.data, '-l', self.logfile, '-w', '-t', '120',
                   '-o', '-p %d -k %s' % (port, self.sockdir), 'start'])
        with open(self.portfile, 'w') as fh:
            fh.write('%d\n' % port)
        with open(self.hostfile, 'w') as fh:
            fh.write(socket.getfqdn() + '\n')
        log('private DB running on %s:%d (socket %s)' % (self.host(), port, self.sockdir))

    def stop(self, log=print):
        if self.running():
            self._run([self.bin('pg_ctl'), '-D', self.data, '-m', 'fast', '-w', 'stop'])
            log('private DB stopped')

    def create(self, log=print):
        """Create the database and load the apogee_drp schema (idempotent)."""
        p = self._run([self.bin('psql'), '-h', self.sockdir, '-p', str(self.port()), '-d', 'postgres', '-X',
                       '-tAc', "select 1 from pg_database where datname='%s'" % self.dbname])
        if p.stdout.strip() != '1':
            self._run([self.bin('createdb'), '-h', self.sockdir, '-p', str(self.port()), self.dbname])
        q = self._run([self.bin('psql'), '-h', self.sockdir, '-p', str(self.port()), '-d', self.dbname, '-X',
                       '-tAc', "select count(*) from information_schema.schemata where schema_name='apogee_drp'"])
        if q.stdout.strip() == '1':
            return
        schema = self.cfg['db'].get('schema_file') or os.path.join(DATADIR, 'apogee_drp_schema.sql')
        self.psql(file=schema)
        log('apogee_drp schema loaded from %s' % schema)

    def seed_csv(self, table, csvfile):
        with open(csvfile) as fh:
            header = fh.readline().strip()
        self.psql("\\copy apogee_drp.%s (%s) from '%s' with (format csv, header true)" % (table, header, csvfile))

    def count(self, table, where=None):
        sql = 'select count(*) from apogee_drp.%s' % table + (' where ' + where if where else '')
        p = self._run([self.bin('psql'), '-h', self.sockdir, '-p', str(self.port()), '-d', self.dbname, '-X',
                       '-tAc', sql])
        return int(p.stdout.strip() or 0)

    def dump(self, path):
        self._run([self.bin('pg_dump'), '-h', self.sockdir, '-p', str(self.port()), '-d', self.dbname,
                   '-n', 'apogee_drp', '-f', path])

    def info(self):
        """The guard.json 'db' section."""
        return {'mode': self.cfg['db']['mode'], 'host_file': self.hostfile, 'port': self.port(),
                'user': self.user, 'password_file': self.pwfile, 'dbname': self.dbname,
                'hosts': sorted({self.host(), socket.gethostname(), socket.getfqdn(), 'localhost', '127.0.0.1',
                                 self.sockdir})}


# ---------------------------------------------------------------------- seeding

def seed_dir(run):
    d = os.path.join(run, 'db', 'seed')
    os.makedirs(d, exist_ok=True)
    return d


def fetch_star_visits(cfg, stars, mjd=None):
    """Visit rows of the given stars from the real DB (read-only). Returns (cols, rows)."""
    sel = cfg['selection']
    where = "apogee_id = any(%s) and telescope=%s and apred_vers=%s"
    params = [list(stars), sel['telescope'], sel['apred']]
    if mjd is not None:
        where += ' and mjd<=%s'
        params.append(int(mjd))
    # No ORDER BY on purpose: rv.py queries the visit table without one, so the visits are combined in
    # the order the DB returns them (heap order, not pk order). Seeding the rows in the order the real DB
    # returns them reproduces production's visit order in the private DB as closely as possible.
    return real_query(cfg, 'select * from apogee_drp.visit where ' + where, params)


def fetch_exposures(cfg, mjds):
    """apogee_drp.exposure rows of the given MJDs at the selection's observatory (read-only)."""
    obs = str(cfg['selection']['telescope'])[:3].lower()
    return real_query(cfg, 'select * from apogee_drp.exposure where mjd = any(%s) and observatory=%s order by num',
                      [list(int(m) for m in mjds), obs])


def write_csv(path, cols, rows, drop=('pk',)):
    keep = [i for i, c in enumerate(cols) if c not in drop]
    with open(path, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow([cols[i] for i in keep])
        for r in rows:
            w.writerow(['' if r[i] is None else (_pgarray(r[i]) if isinstance(r[i], (list, tuple)) else r[i])
                        for i in keep])


def _pgarray(v):
    return '{' + ','.join('NULL' if x is None else str(x) for x in v) + '}'


def read_csv(path):
    with open(path, newline='') as fh:
        r = csv.DictReader(fh)
        return list(r)

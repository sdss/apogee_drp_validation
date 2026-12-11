"""Configuration for an apvalidate run.

A run is configured by one YAML file, optionally pointing at a site file (``site: utah.yaml``), with
``${VAR}`` / ``${VAR:-default}`` expansion from the environment and ``--set a.b=value`` overrides.
The packaged defaults (``data/default.yaml``) are merged underneath.
"""
import copy
import os
import re

import yaml

DATADIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')



class ConfigError(Exception):
    pass


def _expand_str(text, env):
    """Expand ${VAR} and ${VAR:-default}; defaults may themselves contain ${...}."""
    out = []
    i = 0
    while True:
        j = text.find('${', i)
        if j < 0:
            out.append(text[i:])
            break
        out.append(text[i:j])
        depth, k = 1, j + 2
        while k < len(text) and depth:
            if text.startswith('${', k):
                depth += 1
                k += 2
                continue
            if text[k] == '}':
                depth -= 1
            k += 1
        if depth:
            raise ConfigError('unterminated ${ in %r' % text)
        body = text[j + 2:k - 1]
        name, sep, default = body.partition(':-')
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name):
            raise ConfigError('bad variable reference ${%s}' % body)
        val = env.get(name)
        if val is None or val == '':
            if not sep:
                raise ConfigError('environment variable %s is not set (use ${%s:-default})' % (name, name))
            val = _expand_str(default, env)
        out.append(val)
        i = k
    return ''.join(out)


def expand(value, env=None):
    """Expand ${VAR} and ${VAR:-default} (recursively in lists/dicts), then ~."""
    env = os.environ if env is None else env
    if isinstance(value, dict):
        return {k: expand(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, env) for v in value]
    if not isinstance(value, str):
        return value
    out = _expand_str(value, env)
    if out.startswith('~'):
        out = os.path.expanduser(out)
    return out


def merge(base, over):
    """Deep-merge dict ``over`` into a copy of ``base`` (lists are replaced, not appended)."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def parse_value(text):
    """Parse a --set value with YAML rules (numbers, booleans, lists)."""
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return text


def set_path(cfg, dotted, value):
    keys = dotted.split('.')
    d = cfg
    for k in keys[:-1]:
        if not isinstance(d.get(k), dict):
            d[k] = {}
        d = d[k]
    d[keys[-1]] = value


def _find_site(name, cfgdir):
    for cand in (name, os.path.join(cfgdir, name), os.path.join(DATADIR, 'sites', name),
                 os.path.join(DATADIR, 'sites', name + '.yaml')):
        if os.path.isfile(cand):
            return cand
    raise ConfigError('site file not found: %s' % name)


def load(path=None, overrides=None, env=None, text=None):
    """Load and resolve a run configuration.

    Parameters
    ----------
    path : str
        Run config YAML file.
    overrides : list of str
        ``key.sub=value`` strings.
    text : str
        Config YAML given directly (tests).
    """
    with open(os.path.join(DATADIR, 'default.yaml')) as fh:
        cfg = yaml.safe_load(fh)
    if text is not None:
        user = yaml.safe_load(text) or {}
        cfgdir = os.getcwd()
    elif path is not None:
        with open(path) as fh:
            user = yaml.safe_load(fh) or {}
        cfgdir = os.path.dirname(os.path.abspath(path))
    else:
        user, cfgdir = {}, os.getcwd()
    site = user.get('site')
    if isinstance(site, str):
        with open(_find_site(site, cfgdir)) as fh:
            sitecfg = yaml.safe_load(fh) or {}
        user = dict(user)
        user['site'] = sitecfg.get('site', sitecfg)
        for k, v in sitecfg.items():           # a site file may also set db/exec defaults
            if k != 'site' and k not in user:
                user[k] = v
            elif k != 'site' and isinstance(v, dict) and isinstance(user.get(k), dict):
                user[k] = merge(v, user[k])
    cfg = merge(cfg, user)
    for o in overrides or []:
        if '=' not in o:
            raise ConfigError('--set needs key=value: %s' % o)
        k, v = o.split('=', 1)
        set_path(cfg, k.strip(), parse_value(v))
    cfg = expand(cfg, env)
    cfg['_cfgdir'] = cfgdir
    validate(cfg)
    return cfg


def validate(cfg):
    for key in ('name', 'root'):
        if not cfg.get(key):
            raise ConfigError('config needs "%s"' % key)
    if not re.fullmatch(r'[A-Za-z0-9_.+-]+', str(cfg['name'])):
        raise ConfigError('name may only use letters, digits and _.+-')
    site = cfg.get('site') or {}
    if not site.get('reference'):
        raise ConfigError('site.reference (the read-only reference APOGEE_REDUX) is required')
    mode = cfg['db']['mode']
    if mode not in ('private', 'replay', 'stub'):
        raise ConfigError('db.mode must be private, replay or stub')
    be = cfg['exec']['backend']
    if be not in ('local', 'slurm'):
        raise ConfigError('exec.backend must be local or slurm')
    check_slurm_policy(cfg['exec'].get('slurm', {}), nodes=cfg['exec']['slurm'].get('nodes', 1))


def check_slurm_policy(s, nodes=1):
    """Raise ConfigError if a Slurm setting violates the policy (forbidden accounts, node cap)."""
    forbid = [f.lower() for f in s.get('forbid', [])]
    for key in ('account', 'partition', 'qos'):
        val = str(s.get(key, '') or '').lower()
        if any(f and f in val for f in forbid):
            raise ConfigError('slurm %s "%s" is forbidden by policy (%s)' % (key, val, forbid))
    if int(nodes) > int(s.get('max_nodes', 4)):
        raise ConfigError('slurm nodes %s > max_nodes %s' % (nodes, s.get('max_nodes')))


def run_dir(cfg):
    return os.path.join(os.path.abspath(cfg['root']), cfg['name'])


def dump(cfg, path):
    out = {k: v for k, v in cfg.items() if not k.startswith('_')}
    with open(path, 'w') as fh:
        yaml.safe_dump(out, fh, sort_keys=False, default_flow_style=False)

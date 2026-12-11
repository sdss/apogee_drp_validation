"""Declared, intended differences between the test and the reference.

Each entry (YAML list) matches checks by glob patterns and may carry a bound:

    - id: chipfit-idl-rejection
      product: "apVisitSum-*"        # glob on the file's relative path or basename
      ext: "*"                       # glob on EXTNAME (or HDU number), optional
      column: CHIPFIT                # table column, optional
      card: URI                      # header card, optional (any field may be a list of globs)
      check: "column_*"              # glob on the check name, optional
      bound: {max: 0.006}            # optional: the check's value must be <= max (abs value)
      reason: IDL's rejection loop indexes the full array with subset indices.

A FAIL (or INFO) check that matches becomes KNOWN when it is within the bound (or there is no bound);
outside the bound it stays/becomes FAIL with a note. Entries never turn a PASS into anything else.
"""
import fnmatch
import os

import yaml

DATADIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')


def _g(pat, val):
    """Glob match, case-insensitive; ``pat`` may be a list (any matches)."""
    if pat is None:
        return True
    if val is None:
        return False
    pats = pat if isinstance(pat, (list, tuple)) else [pat]
    return any(fnmatch.fnmatchcase(str(val).upper(), str(x).upper()) for x in pats)


class KnownDifferences(object):

    def __init__(self, entries=None):
        self.entries = list(entries or [])
        for e in self.entries:
            if 'id' not in e:
                raise ValueError('known difference without an id: %r' % (e,))
            if 'reason' not in e:
                raise ValueError('known difference %s has no reason' % e['id'])

    @classmethod
    def load(cls, files, cfgdir=None):
        entries = []
        for f in files or []:
            if f == 'default':
                f = os.path.join(DATADIR, 'known_differences.yaml')
            elif cfgdir and not os.path.isabs(f) and not os.path.exists(f):
                f = os.path.join(cfgdir, f)
            with open(f) as fh:
                entries += yaml.safe_load(fh) or []
        return cls(entries)

    def match(self, rel, ext, check, column=None, card=None, value=None):
        """Return (id, within_bound) for the first matching entry, or None."""
        base = os.path.basename(rel)
        for e in self.entries:
            p = e.get('product')
            if p is not None:
                ps = p if isinstance(p, (list, tuple)) else [p]
                if not any(fnmatch.fnmatch(rel, x) or fnmatch.fnmatch(base, x) for x in ps):
                    continue
            if not _g(e.get('ext'), ext):
                continue
            if e.get('column') is not None and not _g(e.get('column'), column):
                continue
            if e.get('card') is not None and not _g(e.get('card'), card):
                continue
            if e.get('check') is not None and not _g(e.get('check'), check):
                continue
            if e.get('column') is None and column is not None and e.get('check') is None:
                continue          # an image-level entry does not swallow table-column checks
            if e.get('card') is None and card is not None and e.get('check') is None:
                continue          # likewise for header cards
            within = True
            b = e.get('bound') or {}
            if 'max' in b:
                try:
                    within = abs(float(value)) <= float(b['max'])
                except (TypeError, ValueError):
                    within = False
            return e['id'], within
        return None

    def by_id(self):
        return {e['id']: e for e in self.entries}

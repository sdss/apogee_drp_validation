"""Product-by-product comparison of a test tree against a reference tree.

Every HDU is compared. Image HDUs get a role from their EXTNAME:
* ``MASK`` (integer)       -> bit-by-bit mask comparison;
* ``X ERROR`` / ``ERROR``  -> error: ratio test/ref, placeholder (>=1e9) counts, err<=0 counts;
* the HDU an error belongs to (``FLUX``, ``SKY FLUX``, ``TELLURIC``) -> flux: |d|/sigma_ref on good pixels;
* anything else            -> generic image (exact fraction, |d| percentiles, relative difference).
Tables are matched by a key column where one exists, and compared column by column. Header cards are
compared (volatile cards ignored). Every metric is checked against a threshold and gets a verdict:
PASS, FAIL, KNOWN (a declared known difference, within its bound) or INFO.
"""
import fnmatch
import glob
import os
import re
import traceback
import warnings

import numpy as np

PLACEHOLDER = 1e9
VOLATILE_CARDS = {'DATE', 'CHECKSUM', 'DATASUM', 'HISTORY', 'COMMENT', 'V_APRED', 'APRED', 'EXTNAME',
                  'DATE-RED', 'SVNVERS', 'V_APOGEE', 'APGITVER', ''}
TABLE_KEYS = ('FILE', 'FILENAME', 'APOGEE_ID', 'FIBERID', 'NAME', 'NUM')
PRODUCT_RE = re.compile(r'^(ap2Dmodel|ap2D|ap1D|apCframe|apPlate|apVisitSum|apVisit|apStar|allVisitMJD|'
                        r'allStarMJD|allVisit|allStar|apEPSF|apPSFModel|apPSF|apWaveFPI|apWave|apFlux|apLSF|'
                        r'apTelluric|apFlat|apDarkRate|apDark|apBPM|apDetector|apLittrow|apPersist|apSparse|'
                        r'apFiber|apETrace|apFPILines|apLines|ap\w+)')

DEFAULT_THRESHOLDS = {
    'flux_dsig_p50': 0.1,          # |test-ref|/sigma_ref on pixels good in both masks
    'flux_dsig_p99': 1.0,
    'err_ratio_p50_lo': 0.98,
    'err_ratio_p50_hi': 1.02,
    'err_ratio_p1_min': 0.8,
    'err_ratio_p99_max': 1.25,
    'placeholder_unmasked_extra': 0,   # allowed (test - ref) unmasked placeholder errors
    'mask_identical_min': 0.999,
    'mask_bit_rel': 0.01,
    'mask_bit_abs': 10,
    'image_rel_p99': 1e-3,         # generic float image: p99|d| / median|ref|
    'nan_mismatch_frac': 1e-4,     # finite in one tree, not the other
    'table_rel_p99': 1e-4,
    'table_abs': {'VHELIO': 0.05, 'VRAD': 0.05, 'VREL': 0.05, 'VSCATTER': 0.05, 'VHELIO_AVG': 0.05,
                  'VERR': 0.05, 'RV_TEFF': 50.0, 'RV_LOGG': 0.1, 'RV_FEH': 0.05, 'SNR': None},
    'snr_rel_p90': 0.01,           # relative, for SNR-like columns
    'header_fail': False,          # header card differences are INFO unless True
}


class Thresholds(object):
    def __init__(self, overrides=None):
        self.over = overrides or {}

    def get(self, key, product=None, ext=None):
        """Lookup order: 'product:EXT' section, 'product' section, top-level override, default."""
        scopes = []
        if product and ext:
            scopes.append('%s:%s' % (product, ext))
        if product:
            scopes.append(product)
        for s in scopes:
            d = self.over.get(s)
            if isinstance(d, dict) and key in d:
                return self._merge(key, d[key])
        if key in self.over and (key == 'table_abs' or not isinstance(self.over[key], dict)):
            return self._merge(key, self.over[key])
        return DEFAULT_THRESHOLDS[key]

    @staticmethod
    def _merge(key, value):
        if key == 'table_abs':
            d = dict(DEFAULT_THRESHOLDS['table_abs'])
            d.update(value or {})
            return d
        return value


def product_type(path):
    m = PRODUCT_RE.match(os.path.basename(path))
    return m.group(1) if m else 'other'


def plate_of(path):
    b = os.path.basename(path)
    m = re.match(r'apVisit-[^-]+-[^-]+-(\d+)-(\d+)-\d+\.fits', b) or re.match(r'apPlate-.-(\d+)-(\d+)\.fits', b) or \
        re.match(r'apVisitSum-(\d+)-(\d+)\.fits', b)
    if m:
        return m.group(1)
    m = re.search(r'/visit/[^/]+/[^/]+/(\d+)/\d+/', path)
    return m.group(1) if m else None


_BITMASK = {}


def bitmask_info(badval=None):
    """(badval, names) from apogee_drp.utils.bitmask if importable, else generic."""
    if 'v' not in _BITMASK:
        names = ['BIT%d' % i for i in range(32)]
        bad = None
        try:
            from apogee_drp.utils import bitmask
            pb = bitmask.PixelBitMask()
            bad = int(pb.badval())
            for i, n in enumerate(pb.name):
                if n:
                    names[i] = str(n)
        except Exception:
            pass
        _BITMASK['v'] = (bad, names)
    bad, names = _BITMASK['v']
    if badval is not None:
        bad = int(badval)
    return bad, names


def _pct(a, qs):
    if a.size == 0:
        return [None] * len(qs)
    return [float(x) for x in np.percentile(a, qs)]


def _mask_u(m):
    m = np.asarray(m)
    if m.dtype.itemsize == 1:
        return m.astype(np.int64) & 0xFF
    if m.dtype.itemsize == 2:
        return m.astype(np.int64) & 0xFFFF
    if m.dtype.itemsize == 4:
        return m.astype(np.int64) & 0xFFFFFFFF
    return m.astype(np.int64)


# ------------------------------------------------------------------------- image metrics

def mask_metrics(r, t, names):
    r = _mask_u(r)
    t = _mask_u(t)
    out = {'n': int(r.size), 'identical_frac': float(np.mean(r == t)) if r.size else 1.0,
           'n_differ': int(np.sum(r != t)), 'bits': []}
    nb = 8 * np.asarray(r).dtype.itemsize if r.size else 0
    x = np.bitwise_or(r, t)
    present = int(np.bitwise_or.reduce(x.ravel())) if x.size else 0
    for b in range(min(nb, 32)):
        if not present & (1 << b):
            continue
        br = (r >> b) & 1
        bt = (t >> b) & 1
        out['bits'].append({'bit': b, 'name': names[b] if b < len(names) else 'BIT%d' % b,
                            'ref': int(br.sum()), 'test': int(bt.sum()),
                            'ref_only': int((br & (1 - bt)).sum()), 'test_only': int((bt & (1 - br)).sum())})
    return out


def float_metrics(r, t):
    r = np.asarray(r, dtype=np.float64)
    t = np.asarray(t, dtype=np.float64)
    fr, ft = np.isfinite(r), np.isfinite(t)
    both = fr & ft
    d = t[both] - r[both]
    ad = np.abs(d)
    med_ref = float(np.median(np.abs(r[both]))) if both.any() else None
    p = _pct(ad, [50, 90, 99, 99.9])
    out = {'n': int(r.size), 'finite_both': int(both.sum()), 'finite_ref_only': int((fr & ~ft).sum()),
           'finite_test_only': int((ft & ~fr).sum()), 'exact_frac': float(np.mean(ad == 0)) if ad.size else 1.0,
           'absdiff_p50': p[0], 'absdiff_p90': p[1], 'absdiff_p99': p[2], 'absdiff_p999': p[3],
           'absdiff_max': float(ad.max()) if ad.size else None, 'median_abs_ref': med_ref,
           'median_diff': float(np.median(d)) if d.size else None}
    out['rel_p99'] = (p[2] / med_ref) if (p[2] is not None and med_ref) else (0.0 if p[2] == 0 else None)
    return out


def flux_metrics(r, t, err_r, good):
    r = np.asarray(r, dtype=np.float64)
    t = np.asarray(t, dtype=np.float64)
    e = np.asarray(err_r, dtype=np.float64)
    g = good & np.isfinite(r) & np.isfinite(t) & np.isfinite(e) & (e > 0) & (e < PLACEHOLDER)
    z = np.abs(t[g] - r[g]) / e[g]
    p = _pct(z, [50, 90, 99])
    return {'n_good': int(g.sum()), 'dsig_p50': p[0], 'dsig_p90': p[1], 'dsig_p99': p[2],
            'dsig_max': float(z.max()) if z.size else None, 'n_gt1sig': int((z > 1).sum()),
            'n_gt5sig': int((z > 5).sum()), 'median_ratio': float(np.median(t[g] / r[g])) if g.any() and
            np.all(r[g] != 0) else None}


def error_metrics(r, t, bad_r, bad_t):
    r = np.asarray(r, dtype=np.float64)
    t = np.asarray(t, dtype=np.float64)
    ph_r = r >= PLACEHOLDER
    ph_t = t >= PLACEHOLDER
    good = (~bad_r) & (~bad_t) & np.isfinite(r) & np.isfinite(t) & (r > 0) & (t > 0) & ~ph_r & ~ph_t
    ratio = t[good] / r[good]
    p = _pct(ratio, [1, 50, 99])
    return {'n_good': int(good.sum()), 'ratio_p1': p[0], 'ratio_p50': p[1], 'ratio_p99': p[2],
            'n_ratio_gt1.5': int((ratio > 1.5).sum()), 'n_ratio_lt0.67': int((ratio < 1 / 1.5).sum()),
            'placeholder_ref': int(ph_r.sum()), 'placeholder_test': int(ph_t.sum()),
            'placeholder_ref_unmasked': int((ph_r & ~bad_r).sum()),
            'placeholder_test_unmasked': int((ph_t & ~bad_t).sum()),
            'placeholder_ref_1e10': int(np.isclose(r, 1e10, rtol=1e-6).sum()),
            'placeholder_test_1e10': int(np.isclose(t, 1e10, rtol=1e-6).sum()),
            'nonpos_ref': int((np.isfinite(r) & (r <= 0)).sum()), 'nonpos_test': int((np.isfinite(t) & (t <= 0)).sum())}


# ------------------------------------------------------------------------- roles

def assign_roles(hdul):
    """Return {index: (role, partner_index)} for image HDUs."""
    names = {}
    for i, h in enumerate(hdul):
        names[i] = str(h.header.get('EXTNAME', '')).strip().upper()
    byname = {}
    for i, n in names.items():
        if n and n not in byname:
            byname[n] = i
    roles = {}
    mask_idx = byname.get('MASK')
    for i, h in enumerate(hdul):
        if h.data is None or not _is_image(h):
            continue
        n = names[i]
        if n == 'MASK' or (n.endswith('MASK') and np.issubdtype(h.data.dtype, np.integer)):
            roles[i] = ('mask', None)
        elif n == 'ERROR' or n.endswith(' ERROR') or n in ('ERR', 'SIGMA'):
            base = n[:-len('ERROR')].strip() if n.endswith('ERROR') else ''
            partner = None
            for cand in ([base + ' FLUX', base] if base else ['FLUX']):
                if cand in byname:
                    partner = byname[cand]
                    break
            roles[i] = ('error', partner)
            if partner is not None:
                roles[partner] = ('flux', i)
    # unnamed products: ext1 float, ext2 float, ext3 int -> flux, error, mask
    if not any(names.values()) and len(hdul) > 3:
        try:
            if all(_is_image(hdul[k]) and hdul[k].data is not None for k in (1, 2, 3)) and \
                    np.issubdtype(hdul[3].data.dtype, np.integer):
                roles.update({1: ('flux', 2), 2: ('error', 1), 3: ('mask', None)})
                mask_idx = 3
        except Exception:
            pass
    for i, h in enumerate(hdul):
        if h.data is not None and _is_image(h) and i not in roles:
            roles[i] = ('image', None)
    return roles, mask_idx


def _is_image(h):
    from astropy.io import fits
    return isinstance(h, (fits.PrimaryHDU, fits.ImageHDU, fits.CompImageHDU))


# ------------------------------------------------------------------------- checks

class Checker(object):
    def __init__(self, thresholds, known, product, rel):
        self.th = thresholds
        self.known = known
        self.product = product
        self.rel = rel
        self.checks = []

    def add(self, ext, check, value, ok, limit, column=None, card=None, info=False, detail=None):
        if value is None:
            verdict = 'INFO'
        elif info:
            verdict = 'INFO'
        else:
            verdict = 'PASS' if ok else 'FAIL'
        rec = {'ext': ext, 'check': check, 'value': value, 'limit': limit, 'verdict': verdict}
        if column:
            rec['column'] = column
        if card:
            rec['card'] = card
        if detail is not None:
            rec['detail'] = detail
        if self.known is not None and verdict in ('FAIL', 'INFO'):
            k = self.known.match(self.rel, ext, check, column=column, card=card, value=value)
            if k is not None:
                kid, within = k
                rec['known'] = kid
                if within:
                    rec['verdict'] = 'KNOWN'
                elif verdict == 'INFO':
                    rec['verdict'] = 'FAIL'
                    rec['note'] = 'outside known-difference bound'
                else:
                    rec['note'] = 'outside known-difference bound'
        self.checks.append(rec)
        return rec

    def t(self, key, ext=None):
        return self.th.get(key, self.product, ext)


def check_image(ck, ext, role, m):
    if 'shape' in m:
        ck.add(ext, 'shape', m['shape'], False, 'equal')
        return
    if role == 'mask':
        mm = m['mask']
        lim = ck.t('mask_identical_min', ext)
        ck.add(ext, 'mask_identical_frac', mm['identical_frac'], mm['identical_frac'] >= lim, '>= %g' % lim)
        rel, ab = ck.t('mask_bit_rel', ext), ck.t('mask_bit_abs', ext)
        for b in mm['bits']:
            diff = abs(b['test'] - b['ref'])
            ok = diff <= max(ab, rel * max(b['ref'], 1))
            ck.add(ext, 'mask_bit_count:%s' % b['name'], diff, ok, '<= max(%d, %g*ref)' % (ab, rel),
                   detail={'ref': b['ref'], 'test': b['test'], 'ref_only': b['ref_only'], 'test_only': b['test_only']})
        return
    if role == 'int':
        ck.add(ext, 'int_identical', m['n_differ'], m['n_differ'] == 0, '== 0')
        return
    f = m['float']
    n = max(f['n'], 1)
    mis = (f['finite_ref_only'] + f['finite_test_only']) / float(n)
    lim = ck.t('nan_mismatch_frac', ext)
    ck.add(ext, 'nan_mismatch_frac', mis, mis <= lim, '<= %g' % lim,
           detail={'finite_ref_only': f['finite_ref_only'], 'finite_test_only': f['finite_test_only']})
    if role == 'flux' and 'flux' in m:
        x = m['flux']
        l50, l99 = ck.t('flux_dsig_p50', ext), ck.t('flux_dsig_p99', ext)
        ck.add(ext, 'flux_dsig_p50', x['dsig_p50'], x['dsig_p50'] is not None and x['dsig_p50'] <= l50, '<= %g' % l50)
        ck.add(ext, 'flux_dsig_p99', x['dsig_p99'], x['dsig_p99'] is not None and x['dsig_p99'] <= l99, '<= %g' % l99,
               detail={'n_gt1sig': x['n_gt1sig'], 'n_gt5sig': x['n_gt5sig'], 'max': x['dsig_max']})
    elif role == 'error' and 'error' in m:
        x = m['error']
        lo, hi = ck.t('err_ratio_p50_lo', ext), ck.t('err_ratio_p50_hi', ext)
        p1, p99 = ck.t('err_ratio_p1_min', ext), ck.t('err_ratio_p99_max', ext)
        v = x['ratio_p50']
        ck.add(ext, 'err_ratio_p50', v, v is not None and lo <= v <= hi, '[%g, %g]' % (lo, hi))
        ck.add(ext, 'err_ratio_p1', x['ratio_p1'], x['ratio_p1'] is not None and x['ratio_p1'] >= p1, '>= %g' % p1)
        ck.add(ext, 'err_ratio_p99', x['ratio_p99'], x['ratio_p99'] is not None and x['ratio_p99'] <= p99,
               '<= %g' % p99)
        extra = x['placeholder_test_unmasked'] - x['placeholder_ref_unmasked']
        lim = ck.t('placeholder_unmasked_extra', ext)
        ck.add(ext, 'placeholder_unmasked_extra', extra, extra <= lim, '<= %d' % lim,
               detail={'ref_unmasked': x['placeholder_ref_unmasked'], 'test_unmasked': x['placeholder_test_unmasked'],
                       'ref_total': x['placeholder_ref'], 'test_total': x['placeholder_test']})
        ck.add(ext, 'placeholder_total_diff', x['placeholder_test'] - x['placeholder_ref'], True, '', info=True)
    else:
        lim = ck.t('image_rel_p99', ext)
        v = f['rel_p99']
        ck.add(ext, 'image_rel_p99', v, v is not None and v <= lim, '<= %g' % lim,
               detail={'exact_frac': f['exact_frac'], 'absdiff_max': f['absdiff_max']})


def _colvals(a):
    a = np.asarray(a)
    if a.dtype.kind in 'SU':
        return np.char.strip(a.astype(str)), 'str'
    if a.dtype.kind == 'b':
        return a.astype(np.int64), 'num'
    if a.dtype.kind in 'iuf':
        return a.astype(np.float64), 'num'
    return np.asarray([str(x).strip() for x in a.ravel()]).reshape(a.shape), 'str'


def _norm_paths(a, roots):
    """Make path strings comparable across trees: the reference/test roots become '<ROOT>'."""
    if not roots or a.dtype.kind not in 'U':
        return a
    out = a
    for root in roots:
        if root:
            out = np.char.replace(out, root.rstrip('/'), '<ROOT>')
    return out


def compare_table(ck, ext, r, t, key_cols=TABLE_KEYS, ignore=(), roots=None):
    roots_r, roots_t = (roots or (None, None))
    rn = {n.upper(): n for n in r.dtype.names}
    tn = {n.upper(): n for n in t.dtype.names}
    out = {'rows_ref': len(r), 'rows_test': len(t), 'cols_ref_only': sorted(set(rn) - set(tn)),
           'cols_test_only': sorted(set(tn) - set(rn)), 'columns': {}}
    ck.add(ext, 'table_rows', len(t) - len(r), len(t) == len(r), '== 0', detail={'ref': len(r), 'test': len(t)})
    ck.add(ext, 'table_columns', len(out['cols_ref_only']) + len(out['cols_test_only']),
           not out['cols_ref_only'] and not out['cols_test_only'], '== 0',
           detail={'ref_only': out['cols_ref_only'][:20], 'test_only': out['cols_test_only'][:20]})
    key = None
    for k in key_cols:
        if k in rn and k in tn:
            if np.ndim(r[rn[k]]) != 1 or np.ndim(t[tn[k]]) != 1:    # vector-valued column: not a key
                continue
            kr = np.char.strip(np.asarray(r[rn[k]]).astype(str))
            if len(set(kr)) == len(kr):
                key = k
                break
    if key:
        kr = [os.path.basename(x) for x in np.char.strip(np.asarray(r[rn[key]]).astype(str))]
        kt = [os.path.basename(x) for x in np.char.strip(np.asarray(t[tn[key]]).astype(str))]
        it = {v: i for i, v in enumerate(kt)}
        pairs = [(i, it[v]) for i, v in enumerate(kr) if v in it]
        out['key'] = key
        out['keys_ref_only'] = len(set(kr) - set(kt))
        out['keys_test_only'] = len(set(kt) - set(kr))
        if out['keys_ref_only'] or out['keys_test_only']:
            ck.add(ext, 'table_keys', out['keys_ref_only'] + out['keys_test_only'], False, '== 0',
                   detail={'key': key, 'ref_only': sorted(set(kr) - set(kt))[:10],
                           'test_only': sorted(set(kt) - set(kr))[:10]})
    else:
        n = min(len(r), len(t))
        pairs = [(i, i) for i in range(n)]
        out['key'] = None
    ir = np.array([p[0] for p in pairs], dtype=int)
    itt = np.array([p[1] for p in pairs], dtype=int)
    absmap = ck.t('table_abs', ext)
    rel_lim = ck.t('table_rel_p99', ext)
    for up in sorted(set(rn) & set(tn)):
        if up in ignore:
            continue
        try:
            a, kind_a = _colvals(np.asarray(r[rn[up]])[ir] if len(ir) else np.asarray(r[rn[up]])[:0])
            b, kind_b = _colvals(np.asarray(t[tn[up]])[itt] if len(itt) else np.asarray(t[tn[up]])[:0])
        except Exception as e:
            out['columns'][up] = {'error': str(e)}
            continue
        if a.shape != b.shape:
            ck.add(ext, 'column_shape', str((a.shape, b.shape)), False, 'equal', column=up)
            continue
        if kind_a == 'str' or kind_b == 'str':
            a = _norm_paths(a.astype(str), [roots_r])
            b = _norm_paths(b.astype(str), [roots_t])
            nd = int(np.sum(a != b))
            out['columns'][up] = {'n': int(a.size), 'n_differ': nd}
            if nd:
                ex = [(str(x), str(y)) for x, y in zip(a.ravel(), b.ravel()) if str(x) != str(y)][:3]
                ck.add(ext, 'column_str_differ', nd, False, '== 0', column=up, detail={'examples': ex})
            continue
        fa, fb = np.isfinite(a), np.isfinite(b)
        both = fa & fb
        d = np.abs(b[both] - a[both])
        nd = int(np.sum(d > 0)) + int(np.sum(fa != fb))
        # relative to the value, floored at 1e-3 of the column's typical (median nonzero) size, so a column
        # whose reference is 0 gives a readable ratio instead of d/1e-30
        aa = np.abs(a[both])
        nz = aa[aa > 0]
        floor = 1e-3 * float(np.median(nz)) if nz.size else 1.0
        rel = d / np.maximum(aa, max(floor, 1e-30))
        col = {'n': int(a.size), 'n_differ': nd, 'nan_mismatch': int(np.sum(fa != fb)),
               'absdiff_p50': _pct(d, [50])[0], 'absdiff_p99': _pct(d, [99])[0],
               'absdiff_max': float(d.max()) if d.size else None, 'rel_p99': _pct(rel, [99])[0],
               'median_diff': float(np.median(b[both] - a[both])) if both.any() else None}
        out['columns'][up] = col
        if nd == 0:
            continue
        if up in absmap and absmap[up] is not None:
            lim = absmap[up]
            ck.add(ext, 'column_abs_p99', col['absdiff_p99'], col['absdiff_p99'] <= lim and not col['nan_mismatch'],
                   '<= %g' % lim, column=up, detail={k: col[k] for k in ('absdiff_max', 'median_diff', 'n_differ',
                                                                          'nan_mismatch')})
        elif 'SNR' in up:
            lim = ck.t('snr_rel_p90', ext)
            v = _pct(rel, [90])[0]
            ck.add(ext, 'column_rel_p90', v, v is not None and v <= lim and not col['nan_mismatch'], '<= %g' % lim,
                   column=up, detail={'rel_p99': col['rel_p99'], 'n_differ': nd})
        else:
            v = col['rel_p99']
            ck.add(ext, 'column_rel_p99', v, v is not None and v <= rel_lim and not col['nan_mismatch'],
                   '<= %g' % rel_lim, column=up, detail={'absdiff_max': col['absdiff_max'], 'n_differ': nd,
                                                          'nan_mismatch': col['nan_mismatch']})
    return out


def compare_headers(ck, ext, hr, ht, ignore=(), roots=None):
    skip = VOLATILE_CARDS | {c.upper() for c in ignore}
    keys = [k for k in (set(hr.keys()) | set(ht.keys())) if k.upper() not in skip and not k.startswith('NAXIS')
            and k not in ('BITPIX', 'XTENSION', 'PCOUNT', 'GCOUNT', 'TFIELDS', 'SIMPLE', 'EXTEND')
            and not re.match(r'T(FORM|TYPE|DIM|UNIT|NULL|SCAL|ZERO|DISP)\d+', k)]
    diffs = []
    for k in sorted(keys):
        a, b = hr.get(k), ht.get(k)
        if a is None or b is None:
            if (a is None) != (b is None):
                diffs.append((k, a, b))
            continue
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
            if a == b or (np.isfinite(a) and np.isfinite(b) and abs(a - b) <= 1e-6 * max(abs(a), abs(b))):
                continue
        elif str(a).strip() == str(b).strip():
            continue
        elif roots and isinstance(a, str) and isinstance(b, str) and roots[0] and roots[1] and \
                a.strip().replace(roots[0].rstrip('/'), '<ROOT>') == b.strip().replace(roots[1].rstrip('/'), '<ROOT>'):
            continue
        diffs.append((k, a, b))
    fail = bool(ck.t('header_fail'))
    for k, a, b in diffs:
        ck.add(ext, 'header_card', '%r -> %r' % (a, b), False, 'equal', card=k, info=not fail)
    return [{'card': k, 'ref': str(a)[:60], 'test': str(b)[:60]} for k, a, b in diffs]


# ------------------------------------------------------------------------- files

def _root_of(path, rel):
    p = os.path.abspath(path)
    return p[:-len(rel)].rstrip('/') if p.endswith(rel) else None


def apstar_visit_order(hr0, ht0):
    """Permutation p such that test visit row p[i] corresponds to reference visit row i (by SFILEn).

    Returns None when the headers don't allow a unique alignment, [] when the orders already agree."""
    try:
        n = int(hr0.get('NVISITS', 0))
    except (TypeError, ValueError):
        return None
    if n < 2 or int(ht0.get('NVISITS', -1)) != n:
        return None
    fr = [str(hr0.get('SFILE%d' % (i + 1), '')).strip() for i in range(n)]
    ft = [str(ht0.get('SFILE%d' % (i + 1), '')).strip() for i in range(n)]
    if '' in fr or len(set(fr)) != n or sorted(fr) != sorted(ft):
        return None
    perm = [ft.index(f) for f in fr]
    return [] if perm == list(range(n)) else perm


def _reorder_rows(arr, perm, offset=2):
    """apStar images: rows 0..offset-1 are combined spectra, then one row per visit."""
    if not perm or arr.ndim != 2 or arr.shape[0] != len(perm) + offset:
        return arr
    idx = list(range(offset)) + [offset + p for p in perm]
    return arr[idx]


def compare_file(ref, test, rel, thresholds=None, known=None, badval=None, ignore_cards=(), ignore_columns=()):
    from astropy.io import fits
    th = thresholds if isinstance(thresholds, Thresholds) else Thresholds(thresholds)
    product = product_type(rel)
    ck = Checker(th, known, product, rel)
    res = {'file': rel, 'product': product, 'plate': plate_of(rel), 'hdus': [], 'headers': []}
    bad, names = bitmask_info(badval)
    roots = (_root_of(ref, rel), _root_of(test, rel))
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        with fits.open(ref, memmap=False) as hr, fits.open(test, memmap=False) as ht:
            if len(hr) != len(ht):
                ck.add('file', 'hdu_count', len(ht) - len(hr), False, '== 0', detail={'ref': len(hr), 'test': len(ht)})
            roles_r, mask_r_idx = assign_roles(hr)
            n = min(len(hr), len(ht))
            perm = apstar_visit_order(hr[0].header, ht[0].header) if product == 'apStar' else None
            if perm:
                ck.add('0', 'visit_order', 'test row order %s' % perm, True, '', info=True,
                       detail={'note': 'visit rows aligned by SFILEn before comparing'})
                res['visit_order'] = perm
            ignore_cards = tuple(ignore_cards) + ((
                tuple(k for k in hr[0].header.keys() if re.match(r'^[A-Z]+\d+$', k)) if perm else ()))
            masks = {}
            for side, hd, idx in (('ref', hr, mask_r_idx), ('test', ht, mask_r_idx)):
                if idx is not None and idx < len(hd) and hd[idx].data is not None:
                    masks[side] = _mask_u(hd[idx].data)
            if perm and 'test' in masks:
                masks['test'] = _reorder_rows(masks['test'], perm)
            for i in range(n):
                a, b = hr[i], ht[i]
                ext = str(a.header.get('EXTNAME', '')).strip() or str(i)
                rec = {'index': i, 'ext': ext}
                res['headers'] += [dict(d, ext=ext) for d in compare_headers(ck, ext, a.header, b.header, ignore_cards, roots)]
                if a.data is None and b.data is None:
                    rec['kind'] = 'empty'
                    res['hdus'].append(rec)
                    continue
                if (a.data is None) != (b.data is None):
                    ck.add(ext, 'data_present', 'ref' if b.data is None else 'test', False, 'both')
                    res['hdus'].append(rec)
                    continue
                if not _is_image(a):
                    rec['kind'] = 'table'
                    if _is_image(b):
                        ck.add(ext, 'hdu_type', 'table vs image', False, 'same')
                    else:
                        rec['table'] = compare_table(ck, ext, a.data, b.data, ignore=set(ignore_columns), roots=roots)
                    res['hdus'].append(rec)
                    continue
                role, partner = roles_r.get(i, ('image', None))
                da, db = np.asarray(a.data), np.asarray(b.data)
                if perm:
                    db = _reorder_rows(db, perm)
                rec['kind'] = 'image'
                rec['role'] = role
                rec['shape'] = list(da.shape)
                m = {}
                if da.shape != db.shape:
                    m['shape'] = '%s vs %s' % (da.shape, db.shape)
                elif role == 'mask' or (np.issubdtype(da.dtype, np.integer) and np.issubdtype(db.dtype, np.integer)):
                    if role == 'mask':
                        m['mask'] = mask_metrics(da, db, names)
                    else:
                        role = rec['role'] = 'int'
                        m['n_differ'] = int(np.sum(da != db))
                else:
                    m['float'] = float_metrics(da, db)
                    shape_ok = lambda k: k in masks and masks[k].shape == da.shape
                    bad_r = (masks['ref'] & bad) > 0 if (bad and shape_ok('ref')) else np.zeros(da.shape, bool)
                    bad_t = (masks['test'] & bad) > 0 if (bad and shape_ok('test')) else np.zeros(da.shape, bool)
                    if role == 'flux' and partner is not None and partner < len(hr) and \
                            hr[partner].data is not None and np.shape(hr[partner].data) == da.shape:
                        m['flux'] = flux_metrics(da, db, hr[partner].data, ~bad_r & ~bad_t)
                    elif role == 'error':
                        m['error'] = error_metrics(da, db, bad_r, bad_t)
                rec['metrics'] = m
                check_image(ck, ext, role, m)
                res['hdus'].append(rec)
    res['checks'] = ck.checks
    res['verdict'] = file_verdict(ck.checks)
    return res


def file_verdict(checks):
    vs = {c['verdict'] for c in checks}
    if 'FAIL' in vs:
        return 'FAIL'
    if 'KNOWN' in vs:
        return 'KNOWN'
    return 'PASS'


def _worker(args):
    ref, test, rel, th, known_entries, badval, ign_cards, ign_cols = args
    from .known import KnownDifferences
    try:
        known = KnownDifferences(known_entries) if known_entries else None
        return compare_file(ref, test, rel, th, known, badval, ign_cards, ign_cols)
    except Exception as e:
        return {'file': rel, 'product': product_type(rel), 'plate': plate_of(rel), 'verdict': 'ERROR',
                'error': '%s: %s' % (type(e).__name__, e), 'traceback': traceback.format_exc()[-2000:],
                'checks': [{'ext': 'file', 'check': 'compare_error', 'value': str(e), 'verdict': 'FAIL',
                            'limit': ''}]}


def compare_pairs(pairs, thresholds=None, known=None, badval=None, ignore_cards=(), ignore_columns=(), workers=1):
    """pairs: list of (ref, test, rel). Returns list of file results."""
    entries = known.entries if known is not None else None
    args = [(r, t, rel, thresholds, entries, badval, tuple(ignore_cards), tuple(ignore_columns)) for r, t, rel in pairs]
    if workers and workers > 1 and len(args) > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=workers) as ex:
            return list(ex.map(_worker, args, chunksize=1))
    return [_worker(a) for a in args]


def collect_pairs(ref_root, test_root, globs, created=None):
    """Pair files by relative path. Returns (pairs, ref_only, test_only)."""
    rels_t, rels_r = set(), set()
    for g in globs:
        rels_t |= {os.path.relpath(f, test_root) for f in glob.glob(os.path.join(test_root, g)) if os.path.isfile(f)}
        rels_r |= {os.path.relpath(f, ref_root) for f in glob.glob(os.path.join(ref_root, g)) if os.path.isfile(f)}
    for f in created or []:
        if f.endswith(('.fits', '.fits.gz', '.fits.fz')):
            rels_t.add(os.path.relpath(f, test_root))
    pairs, test_only = [], []
    # a symlink (e.g. the unversioned apStar -> versioned file) duplicates its target: skip it
    rels_t = {r for r in rels_t if not os.path.islink(os.path.join(test_root, r))}
    rels_r = {r for r in rels_r if not os.path.islink(os.path.join(ref_root, r))}
    for rel in sorted(rels_t):
        r = os.path.join(ref_root, rel)
        if os.path.isfile(r):
            pairs.append((r, os.path.join(test_root, rel), rel))
        else:
            test_only.append(rel)
    ref_only = sorted(rel for rel in rels_r if rel not in rels_t)
    return pairs, ref_only, test_only


# ------------------------------------------------------------------------- aggregation

def aggregate(results):
    """Per product type (and plate) summaries of the main metrics."""
    groups = {}
    for r in results:
        key = (r.get('product', 'other'), r.get('plate') or '')
        groups.setdefault(key, []).append(r)
    out = []
    for (prod, plate), rs in sorted(groups.items()):
        g = {'product': prod, 'plate': plate, 'n_files': len(rs),
             'n_fail': sum(1 for r in rs if r.get('verdict') in ('FAIL', 'ERROR')),
             'n_known': sum(1 for r in rs if r.get('verdict') == 'KNOWN')}
        vals = {}
        bits = {}
        worst = {}
        for r in rs:
            for h in r.get('hdus', []):
                m = h.get('metrics') or {}
                ext = h.get('ext')
                if 'flux' in m:
                    _acc(vals, '%s dsig_p50' % ext, m['flux']['dsig_p50'])
                    _acc(vals, '%s dsig_p99' % ext, m['flux']['dsig_p99'], worst, r['file'])
                if 'error' in m:
                    e = m['error']
                    _acc(vals, '%s err_ratio_p50' % ext, e['ratio_p50'], worst, r['file'], mode='dev1')
                    _acc(vals, '%s err_ratio_p99' % ext, e['ratio_p99'])
                    _acc(vals, '%s placeholder_unmasked ref' % ext, e['placeholder_ref_unmasked'], mode='sum')
                    _acc(vals, '%s placeholder_unmasked test' % ext, e['placeholder_test_unmasked'], mode='sum')
                if 'mask' in m:
                    _acc(vals, '%s identical' % ext, m['mask']['identical_frac'], worst, r['file'], mode='min')
                    for b in m['mask']['bits']:
                        k = (ext, b['name'])
                        x = bits.setdefault(k, [0, 0, 0, 0])
                        x[0] += b['ref']
                        x[1] += b['test']
                        x[2] += b['ref_only']
                        x[3] += b['test_only']
        g['metrics'] = {k: _summ(v) for k, v in vals.items()}
        g['worst'] = worst
        g['bits'] = [{'ext': k[0], 'bit': k[1], 'ref': v[0], 'test': v[1], 'ref_only': v[2], 'test_only': v[3]}
                     for k, v in sorted(bits.items())]
        out.append(g)
    return out


def _acc(vals, key, v, worst=None, f=None, mode='max'):
    if v is None:
        return
    vals.setdefault(key, {'v': [], 'mode': mode})['v'].append(v)
    if worst is not None:
        cur = worst.get(key)
        score = {'max': v, 'min': -v, 'dev1': abs(v - 1), 'sum': v}[mode]
        if cur is None or score > cur[0]:
            worst[key] = (score, f, v)


def _summ(d):
    v = np.asarray(d['v'], dtype=float)
    if d['mode'] == 'sum':
        return {'sum': float(v.sum())}
    return {'median': float(np.median(v)), 'min': float(v.min()), 'max': float(v.max())}


def verdict_counts(results):
    out = {'PASS': 0, 'KNOWN': 0, 'FAIL': 0, 'ERROR': 0}
    for r in results:
        out[r.get('verdict', 'ERROR')] = out.get(r.get('verdict', 'ERROR'), 0) + 1
    return out


def matches(path, patterns):
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(os.path.basename(path), p) for p in patterns)

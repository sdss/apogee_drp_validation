"""Tests for the product comparison: every metric must see the difference it is meant to see."""
import os

import numpy as np
import pytest

astropy = pytest.importorskip('astropy')
from astropy.io import fits  # noqa: E402

from apogee_drp_validation import compare as cmp  # noqa: E402
from apogee_drp_validation.known import KnownDifferences  # noqa: E402

BAD = 1  # treat bit 0 as the only "bad" bit in these tests


def write_product(path, flux, err, mask, extra=None, table=None, hdr=None):
    hl = [fits.PrimaryHDU()]
    if hdr:
        for k, v in hdr.items():
            hl[0].header[k] = v
    hl.append(fits.ImageHDU(flux.astype(np.float32), name='FLUX'))
    hl.append(fits.ImageHDU(err.astype(np.float32), name='ERROR'))
    hl.append(fits.ImageHDU(mask.astype(np.int16), name='MASK'))
    for name, arr in (extra or []):
        hl.append(fits.ImageHDU(arr, name=name))
    if table is not None:
        hl.append(fits.BinTableHDU(table))
    fits.HDUList(hl).writeto(path, overwrite=True)


def base(seed=1, shape=(10, 500)):
    rng = np.random.RandomState(seed)
    flux = 1000 + rng.normal(0, 30, shape)
    err = np.full(shape, 30.0)
    mask = np.zeros(shape, np.int16)
    mask[0, :5] = 1
    mask[2, 10:20] = 4
    return flux, err, mask


def run(tmp_path, ref, test, known=None, th=None, name='apPlate-a-1-2.fits'):
    r, t = tmp_path / ('ref_' + name), tmp_path / name
    write_product(str(r), *ref)
    write_product(str(t), *test)
    return cmp.compare_file(str(r), str(t), name, th, known, badval=BAD)


def checks(res, verdict=None):
    return {(c['ext'], c['check']): c for c in res['checks'] if verdict is None or c['verdict'] == verdict}


def test_identical_passes(tmp_path):
    f, e, m = base()
    res = run(tmp_path, (f, e, m), (f, e, m))
    assert res['verdict'] == 'PASS', [c for c in res['checks'] if c['verdict'] == 'FAIL']
    flux = [h for h in res['hdus'] if h.get('ext') == 'FLUX'][0]
    assert flux['role'] == 'flux' and flux['metrics']['flux']['dsig_p99'] == 0


def test_error_array_bug_is_caught_even_if_flux_matches(tmp_path):
    """The dither-combine lesson: flux identical, errors wrong -> must FAIL on the error checks."""
    f, e, m = base()
    e2 = e.copy()
    e2[:, ::3] *= 0.5                      # a third of the errors halved
    res = run(tmp_path, (f, e, m), (f, e2, m))
    fails = checks(res, 'FAIL')
    assert ('ERROR', 'err_ratio_p1') in fails
    assert ('FLUX', 'flux_dsig_p99') not in fails
    assert res['verdict'] == 'FAIL'


def test_placeholder_errors_counted_unmasked(tmp_path):
    f, e, m = base()
    e2 = e.copy()
    e2[5, 100:140] = 1e10                  # unmasked placeholders appear in test
    res = run(tmp_path, (f, e, m), (f, e2, m))
    c = checks(res)[('ERROR', 'placeholder_unmasked_extra')]
    assert c['verdict'] == 'FAIL' and c['value'] == 40
    err = [h for h in res['hdus'] if h.get('ext') == 'ERROR'][0]['metrics']['error']
    assert err['placeholder_test_1e10'] == 40 and err['placeholder_ref'] == 0


def test_single_mask_bit_difference(tmp_path):
    f, e, m = base()
    m2 = m.copy()
    m2[4, :50] |= 8                         # 50 pixels gain bit 3; nothing else changes
    res = run(tmp_path, (f, e, m), (f, e, m2))
    mk = [h for h in res['hdus'] if h.get('ext') == 'MASK'][0]['metrics']['mask']
    bits = {b['bit']: b for b in mk['bits']}
    assert bits[3]['test_only'] == 50 and bits[3]['ref'] == 0
    assert bits[2]['ref_only'] == 0 and bits[0]['test'] == bits[0]['ref']
    fails = checks(res, 'FAIL')
    assert any(k[1].startswith('mask_bit_count') for k in fails)


def test_mask_bit15_int16_sign(tmp_path):
    f, e, m = base()
    m2 = m.copy()
    m2[1, 1] = np.int16(-32768)             # bit 15 in int16
    res = run(tmp_path, (f, e, m), (f, e, m2))
    mk = [h for h in res['hdus'] if h.get('ext') == 'MASK'][0]['metrics']['mask']
    assert {b['bit'] for b in mk['bits']} >= {15}


def test_flux_offset_in_sigma(tmp_path):
    f, e, m = base()
    res = run(tmp_path, (f, e, m), (f + 60, e, m))   # 2 sigma everywhere
    c = checks(res)[('FLUX', 'flux_dsig_p50')]
    assert c['verdict'] == 'FAIL' and abs(c['value'] - 2) < 0.01


def test_flux_diff_on_bad_pixels_ignored(tmp_path):
    f, e, m = base()
    f2 = f.copy()
    f2[0, :5] += 1e4                        # only masked (bit 0) pixels differ
    res = run(tmp_path, (f, e, m), (f2, e, m))
    assert checks(res)[('FLUX', 'flux_dsig_p99')]['verdict'] == 'PASS'


def test_nan_mismatch(tmp_path):
    f, e, m = base()
    f2 = f.copy()
    f2[3, :100] = np.nan
    res = run(tmp_path, (f, e, m), (f2, e, m))
    c = checks(res)[('FLUX', 'nan_mismatch_frac')]
    assert c['verdict'] == 'FAIL' and c['detail']['finite_ref_only'] == 100


def test_generic_image_and_shape(tmp_path):
    f, e, m = base()
    w = np.tile(np.linspace(15000, 17000, 500), (10, 1))
    r, t = tmp_path / 'r.fits', tmp_path / 't.fits'
    write_product(str(r), f, e, m, extra=[('WAVELENGTH', w)])
    write_product(str(t), f, e, m, extra=[('WAVELENGTH', w * (1 + 1e-2))])
    res = cmp.compare_file(str(r), str(t), 'apCframe-a-00000001.fits', badval=BAD)
    assert checks(res)[('WAVELENGTH', 'image_rel_p99')]['verdict'] == 'FAIL'
    write_product(str(t), f, e, m, extra=[('WAVELENGTH', w[:, :400])])
    res = cmp.compare_file(str(r), str(t), 'apCframe-a-00000001.fits', badval=BAD)
    assert checks(res)[('WAVELENGTH', 'shape')]['verdict'] == 'FAIL'


def _tab(ids, vh, snr, flag):
    return fits.BinTableHDU.from_columns([
        fits.Column(name='APOGEE_ID', format='20A', array=np.array(ids)),
        fits.Column(name='VHELIO', format='E', array=np.array(vh, np.float32)),
        fits.Column(name='SNR', format='E', array=np.array(snr, np.float32)),
        fits.Column(name='STARFLAG', format='K', array=np.array(flag))]).data


def test_table_keyed_columns(tmp_path):
    f, e, m = base()
    ref = _tab(['a', 'b', 'c'], [1.0, 2.0, 3.0], [100, 50, 20], [0, 0, 1])
    test = _tab(['c', 'a', 'b'], [3.0, 1.0, 2.2], [20, 100, 50], [1, 0, 0])   # reordered; b off by 0.2 km/s
    r, t = tmp_path / 'r.fits', tmp_path / 't.fits'
    write_product(str(r), f, e, m, table=ref)
    write_product(str(t), f, e, m, table=test)
    res = cmp.compare_file(str(r), str(t), 'allStarMJD-x.fits', badval=BAD)
    tab = [h for h in res['hdus'] if h.get('kind') == 'table'][0]['table']
    assert tab['key'] == 'APOGEE_ID'
    assert tab['columns']['SNR']['n_differ'] == 0 and tab['columns']['STARFLAG']['n_differ'] == 0
    c = [x for x in res['checks'] if x.get('column') == 'VHELIO'][0]
    assert c['check'] == 'column_abs_p99' and c['verdict'] == 'FAIL' and c['value'] > 0.1


def test_table_rows_and_missing_keys(tmp_path):
    f, e, m = base()
    r, t = tmp_path / 'r.fits', tmp_path / 't.fits'
    write_product(str(r), f, e, m, table=_tab(['a', 'b', 'c'], [1, 2, 3], [1, 1, 1], [0, 0, 0]))
    write_product(str(t), f, e, m, table=_tab(['a', 'b'], [1, 2], [1, 1], [0, 0]))
    res = cmp.compare_file(str(r), str(t), 'allStarMJD-x.fits', badval=BAD)
    fails = {c['check'] for c in res['checks'] if c['verdict'] == 'FAIL'}
    assert {'table_rows', 'table_keys'} <= fails


def test_table_relative_diff_with_zero_reference(tmp_path):
    """A column whose reference value is 0 gives a finite, readable relative difference (still a FAIL)."""
    f, e, m = base()
    def tab(v):
        return fits.BinTableHDU.from_columns([
            fits.Column(name='APOGEE_ID', format='20A', array=np.array(['a', 'b', 'c', 'd'])),
            fits.Column(name='BESTMOD', format='E', array=np.array(v, np.float32))]).data
    r, t = tmp_path / 'r.fits', tmp_path / 't.fits'
    write_product(str(r), f, e, m, table=tab([0, 4, 5, 6]))
    write_product(str(t), f, e, m, table=tab([2, 4, 5, 6]))
    res = cmp.compare_file(str(r), str(t), 'apTellstar-1-2.fits', badval=BAD)
    c = [x for x in res['checks'] if x.get('column') == 'BESTMOD'][0]
    assert c['verdict'] == 'FAIL' and c['value'] < 1e4


def test_table_vector_key_column_is_not_a_key(tmp_path):
    """A key-named column holding an array per row (as in apStar) is skipped, not hashed."""
    f, e, m = base()
    def tab():
        return fits.BinTableHDU.from_columns([
            fits.Column(name='FILE', format='3K', array=np.arange(6).reshape(2, 3)),
            fits.Column(name='APOGEE_ID', format='20A', array=np.array(['a', 'b'])),
            fits.Column(name='SNR', format='E', array=np.array([1, 2], np.float32))]).data
    r, t = tmp_path / 'r.fits', tmp_path / 't.fits'
    write_product(str(r), f, e, m, table=tab())
    write_product(str(t), f, e, m, table=tab())
    res = cmp.compare_file(str(r), str(t), 'apStar-x.fits', badval=BAD)
    tab_ = [h for h in res['hdus'] if h.get('kind') == 'table'][0]['table']
    assert tab_['key'] == 'APOGEE_ID'
    assert not [c for c in res['checks'] if c['verdict'] == 'FAIL']


def test_header_cards_info_and_known(tmp_path):
    f, e, m = base()
    known = KnownDifferences([{'id': 'uri', 'card': 'URI', 'reason': 'x'}])
    res = run(tmp_path, (f, e, m, None, None, {'URI': 'm/apogee/x', 'SNR': 50.0, 'GAIN': 1.9}),
              (f, e, m, None, None, {'URI': 'apogee/x', 'SNR': 50.0, 'GAIN': 1.899999976}), known=known)
    hc = [c for c in res['checks'] if c['check'] == 'header_card']
    assert [c['card'] for c in hc] == ['URI'] and hc[0]['verdict'] == 'KNOWN'   # float32 GAIN tolerated
    assert res['verdict'] in ('PASS', 'KNOWN')


def test_known_difference_bound(tmp_path):
    f, e, m = base()
    known = KnownDifferences([{'id': 'off', 'product': 'apPlate-*', 'ext': 'FLUX', 'check': 'flux_dsig_*',
                               'bound': {'max': 3.0}, 'reason': 'test'}])
    res = run(tmp_path, (f, e, m), (f + 60, e, m), known=known)     # 2 sigma: within bound
    assert checks(res)[('FLUX', 'flux_dsig_p50')]['verdict'] == 'KNOWN'
    res = run(tmp_path, (f, e, m), (f + 150, e, m), known=known)    # 5 sigma: outside bound
    c = checks(res)[('FLUX', 'flux_dsig_p50')]
    assert c['verdict'] == 'FAIL' and 'bound' in c.get('note', '')


def test_known_column_entry_does_not_hide_image(tmp_path):
    kd = KnownDifferences([{'id': 'c', 'product': '*', 'column': 'CHIPFIT', 'reason': 'x'}])
    assert kd.match('apVisitSum-1-2.fits', '1', 'column_rel_p99', column='CHIPFIT', value=0.001) == ('c', True)
    assert kd.match('apVisitSum-1-2.fits', 'FLUX', 'flux_dsig_p99', value=5) is None


def test_thresholds_scoping():
    th = cmp.Thresholds({'flux_dsig_p99': 2.0, 'apVisit': {'flux_dsig_p99': 3.0},
                         'apVisit:SKY FLUX': {'flux_dsig_p99': 4.0}, 'table_abs': {'VHELIO': 0.1}})
    assert th.get('flux_dsig_p99') == 2.0
    assert th.get('flux_dsig_p99', 'apVisit') == 3.0
    assert th.get('flux_dsig_p99', 'apVisit', 'SKY FLUX') == 4.0
    assert th.get('flux_dsig_p50', 'apVisit') == cmp.DEFAULT_THRESHOLDS['flux_dsig_p50']
    assert th.get('table_abs')['VHELIO'] == 0.1 and th.get('table_abs')['VRAD'] == 0.05


def test_roles_sky_and_telluric(tmp_path):
    f, e, m = base()
    p = tmp_path / 'x.fits'
    write_product(str(p), f, e, m, extra=[('SKY FLUX', f.astype(np.float32)), ('SKY ERROR', e.astype(np.float32)),
                                          ('TELLURIC', f.astype(np.float32)), ('TELLURIC ERROR', e.astype(np.float32))])
    with fits.open(str(p)) as h:
        roles, mi = cmp.assign_roles(h)
    names = {h: r for h, r in roles.items()}
    assert names[1] == ('flux', 2) and names[2] == ('error', 1) and names[3][0] == 'mask'
    assert names[4] == ('flux', 5) and names[6] == ('flux', 7) and mi == 3


def test_collect_pairs_and_aggregate(tmp_path):
    f, e, m = base()
    ref, test = tmp_path / 'ref', tmp_path / 'test'
    for root in (ref, test):
        (root / 'v').mkdir(parents=True)
    write_product(str(ref / 'v' / 'apVisit-daily-apo25m-28742-61381-001.fits'), f, e, m)
    write_product(str(test / 'v' / 'apVisit-daily-apo25m-28742-61381-001.fits'), f, e * 2, m)
    write_product(str(ref / 'v' / 'apVisit-daily-apo25m-28742-61381-002.fits'), f, e, m)
    pairs, ref_only, test_only = cmp.collect_pairs(str(ref), str(test), ['v/apVisit-*.fits'])
    assert len(pairs) == 1 and len(ref_only) == 1 and not test_only
    res = cmp.compare_pairs(pairs, badval=BAD)
    g = cmp.aggregate(res)
    assert g[0]['plate'] == '28742' and g[0]['n_fail'] == 1
    assert abs(g[0]['metrics']['ERROR err_ratio_p50']['median'] - 2.0) < 1e-6


def test_paths_normalised_across_roots(tmp_path):
    f, e, m = base()
    ref, test = tmp_path / 'ref', tmp_path / 'test'
    (ref / 'd').mkdir(parents=True)
    (test / 'd').mkdir(parents=True)

    def tab(root, order):
        files = ['%s/v/apVisit-%d.fits' % (root, i) for i in order]
        return fits.BinTableHDU.from_columns([
            fits.Column(name='FILENAME', format='300A', array=np.array(files)),
            fits.Column(name='VREL', format='E', array=np.array([float(i) for i in order], np.float32))]).data
    write_product(str(ref / 'd' / 'apStar-x.fits'), f, e, m, table=tab(str(ref), [1, 2, 3]))
    write_product(str(test / 'd' / 'apStar-x.fits'), f, e, m, table=tab(str(test), [1, 3, 2]))
    res = cmp.compare_file(str(ref / 'd' / 'apStar-x.fits'), str(test / 'd' / 'apStar-x.fits'), 'd/apStar-x.fits',
                           badval=BAD)
    assert res['verdict'] == 'PASS', [c for c in res['checks'] if c['verdict'] == 'FAIL']


def test_apstar_visit_rows_aligned_by_sfile(tmp_path):
    rng = np.random.RandomState(3)
    nv = 3
    flux = 1000 + rng.normal(0, 30, (nv + 2, 300))
    err = np.full(flux.shape, 30.0)
    mask = np.zeros(flux.shape, np.int16)
    mask[3, :7] = 8
    hr = {'NVISITS': nv, 'SFILE1': 'a.fits', 'SFILE2': 'b.fits', 'SFILE3': 'c.fits', 'VREL1': 1.0, 'VREL2': 2.0}
    ht = {'NVISITS': nv, 'SFILE1': 'a.fits', 'SFILE2': 'c.fits', 'SFILE3': 'b.fits', 'VREL1': 1.0, 'VREL3': 2.0}
    idx = [0, 1, 2, 4, 3]                      # visits 2 and 3 swapped in the test file
    r, t = tmp_path / 'apStar-r.fits', tmp_path / 'apStar-x.fits'
    write_product(str(r), flux, err, mask, hdr=hr)
    write_product(str(t), flux[idx], err[idx], mask[idx], hdr=ht)
    res = cmp.compare_file(str(r), str(t), 'apStar-x.fits', badval=BAD)
    assert res['visit_order'] == [0, 2, 1]
    assert res['verdict'] == 'PASS', [c for c in res['checks'] if c['verdict'] == 'FAIL']
    assert any(c['check'] == 'visit_order' and c['verdict'] == 'INFO' for c in res['checks'])

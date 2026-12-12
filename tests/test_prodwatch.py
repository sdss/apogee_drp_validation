import os
import time

from apogee_drp_validation import prodwatch as pw


def test_attribution_of_production_changes(tmp_path):
    t0 = time.time() - 100
    ext = tmp_path / 'psf'
    ext.mkdir()
    old = ext / 'apPSF-a-53570003.fits'
    old.write_text('x')
    os.utime(old, (t0 - 10000, t0 - 10000))                 # untouched during the run
    (ext / 'apPSF-c-58220003.fits').write_text('new')         # production made a new night's PSF
    ours = tmp_path / 'lsf'
    ours.mkdir()
    (ours / 'apLSF-a-53780015.fits').write_text('?')           # same name as a product of this run
    quiet = tmp_path / 'dark'
    quiet.mkdir()
    f = quiet / 'apDark-a-1.fits'
    f.write_text('x')
    os.utime(f, (t0 - 10000, t0 - 10000))                    # only the directory entry list changed
    changes = [{'kind': 'dir', 'path': str(d), 'before': [0, 1], 'after': [1, 2]} for d in (ext, ours, quiet)]
    changes.append({'kind': 'file', 'path': str(old), 'before': [1, 0], 'after': [2, 0]})
    pw.attribute(changes, t0, time.time(), run_names=['/sandbox/redux/x/apPSF-a-53570003.fits'],
                 run_globs=['daily/cal/apogee-n/lsf/apLSF-?-53780015*.fits'])
    a = {os.path.basename(c['path']): c['attribution'] for c in changes if c['kind'] == 'dir'}
    assert a == {'psf': 'external', 'lsf': 'suspect', 'dark': 'touched'}
    assert [c for c in changes if c['kind'] == 'file'][0]['attribution'] == 'suspect'
    assert changes[0]['modified'] == ['apPSF-c-58220003.fits']
    assert changes[1]['matches_run'] == ['apLSF-a-53780015.fits']

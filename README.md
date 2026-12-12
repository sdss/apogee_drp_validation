# apogee_drp_validation

Validation harness for the APOGEE DRP (`sdss/apogee_drp`); command `apvalidate`.

Runs any part of the APOGEE DRP on real data in a private sandbox, then compares the products,
extension by extension, with a reference reduction (normally production's IDL products) and writes a
report. It never writes production files or rows in the production database. Design and rationale:
[`docs/HARNESS_DESIGN.md`](docs/HARNESS_DESIGN.md).

This is a separate package from `apogee_drp` on purpose: one harness version tests any checkout
(a branch, an old commit, production), and it is never part of a pipeline deployment.

## Install

```bash
git clone git@github.com:sdss/apogee_drp_validation.git
cd apogee_drp_validation
pip install -e .            # or run bin/apvalidate from the checkout; it finds python/ itself
```

Needs numpy, astropy and PyYAML; `psycopg2` for the real-DB reads and the private DB; the Postgres
binaries (`initdb`, `pg_ctl`, `psql`) for `db.mode: private|replay` (`module load postgresql` at Utah).

## A new machine: one command

On a machine without the SDSS software stack (Tempest, a laptop, ...), one script installs everything
the stages need, at the versions production runs at Utah:

```bash
git clone https://github.com/sdss/apogee_drp_validation.git
apogee_drp_validation/bin/apvalidate-install --prefix ~/apval-env \
    --reference /path/to/redux --raw-apo /path/to/apogee/apo --raw-lco /path/to/apogee/lco \
    --sdsscore /path/to/sdsscore --platelist /path/to/platelist     # all optional; edit activate.sh later
source ~/apval-env/activate.sh
apvalidate env doctor            # anything missing? (APVAL_SITE points at ~/apval-env/site.yaml)
apvalidate suite run night61381-apo --backend local    # runs go to $APVAL_ROOT (~/apval-env/runs)
```

It needs only bash, curl and tar, and it:

1. uses conda/mamba/micromamba from `PATH`, or downloads micromamba into `PREFIX/bin`;
2. builds `PREFIX/env` from a **lock file**: Python, the Postgres server (private DB), cfitsio
   (`funpack`), git, and every package the pipeline imports (directly or through another package) at
   the recorded version: conda for compiled packages, pip for the rest. When an exact version is not
   available it falls back to the same major.minor, then to any version, and says so;
3. clones the SDSS git packages (doppler, dlnpyutils, holtztools, thecannon, gausspy, sdss_access,
   semaphore, slurm, tree, sdsstools) and `apogee_drp` at the recorded commits into `PREFIX/src`
   (`--code DIR` uses your checkout instead, `--code-ref REF` another branch or commit);
4. installs this harness into the environment, writes `PREFIX/activate.sh` (the environment, the code
   under test and the data roots) and `PREFIX/site.yaml` (a site file that sources it);
5. runs `apvalidate env doctor`, which checks every import, tool, data root and (with `--deep`) that
   a throwaway Postgres starts, *inside* the site's environment, and lists what is missing.

Re-running it finishes an interrupted install; an edited `site.yaml` is never overwritten.

The packaged lock, `data/environments/utah-daily.yaml`, was captured at Utah inside
`module load apogee_drp/daily`. Refresh it there when production's software changes:

```bash
bin/apvalidate env capture --code $APOGEE_DRP_DIR --name utah-daily   # scans imports, records versions/commits
bin/apvalidate env doctor --site utah                                  # check any site against the lock
```

Data are not installed: point `--reference` at a reference reduction (a SAS copy, or the subtree a
suite needs: `apvalidate setup CONFIG --dry-run` lists it) and the raw roots at the raw data. Without
access to the SDSS database (`pipelines.sdss.org`), use `db.mode: replay` with a `dbcache` recorded at
a site that has it (`apvalidate bundle`).

## Quick start (Utah)

```bash
module load apogee_drp/daily            # sets APOGEE_REDUX (the reference), APOGEE_DATA_N, ...
export APVAL_CODE=~/projects/apogee_drp  # apogee_drp checkout under test (default: $APOGEE_DRP_DIR)
cd ~/projects/apogee_drp_validation     # this repository
bin/apvalidate setup  python/apogee_drp_validation/data/examples/plan_28742.yaml --dry-run   # sizes only
bin/apvalidate submit python/apogee_drp_validation/data/examples/plan_28742.yaml             # one Slurm job
# ... or interactively, step by step:
bin/apvalidate setup   CONFIG
bin/apvalidate run     CONFIG [--stage apred] [--force]
bin/apvalidate compare CONFIG
bin/apvalidate report  CONFIG          # RUN/report.md and RUN/report.html
```

`RUN` is `<root>/<name>` from the config (`/scratch/general/nfs1/$USER/apval/<name>` with the Utah site).
`source RUN/env.sh` gives a shell inside the sandbox (tree, guard and code under test on the path).

## Test suites: hit go, check everything

A suite is a fixed set of cases, one stage or calibration product each, with the results each case is
expected to give. The packaged suite `night61381-apo` covers one APO night against production:

| group | cases |
|---|---|
| nightly calibrations | psf 58190003, wave 58190004, dailywave 61381, fpi 58190009, flux 58190013, telluric 61381-53780015 |
| visit stages, plate 28742 | ap3d, ap2d, ap1dvisit, apred (all three) |
| rv | 9-visit cool star, 1-visit bright star, hot variable star, faint star |
| master calibrations | detector, dark, flat, bpm, fiber, sparse, modelpsf, lsf, littrow, persist |

```bash
export APVAL_CODE=~/projects/apogee_drp_valtest          # checkout under test
bin/apvalidate suite list                                 # cases, tags, declared expected failures
bin/apvalidate suite run --tag smoke                      # one Slurm array (<= 4 nodes at once) + a report job
bin/apvalidate suite run                                  # every case
bin/apvalidate suite run --case cal-psf-58190003 --backend local
bin/apvalidate suite report                               # re-evaluate finished runs -> suite_report.md/html
```

Each case's `expect` block says what should happen: task status, how many product files are compared,
reference products the run may not produce, and **expected failures** (open bugs, accepted
limitations), each with a bound and a reason. The suite report gives every case an outcome:
PASS (as expected), XFAIL (fails only in the declared ways), XPASS (a declared failure no longer happens:
update the case), FAIL (anything new or worse), ERROR (did not complete).

`apvalidate suite baseline --write` records what the last runs did as the cases' expectations, keeping
reasons already written; new expected failures get a `TODO` reason to fill in before committing. Known
differences (`data/known_differences.yaml`) are different: intended Python/IDL differences, never a FAIL.

A makecal case names only the product (`{type: psf, id: 58190003}`): its direct prerequisites and its
files come from the checkout's own calibration dependency graph (`apogee_drp.apred.cal.dependencies`)
and product registry, resolved against the reference. Prerequisites are copied in, the product is rebuilt.

Write your own suite as a directory with `suite.yaml` and `cases/*.yaml` and pass its path.

## Configuration

A run config names the selection and the stages; a site file (`site: utah.yaml`, or your own) holds
what differs between machines. `${VAR}` and `${VAR:-default}` are expanded; `--set key=value` overrides
anything. All keys and their defaults: `python/apogee_drp_validation/data/default.yaml`.

The code under test is `site.code`, which defaults to `$APVAL_CODE` and then `$APOGEE_DRP_DIR`; it must be an
`apogee_drp` checkout (with `python/apogee_drp`). Pipeline processes and the harness's own `apogee_drp` imports
(apload, bitmask names) both use it.

```yaml
name: plan28742-61381
root: "${APVAL_ROOT:-/scratch/general/nfs1/${USER}/apval}"
site: utah.yaml
selection: {apred: daily, telescope: apo25m, mjd: 61381, plans: [apPlan-28742-61381]}
stages: [apred]
force: true
```

Selections: `plans` (names, paths or `all` for the night), `stars` (APOGEE IDs; their earlier visits are
seeded into the private DB and their apVisit files copied), `cals` (`{type: psf, id: 58190003}`),
`inputs` (extra globs to copy from the reference), `seed_exposures` (MJDs whose `apogee_drp.exposure`
rows are copied, read-only, into the private DB; e.g. `fpi` reads the night's exposures).

Stages: `ap3d`, `ap2d`, `ap1dvisit`, `apred` (= `bin/apred`: ap3d+ap2d+ap1dvisit), `makecal`, `rv`,
`summary`, `qa`, `daily` (`run_daily`). `force: true` (or `--force`) removes each stage's cache files in the
test tree and adds its clobber flags (rv `-c` and `_doppler.pkl`; apVisitSum and `*_pbs.*.log` for
runapred; `--clobber` for ap3d/ap1dvisit; existing products for makecal).

## What protects production

- Inputs are **copied** into `RUN/redux` (never symlinked); setup and run refuse a tree with symlinks and
  a run directory that overlaps the reference, raw data or the code.
- Every pipeline Python process loads `RUN/shim/sitecustomize.py`, which installs the guard: writes,
  deletes, renames, links, chmods under protected roots raise `PermissionError`; `mail`/`sendmail` are
  refused; email via `smtplib` or `apogee_drp.utils.email` goes to `RUN/logs/email*.log`; every
  `psycopg2` connection except the private DB is forced read-only; `DBSession` writes go to the private
  Postgres; Slurm submissions are policy-checked (no `*fast*` account/qos, at most `max_nodes`) or run locally.
- A production watch snapshots the reference files and real-DB rows of the selection before and after
  each run. Any change is reported as a safety FAIL (this catches non-Python writers such as IDL).

## Database modes

- `private` (default): a throwaway Postgres in `RUN/db` gets the `apogee_drp` schema and seeds;
  catalogdb/targetdb reads go to the real DB read-only and are recorded in `RUN/dbcache`.
- `replay`: the same private Postgres, but catalog reads are answered from a recorded `dbcache`
  (use `apvalidate bundle` on a machine with DB access to carry it, the seeds and the inputs).
- `stub`: no database at all; reads return empty and writes are logged to `RUN/logs/db_stub.jsonl`.
  Enough for ap3d, ap2d and most makecal products.

`apvalidate db CONFIG status|start|stop|dump|psql` controls the private server.

## Comparison

Every HDU of every product is compared: flux as |Δ|/σ on pixels good in both masks; errors as the
test/ref ratio (p1/p50/p99) plus counts of placeholder errors (≥1e9, unmasked and total); masks bit by
bit (counts per bit, ref-only and test-only pixels); other images by exact fraction and relative |Δ|;
tables column by column, matched by `FILE`/`APOGEE_ID`/... where possible; header cards. Each metric is
checked against a threshold (`compare.DEFAULT_THRESHOLDS`; override in `compare.thresholds`, per product
`apVisit: {...}` or per extension `"apVisit:SKY FLUX": {...}`).

Intended differences go in a known-differences file (`compare.known_differences`, the packaged list is
`data/known_differences.yaml`). A matching check is reported as KNOWN when within its bound and FAIL
outside it.

`apvalidate diff REF_ROOT TEST_ROOT 'daily/visit/apo25m/*/28742/61381/apVisit-*.fits'` compares two
trees ad hoc, without a run.

## Output

`RUN/report.md` and `report.html`: verdicts, safety checks, provenance (git hashes, dirty files and diff,
package versions, modules, host, Slurm job), inputs by origin, stages (status, time, memory, cache files
removed), comparison overview per product and plate, mask-bit table, failures, known differences.
Machine-readable: `compare.json`, `stages.json`, `manifest.json`, `provenance/`.

## Tests

```bash
python -m pytest -o addopts="" tests
```

They need numpy, astropy and PyYAML; no database, network or Utah access.

# APOGEE DRP validation harness: design

Status: design, 2026-12-10. Implementation: `python/apogee_drp_validation/` and `bin/apvalidate` in
`sdss/apogee_drp` (branch `validation-harness`, off `daily`).

## 1. Goal

Run any part of the APOGEE DRP on real data in a private sandbox and compare the outputs, product by
product, with a reference reduction (normally production's IDL products). The scope can be one star's RV,
one plan, one calibration product, or a whole night's `run_daily`. The harness must:

- never write production files or rows in the production database;
- run on Utah CHPC, a laptop or another cluster, configured by a file and env vars, not hard-coded paths;
- leave a readable report that says what ran, with what code and inputs, and how every product compares.

It replaces the hand-built night-61381 validation (`REPORT.md`): `setup_tree.py`, `setup_caltest.py`,
`compare_products.py`, `dailytest/shim/sitecustomize.py`, `db/start.sh`, `run_daily_test.sh`,
`continue_daily*.sh`, `compare_daily.py`, `compare_apvisit.py` and `rvcheck*.sh`.

## 2. Lessons from the hand-built validation

| Lesson | What the harness does |
|---|---|
| A symlinked input lets a stage overwrite production (`rv.py` removes and relinks `apStar`; makecal writes next to its inputs). | Inputs are always **copied**. Symlinks are refused at setup and verified absent before every run. |
| Production may be **writable** by the account running the harness (developer accounts can have write access to `redux/daily/...`). File permissions protect nothing. | A runtime **write guard** in every pipeline Python process denies writes under protected roots, and a before/after **production watch** detects anything that got through (IDL, C libraries). |
| Comparing flux, S/N and RVs missed a large error-array and mask bug in the dither combine. | Every extension is compared: flux as \|Δ\|/σ, error as test/ref ratio, masks **bit by bit**, placeholder errors (≥1e9) counted on both sides, headers and table columns. No check stops at a median: each reports p50/p90/p99/max and outlier counts. |
| rv reuses `_doppler.pkl` unless `-c`; runapred skips plans whose apVisitSum exists or whose `_pbs.*.log` ends in "apred completed successfully"; ap1dvisit doesn't rewrite an existing apPlate without `--clobber`; makecal skips existing products. | Each stage declares its **cache files** and its **force** flags. `--force` removes the cache files *in the test tree* and adds the flags. The report records which stages actually ran and which were skipped. |
| `run_daily` sends email, submits Slurm jobs (with `qos='sdss-fast'` by default), hard-codes `SLURMDIR=/scratch/general/nfs1/`. | The guard captures `utils.email.send` and every `smtplib` connection, rejects `sdss-np-fast`/`sdss-fast`, caps nodes, redirects `SLURMDIR` into the run, or runs the Slurm task lists locally. |
| Real catalog reads (catalogdb, targetdb, sdss_id) are needed by ap1dvisit; the apogee_drp tables get writes. | DB routing: `apogee_drp.*` goes to a private Postgres; other schemas go to the real DB on a connection forced read-only. Every query is logged with its route. |
| rv needs every earlier visit of a star: the rows in `apogee_drp.visit` and their apVisit files. | Star selections seed the private DB with the star's visit rows (read-only query, saved as CSV) and copy those apVisit files. |
| The test DB was seeded by hand; DB state after each run was dumped by hand. | `apvalidate db` creates, seeds, starts, stops and dumps the private DB, and records its location in the run. |
| Several comparisons (telluric oversampling, CHIPFIT, URI, sky-fiber selection, fibers 75/225) are intended differences. | A **known-differences** YAML file declares them, with a reason and an optional bound; they are reported separately, and a known difference that exceeds its bound is still a failure. |

## 3. Concepts

- **Run**: one directory, `RUN = <root>/<name>`, holding everything the harness writes:
  ```
  RUN/config.yaml          resolved configuration (all env vars expanded)
  RUN/redux/               the private APOGEE_REDUX tree (only place the pipeline writes)
  RUN/shim/                sitecustomize.py that installs the guard in every pipeline process
  RUN/guard.json           guard settings read by the shim (protected roots, DB, backend)
  RUN/db/                  private Postgres (data/, log, host, port, generated password), dumps
  RUN/dbcache/             recorded results of real-DB read queries (for replay elsewhere)
  RUN/logs/                one log per task; guard.log, route.log, email.log, slurm.log
  RUN/manifest.json        every input: source, destination, size, mtime, origin (reference/regenerated)
  RUN/prodwatch-*.json     production file and DB-row snapshots before/after
  RUN/stages.json          per-stage, per-task status, timings, exit codes, peak RSS
  RUN/compare.json         every comparison metric (machine-readable)
  RUN/report.md, report.html
  ```
- **Reference**: a read-only `APOGEE_REDUX`-style root to copy inputs from and compare against. Usually
  production; it can also be another run's `redux/` (for A/B tests of a fix).
- **Selection**: what to process: an `apred` version, a telescope, an MJD, and any of `plans` (names or
  `all`), `cals` (type+ID), `stars` (APOGEE IDs), `exposures`.
- **Stage**: a unit of pipeline work with declared inputs, outputs, cache files, force flags and commands.

## 4. Isolated tree

`apvalidate setup` builds `RUN/redux/<apred>/` for the selection:

1. **Plans**: each plan YAML is copied to the same relative path with every occurrence of the reference
   root rewritten to the tree root. For `daily`, the plans are regenerated by the pipeline (`mkplan` is part
   of the stage), so no plan is copied.
2. **Calibrations**: every ID a plan names (`detid bpmid darkid flatid littrowid persistid sparseid fiberid
   psfid modelpsf waveid lsfid fluxid responseid fpi`, telluric for the night) is resolved to files under
   `cal/<instrument>/<type>/` of the reference and **copied** (`shutil.copy2`). MJD-named daily cals
   (`apWave-a-61381`) and the night's `apTelluric-<mjd>-<lsfid>` are matched by MJD. A size cap
   (`max_copy_gb`, default 60) refuses a selection that would copy too much (the first hand-built base
   pulled 846 GB because an LSF ID is embedded in every night's telluric file).
3. **Exposure products** a stage consumes but doesn't make (e.g. ap1D for `ap1dvisit` alone, apVisit for
   `rv` alone) are copied from the reference.
4. **Star inputs** for `rv`: visit rows from `apogee_drp.visit` (`mjd <= selection.mjd`) and the apVisit
   files they name. **Exposure rows** for `selection.seed_exposures` MJDs (read-only copy of
   `apogee_drp.exposure`), for stages that query the night's exposures (`fpi`).
5. **Read only, not copied**: raw data (`APOGEE_DATA_N/S`), `SDSSCORE_DIR`, `PLATELIST_DIR`, `MAPPER_DATA_*`,
   the reference itself. They are *protected roots* for the guard.

Inputs that an earlier selected stage produces are **not** copied: they are regenerated. For example, if
the selection runs `ap3d` and `ap1dvisit`, ap2D/ap1D come from the run, not the reference. `manifest.json`
and the report list every input with its origin, so it is clear what was tested end to end and what was
taken from the reference.

Setup refuses a run root inside any protected root, and refuses to proceed if the tree contains a symlink
(checked again before each stage).

## 5. Runtime guard

`RUN/shim/sitecustomize.py` is put first on `PYTHONPATH` for every pipeline process (and inherited by
subprocesses and Slurm tasks). It loads `apogee_drp_validation.guard` from the harness and installs it if
`APVAL_RUN` is set. It chains to any other `sitecustomize` on the path. Each process that installs the
guard logs one `GUARD pid=... argv=...` line, so the report can show the guard was active.

**Writes.** A `sys.addaudithook` hook (Python ≥3.8) inspects `open` (write modes and `O_WRONLY|O_RDWR|
O_CREAT|O_TRUNC|O_APPEND`), `os.remove/rename/rmdir/mkdir/symlink/link/chmod/chown/truncate/utime`,
`shutil.copyfile/rmtree/move`. A target whose real path is under a protected root raises
`PermissionError("apvalidate guard: write to protected path ...")` and is logged. Writes outside the run
root and outside protected roots (e.g. `~/.astropy/cache`, `/tmp`) are allowed and logged once per
directory.

**Subprocesses.** The audit events `subprocess.Popen`, `os.system`, `os.exec`, `os.posix_spawn` are logged.
`mail`, `mailx`, `sendmail` are refused. `sbatch`/`srun`/`salloc` are refused with the local backend.
`idl` is allowed but logged as *unguarded*: IDL can write anywhere, so IDL runs rely on the production
watch.

**Database** (modes in §6). `psycopg2.connect` is wrapped: any connection that is not to the private DB
gets `-c default_transaction_read_only=on`, so a write to the real DB fails in Postgres itself. This also
covers sdssdb/peewee, which connect through psycopg2. `apogee_drp.database.apogeedb.DBSession` is patched
when imported: `open` connects to the private DB; `query` sends SQL that names only non-`apogee_drp`
schemas to the real DB (read-only) or to the replay cache; `ingest/update/delete` are logged with
table and row count. Everything goes to `logs/route.log`.

**Email.** `apogee_drp.utils.email.send` writes the message to `logs/email.log`; `smtplib.SMTP.sendmail`
and `send_message` are replaced the same way, so no other path can send mail.

**Slurm.** `apogee_drp.utils.slurm.SLURMDIR` is set to `RUN/slurm/`. With the Slurm backend, `submit` is
checked first: an account, partition or qos matching `forbid` (default: anything containing `fast`) is
rejected, `qos='sdss-fast'` (the `run_daily` default) is rewritten to the configured qos, and nodes are capped
at `max_nodes` (default 4). With the local backend, `submit` runs the task table (`cmd`, `outfile`,
`errfile`, `dir`) in a local process pool and `queue_wait` returns at once. `runapogee` also imports the
external `slurm` package; its `queue` class is patched the same way.

**Production watch.** Before and after each `apvalidate run`, the harness records size+mtime of the
reference files that the selection could touch (the night's `exposures/`, `visit/` directories, the
cal files, the selected stars' directories, the summary directory) and, if a real DB is reachable,
`count(*)`/`max(pk)` of the real `apogee_drp` tables for the selection (read-only). Any change is a
**FAIL** at the top of the report. This catches what the in-process guard cannot (IDL, cfitsio, a
non-Python tool), and it is the proof that the run left production alone.

## 6. Database modes

| mode | apogee_drp schema | catalogdb, targetdb, ... | needs | for |
|---|---|---|---|---|
| `private` (default) | throwaway local Postgres | real DB, read-only; results recorded in `dbcache/` | Postgres binaries, real-DB access | Utah |
| `replay` | throwaway local Postgres | answered from a recorded `dbcache/`; a miss is an error | Postgres binaries | laptop, other cluster |
| `stub` | none: queries return empty, writes logged to `logs/db_stub.jsonl` | `dbcache/` if given, else empty | nothing | ap3d, makecal, ap2d; anything that doesn't read catalogs |

The private Postgres is created by `initdb` in `RUN/db/data` on a free port. It listens on the node's
hostname (Slurm tasks on other nodes connect over TCP) with a password generated by the harness for this
throwaway server (stored mode 600 in `RUN/db/`; not a user credential). The `apogee_drp` schema is loaded
from `schema_file` (the repo ships one, from a `pg_dump -s -n apogee_drp` of the real DB with the q3c
index removed). Selections that need prior state are seeded: rv stars get their visit rows; the seed rows
are saved as CSV in `RUN/db/seed/`, so a replay run elsewhere loads the same state. After the run the
`apogee_drp` schema is dumped to `RUN/db/after.sql`. A replay bundle (`apvalidate bundle`) packs
`config.yaml`, `dbcache/`, `db/seed/` and the manifest's inputs to move a run to a machine without DB
access (raw data is listed, not packed, unless `--with-raw`).

## 7. Configuration and portability

One YAML file per run, with `${VAR}` and `${VAR:-default}` expansion, plus `--set key=value` overrides on
the command line. A **site** section holds what differs between machines and can live in its own file
(`site: utah.yaml`); the repo ships `utah.yaml` and `laptop.yaml` examples.

```yaml
name: plan28742
root: ${APVAL_ROOT:-/scratch/general/nfs1/${USER}/apval}
site:
  reference: ${APOGEE_REDUX}                 # read-only; inputs + comparison reference
  raw: {apo: ${APOGEE_DATA_N}, lco: ${APOGEE_DATA_S}}
  protected: [${APOGEE_DRP_DIR}, ${SDSSCORE_DIR}]   # added to reference + raw
  code: ~/projects/apogee_drp_validation    # apogee_drp checkout under test
  setup: []                                  # shell lines run before each task, e.g. module loads
  env: {}                                    # extra env vars for the pipeline
  max_copy_gb: 60
db: {mode: private, real_host: pipelines.sdss.org, real_dbname: sdss5db, pg_bin: ''}
exec:
  backend: local                             # local | slurm
  workers: 4
  slurm: {account: sdss-np, partition: sdss-np, qos: sdss, max_nodes: 4, walltime: '24:00:00',
          forbid: ['fast']}
selection: {apred: daily, telescope: apo25m, mjd: 61381, plans: [apPlan-28742-61381], stars: []}
stages: [apred]
force: false
compare:
  known_differences: [known_differences.yaml]
  thresholds: {}                             # overrides of the defaults in §9
```

Nothing in the harness names a Utah path. The pipeline is pointed at the tree only through env vars:
`APOGEE_REDUX=RUN/redux`, `APOGEE_DRP_DIR=<code>`, `PATH=<code>/bin:...`,
`PYTHONPATH=RUN/shim:<code>/python:...`, `APVAL_RUN=RUN`, `MPLBACKEND=Agg`. Everything else
(raw data, sdsscore, platelist) is inherited from the site environment and protected.

## 8. Stages

| stage | unit | command (test tree) | consumes | produces | cache / skip rules | force |
|---|---|---|---|---|---|---|
| `ap3d` | plan | `ap3d --planfile P` | raw, cals | ap2D | skips existing ap2D | `--clobber` |
| `ap2d` | plan | `ap2d --planfile P --clobber` | ap2D, cals | ap1D | always clobbers | — |
| `ap1dvisit` | plan | `apogee_drp.apred.visit.driver.ap1dvisit` (ingest per `db.mode`) | ap1D, cals, catalogdb | apCframe, apPlate, apVisit, apVisitSum, DB `visit` | apPlate exists without clobber | `clobber=True`, delete apPlate/apVisitSum |
| `apred` | plan | `apred P --flag 111` | as above | as above | runapred skip rules | `--clobber`, delete apVisitSum and `*_pbs.*.log` |
| `makecal` | cal (type, id) | `apogee_drp.apred.cal.makecal.makecal(type, id)` | raw, other cals | the cal product | skips existing product | delete product files |
| `rv` | star | `rv STAR APRED TEL -m MJD -v` | apVisit, DB `visit` | apStar, `_doppler.pkl`, DB `star`, `rv_visit` | reuses `_doppler.pkl` | `-c`, delete `_doppler.pkl` |
| `summary` | night | `apogeedrp.create_sumfiles(apred, tel, mjd)` | apVisit/apStar, DB | allVisit/allStar(MJD) | — | — |
| `qa` | night | `apogeedrp.runqa(...)` (Slurm intercepted) | everything | QA HTML/plots | — | `clobber=True` |
| `daily` | night | `runapogee.run_daily(obs, mjd, ...)` (Slurm intercepted, `debug=True`) | raw, master cals | all of the above | all of the above | `clobber=True` + all deletions above |

Stages are selected with `stages:` or `--stage`. Units run in parallel through the executor: local
process pool, or `srun -N1 -n1 --exclusive` tasks inside a Slurm allocation (`apvalidate submit` writes and
submits that allocation with the configured, policy-checked account). Each task is timed (wall, CPU, peak
RSS via `os.wait4`) and its log kept. A stage that exits 0 but logs a Python traceback, or writes
no expected product, is marked FAILED; `run_daily` counting failed plans as complete is caught this way.

## 9. Comparison

`apvalidate compare` pairs each product in the test tree with the same relative path under the reference.
Candidates: the stage's declared product globs for the selection, in either tree, plus any FITS file the
run created or modified. Missing on one side is reported (and fails if the product is expected).

**Per image HDU** (pairing by EXTNAME: `X` ↔ `X ERROR`, `FLUX` ↔ `ERROR`, `MASK`; by number for
products without names):
- shape, dtype, NaN/finite agreement (finite only in ref / only in test);
- exact-equality fraction; \|Δ\| p50/p90/p99/p99.9/max; relative \|Δ\|/median\|ref\|;
- flux-like with an error partner: \|Δ\|/σ_ref on pixels good in both masks (`badval`), p50/p90/p99/max and
  counts > 1σ, > 5σ;
- error: ratio test/ref p1/p50/p99, counts of placeholders (≥1e9, including 1e10) on each side, split
  masked/unmasked; error ≤ 0 counts;
- mask: identical fraction; per bit: count in ref, in test, ref-only, test-only, using the bit names of
  `utils.bitmask.PixelBitMask`.

**Per table HDU**: rows each side, columns only in one, dtype/shape differences; rows matched by a key
(`FILE` for apVisitSum/visit rows, `APOGEE_ID` for allStar, `FIBERID` for plugmap) or by position; per
column: n differing and \|Δ\| p50/p99/max for numbers, n differing for strings (stripped, case kept).

**Headers**: cards that differ, ignoring volatile ones (`DATE CHECKSUM DATASUM HISTORY COMMENT V_APRED
APRED` and anything in `ignore_cards`); numeric cards compared with a relative tolerance.

**Aggregates**: per plate (apVisit, apPlate, apCframe) and per file type, with the worst file named.
**Summary level**: allVisit(MJD)/allStar(MJD): rows, stars only on one side, per column differences for
`nvisits vhelio vrad vscatter verr rv_teff rv_logg rv_feh snr starflag` etc.; for rv, the DB `star` and
`rv_visit` rows of the private DB against the real DB (read-only) or the reference apStar headers.

**Verdicts**: each metric is checked against thresholds (defaults below, overridable per product type and
extension) and gets PASS, FAIL, KNOWN (matches a declared known difference within its bound) or INFO.

| check | default threshold |
|---|---|
| flux \|Δ\|/σ | p50 ≤ 0.1, p99 ≤ 1 |
| error ratio | 0.98 ≤ p50 ≤ 1.02, p1 ≥ 0.8, p99 ≤ 1.25 |
| unmasked placeholder errors | test ≤ ref |
| mask | identical ≥ 99.9% and every bit's count within 1% (or ≤ 10 pixels) |
| exact/integer non-mask | identical |
| table numeric column | p99 relative ≤ 1e-4 |
| summary RV (`vhelio`, `vrad`) | \|Δ\| p99 ≤ 0.05 km/s |

**Known differences** (YAML, matched by glob on product, extension/column/card and metric):

```yaml
- id: chipfit-idl-rejection
  product: "apVisitSum-*"
  column: CHIPFIT
  bound: {max_abs: 0.006}
  reason: IDL's rejection loop indexes the full array with gd-subset indices; Python fits as intended.
- id: uri-truncation
  product: "apVisit*"
  card: URI
  reason: IDL writes m/apogee/... (MWM_ROOT length bug).
```

## 10. Report

`report.md` (and `report.html`, the same content, self-contained) has:
1. **Verdict box**: overall status; FAIL counts; the production-watch result; real-DB write check (route log
   counts by route, read-only enforcement, before/after row counts); emails captured; Slurm submissions.
2. **Provenance**: harness and code-under-test git hash, branch, dirty files (full diff saved in the run),
   versions and paths of Python, numpy, astropy, doppler, sdssdb; `LOADEDMODULES`; host; Slurm job id;
   the resolved config; start/end times.
3. **Inputs**: counts and sizes by origin (copied from reference / regenerated / read-only), with the full
   list in `manifest.json`.
4. **Stages**: per stage and task: status, wall time, peak RSS, log path; skipped vs ran.
5. **Comparison**: one table per product type (per plate where it applies) with the main metrics and
   verdicts; then every FAIL with its file, extension and numbers; then KNOWN differences; then INFO.
6. **Summary-level** tables (allVisit/allStar/RV).

## 11. Command line

```
apvalidate setup   CONFIG             # tree, manifest, shim, private DB (created, seeded)
apvalidate run     CONFIG [--stage S]... [--force]   # prodwatch, DB start, stages, DB dump/stop, prodwatch
apvalidate compare CONFIG             # compare.json
apvalidate report  CONFIG             # report.md/html
apvalidate all     CONFIG             # setup + run + compare + report
apvalidate submit  CONFIG [-- all args]   # same, as one Slurm job under the configured policy
apvalidate db      CONFIG start|stop|status|dump|psql
apvalidate diff    REF TEST [GLOB...] # ad-hoc tree-vs-tree comparison, no config needed
apvalidate bundle  CONFIG OUT.tar     # replay bundle
```

All subcommands accept `--set key=value`.

## 12. Testing

Unit tests (`tests/`, no DB, no network, no Utah):
- config expansion and overrides; site files;
- tree: plan rewriting, cal resolution on a fake reference tree, copy-not-link, size cap, refusal of a run
  root inside a protected root;
- guard: denied writes (`open`, `os.remove`, `os.rename`, `shutil.copyfile`) under a protected root in a
  subprocess, allowed writes in the run, email capture, smtplib capture, sbatch refusal, Slurm policy
  rewrite/rejection, DB routing classification;
- compare: synthetic FITS pairs with known flux, error, mask (single-bit), placeholder, table and header
  differences; the per-metric verdicts; known-difference matching and bounds;
- report rendering.

Integration (on Utah, recorded in the shared notes): `apPlan-28742-61381` through `apred`, and one star
through `rv`, both against production.

## 13. Non-goals and limits

- The guard cannot stop a non-Python writer (IDL, a C library opening files itself). Those are caught after
  the fact by the production watch, not prevented. IDL stages are therefore opt-in.
- The comparison does not judge which side is right; it measures and classifies differences. Declared
  known differences are the record of what has been judged.
- Partial selections (one plan) take some inputs from the reference; only a `daily` selection from raw
  data and master cals is end to end. The report says which.

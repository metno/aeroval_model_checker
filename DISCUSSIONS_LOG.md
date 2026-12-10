## 2026-11-30 — Improve checker
**Prompt:** Make the Aerocom3 checker better; add no-level and exactly-one-year checks.
**Actions:**
- Added checks.py (level, timesteps, lat/lon, dim order, units attr), aggregated errors, JSON report, tests
- Fixed reader-init failure continuing with None
**Outcome:** Decisions: no loguru, fixed timestep counts, any lev/level fails.

## 2026-11-30 — EMEP checker
**Prompt:** Add a checker for EMEP files (pyaerocom ReadMscwCtm), selectable from the CLI.
**Actions:**
- CLI now has sub-commands `aerocom` and `emep`; added emep.py, emep_checks.py, tests/test_emep.py
- Decisions: year subfolders only, extra files warn, selected checks, test on synthetic data
**Outcome:** EMEP checker works on synthetic and one real file; big real files not testable (permissions).

## 2026-11-30 — EMEP real data and timestep rules
**Prompt:** Test on EMEP_plus_spores (2012-2022); fewer steps than a full year should only warn.
**Actions:**
- Real run found leap years 2012/2020 (366 steps) and short 2016/2021 (364) flagged by fixed counts
- EMEP: leap-aware max, too many steps or wrong year = error, fewer = warning; weekly dropped
**Outcome:** Rules changed for EMEP; aerocom leap-year handling still open.

## 2026-11-30 — Check all files, --only-failures
**Prompt:** aerocom command crashed on one bad file name; check all files and add a flag to print only failures.
**Actions:**
- Fixed TypeError (metadata None); all files always checked; strict no longer stops early; exit code 1 on failure
- Added -f/--only-failures for aerocom and emep; regression test
**Outcome:** Real MONARCH folder: 3 of 31 files fail (2 without frequency, 1 unit ppb).

## 2026-12-01 — S3 / RGW bucket support
**Prompt:** Make `aerocom` work with S3 (credentials via .env) and public RGW buckets; review the pyaerocom `s3-read` implementation.
**Actions:**
- Added remote.py, `.env.example`, deps zarr/s3fs/python-dotenv, tests/test_remote.py; aerocom accepts `s3://` and `https://` URLs
- Found: RGW `tenant:bucket` names rejected by botocore; test bucket denies anonymous GetObject (listing only)
- Reviewed pyaerocom s3-read: `fs.find` lists every chunk (use `ls`); no endpoint_url/tenant-name support; top-level `import s3fs` in iris_io makes it a hard dependency; `ds.close()` before lazy cube use is risky
**Outcome:** Listing, name and check logic work and are tested locally; real data read on the RGW bucket needs access to GetObject.

## 2026-12-01 — EMEP bucket support
**Prompt:** Add bucket support to pyaerocom's EMEP reader and to the checker.
**Actions:**
- `ReadMscwCtm` got `is_bucket`/`bucket_is_public` (zarr `Base_{freq}.zarr`), tests in a clone; patch saved as `pyaerocom_emep_bucket.patch`, clone installed in the venv
- `emep` command accepts bucket URLs and `--env-file`; added `find_emep_stores`, zarr file pattern, test
**Outcome:** 25 tests pass locally; real-bucket EMEP run untested (no EMEP bucket available). Run `uv lock` (lock file stale).

## 2026-12-01 — Leap days in aerocom time check
**Prompt:** Reverse the earlier decision: add leap days to the time check.
**Actions:**
- `checks.expected_timesteps` (366 daily / 8784 hourly in leap years); test and docs updated
**Outcome:** 2024 daily stores with 366 steps now pass the step count.

## 2026-12-01 — Flat EMEP stores in buckets
**Prompt:** The RGW emep bucket has flat `EMEP_plus_spores_<year>.zarr` stores; support them in checker and pyaerocom reader, with year and frequency in the name.
**Actions:**
- Agreed name format `<model>_<year>_<ts_type>.zarr` (aerocom freq words); freq parsed from the name only (no data reads)
- Checker: `FLAT_ZARR_PATTERN`, `year_of_file`, flat discovery; reader: `FLAT_STORE_PATTERN`; tests; patch regenerated
**Outcome:** Works on synthetic data; the current bucket files (no freq in name) are ignored with a warning until re-uploaded.

## 2026-12-01 — Public RGW emep bucket, scripts, reader fix
**Prompt:** Test the emep RGW bucket; how to check/change public permissions.
**Actions:**
- Diagnosed 403 `missing s3:GetObject` (listing public, reads not); added `check_rgw_public.sh` and `make_rgw_public.sh` (s3cmd bucket policy); `emep` exits cleanly on unlistable sources
- Bucket re-uploaded with proper names; found and fixed `combine_attrs` bug in `ReadMscwCtm` bucket branch (test added); warning text no longer says Base_day.nc; patch regenerated
**Outcome:** `emep` on `my-aeroval.emep` exits 0 (one 364-step warning for 2021).

## 2026-12-01 — Moving the pyaerocom changes to the laptop
**Prompt:** `git apply` of the patch failed, then `--3way` left conflict markers; asked for a script to copy files, check markers, run tests.
**Actions:**
- Added `pyaerocom_patched_files/` (final versions of the 3 files) and `apply_pyaerocom_files.sh` (dry run, backup, marker check, reader tests)
**Outcome:** Script verified on a throwaway clone (81 passed, 1 xfailed); to be deleted once the changes are pushed.

## 2026-12-01 — Auto-detect checker type
**Prompt:** Guess from file names whether to use the aerocom or EMEP checker.
**Actions:**
- Added `detect.py` and an `auto` command (new sub-command rather than an option); tests in `tests/test_detect.py`
**Outcome:** 32 tests pass, mypy/ruff clean; verified on both RGW buckets (emep → emep, cams2-83 → aerocom); mixed or unknown names exit 1.
## 2026-12-01 — Reusable dataset checking for AUS
**Prompt:** Replace the upload runner's CF checker and support S3 evaluations.
**Actions:**
- Added a public opened-dataset API and regression tests; documented filename and time-decoding requirements.
**Outcome:** The runner can apply AeroCom checks to local NetCDF or lazily opened S3 Zarr without giving the checker credentials.

## 2026-12-04 — EMEP validation uses the checker
**Prompt:** Use aeroval-model-checker for EMEP in the runner too, so results are consistent with the checker CLI.
**Actions:**
- Checker: added `api.check_emep_dataset` (reuses `emep_checks`), empty time axis is now an error; tests added.
- Runner: `aus_run/emep.py` now delegates errors/warnings to the checker, keeps only lat/lon check and metadata extraction; tests updated (checker wording, weekly rejected).
- Updated checker/runner docs.
**Outcome:** Checker 36 and runner 48 tests pass. Behaviour changes: weekly EMEP rejected; unit/dimension problems of single fields are warnings (field skipped). Runner needs the checker version with `check_emep_dataset` (pyproject installs from GitHub main).

## 2026-12-10 — CMIP7 support in the checker
**Prompt:** Add support for CMIP files in the checker, like aerocom3 and EMEP files.
**Actions:**
- Added `cmip7_checks.py`, `cmip7.py`, the `cmip7` CLI command, `auto` detection, `api.check_cmip7_file_dataset`, `tests/test_cmip7.py`; updated README/DOCUMENTATION.
- Ran it on the lustre files and the public bucket: both pass incl. the `ReadCmip7` reader stage.
**Outcome:** 41 tests pass (plus 4 in test_detect); the reader stage is skipped with a warning where pyaerocom lacks `ReadCmip7`.

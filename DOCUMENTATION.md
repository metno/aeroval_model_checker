# Documentation

## Layout
- `src/aeroval_model_checker/main.py`: typer CLI, runs the stages (file names, xarray checks, pyaerocom reader).
- `src/aeroval_model_checker/checks.py`: pure per-dataset check functions returning lists of error strings.
- `src/aeroval_model_checker/emep_checks.py`: pure EMEP check functions (time, variables, grid).
- `src/aeroval_model_checker/cmip7_checks.py`: pure CMIP7 check functions (file name, time, variable, cross-file).
- `src/aeroval_model_checker/cmip7.py`: CMIP7 folder/bucket discovery, per-file checks, pyaerocom `ReadCmip7` reader stage.
- `src/aeroval_model_checker/emep.py`: EMEP folder discovery, per-file checks, cross-file checks, pyaerocom reader stage.
- `src/aeroval_model_checker/utils.py`: file-name check, orchestration (`check_modeldata`), pyaerocom helpers, JSON report.
- `src/aeroval_model_checker/remote.py`: bucket support (URL parsing, `.env` settings, listing, zarr store checks, pyaerocom bucket reader).
- `tests/test_checks.py`: pytest tests on small synthetic datasets.

## Bucket decisions
- Only `.zarr` stores are checked remotely (no `.nc` over S3); other entries warn. Listing uses one `ls` of the bucket/prefix, not `find` (which lists every chunk).
- Ceph RGW bucket names `tenant:bucket` are rejected by botocore's client-side validation; `allow_tenant_bucket_names` removes that validator process-wide (server still validates).
- Secrets only from `.env`/environment, never from the CLI, never printed (`RemoteSource.display` is safe to log).
- The public bucket `https://rgw.met.no/6f4f...:my-aeroval.cams2-83` allows anonymous listing but denies `GetObject` (403), so contents could only be tested on local zarr stores in pytest.
- `aerocom` cognitive complexity is 22 (was 19) because of the local/remote branching; kept, helpers already extracted.
- pyaerocom is pinned to the `s3-cmip` branch (bucket support in `ReadGridded`/`ReadMscwCtm` and `ReadCmip7`) in `pyproject.toml`; switch back to a release once merged. `uv.lock` is stale until `uv lock` is run.
- pyaerocom s3-read review notes: see DISCUSSIONS_LOG.md.

## Decisions
- Checks use metadata only: example files are up to ~10 GB.
- Timestep counts are leap-year aware: 365/366 daily, 8760/8784 hourly, 12 monthly (user decision, revised 2026-12-01).
- Any `lev`/`level` name fails, regardless of size (user decision).
- No loguru: console output uses rich (user decision).
- On the lustre filesystem set `HDF5_USE_FILE_LOCKING=FALSE`, otherwise netCDF4 may fail with an HDF error.
- Files without a frequency suffix (e.g. `..._Surface_2019.nc`) fail the file name check.

## EMEP decisions (user decisions unless noted)
- CLI is split in sub-commands `aerocom` and `emep`.
- Year subfolders only; files not matching `Base_{freq}.nc` give warnings, not errors.
- EMEP time steps: more than a full year (leap-year aware) or timestamps outside the year folder is an error; fewer steps only a warning (user decision, after real data showed complete leap years 2012/2020 and incomplete 2016/2021). The year is taken from the folder name, as EMEP file names have no year. A single end-of-period stamp exactly at the next year's Jan 1 00:00:00 is allowed with a prominent warning; any other timestamp outside the year is an error.
- Weekly files are not supported (user: they do not need to exist); `Base_week.nc` is ignored with a warning.
- The aerocom command first used fixed counts (365/8760/12), but the user changed their mind (2026-12-01): leap years now expect 366 daily / 8784 hourly steps (the 2024 daily stores on the S3 test bucket had 366).
- Reader stage reads only the first pyaerocom name mapped to each EMEP variable (my choice, to limit cost).
- No lev/level or lat/lon range/monotonic checks for EMEP (not selected).
- Testing: the big example files were unreadable (permissions); tested on synthetic files and the readable `Base_sources.nc` (as fullrun).

## EMEP bucket support
- Buckets hold only `Base_{freq}.zarr` stores in year folders (user decision); no h5netcdf/.nc in buckets.
- Also accepted (user decision): flat `<model>_<year>_<ts_type>.zarr` stores (e.g. `EMEP_2021_daily.zarr`, ts_type hourly/daily/monthly/yearly like aerocom) directly in the bucket/prefix. Year and frequency are read from the name, never from the data, so no store has to be opened to find the frequency (EMEP runs can mix frequencies). Both in the checker and in `ReadMscwCtm` (`FLAT_STORE_PATTERN`).
- Reader bug found on the real RGW bucket (2021+2022 flat stores): `xr.combine_by_coords` defaults to `combine_attrs="no_conflicts"` and failed on differing `current_date_first/last` attrs; the bucket branch now uses `combine_attrs="override"` like `open_mfdataset`. Regression test in the pyaerocom clone. The real bucket (`my-aeroval.emep`, public after the policy fix) passes the checker; 2021 has 364 daily steps (warning only).
- `emep.find_emep_stores` lists with `fs.ls`; stores are opened lazily via `remote.open_store`; year comes from the folder name.
- pyaerocom: `ReadMscwCtm(is_bucket=True, bucket_is_public=...)` added in the `s3-read` clone (patch: `pyaerocom_emep_bucket.patch`, to be pushed by the user); the reader stage is skipped with a warning if the installed pyaerocom lacks it.

## Dev
`uv sync` (or `pip install -e . pytest ruff mypy ...`), then `pytest`.

## `auto` command
`detect.py` classifies names (`classify_names`) collected from a local path or bucket (`collect_local_names`, `collect_remote_names`; the root plus one level of year folders). Names starting with `aerocom3_` mean aerocom; EMEP name patterns from `emep_checks.py` mean EMEP. Exactly one kind must be found, otherwise the command exits 1. It then calls `aerocom(...)` or `emep(...)` with the forwarded options.

## Python dataset API

`aeroval_model_checker.api.check_dataset(dataset, basename, strict=False)` checks
an already opened xarray Dataset using the same AeroCom filename and dataset
checks as the CLI. It returns `(metadata, errors)`; callers must reject a dataset
when `errors` is nonempty. Use an original six-component AeroCom `.nc` or `.zarr`
basename, even when local storage uses a hashed filename.

`aeroval_model_checker.api.check_emep_dataset(dataset, year, frequency)` runs the
same EMEP checks as the folder/bucket CLI on one opened file or store (time axis,
data variable dims/units, at least one variable pyaerocom can read) and returns
`(variables, errors, warnings)`. `frequency` is `hourly`, `daily`, `monthly` or
`yearly`; weekly is an error. An empty time axis is an error. The AUS runner uses it
for native EMEP uploads so that results match the CLI.

The caller owns opening/closing the dataset and resolving remote credentials.
For time checks, decode using `xr.coders.CFDatetimeCoder(use_cftime=True)`.
The AUS runner uses this interface for local NetCDF and registered S3 Zarr;
it does not require credentials in the checker API or evaluation configuration.


## CMIP7 decisions (2026-12-10; modelled on the EMEP checker, rules mirror `ReadCmip7`)
- Command `cmip7` (also picked by `auto`); flat layout only (files/stores directly in the folder or bucket/prefix), as in the NorESM3 data. Only `.zarr` in buckets.
- Errors are what `ReadCmip7` would refuse: unparsable names, missing variable, extra dimensions, missing units, time outside the name's range, not increasing, overlap/duplicate ranges, several brandings, differing grids. Gaps, several simulations, fewer years than named, empty units and extra data variables only warn.
- The file name frequency is verified against the time spacing (not only the count), which also works for cftime calendars without leap days.
- The reader stage and variable-support check need pyaerocom with `ReadCmip7`; the checker pins pyaerocom to the `s3-cmip` branch, which has it; with a pyaerocom without `ReadCmip7` both are skipped with a warning. Verified 2026-12-10 in a fresh env installed from `s3-cmip` (45 tests pass; lustre files and public bucket pass incl. the reader stage). The filename regex is duplicated from pyaerocom on purpose so the checks work without it.
- Tested on the real lustre files and the public bucket `my-aeroval.cmip7` (all pass, including the reader stage).
- `cmip7()` has cognitive complexity 35 (like `emep` 31, `aerocom` 24): a linear sequence of stages; kept for consistency with the other commands.
- `tests/test_detect.py` imports `tests.test_emep`, which collides with pyaerocom's own `tests` package when pyaerocom is installed editable (as in the shared VM venv); run it in an env without that, or the other tests with `--ignore=tests/test_detect.py`.

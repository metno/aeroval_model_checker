# Documentation

## Layout
- `src/aeroval_model_checker/main.py`: typer CLI, runs the stages (file names, xarray checks, pyaerocom reader).
- `src/aeroval_model_checker/checks.py`: pure per-dataset check functions returning lists of error strings.
- `src/aeroval_model_checker/emep_checks.py`: pure EMEP check functions (time, variables, grid).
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
- pyaerocom is pinned to the `s3-read` branch (bucket support in `ReadGridded`) in `pyproject.toml`; switch back to a release once merged. `uv.lock` is stale until `uv lock` is run.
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

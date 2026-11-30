# Documentation

## Layout
- `src/aeroval_model_checker/main.py`: typer CLI, runs the stages (file names, xarray checks, pyaerocom reader).
- `src/aeroval_model_checker/checks.py`: pure per-dataset check functions returning lists of error strings.
- `src/aeroval_model_checker/emep_checks.py`: pure EMEP check functions (time, variables, grid).
- `src/aeroval_model_checker/emep.py`: EMEP folder discovery, per-file checks, cross-file checks, pyaerocom reader stage.
- `src/aeroval_model_checker/utils.py`: file-name check, orchestration (`check_modeldata`), pyaerocom helpers, JSON report.
- `tests/test_checks.py`: pytest tests on small synthetic datasets.

## Decisions
- Checks use metadata only: example files are up to ~10 GB.
- Timestep counts are fixed (365/8760/12), also for leap years (user decision).
- Any `lev`/`level` name fails, regardless of size (user decision).
- No loguru: console output uses rich (user decision).
- On the lustre filesystem set `HDF5_USE_FILE_LOCKING=FALSE`, otherwise netCDF4 may fail with an HDF error.
- Files without a frequency suffix (e.g. `..._Surface_2019.nc`) fail the file name check.

## EMEP decisions (user decisions unless noted)
- CLI is split in sub-commands `aerocom` and `emep`.
- Year subfolders only; files not matching `Base_{freq}.nc` give warnings, not errors.
- EMEP time steps: more than a full year (leap-year aware) or timestamps outside the year folder is an error; fewer steps only a warning (user decision, after real data showed complete leap years 2012/2020 and incomplete 2016/2021). The year is taken from the folder name, as EMEP file names have no year. A single end-of-period stamp exactly at the next year's Jan 1 00:00:00 is allowed with a prominent warning; any other timestamp outside the year is an error.
- Weekly files are not supported (user: they do not need to exist); `Base_week.nc` is ignored with a warning.
- The aerocom command still uses fixed counts (365/8760/12), which wrongly rejects leap years; decision pending.
- Reader stage reads only the first pyaerocom name mapped to each EMEP variable (my choice, to limit cost).
- No lev/level or lat/lon range/monotonic checks for EMEP (not selected).
- Testing: the big example files were unreadable (permissions); tested on synthetic files and the readable `Base_sources.nc` (as fullrun).

## Dev
`uv sync` (or `pip install -e . pytest ruff mypy ...`), then `pytest`.

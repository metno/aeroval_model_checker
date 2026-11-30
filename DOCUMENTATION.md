# Documentation

## Layout
- `src/aeroval_model_checker/main.py`: typer CLI, runs the stages (file names, xarray checks, pyaerocom reader).
- `src/aeroval_model_checker/checks.py`: pure per-dataset check functions returning lists of error strings.
- `src/aeroval_model_checker/utils.py`: file-name check, orchestration (`check_modeldata`), pyaerocom helpers, JSON report.
- `tests/test_checks.py`: pytest tests on small synthetic datasets.

## Decisions
- Checks use metadata only: example files are up to ~10 GB.
- Timestep counts are fixed (365/8760/12), also for leap years (user decision).
- Any `lev`/`level` name fails, regardless of size (user decision).
- No loguru: console output uses rich (user decision).
- On the lustre filesystem set `HDF5_USE_FILE_LOCKING=FALSE`, otherwise netCDF4 may fail with an HDF error.
- Files without a frequency suffix (e.g. `..._Surface_2019.nc`) fail the file name check.

## Dev
`uv sync` (or `pip install -e . pytest ruff mypy ...`), then `pytest`.

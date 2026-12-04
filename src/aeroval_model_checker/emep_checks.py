# %%
"""Metadata-only checks of EMEP MSC-W ``Base_*.nc`` files, mirroring what pyaerocom's ``ReadMscwCtm`` needs.

Each check takes an ``xarray.Dataset`` (or extracted metadata) and returns a list of error
strings (empty list means the check passed).
"""

import calendar
import re
from pathlib import PurePath

import numpy as np
import xarray as xr

from aeroval_model_checker.checks import (
    LAT_NAMES,
    LON_NAMES,
    find_coord,
    is_strictly_increasing,
)

# Same patterns as pyaerocom.io.mscw_ctm.reader.ReadMscwCtm, except weekly files (not supported here)
FREQ_CODES = {
    "hour": "hourly",
    "day": "daily",
    "month": "monthly",
    "fullrun": "yearly",
}
FILE_PATTERN = re.compile(rf"^Base_({'|'.join(FREQ_CODES)})\.nc$")
# Remote buckets hold Zarr stores instead of netcdf files
ZARR_FILE_PATTERN = re.compile(rf"^Base_({'|'.join(FREQ_CODES)})\.zarr$")
# Flat stores in buckets: <model name>_<year>_<ts_type>.zarr, e.g. EMEP_2021_daily.zarr
FLAT_ZARR_PATTERN = re.compile(
    rf"^.+_((?:19|20)\d\d)_({'|'.join(FREQ_CODES.values())})\.zarr$"
)
YEAR_PATTERN = re.compile(r".*((?:19|20)\d\d).*")
REVERSE_FREQ_CODES = {v: k for k, v in FREQ_CODES.items()}
# Time steps in a full non-leap year; leap years add one day (see max_timesteps)
FULL_YEAR_TIMESTEPS = {"hour": 8760, "day": 365, "month": 12, "fullrun": 1}
STEPS_PER_DAY = {"hour": 24, "day": 1}
# pyaerocom fills in units for these prefixes when the units attribute is empty
EMPTY_UNITS_ALLOWED_PREFIXES = ("AOD", "AbsCoef")
GRID_TOLERANCE = 1e-6


def freq_code_from_filename(filename: str) -> str:
    """Return the frequency code (hour/day/month/fullrun) of a ``Base_{freq}.nc`` file name.

    Args:
        filename: File name matching ``FILE_PATTERN``.

    Returns:
        Frequency code.
    """
    flat = FLAT_ZARR_PATTERN.match(filename)
    if flat is not None:
        return REVERSE_FREQ_CODES[flat.group(2)]
    match = FILE_PATTERN.match(filename) or ZARR_FILE_PATTERN.match(filename)
    assert match is not None, (
        f"{filename} does not match {FILE_PATTERN.pattern}, {ZARR_FILE_PATTERN.pattern} or {FLAT_ZARR_PATTERN.pattern}"
    )
    return match.group(1)


def year_of_file(path: PurePath) -> int:
    """Return the year of a file: from the name for flat stores, else from the year folder.

    Args:
        path: Path of an EMEP file or store.

    Returns:
        The year.
    """
    flat = FLAT_ZARR_PATTERN.match(path.name)
    if flat is not None:
        return int(flat.group(1))
    year_match = YEAR_PATTERN.match(path.parent.name)
    assert year_match is not None, f"{path.parent.name} is not a year folder"
    return int(year_match.group(1))


def emep_data_variables(data: xr.Dataset) -> list[str]:
    """List the real data variables, excluding grid-mapping, scalar and bounds variables.

    Args:
        data: Opened dataset.

    Returns:
        Variable names.
    """
    grid_mappings = {
        str(v.attrs["grid_mapping"])
        for v in data.data_vars.values()
        if "grid_mapping" in v.attrs
    }
    return [
        str(name)
        for name, var in data.data_vars.items()
        if name not in grid_mappings
        and var.ndim > 0
        and not str(name).endswith(("_bnds", "_bounds"))
    ]


def max_timesteps(freq_code: str, year: int) -> int:
    """Return the number of time steps in a full year (leap-year aware).

    Args:
        freq_code: Frequency code (key of ``FREQ_CODES``).
        year: Calendar year.

    Returns:
        Number of time steps in a full year.
    """
    assert freq_code in FREQ_CODES, f"Unknown frequency code {freq_code}"
    if calendar.isleap(year) and freq_code in STEPS_PER_DAY:
        return FULL_YEAR_TIMESTEPS[freq_code] + STEPS_PER_DAY[freq_code]
    return FULL_YEAR_TIMESTEPS[freq_code]


def _is_next_year_start(stamp: object, year: int) -> bool:
    """Return True if ``stamp`` is exactly ``year + 1``-01-01 00:00:00."""
    fields = ("year", "month", "day", "hour", "minute", "second")
    return tuple(getattr(stamp, f) for f in fields) == (year + 1, 1, 1, 0, 0, 0)


def check_emep_timesteps(
    data: xr.Dataset, freq_code: str, year: int
) -> tuple[list[str], list[str]]:
    """Check the time axis: 1-D, decodable, strictly increasing, inside ``year``, at most one year.

    Fewer steps than a full year only gives a warning; more than a year is an error.

    Args:
        data: Opened dataset (time decoded with cftime).
        freq_code: Frequency code from the file name (key of ``FREQ_CODES``).
        year: Year of the folder containing the file.

    Returns:
        Tuple (errors, warnings).
    """
    assert freq_code in FREQ_CODES, f"Unknown frequency code {freq_code}"
    if "time" not in data.coords:
        return ["Time dimension missing"], []
    times = data["time"].values
    if times.ndim != 1:
        return [f"Time must be 1-dimensional, got {times.ndim} dimensions"], []
    if times.size == 0:
        return ["Time dimension is empty"], []
    try:
        stamps = times.tolist()
        outside = [t for t in stamps if t.year != year]
    except AttributeError:
        return ["Time values could not be decoded as dates (check units/calendar)"], []

    errors: list[str] = []
    warnings: list[str] = []
    boundary = [t for t in outside if _is_next_year_start(t, year)]
    if boundary:
        warnings.append(
            f"!!! BIG WARNING: timestamp {boundary[0]} is outside the year folder {year} "
            "(first instant of the next year, probably an end-of-period stamp). Allowed, but check that the data really is for "
            f"{year} and that pyaerocom assigns it to the right year !!!"
        )
    other = sorted({t.year for t in outside if not _is_next_year_start(t, year)})
    if other:
        errors.append(
            f"Timestamps in years {other}, expected only {year} (the year folder)"
        )
    full = max_timesteps(freq_code, year)
    if len(times) > full:
        errors.append(
            f"Too many timesteps for Base_{freq_code}.nc in {year}: got {len(times)}, a full year has {full}"
        )
    elif len(times) < full:
        warnings.append(
            f"Fewer timesteps than a full year of {FREQ_CODES[freq_code]} data in {year}: got {len(times)}, expected {full}"
        )
    if len(times) > 1 and not is_strictly_increasing(times):
        errors.append("Timestamps are not strictly increasing")
    return errors, warnings


def check_emep_variable(data: xr.Dataset, var: str) -> list[str]:
    """Check one data variable has time/lat/lon dims and a usable ``units`` attribute.

    Args:
        data: Opened dataset.
        var: Name of the data variable.

    Returns:
        List of error messages.
    """
    errors = []
    array = data[var]
    dims = {str(d) for d in array.dims}
    if "time" not in dims:
        errors.append(f"{var}: missing time dimension (dims are {tuple(array.dims)})")
    projected = "grid_mapping" in array.attrs
    lat, lon = find_coord(data, LAT_NAMES), find_coord(data, LON_NAMES)
    has_lat_lon_dims = lat in dims and lon in dims
    if not (has_lat_lon_dims or projected):
        errors.append(
            f"{var}: missing lat/lon dimensions and no grid_mapping attribute (dims are {tuple(array.dims)})"
        )

    units = array.attrs.get("units")
    if not isinstance(units, str):
        errors.append(f"{var}: no 'units' attribute")
    elif not units.strip() and var.split("_")[0] not in EMPTY_UNITS_ALLOWED_PREFIXES:
        errors.append(f"{var}: empty 'units' attribute")
    return errors


def get_grid(data: xr.Dataset) -> tuple[np.ndarray, np.ndarray] | None:
    """Return the lat/lon coordinate values, or None if either is missing.

    Args:
        data: Opened dataset.

    Returns:
        Tuple (lat, lon) of arrays, or None.
    """
    lat, lon = find_coord(data, LAT_NAMES), find_coord(data, LON_NAMES)
    if lat is None or lon is None:
        return None
    return data.coords[lat].values.astype(float), data.coords[lon].values.astype(float)


def check_same_grid(
    grids: dict[str, tuple[np.ndarray, np.ndarray] | None],
) -> list[str]:
    """Check that all files share the grid of the first file that has one.

    Args:
        grids: Mapping from file name to its (lat, lon) arrays (None when missing).

    Returns:
        List of error messages.
    """
    present = {name: grid for name, grid in grids.items() if grid is not None}
    if len(present) < 2:
        return []
    ref_name, (ref_lat, ref_lon) = next(iter(present.items()))
    errors = []
    for name, (lat, lon) in present.items():
        same = (
            lat.shape == ref_lat.shape
            and lon.shape == ref_lon.shape
            and np.allclose(lat, ref_lat, atol=GRID_TOLERANCE)
            and np.allclose(lon, ref_lon, atol=GRID_TOLERANCE)
        )
        if not same:
            errors.append(f"Grid of {name} differs from grid of {ref_name}")
    return errors


def check_any_supported_variable(found: set[str], supported: set[str]) -> list[str]:
    """Check that at least one variable is one pyaerocom can read.

    Args:
        found: Data variable names found in the files.
        supported: EMEP variable names known to pyaerocom (emep_variables.toml).

    Returns:
        List of error messages.
    """
    if found & supported:
        return []
    return [
        f"None of the {len(found)} variables found is supported by pyaerocom (see emep_variables.toml)"
    ]


# %%

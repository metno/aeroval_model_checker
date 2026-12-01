# %%
"""Individual checks of an opened aerocom3 dataset.

All checks are metadata-only (no data values are loaded), since aerocom3 files can be
several GB. Each check takes an ``xarray.Dataset`` and returns a list of error strings
(empty list means the check passed).
"""

import calendar
from itertools import pairwise

import numpy as np
import xarray as xr

# Vertical dimension names that must not appear: files must contain a single level.
FORBIDDEN_LEVEL_NAMES = ("lev", "level")
# Timesteps in a non-leap year; leap years add one day for daily and hourly (see expected_timesteps)
NUMBER_TIMESTEPS = {"hourly": 8760, "daily": 365, "monthly": 12}
STEPS_PER_LEAP_DAY = {"hourly": 24, "daily": 1, "monthly": 0}
LAT_NAMES = ("lat", "latitude")
LON_NAMES = ("lon", "longitude")
EXPECTED_DIM_ORDER = ("time", "lat", "lon")
LAT_RANGE = (-90.0, 90.0)
LON_RANGE = (-180.0, 360.0)


def check_no_level_dim(data: xr.Dataset) -> list[str]:
    """Check that no ``lev``/``level`` dimension, coordinate or variable exists.

    Args:
        data: Opened dataset.

    Returns:
        List of error messages.
    """
    names = {str(n) for n in (*data.dims, *data.coords, *data.variables)}
    found = sorted(n for n in names if n.lower() in FORBIDDEN_LEVEL_NAMES)
    if found:
        return [
            f"Found vertical level dimension/variable {found}. Files must contain only one level (and lat/lon)"
        ]
    return []


def expected_timesteps(year: int, freq: str) -> int:
    """Return the number of timesteps in a full year (366/8784 for daily/hourly in leap years)."""
    assert freq in NUMBER_TIMESTEPS, f"Unknown frequency {freq}"
    leap_steps = STEPS_PER_LEAP_DAY[freq] if calendar.isleap(year) else 0
    return NUMBER_TIMESTEPS[freq] + leap_steps


def check_timesteps(data: xr.Dataset, year: int, freq: str) -> list[str]:
    """Check that the file contains exactly one year of timesteps.

    The number of timesteps must match the frequency exactly (365/366 daily, 8760/8784 hourly,
    12 monthly, leap-year aware) and every timestamp must lie in ``year``.

    Args:
        data: Opened dataset (time decoded).
        year: Year given in the file name.
        freq: Frequency given in the file name (key of ``NUMBER_TIMESTEPS``).

    Returns:
        List of error messages.
    """
    assert freq in NUMBER_TIMESTEPS, f"Unknown frequency {freq}"
    if "time" not in data.coords:
        return ["Time dimension missing"]
    times = data["time"].values
    if times.ndim != 1:
        return [f"Time must be 1-dimensional, got {times.ndim} dimensions"]

    errors = []
    expected = expected_timesteps(year, freq)
    if len(times) != expected:
        errors.append(
            f"Incorrect number of timesteps in file. Expected exactly {expected}, got {len(times)}. "
            "Check that frequency in file name matches the actual frequency"
        )
    try:
        years = {t.year for t in times.tolist()}
    except AttributeError:
        return [
            *errors,
            "Time values could not be decoded as dates (check units/calendar)",
        ]
    if years != {year}:
        errors.append(f"Timestamps span years {sorted(years)}, expected only {year}")
    if len(times) > 1 and not is_strictly_increasing(times):
        errors.append("Timestamps are not strictly increasing")
    return errors


def is_strictly_increasing(times: np.ndarray) -> bool:
    """Return True if ``times`` is strictly increasing."""
    values = times.tolist()
    return all(a < b for a, b in pairwise(values))


def find_coord(data: xr.Dataset, names: tuple[str, ...]) -> str | None:
    """Return the first coordinate name in ``data`` that is in ``names``."""
    return next((str(c) for c in data.coords if str(c) in names), None)


def check_lat_lon(data: xr.Dataset) -> list[str]:
    """Check latitude/longitude coordinates exist, are 1-D, monotonic and in range.

    Args:
        data: Opened dataset.

    Returns:
        List of error messages.
    """
    errors = []
    for label, names, (low, high) in (
        ("latitude", LAT_NAMES, LAT_RANGE),
        ("longitude", LON_NAMES, LON_RANGE),
    ):
        name = find_coord(data, names)
        if name is None:
            errors.append(f"Missing {label} coordinate (expected one of {names})")
            continue
        coord = data.coords[name]
        if label not in (
            coord.attrs.get("standard_name"),
            coord.attrs.get("long_name"),
        ):
            errors.append(
                f"Coordinate {name} has neither standard_name nor long_name '{label}'"
            )
        if coord.ndim != 1:
            errors.append(f"Coordinate {name} must be 1-dimensional, got {coord.ndim}")
            continue
        values = coord.values.astype(float)
        if not np.isfinite(values).all():
            errors.append(f"Coordinate {name} contains NaN/inf")
        elif values.min() < low or values.max() > high:
            errors.append(
                f"Coordinate {name} outside [{low}, {high}]: min={values.min()}, max={values.max()}"
            )
        elif len(values) > 1 and not (
            np.all(np.diff(values) > 0) or np.all(np.diff(values) < 0)
        ):
            errors.append(f"Coordinate {name} is not strictly monotonic")
    return errors


def check_dim_order(data: xr.Dataset, var: str) -> list[str]:
    """Check that the variable has dimensions ordered (time, lat, lon).

    Args:
        data: Opened dataset.
        var: Name of the data variable.

    Returns:
        List of error messages.
    """
    dims = tuple(str(d) for d in data[var].dims)
    lat, lon = find_coord(data, LAT_NAMES), find_coord(data, LON_NAMES)
    if lat is None or lon is None:
        return []  # reported by check_lat_lon
    expected = (EXPECTED_DIM_ORDER[0], lat, lon)
    if dims != expected:
        return [f"Dimensions of {var} are {dims}, expected {expected}"]
    return []


def check_units_attr(data: xr.Dataset, var: str) -> list[str]:
    """Check that the variable has a non-empty ``units`` attribute.

    Args:
        data: Opened dataset.
        var: Name of the data variable.

    Returns:
        List of error messages.
    """
    units = data[var].attrs.get("units")
    if not isinstance(units, str) or not units.strip():
        return [f"Variable {var} has no (or empty) 'units' attribute"]
    return []


# %%

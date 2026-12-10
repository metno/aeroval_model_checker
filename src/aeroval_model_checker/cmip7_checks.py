# %%
"""Metadata-only checks of CMIP7 files, mirroring what pyaerocom's ``ReadCmip7`` needs.

File names are ``<variable>_<branding>_<frequency>_<region>_<grid>_<source>_<experiment>_<variant>_<start>-<end>``
followed by ``.nc`` or ``.zarr``. Each check takes an ``xarray.Dataset`` (or parsed names) and
returns a list of error strings (empty list means the check passed).
"""

import re
from collections import defaultdict
from datetime import timedelta
from itertools import pairwise
from typing import NamedTuple

import numpy as np
import xarray as xr

from aeroval_model_checker.checks import check_lat_lon, is_strictly_increasing
from aeroval_model_checker.emep_checks import check_same_grid

# CMIP7 frequency code -> pyaerocom ts_type
FREQUENCIES = {"1hr": "hourly", "day": "daily", "mon": "monthly", "yr": "yearly"}
NETCDF_SUFFIX = ".nc"
ZARR_SUFFIX = ".zarr"
# Number of digits allowed on each side of the time range (YYYY, YYYYMM, ... YYYYMMDDhhmmss)
TIMERANGE_DIGITS = (4, 6, 8, 10, 12, 14)
EXPECTED_DIMS = {"time", "lat", "lon"}
BOUNDS_SUFFIXES = ("_bnds", "_bounds")
# Allowed spacing between consecutive time steps for each frequency (days)
SPACING_DAYS = {
    "1hr": (1 / 24, 1 / 24),
    "day": (1.0, 1.0),
    "mon": (28.0, 31.0),
    "yr": (365.0, 366.0),
}
SPACING_TOLERANCE_DAYS = 1e-6
FILENAME_PATTERN = re.compile(
    r"^(?P<variable>[A-Za-z0-9]+)_(?P<branding>[A-Za-z0-9-]+)_(?P<frequency>[A-Za-z0-9]+)"
    r"_(?P<region>[A-Za-z0-9-]+)_(?P<grid_label>[A-Za-z0-9-]+)_(?P<source_id>[A-Za-z0-9-]+)"
    r"_(?P<experiment_id>[A-Za-z0-9-]+)_(?P<variant_label>[A-Za-z0-9-]+)"
    r"_(?P<start>\d+)-(?P<end>\d+)(?P<suffix>\.nc|\.zarr)$"
)


class Cmip7Name(NamedTuple):
    """The fields of a CMIP7 file name."""

    variable: str
    branding: str
    frequency: str
    region: str
    grid_label: str
    source_id: str
    experiment_id: str
    variant_label: str
    start: str
    end: str
    suffix: str

    @property
    def start_year(self) -> int:
        """First year of the time range in the name."""
        return int(self.start[:4])

    @property
    def end_year(self) -> int:
        """Last year of the time range in the name."""
        return int(self.end[:4])

    @property
    def simulation(self) -> tuple[str, str, str, str, str]:
        """Fields that, together, identify one simulation."""
        return (
            self.source_id,
            self.experiment_id,
            self.variant_label,
            self.grid_label,
            self.region,
        )

    @property
    def stream(self) -> tuple[str, str, str, str, str, str, str]:
        """Simulation, variable and frequency: the files of one stream must not overlap in time."""
        return (*self.simulation, self.variable, self.frequency)


def is_cmip7_candidate(name: str) -> bool:
    """Return True if ``name`` is a ``.nc`` file or ``.zarr`` store (whatever its format)."""
    return name.endswith((NETCDF_SUFFIX, ZARR_SUFFIX))


def parse_cmip7_name(name: str) -> tuple[Cmip7Name | None, list[str]]:
    """Parse a CMIP7 file name and report everything that is wrong with it.

    Args:
        name: File or store name (not a full path).

    Returns:
        Tuple (parsed name or None when it cannot be parsed, errors).
    """
    match = FILENAME_PATTERN.match(name)
    if match is None:
        return None, [
            f"{name} does not follow <variable>_<branding>_<frequency>_<region>_<grid>_<source>_<experiment>_<variant>_<start>-<end>(.nc|.zarr)"
        ]
    parsed = Cmip7Name(**match.groupdict())
    errors = []
    if parsed.frequency not in FREQUENCIES:
        errors.append(
            f"{name}: unsupported frequency {parsed.frequency}, expected one of {sorted(FREQUENCIES)}"
        )
    for label, value in (("start", parsed.start), ("end", parsed.end)):
        if len(value) not in TIMERANGE_DIGITS:
            errors.append(
                f"{name}: time range {label} {value} must have {TIMERANGE_DIGITS} digits"
            )
    if not errors and parsed.end_year < parsed.start_year:
        errors.append(
            f"{name}: time range ends ({parsed.end}) before it starts ({parsed.start})"
        )
    return (None if errors else parsed), errors


def cmip7_data_variables(data: xr.Dataset) -> list[str]:
    """List the data variables, excluding scalar, grid-mapping and bounds variables.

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
        and not str(name).endswith(BOUNDS_SUFFIXES)
    ]


def _spacing_errors(stamps: list, frequency: str) -> list[str]:
    """Check that consecutive time steps are spaced as the frequency in the file name says."""
    low, high = SPACING_DAYS[frequency]
    low -= SPACING_TOLERANCE_DAYS
    high += SPACING_TOLERANCE_DAYS
    days = np.array([(b - a) / timedelta(days=1) for a, b in pairwise(stamps)])
    bad = int(np.count_nonzero((days < low) | (days > high)))
    if bad == 0:
        return []
    message = (
        f"{bad} of {len(days)} time steps are not spaced as {frequency} data "
        f"(steps between {days.min():.4g} and {days.max():.4g} days, expected {low:.4g}-{high:.4g}); "
        "check that the frequency in the file name matches the data"
    )
    return [message]


def check_cmip7_timesteps(
    data: xr.Dataset, name: Cmip7Name
) -> tuple[list[str], list[str]]:
    """Check the time axis: decodable, strictly increasing, inside the file name's range, spaced by frequency.

    Args:
        data: Opened dataset (time decoded with cftime).
        name: Parsed file name.

    Returns:
        Tuple (errors, warnings).
    """
    if "time" not in data.coords:
        return ["Time dimension missing"], []
    times = data["time"].values
    if times.ndim != 1:
        return [f"Time must be 1-dimensional, got {times.ndim} dimensions"], []
    if times.size == 0:
        return ["Time dimension is empty"], []
    try:
        stamps = times.tolist()
        years = sorted({t.year for t in stamps})
    except AttributeError:
        return ["Time values could not be decoded as dates (check units/calendar)"], []

    errors: list[str] = []
    warnings: list[str] = []
    outside = [y for y in years if not name.start_year <= y <= name.end_year]
    if outside:
        errors.append(
            f"Timestamps in years {outside}, outside the time range {name.start}-{name.end} in the file name"
        )
    if len(stamps) > 1 and not is_strictly_increasing(times):
        errors.append("Timestamps are not strictly increasing")
    elif len(stamps) > 1 and name.frequency in SPACING_DAYS:
        errors += _spacing_errors(stamps, name.frequency)
    if not outside and (years[0] > name.start_year or years[-1] < name.end_year):
        warnings.append(
            f"Data cover {years[0]}-{years[-1]} but the file name says {name.start_year}-{name.end_year}"
        )
    return errors, warnings


def check_cmip7_variable(
    data: xr.Dataset, name: Cmip7Name
) -> tuple[list[str], list[str]]:
    """Check that the variable of the file name is in the file, is (time, lat, lon) only and has units.

    Args:
        data: Opened dataset.
        name: Parsed file name.

    Returns:
        Tuple (errors, warnings).
    """
    var = name.variable
    if var not in data.data_vars:
        message = (
            f"Variable {var} from the file name not found in the file (data variables: {cmip7_data_variables(data)}). "
            "Make sure the name in the file is the same as in the file name"
        )
        return [message], []
    errors: list[str] = []
    warnings: list[str] = []
    array = data[var]
    if set(array.dims) != EXPECTED_DIMS:
        errors.append(
            f"{var} has dimensions {tuple(array.dims)}, only 2D data with dimensions {sorted(EXPECTED_DIMS)} are supported (no levels)"
        )
    units = array.attrs.get("units")
    if not isinstance(units, str):
        errors.append(f"{var}: no 'units' attribute")
    elif not units.strip():
        warnings.append(f"{var}: empty 'units' attribute")
    declared = data.attrs.get("variable_id", var)
    if declared != var:
        errors.append(
            f"Global attribute variable_id is {declared}, but the file name says {var}"
        )
    others = [v for v in cmip7_data_variables(data) if v != var]
    if others:
        warnings.append(f"Ignoring other data variables in the file: {others}")
    return errors, warnings


def check_cmip7_dataset(
    data: xr.Dataset, name: Cmip7Name
) -> tuple[list[str], list[str]]:
    """Run all checks on one opened CMIP7 file or store.

    Args:
        data: Opened dataset, time decoded with cftime.
        name: Parsed file name.

    Returns:
        Tuple (errors, warnings).
    """
    var_errors, var_warnings = check_cmip7_variable(data, name)
    time_errors, time_warnings = check_cmip7_timesteps(data, name)
    return (
        var_errors + check_lat_lon(data) + time_errors,
        var_warnings + time_warnings,
    )


def check_cmip7_streams(
    names: dict[str, Cmip7Name],
) -> tuple[dict[str, list[str]], list[str]]:
    """Check the files of the same simulation, variable and frequency against each other.

    Different brandings, and overlapping or duplicate time ranges are errors (``ReadCmip7`` refuses
    them); gaps between time ranges are warnings.

    Args:
        names: Parsed names by file name.

    Returns:
        Tuple (errors by label, warnings).
    """
    errors: dict[str, list[str]] = {}
    warnings: list[str] = []
    streams: dict[tuple, list[tuple[str, Cmip7Name]]] = defaultdict(list)
    for file, parsed in names.items():
        streams[parsed.stream].append((file, parsed))
    for stream, members in streams.items():
        label = "_".join(stream)
        brandings = sorted({p.branding for _, p in members})
        if len(brandings) > 1:
            errors[f"{label} (branding)"] = [
                f"Several brandings for the same variable and frequency: {brandings}"
            ]
        ordered = sorted(members, key=lambda m: m[1].start_year)
        for (file_a, a), (file_b, b) in pairwise(ordered):
            if b.start_year <= a.end_year:
                errors[f"{label} (time range)"] = [
                    f"{file_a} and {file_b} overlap in time ({a.start}-{a.end}, {b.start}-{b.end})"
                ]
            elif b.start_year > a.end_year + 1:
                warnings.append(
                    f"{label}: gap between {file_a} (ends {a.end_year}) and {file_b} (starts {b.start_year})"
                )
    return errors, warnings


def check_cmip7_simulations(names: dict[str, Cmip7Name]) -> list[str]:
    """Warn if several simulations are mixed: ``ReadCmip7`` then needs source_id/experiment_id/variant_label.

    Args:
        names: Parsed names by file name.

    Returns:
        Warnings (empty for a single simulation).
    """
    simulations = sorted({p.simulation for p in names.values()})
    if len(simulations) <= 1:
        return []
    listed = ["_".join(s) for s in simulations]
    message = (
        f"{len(simulations)} simulations (source_experiment_variant_grid_region) found: {listed}. "
        "pyaerocom needs source_id, experiment_id and/or variant_label in model_kwargs to pick one"
    )
    return [message]


def check_cmip7_grids(
    names: dict[str, Cmip7Name], grids: dict[str, tuple[np.ndarray, np.ndarray] | None]
) -> dict[str, list[str]]:
    """Check that all files of one simulation share the same grid.

    Args:
        names: Parsed names by file name.
        grids: (lat, lon) by file name (None when missing).

    Returns:
        Errors by label; only non-empty entries.
    """
    by_simulation: dict[tuple, dict[str, tuple[np.ndarray, np.ndarray] | None]] = (
        defaultdict(dict)
    )
    for file, parsed in names.items():
        by_simulation[parsed.simulation][file] = grids[file]
    results = {}
    for simulation, group in by_simulation.items():
        errors = check_same_grid(group)
        if errors:
            results["_".join(simulation) + " (grid)"] = errors
    return results


def check_any_mapped_variable(found: set[str], supported: set[str]) -> list[str]:
    """Check that at least one variable is one pyaerocom can read.

    Args:
        found: Variable names (from the file names).
        supported: CMIP7 variable names known to pyaerocom (cmip7_variables.toml).

    Returns:
        List of error messages.
    """
    if found & supported:
        return []
    return [
        f"None of the variables found {sorted(found)} is supported by pyaerocom (see cmip7_variables.toml)"
    ]


# %%

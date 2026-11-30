from pathlib import Path
from rich import print
import pyaerocom as pya
from iris.cube import Cube
import xarray as xr

from pyaerocom.units import Unit
from pyaerocom.units.helpers import get_standard_unit

import json
import logging
from datetime import UTC, datetime
import traceback

from functools import wraps

import warnings

from aeroval_model_checker.checks import (
    check_dim_order,
    check_lat_lon,
    check_no_level_dim,
    check_timesteps,
    check_units_attr,
)

warnings.filterwarnings("ignore")


def suppress_logging(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        # Store original level
        logger = logging.getLogger()
        original_level = logger.level
        # Set level to disable all logs
        logger.setLevel(logging.CRITICAL + 1)
        try:
            # Call the function
            return func(*args, **kwargs)
        finally:
            # Restore original level
            logger.setLevel(original_level)

    return wrapper


# import warnings

# warnings.filterwarnings("error")

VALID_LAYER = ["Surface", "Column"]
VALID_FREQ = ["daily", "hourly", "monthly"]


_ONLY_FAILURES = False


def set_only_failures(value: bool) -> None:
    """Set whether only errors, warnings and the final summary are printed."""
    global _ONLY_FAILURES  # noqa: PLW0603 - simple module-level output switch
    _ONLY_FAILURES = value


def print_error(msg: str):
    print(f"[bold red]{msg}[/bold red] :red_circle:")


def print_success(msg: str):
    if not _ONLY_FAILURES:
        print(f"[bold green]{msg}[/bold green] :green_circle:")


def print_summary(msg: str):
    """Print the final success line, also in only-failures mode."""
    print(f"[bold green]{msg}[/bold green] :green_circle:")


def print_stage(msg: str):
    if not _ONLY_FAILURES:
        print(f":recycling_symbol: {msg}")


def print_warning(msg: str):
    print(f"[bold yellow]{msg}[/bold yellow] :warning:")


def print_debug(msg: str):
    if not _ONLY_FAILURES:
        print(f"[yellow] {msg} [/yellow]")


def filename_checker(filename: str, strict: bool) -> tuple[dict | None, str]:
    results = {}
    error = ""

    parts = filename.split("_")
    if len(parts) != 6 or parts[0] != "aerocom3":
        error = "File name is wrong. Should be on the form aerocom3_MODELNAME_SPECIES_LAYER_YEAR_FREQ.nc"
        return None, error

    model = parts[1]
    poll = parts[2]
    layer = parts[3]
    year = parts[4]
    freq = parts[5]

    if strict:
        if poll not in pya.config.VARS:
            error = f"Pollutant {poll} not allowed. This error might also appear if you have an invalid name for the model"

    if layer not in VALID_LAYER:
        error = f"Layer {layer} not allowed. Please use one of {VALID_LAYER}. This error might also appear if you have an invalid name for the model"
        return None, error

    if freq not in VALID_FREQ:
        error = f"Frequency {freq} not allowed. Please use one of {VALID_FREQ}. This error might also appear if you have an invalid name for the model"
        return None, error

    try:
        i = int(year)
    except:
        error = f"Year {year} is not an int. This error might also appear if you have an invalid name for the model"
        return None, error

    results = dict(model=model, poll=poll, layer=layer, year=year, freq=freq)

    return results, error


def init_pya(model_dir: Path) -> tuple[pya.io.ReadUngridded | None, str]:
    try:
        reader = pya.io.ReadGridded(data_dir=str(model_dir))
        return reader, ""
    except Exception as e:
        return None, str(e)


@suppress_logging
def try_read(
    reader: pya.io.ReadGridded, var: str, verbose: bool
) -> tuple[Cube | None, str]:
    try:
        data = reader.read(var)
        return data, ""
    except Exception as e:
        return None, str(e)


def check_modeldata(modelfile: Path, strict: bool) -> list[str]:
    """Run all xarray-based checks on one model file.

    Args:
        modelfile: Path to an aerocom3 netcdf file with a valid file name.
        strict: If True, variables unknown to pyaerocom are also unit-checked.

    Returns:
        List of error messages (empty if all checks passed).
    """
    try:
        data = xr.open_dataset(modelfile, decode_timedelta=True, use_cftime=True)
    except Exception as e:
        return [f"Could not open model file {modelfile} due to {str(e)}"]

    with data:
        return _check_opened_dataset(data, modelfile, strict)


def _check_opened_dataset(data: xr.Dataset, modelfile: Path, strict: bool) -> list[str]:
    """Run all checks on an opened dataset, collecting every error found."""
    _, _, poll, _, year, freq = modelfile.stem.split("_")

    errors = check_no_level_dim(data) + check_lat_lon(data) + check_timesteps(
        data, int(year), freq
    )

    if poll not in data:
        errors.append(
            f"Could not find pollutant in file {modelfile}. Make sure name in model file is the same as in file name"
        )
        return errors

    errors += check_dim_order(data, poll) + check_units_attr(data, poll)
    if "units" in data[poll].attrs and (poll in pya.config.VARS or strict):
        errors += _check_unit_convertible(data, poll, freq, modelfile)
    return errors


def _check_unit_convertible(
    data: xr.Dataset, poll: str, freq: str, modelfile: Path
) -> list[str]:
    """Check that the units of ``poll`` can be converted to the pyaerocom standard unit."""
    try:
        to_unit_str = get_standard_unit(poll)
        to_unit = Unit(to_unit_str, aerocom_var=poll, ts_type=freq)
        current_unit = Unit(data[poll].units, aerocom_var=poll, ts_type=freq)
        if to_unit != current_unit:
            return [
                f"Unit of provided pollutant {data[poll].units} can not be converted to {to_unit_str} for {poll}"
            ]
    except Exception as e:
        return [
            f"Something went wrong when trying to check the unit of the model file {modelfile}: {str(e)}"
        ]
    return []


def write_report(
    report_dir: Path,
    model_dir: Path,
    file_errors: dict[str, list[str]],
    warnings: list[str] | None = None,
) -> Path:
    """Write the per-file check results as a UTC-timestamped JSON file.

    Args:
        report_dir: Folder to write to (created if missing).
        model_dir: Folder that was checked.
        file_errors: Mapping from file name to list of error messages.
        warnings: Optional warnings (not failures) to include in the report.

    Returns:
        Path of the written report.
    """
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y_%m_%d_%H_%M_%S")
    path = report_dir / f"{stamp}_aeroval_model_checker_report.json"
    report = {
        "model_dir": str(model_dir),
        "warnings": warnings or [],
        "n_files": len(file_errors),
        "n_files_with_errors": sum(1 for e in file_errors.values() if e),
        "files": {name: {"passed": not errs, "errors": errs} for name, errs in file_errors.items()},
    }
    path.write_text(json.dumps(report, indent=2))
    print_debug(f"Report written to {path}")
    return path

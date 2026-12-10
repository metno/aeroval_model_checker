# %%
"""Python interface for validating one already-open AeroCom dataset."""

from pathlib import PurePosixPath

import xarray as xr
from pyaerocom.io.mscw_ctm.reader import ReadMscwCtm

from aeroval_model_checker.cmip7_checks import check_cmip7_dataset, parse_cmip7_name
from aeroval_model_checker.emep_checks import (
    REVERSE_FREQ_CODES,
    check_any_supported_variable,
    check_emep_timesteps,
    check_emep_variable,
    emep_data_variables,
)
from aeroval_model_checker.utils import check_opened_dataset, filename_checker


def check_dataset(
    data: xr.Dataset,
    basename: str,
    strict: bool = False,
) -> tuple[dict | None, list[str]]:
    """Validate a local NetCDF file or remote Zarr store without downloading it.

    Args:
        data: Open dataset. The caller owns its lifetime.
        basename: Original AeroCom file/store name (not a hashed upload name).
        strict: Also reject variables unknown to pyaerocom.

    Returns:
        Parsed filename metadata and all validation errors. The dataset checks
        read coordinates/attributes, not the model data array.
    """
    path = PurePosixPath(basename)
    if path.name != basename or path.suffix not in {".nc", ".zarr"}:
        return None, ["Expected a single AeroCom .nc or .zarr basename"]
    metadata, error = filename_checker(path.stem, strict)
    errors = [error] if error else []
    if metadata is not None:
        errors.extend(check_opened_dataset(data, path, strict))
    return metadata, errors


def check_emep_dataset(
    data: xr.Dataset, year: int, frequency: str
) -> tuple[list[str], list[str], list[str]]:
    """Validate one already-open EMEP MSC-W file or Zarr store (same checks as the CLI).

    Args:
        data: Open dataset, time decoded with cftime. The caller owns its lifetime.
        year: Year the file is announced to hold.
        frequency: One of ``hourly``, ``daily``, ``monthly``, ``yearly``.

    Returns:
        Tuple (data variable names, errors, warnings). Weekly data is not supported.
    """
    if frequency not in REVERSE_FREQ_CODES:
        return [], [f"EMEP frequency {frequency} is not supported by the checker"], []
    variables = emep_data_variables(data)
    errors, warnings = check_emep_timesteps(data, REVERSE_FREQ_CODES[frequency], year)
    if not variables:
        errors.append("File contains no data variables")
    for var in variables:
        errors += check_emep_variable(data, var)
    errors += check_any_supported_variable(
        set(variables), set(ReadMscwCtm().var_map.values())
    )
    return variables, errors, warnings


def check_cmip7_file_dataset(
    data: xr.Dataset, basename: str
) -> tuple[dict | None, list[str], list[str]]:
    """Validate one already-open CMIP7 file or Zarr store (same checks as the CLI).

    Args:
        data: Open dataset, time decoded with cftime. The caller owns its lifetime.
        basename: Original CMIP7 file/store name, e.g. ``od550aer_tavg-u-hxy-u_mon_glb_g025_NorESM3-LM_historical_r1i1p1f1_2010-2019.nc``.

    Returns:
        Tuple (parsed name fields or None, errors, warnings).
    """
    name, errors = parse_cmip7_name(basename)
    if name is None:
        return None, errors, []
    dataset_errors, warnings = check_cmip7_dataset(data, name)
    return name._asdict(), errors + dataset_errors, warnings


# %%

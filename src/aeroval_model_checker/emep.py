# %%
"""Folder discovery and orchestration for checking EMEP MSC-W model output."""

import re
from pathlib import Path

import numpy as np
import pyaerocom as pya
import xarray as xr
from pyaerocom.io.mscw_ctm.reader import ReadMscwCtm

from aeroval_model_checker.emep_checks import (
    FILE_PATTERN,
    FREQ_CODES,
    YEAR_PATTERN,
    check_any_supported_variable,
    check_emep_timesteps,
    check_emep_variable,
    check_same_grid,
    emep_data_variables,
    freq_code_from_filename,
    get_grid,
)
from aeroval_model_checker.utils import suppress_logging


def find_emep_files(model_dir: Path) -> tuple[dict[Path, list[Path]], list[str], list[str]]:
    """Find the ``Base_{freq}.nc`` files in the year subfolders of ``model_dir``.

    Only year subfolders (name containing 19XX/20XX) are accepted, as in pyaerocom's reader.

    Args:
        model_dir: Folder containing one subfolder per year.

    Returns:
        Tuple (files per year folder, warnings, errors).
    """
    warnings: list[str] = []
    errors: list[str] = []
    if not model_dir.is_dir():
        return {}, warnings, [f"{model_dir} is not a directory"]

    for path in sorted(model_dir.iterdir()):
        if path.is_file() and FILE_PATTERN.match(path.name):
            errors.append(
                f"{path.name} is directly in {model_dir}. Files must be in year subfolders (e.g. {model_dir}/2019/)"
            )

    files_per_folder: dict[Path, list[Path]] = {}
    for folder in sorted(p for p in model_dir.iterdir() if p.is_dir()):
        if not re.match(YEAR_PATTERN, folder.name):
            warnings.append(f"Ignoring subfolder {folder.name}: no year (19XX/20XX) in the name")
            continue
        entries = sorted(p for p in folder.iterdir() if p.is_file())
        matching = [p for p in entries if FILE_PATTERN.match(p.name)]
        warnings += [
            f"Ignoring {p.relative_to(model_dir)}: does not match Base_({'|'.join(FREQ_CODES)}).nc"
            for p in entries
            if p not in matching
        ]
        if matching:
            files_per_folder[folder] = matching
        else:
            warnings.append(f"Ignoring year folder {folder.name}: contains no Base_{{freq}}.nc files")

    if not files_per_folder:
        errors.append(f"No year subfolders with Base_{{freq}}.nc files found in {model_dir}")
    return files_per_folder, warnings, errors


def check_emep_file(
    path: Path,
) -> tuple[list[str], list[str], list[str], tuple[np.ndarray, np.ndarray] | None]:
    """Run all dataset checks on one EMEP file.

    Args:
        path: Path to a file matching ``FILE_PATTERN``, inside a year folder.

    Returns:
        Tuple (errors, warnings, data variable names, (lat, lon) grid or None).
    """
    year_match = re.match(YEAR_PATTERN, path.parent.name)
    assert year_match is not None, f"{path.parent.name} is not a year folder"
    try:
        data = xr.open_dataset(path, decode_timedelta=True, use_cftime=True)
    except Exception as e:  # noqa: BLE001 - any open failure is a finding
        return [f"Could not open model file {path} due to {e!s}"], [], [], None

    with data:
        variables = emep_data_variables(data)
        errors, warnings = check_emep_timesteps(
            data, freq_code_from_filename(path.name), int(year_match.group(1))
        )
        if not variables:
            errors.append("File contains no data variables")
        for var in variables:
            errors += check_emep_variable(data, var)
        return errors, warnings, variables, get_grid(data)


def check_emep_folder_consistency(
    files_per_folder: dict[Path, list[Path]],
    grids: dict[Path, tuple[np.ndarray, np.ndarray] | None],
    variables: dict[Path, list[str]],
) -> dict[str, list[str]]:
    """Run the checks that span several files: shared grid per (year, frequency), supported variables.

    Args:
        files_per_folder: Files found per year folder.
        grids: (lat, lon) of each file.
        variables: Data variable names of each file.

    Returns:
        Mapping from a label (folder or file group) to error messages; only non-empty entries.
    """
    results: dict[str, list[str]] = {}
    for folder, files in files_per_folder.items():
        group = {f.name: grids[f] for f in files}
        errors = check_same_grid(group)
        if errors:
            results[f"{folder.name} (grid)"] = errors

    found = {v for vs in variables.values() for v in vs}
    errors = check_any_supported_variable(found, set(ReadMscwCtm().var_map.values()))
    if errors:
        results["variables"] = errors
    return results


@suppress_logging
def read_emep_variables(
    model_dir: Path, variables: dict[Path, list[str]]
) -> dict[str, list[str]]:
    """Try to read every supported variable with pyaerocom's ``ReadMscwCtm``.

    For each EMEP variable in each file, the first pyaerocom variable name mapped to it is read.

    Args:
        model_dir: Folder with year subfolders.
        variables: Data variable names of each file.

    Returns:
        Mapping from "file::variable" to error messages; only failures.
    """
    try:
        reader = ReadMscwCtm(data_id=model_dir.name, data_dir=str(model_dir))
    except Exception as e:  # noqa: BLE001 - reader init failure is a finding
        return {"reader": [f"Failed to initialize pyaerocom ReadMscwCtm: {e!s}"]}

    emep_to_aerocom: dict[str, str] = {}
    for aerocom_name, emep_name in reader.var_map.items():
        emep_to_aerocom.setdefault(emep_name, aerocom_name)

    failures: dict[str, list[str]] = {}
    for path, names in variables.items():
        ts_type = FREQ_CODES[freq_code_from_filename(path.name)]
        for name in names:
            if name not in emep_to_aerocom or emep_to_aerocom[name] not in pya.const.VARS:
                continue
            try:
                reader.read_var(emep_to_aerocom[name], ts_type=ts_type)
            except Exception as e:  # noqa: BLE001 - any read failure is a finding
                failures[f"{path.parent.name}/{path.name}::{name}"] = [str(e)]
    return failures


# %%

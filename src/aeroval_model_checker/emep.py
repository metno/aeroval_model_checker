# %%
"""Folder discovery and orchestration for checking EMEP MSC-W model output."""

import re
from pathlib import Path, PurePath, PurePosixPath

import numpy as np
import pyaerocom as pya
import s3fs
import xarray as xr
from pyaerocom.io.mscw_ctm.reader import ReadMscwCtm

from aeroval_model_checker.emep_checks import (
    FILE_PATTERN,
    FLAT_ZARR_PATTERN,
    FREQ_CODES,
    YEAR_PATTERN,
    ZARR_FILE_PATTERN,
    check_any_supported_variable,
    check_emep_timesteps,
    check_emep_variable,
    check_same_grid,
    emep_data_variables,
    freq_code_from_filename,
    get_grid,
    year_of_file,
)
from aeroval_model_checker.remote import (
    RemoteSource,
    init_remote_reader,
    open_store,
    s3_environment,
)
from aeroval_model_checker.utils import suppress_logging


def find_emep_files(
    model_dir: Path,
) -> tuple[dict[Path, list[Path]], list[str], list[str]]:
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
            warnings.append(
                f"Ignoring subfolder {folder.name}: no year (19XX/20XX) in the name"
            )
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
            warnings.append(
                f"Ignoring year folder {folder.name}: contains no Base_{{freq}}.nc files"
            )

    if not files_per_folder:
        errors.append(
            f"No year subfolders with Base_{{freq}}.nc files found in {model_dir}"
        )
    return files_per_folder, warnings, errors


def find_emep_stores(
    fs: s3fs.S3FileSystem, remote: RemoteSource
) -> tuple[dict[PurePath, list[PurePath]], list[str], list[str]]:
    """Find the EMEP Zarr stores in a bucket.

    Two layouts are supported: ``Base_{freq}.zarr`` in year folders, and flat
    ``<model>_<year>_<ts_type>.zarr`` stores (e.g. ``EMEP_2021_daily.zarr``) directly in the
    bucket/prefix. Flat stores are grouped under the bucket/prefix itself.

    Args:
        fs: Filesystem from ``get_filesystem``.
        remote: The bucket/prefix to search.

    Returns:
        Tuple (stores per year folder, warnings, errors).
    """
    warnings: list[str] = []
    errors: list[str] = []
    entries = [PurePosixPath(e) for e in sorted(fs.ls(remote.root, detail=False))]
    for entry in entries:
        if ZARR_FILE_PATTERN.match(entry.name):
            errors.append(
                f"{entry.name} is directly in {remote.display}. Stores must be in year folders (e.g. {remote.display}/2019/)"
            )

    stores_per_folder: dict[PurePath, list[PurePath]] = {}
    flat: list[PurePath] = [e for e in entries if FLAT_ZARR_PATTERN.match(e.name)]
    if flat:
        stores_per_folder[PurePosixPath(remote.root)] = flat
    warnings += [
        f"Ignoring {e.name}: not named <model>_<year>_<ts_type>.zarr or Base_{{freq}}.zarr"
        for e in entries
        if e.name.endswith(".zarr")
        and e not in flat
        and not ZARR_FILE_PATTERN.match(e.name)
    ]
    for folder in (e for e in entries if not e.name.endswith(".zarr")):
        if not re.match(YEAR_PATTERN, folder.name):
            warnings.append(f"Ignoring {folder.name}: no year (19XX/20XX) in the name")
            continue
        children: list[PurePath] = [
            PurePosixPath(c) for c in sorted(fs.ls(str(folder), detail=False))
        ]
        matching: list[PurePath] = [
            c for c in children if ZARR_FILE_PATTERN.match(c.name)
        ]
        warnings += [
            f"Ignoring {folder.name}/{c.name}: does not match Base_({'|'.join(FREQ_CODES)}).zarr"
            for c in children
            if c not in matching
        ]
        if matching:
            stores_per_folder[folder] = matching
        else:
            warnings.append(
                f"Ignoring year folder {folder.name}: contains no Base_{{freq}}.zarr stores"
            )

    if not stores_per_folder:
        errors.append(
            f"No flat <model>_<year>_<ts_type>.zarr stores or year folders with Base_{{freq}}.zarr stores found in {remote.display}"
        )
    return stores_per_folder, warnings, errors


def check_emep_file(
    path: PurePath, fs: s3fs.S3FileSystem | None = None
) -> tuple[list[str], list[str], list[str], tuple[np.ndarray, np.ndarray] | None]:
    """Run all dataset checks on one EMEP file.

    Args:
        path: Path to a file matching ``FILE_PATTERN`` (or a store matching ``ZARR_FILE_PATTERN``
            if ``fs`` is given), inside a year folder.
        fs: Bucket filesystem; if given, ``path`` is a Zarr store in that bucket.

    Returns:
        Tuple (errors, warnings, data variable names, (lat, lon) grid or None).
    """
    year = year_of_file(path)
    try:
        data = (
            open_store(fs, str(path))
            if fs is not None
            else xr.open_dataset(path, decode_timedelta=True, use_cftime=True)
        )
    except Exception as e:  # noqa: BLE001 - any open failure is a finding
        return [f"Could not open model file {path} due to {e!s}"], [], [], None

    with data:
        variables = emep_data_variables(data)
        errors, warnings = check_emep_timesteps(
            data, freq_code_from_filename(path.name), year
        )
        if not variables:
            errors.append("File contains no data variables")
        for var in variables:
            errors += check_emep_variable(data, var)
        return errors, warnings, variables, get_grid(data)


def check_emep_folder_consistency(
    files_per_folder: dict[PurePath, list[PurePath]],
    grids: dict[PurePath, tuple[np.ndarray, np.ndarray] | None],
    variables: dict[PurePath, list[str]],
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
    model_dir: Path,
    variables: dict[PurePath, list[str]],
    remote: RemoteSource | None = None,
    settings: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Try to read every supported variable with pyaerocom's ``ReadMscwCtm``.

    For each EMEP variable in each file, the first pyaerocom variable name mapped to it is read.

    Args:
        model_dir: Folder with year subfolders (ignored if ``remote`` is given).
        variables: Data variable names of each file.
        remote: If given, the bucket to read with pyaerocom's bucket support.
        settings: Result of ``load_settings`` (credentials for a private bucket).

    Returns:
        Mapping from "file::variable" to error messages; only failures.
    """
    if remote is not None:
        with s3_environment(remote, settings or {}):
            return _read_emep_variables(variables, remote)
    return _read_emep_variables(variables, None, model_dir)


def _read_emep_variables(
    variables: dict[PurePath, list[str]],
    remote: RemoteSource | None = None,
    model_dir: Path | None = None,
) -> dict[str, list[str]]:
    """Read the variables with a reader on the local folder or on the bucket."""
    try:
        if remote is not None:
            reader, error = init_remote_reader(
                remote, PurePosixPath(remote.root).name, mscw=True
            )
            if reader is None:
                return {
                    "reader": [f"Failed to initialize pyaerocom ReadMscwCtm: {error}"]
                }
        else:
            assert model_dir is not None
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
            if (
                name not in emep_to_aerocom
                or emep_to_aerocom[name] not in pya.const.VARS
            ):
                continue
            try:
                reader.read_var(emep_to_aerocom[name], ts_type=ts_type)
            except Exception as e:  # noqa: BLE001 - any read failure is a finding
                failures[f"{path.parent.name}/{path.name}::{name}"] = [str(e)]
    return failures


# %%

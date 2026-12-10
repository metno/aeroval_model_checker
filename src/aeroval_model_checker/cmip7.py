# %%
"""Folder/bucket discovery and orchestration for checking CMIP7 files."""

from pathlib import Path, PurePath, PurePosixPath

import numpy as np
import pyaerocom as pya
import s3fs
import xarray as xr

from aeroval_model_checker.cmip7_checks import (
    FREQUENCIES,
    ZARR_SUFFIX,
    Cmip7Name,
    check_cmip7_dataset,
    is_cmip7_candidate,
    parse_cmip7_name,
)
from aeroval_model_checker.emep_checks import get_grid
from aeroval_model_checker.remote import (
    S3_SCHEME,
    RemoteSource,
    allow_tenant_bucket_names,
    open_store,
    s3_environment,
)
from aeroval_model_checker.utils import suppress_logging

try:
    from pyaerocom.io.cmip7.model_variables import cmip7_variables
    from pyaerocom.io.cmip7.reader import ReadCmip7
except ImportError:  # older pyaerocom without the CMIP7 reader
    cmip7_variables = None
    ReadCmip7 = None


def pyaerocom_has_cmip7() -> bool:
    """Return True if the installed pyaerocom has ``ReadCmip7``."""
    return ReadCmip7 is not None


def sort_entries(
    entries: list[PurePath], location: str
) -> tuple[dict[PurePath, Cmip7Name], list[str], list[str]]:
    """Parse the names of the files/stores found in a folder or bucket.

    ``.nc`` files and ``.zarr`` stores that cannot be parsed are errors, other entries only warnings.

    Args:
        entries: Paths of the entries found.
        location: Folder or bucket (for messages).

    Returns:
        Tuple (parsed names by path, warnings, errors).
    """
    parsed: dict[PurePath, Cmip7Name] = {}
    warnings: list[str] = []
    errors: list[str] = []
    for entry in entries:
        if not is_cmip7_candidate(entry.name):
            warnings.append(f"Ignoring {entry.name}: not a .nc file or .zarr store")
            continue
        name, name_errors = parse_cmip7_name(entry.name)
        errors += name_errors
        if name is not None:
            parsed[entry] = name
    if not parsed and not errors:
        errors.append(f"No CMIP7 files found in {location}")
    return parsed, warnings, errors


def find_cmip7_files(
    model_dir: Path,
) -> tuple[dict[PurePath, Cmip7Name], list[str], list[str]]:
    """Find the CMIP7 ``.nc`` files and ``.zarr`` stores directly in ``model_dir``.

    Args:
        model_dir: Folder with the files.

    Returns:
        Tuple (parsed names by path, warnings, errors).
    """
    if not model_dir.is_dir():
        return {}, [], [f"{model_dir} is not a directory"]
    entries: list[PurePath] = sorted(model_dir.iterdir())
    return sort_entries(entries, str(model_dir))


def find_cmip7_stores(
    fs: s3fs.S3FileSystem, remote: RemoteSource
) -> tuple[dict[PurePath, Cmip7Name], list[str], list[str]]:
    """Find the CMIP7 Zarr stores in a bucket/prefix (``.nc`` files are not read from buckets).

    Args:
        fs: Filesystem from ``get_filesystem``.
        remote: The bucket/prefix to search.

    Returns:
        Tuple (parsed names by path, warnings, errors).
    """
    entries: list[PurePath] = [
        PurePosixPath(e) for e in sorted(fs.ls(remote.root, detail=False))
    ]
    parsed, warnings, errors = sort_entries(
        [e for e in entries if e.name.endswith(ZARR_SUFFIX)], remote.display
    )
    warnings += [
        f"Ignoring {e.name}: only .zarr stores are checked in buckets"
        for e in entries
        if not e.name.endswith(ZARR_SUFFIX)
    ]
    return parsed, warnings, errors


def open_cmip7_file(path: PurePath, fs: s3fs.S3FileSystem | None = None) -> xr.Dataset:
    """Lazily open a CMIP7 file or store with the time decoded as cftime.

    Args:
        path: Path of the file or store.
        fs: Bucket filesystem; if given, ``path`` is a Zarr store in that bucket.

    Returns:
        The opened dataset.
    """
    if fs is not None:
        return open_store(fs, str(path))
    if path.name.endswith(ZARR_SUFFIX):
        try:
            return xr.open_zarr(str(path), decode_timedelta=True, use_cftime=True)
        except Exception:  # noqa: BLE001 - e.g. no consolidated metadata, retry plainly
            return xr.open_zarr(
                str(path), consolidated=False, decode_timedelta=True, use_cftime=True
            )
    return xr.open_dataset(path, decode_timedelta=True, use_cftime=True)


def check_cmip7_file(
    path: PurePath, name: Cmip7Name, fs: s3fs.S3FileSystem | None = None
) -> tuple[list[str], list[str], tuple[np.ndarray, np.ndarray] | None]:
    """Run all dataset checks on one CMIP7 file.

    Args:
        path: Path of the file or store.
        name: Its parsed name.
        fs: Bucket filesystem; if given, ``path`` is a Zarr store in that bucket.

    Returns:
        Tuple (errors, warnings, (lat, lon) grid or None).
    """
    try:
        data = open_cmip7_file(path, fs)
    except Exception as e:  # noqa: BLE001 - any open failure is a finding
        return [f"Could not open model file {path} due to {e!s}"], [], None
    with data:
        errors, warnings = check_cmip7_dataset(data, name)
        return errors, warnings, get_grid(data)


def mapped_variables() -> set[str] | None:
    """CMIP7 variable names that pyaerocom can read, or None if pyaerocom has no CMIP7 reader."""
    if cmip7_variables is None:
        return None
    return set(cmip7_variables().values())


@suppress_logging
def read_cmip7_variables(
    location: str,
    names: dict[PurePath, Cmip7Name],
    remote: RemoteSource | None = None,
    settings: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Try to read every supported variable of every simulation with pyaerocom's ``ReadCmip7``.

    Args:
        location: Folder with the files (ignored if ``remote`` is given).
        names: Parsed names by path.
        remote: If given, the bucket to read from.
        settings: Result of ``load_settings`` (credentials for a private bucket).

    Returns:
        Mapping from "simulation::aerocom variable (frequency)" to error messages; only failures.
    """
    assert ReadCmip7 is not None, "check pyaerocom_has_cmip7() first"
    if remote is None:
        return _read_cmip7_variables(location, names, None)
    with s3_environment(remote, settings or {}):
        return _read_cmip7_variables(f"{S3_SCHEME}{remote.root}", names, remote)


def _read_cmip7_variables(
    data_dir: str, names: dict[PurePath, Cmip7Name], remote: RemoteSource | None
) -> dict[str, list[str]]:
    """Read the variables with one reader per simulation."""
    assert ReadCmip7 is not None
    if remote is not None and ":" in remote.root.split("/")[0]:
        allow_tenant_bucket_names()
    failures: dict[str, list[str]] = {}
    for simulation in sorted({n.simulation for n in names.values()}):
        source_id, experiment_id, variant_label = simulation[:3]
        label = "_".join(simulation)
        try:
            reader = ReadCmip7(
                data_id=source_id,
                data_dir=data_dir,
                is_bucket=remote is not None,
                bucket_is_public=remote is not None and remote.anonymous,
                source_id=source_id,
                experiment_id=experiment_id,
                variant_label=variant_label,
            )
        except Exception as e:  # noqa: BLE001 - reader init failure is a finding
            failures[label] = [f"Failed to initialize pyaerocom ReadCmip7: {e!s}"]
            continue
        streams = {
            (n.variable, n.frequency)
            for n in names.values()
            if n.simulation == simulation
        }
        for aerocom_name, cmip7_name in reader.var_map.items():
            if aerocom_name not in pya.const.VARS:
                continue
            for _, frequency in sorted(s for s in streams if s[0] == cmip7_name):
                ts_type = FREQUENCIES[frequency]
                try:
                    reader.read_var(aerocom_name, ts_type=ts_type)
                except Exception as e:  # noqa: BLE001 - any read failure is a finding
                    failures[f"{label}::{aerocom_name} ({ts_type})"] = [str(e)]
    return failures


# %%

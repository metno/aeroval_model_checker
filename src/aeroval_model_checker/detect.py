# %%
"""Guess whether a source holds aerocom3 files, EMEP MSC-W output or CMIP7 files, from the file names only."""

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

import s3fs

from aeroval_model_checker.cmip7_checks import FILENAME_PATTERN as CMIP7_PATTERN
from aeroval_model_checker.emep_checks import (
    FILE_PATTERN,
    FLAT_ZARR_PATTERN,
    YEAR_PATTERN,
    ZARR_FILE_PATTERN,
)
from aeroval_model_checker.remote import RemoteSource

AEROCOM_PREFIX = "aerocom3_"
ZARR_SUFFIX = ".zarr"


def classify_names(names: Iterable[str]) -> set[str]:
    """Return which checkers the file names point to.

    Names starting with ``aerocom3_`` are aerocom3 files (also when they look like flat EMEP
    stores). Names like ``Base_day.nc``, ``Base_day.zarr`` or ``<model>_<year>_<freq>.zarr``
    are EMEP files. Names like ``<var>_<branding>_<freq>_..._<start>-<end>.nc|.zarr`` are CMIP7 files.

    Args:
        names: File/store names (not full paths).

    Returns:
        Subset of {"aerocom", "emep", "cmip7"}.
    """
    kinds: set[str] = set()
    for name in names:
        if name.startswith(AEROCOM_PREFIX):
            kinds.add("aerocom")
        elif CMIP7_PATTERN.match(name):
            kinds.add("cmip7")
        elif any(
            p.match(name) for p in (FILE_PATTERN, ZARR_FILE_PATTERN, FLAT_ZARR_PATTERN)
        ):
            kinds.add("emep")
    return kinds


def is_year_folder(name: str) -> bool:
    """Return True for a name that can be an EMEP year folder (has a year, is not a Zarr store)."""
    return re.match(YEAR_PATTERN, name) is not None and not name.endswith(ZARR_SUFFIX)


def collect_local_names(path: Path) -> list[str]:
    """Collect the names in a local file, folder and (one level down) its year folders.

    Args:
        path: A file or a folder.

    Returns:
        The names found; empty if the path does not exist.
    """
    if path.is_file():
        return [path.name]
    if not path.is_dir():
        return []
    names: list[str] = []
    for entry in path.iterdir():
        names.append(entry.name)
        if entry.is_dir() and is_year_folder(entry.name):
            names += [child.name for child in entry.iterdir()]
    return names


def collect_remote_names(fs: s3fs.S3FileSystem, remote: RemoteSource) -> list[str]:
    """Collect the names in a bucket/prefix and (one level down) its year folders.

    Args:
        fs: Filesystem from ``get_filesystem``.
        remote: The bucket/prefix, or a single ``.zarr`` store.

    Returns:
        The names found.
    """
    root = remote.root.rstrip("/")
    if root.endswith(ZARR_SUFFIX):
        return [PurePosixPath(root).name]
    names: list[str] = []
    for entry in fs.ls(root, detail=False):
        name = PurePosixPath(entry).name
        names.append(name)
        if is_year_folder(name):
            names += [PurePosixPath(c).name for c in fs.ls(entry, detail=False)]
    return names


# %%

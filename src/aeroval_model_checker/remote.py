# %%
"""Access to model data in S3 / Ceph RGW buckets (Zarr stores), for the aerocom command.

Two kinds of sources are supported:

- ``s3://bucket[/prefix]``: credentials (and optionally the bucket name) are taken from a
  ``.env`` file or the environment, see ``.env.example``. Secrets are never logged.
- ``https://host/bucket[/prefix]``: a public (anonymous) RGW bucket, no credentials needed.
"""

import atexit
import contextlib
import inspect
import logging
import os
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.parse import urlparse

import pyaerocom as pya
import s3fs
import xarray as xr
from botocore import handlers
from dotenv import dotenv_values
from pyaerocom.io.mscw_ctm.reader import ReadMscwCtm

from aeroval_model_checker.utils import check_opened_dataset

ENV_FILE = Path(".env")
ENV_ACCESS_KEY = "AWS_ACCESS_KEY_ID"
ENV_SECRET_KEY = "AWS_SECRET_ACCESS_KEY"
ENV_ENDPOINT = "AWS_ENDPOINT_URL"
ENV_REGION = "AWS_DEFAULT_REGION"
ENV_BUCKET = "S3_BUCKET"
S3_SCHEME = "s3://"
HTTP_SCHEMES = ("http://", "https://")
ZARR_SUFFIX = ".zarr"


class RemoteSource(NamedTuple):
    """A bucket (and optional prefix) to check, plus how to connect to it."""

    root: str  # "bucket/prefix", as understood by s3fs
    storage_options: dict[str, object]
    anonymous: bool
    endpoint_url: str | None
    display: str  # safe to print and log: never contains secrets


def is_remote(source: str) -> bool:
    """Return True if ``source`` is an S3 or HTTP(S) bucket URL instead of a local path."""
    return source.startswith((S3_SCHEME, *HTTP_SCHEMES))


def load_settings(env_file: Path = ENV_FILE) -> dict[str, str]:
    """Read settings from ``env_file``, with real environment variables taking precedence.

    Args:
        env_file: Path of the ``.env`` file; a missing file is fine.

    Returns:
        Mapping of setting name to value (only non-empty values).
    """
    settings = {k: v for k, v in dotenv_values(env_file).items() if v}
    settings.update(
        {k: v for k, v in os.environ.items() if k.startswith(("AWS_", "S3_")) and v}
    )
    return settings


def parse_remote_source(source: str, settings: dict[str, str]) -> RemoteSource:
    """Turn a bucket URL into connection settings.

    Args:
        source: ``s3://bucket[/prefix]`` (``s3://`` alone uses ``S3_BUCKET`` from the settings)
            or ``http(s)://host/bucket[/prefix]`` for a public RGW bucket.
        settings: Result of ``load_settings``.

    Returns:
        The parsed source.

    Raises:
        ValueError: If the URL is incomplete or credentials are missing for a private bucket.
    """
    if source.startswith(HTTP_SCHEMES):
        parsed = urlparse(source)
        root = parsed.path.strip("/")
        if not parsed.netloc or not root:
            raise ValueError(f"Expected https://host/bucket[/prefix], got {source}")
        endpoint = f"{parsed.scheme}://{parsed.netloc}"
        return RemoteSource(
            root, {"anon": True, "endpoint_url": endpoint}, True, endpoint, source
        )

    root = source.removeprefix(S3_SCHEME).strip("/") or settings.get(ENV_BUCKET, "")
    if not root:
        raise ValueError(
            f"No bucket in {source!r}: give s3://bucket[/prefix] or set {ENV_BUCKET} in .env"
        )
    missing = [k for k in (ENV_ACCESS_KEY, ENV_SECRET_KEY) if k not in settings]
    if missing:
        raise ValueError(
            f"Missing {' and '.join(missing)}: set them in {ENV_FILE} or the environment"
        )
    options: dict[str, object] = {
        "key": settings[ENV_ACCESS_KEY],
        "secret": settings[ENV_SECRET_KEY],
    }
    s3_endpoint = settings.get(ENV_ENDPOINT)
    if s3_endpoint and not s3_endpoint.startswith(HTTP_SCHEMES):
        raise ValueError(
            f"{ENV_ENDPOINT} must be an http(s) URL such as https://rgw.example.org, got {s3_endpoint!r}. "
            f"Remove it for AWS S3 (the bucket goes in the command argument, not in {ENV_ENDPOINT})"
        )
    if s3_endpoint:
        options["endpoint_url"] = s3_endpoint
    if ENV_REGION in settings:
        options["client_kwargs"] = {"region_name": settings[ENV_REGION]}
    return RemoteSource(root, options, False, s3_endpoint, f"{S3_SCHEME}{root}")


def allow_tenant_bucket_names() -> None:
    """Make botocore accept Ceph RGW ``tenant:bucket`` names (it only allows AWS-style names).

    Removes botocore's client-side bucket name validation process-wide; the server still
    validates names, so wrong names are rejected there.
    """
    handlers.BUILTIN_HANDLERS[:] = [
        h
        for h in handlers.BUILTIN_HANDLERS
        if getattr(h[1], "__name__", "") != "validate_bucket_name"
    ]


def get_filesystem(remote: RemoteSource) -> s3fs.S3FileSystem:
    """Create the s3fs filesystem for ``remote`` (no network access yet)."""
    if ":" in remote.root.split("/")[0]:
        allow_tenant_bucket_names()
    fs = s3fs.S3FileSystem(**remote.storage_options)
    # unclosed aiohttp sessions are reported by __del__ at shutdown, when pyaerocom's log filter is already broken
    atexit.register(logging.disable, logging.CRITICAL)
    return fs


def list_stores(
    fs: s3fs.S3FileSystem, remote: RemoteSource
) -> tuple[list[str], list[str]]:
    """List the top-level entries under the bucket/prefix (one request, not one per chunk).

    Args:
        fs: Filesystem from ``get_filesystem``.
        remote: The source to list.

    Returns:
        Tuple (paths of ``.zarr`` stores, warnings about ignored entries). If the source itself
        is a single ``.zarr`` store, it is the only store.
    """
    if remote.root.rstrip("/").endswith(ZARR_SUFFIX):
        return [remote.root.rstrip("/")], []
    entries = sorted(fs.ls(remote.root, detail=False))
    stores = [e for e in entries if e.endswith(ZARR_SUFFIX)]
    warnings = [
        f"Ignoring {PurePosixPath(e).name}: remote checks only support {ZARR_SUFFIX} stores"
        for e in entries
        if e not in stores
    ]
    return stores, warnings


def open_store(fs: s3fs.S3FileSystem, store: str) -> xr.Dataset:
    """Lazily open a Zarr store (metadata only), trying without consolidated metadata as a fallback."""
    mapper = fs.get_mapper(store)
    try:
        return xr.open_zarr(mapper, decode_timedelta=True, use_cftime=True)
    except Exception:  # noqa: BLE001 - e.g. no consolidated metadata, retry plainly
        return xr.open_zarr(
            mapper, consolidated=False, decode_timedelta=True, use_cftime=True
        )


def check_store(fs: s3fs.S3FileSystem, store: str, strict: bool) -> list[str]:
    """Run all xarray checks on one remote Zarr store.

    Args:
        fs: Filesystem from ``get_filesystem``.
        store: s3fs path of the store, e.g. ``bucket/aerocom3_MODEL_VAR_Surface_2019_daily.zarr``.
        strict: Passed on to the dataset checks.

    Returns:
        List of error messages (empty if all checks passed).
    """
    try:
        data = open_store(fs, store)
    except Exception as exc:  # noqa: BLE001 - network, permission and format errors alike
        return [f"Could not open store {store}: {type(exc).__name__}: {str(exc)[:300]}"]
    with data:
        return check_opened_dataset(data, PurePosixPath(store), strict)


def pyaerocom_supports_buckets(mscw: bool = False) -> bool:
    """Return True if the installed pyaerocom reader has the ``is_bucket`` option.

    Args:
        mscw: Check ``ReadMscwCtm`` (EMEP) instead of ``ReadGridded``.
    """
    reader_class = ReadMscwCtm if mscw else pya.io.ReadGridded
    return "is_bucket" in inspect.signature(reader_class.__init__).parameters


@contextlib.contextmanager
def s3_environment(remote: RemoteSource, settings: dict[str, str]) -> Iterator[None]:
    """Temporarily export the connection settings, as pyaerocom's reader only uses the default AWS lookup.

    Args:
        remote: The source to connect to.
        settings: Result of ``load_settings``.

    Yields:
        Nothing; the environment is restored on exit.
    """
    wanted = {
        k: v
        for k, v in settings.items()
        if k in (ENV_ACCESS_KEY, ENV_SECRET_KEY, ENV_REGION)
    }
    if remote.endpoint_url:
        wanted[ENV_ENDPOINT] = remote.endpoint_url
    old = {k: os.environ.get(k) for k in wanted}
    os.environ.update(wanted)
    try:
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def init_remote_reader(
    remote: RemoteSource, model: str, mscw: bool = False
) -> tuple[pya.io.ReadGridded | ReadMscwCtm | None, str]:
    """Initialise a pyaerocom ``ReadGridded`` on the bucket for one model.

    Args:
        remote: The source to read from.
        model: Model name (data_id) in the file names.
        mscw: Create a ``ReadMscwCtm`` (EMEP) instead of a ``ReadGridded``.

    Returns:
        Tuple (reader or None, error message).
    """
    if ":" in remote.root.split("/")[0]:
        allow_tenant_bucket_names()
    try:
        reader_class = ReadMscwCtm if mscw else pya.io.ReadGridded
        reader = reader_class(
            data_id=model,
            data_dir=f"{S3_SCHEME}{remote.root}",
            is_bucket=True,
            bucket_is_public=remote.anonymous,
        )
    except Exception as exc:  # noqa: BLE001 - report any reader failure
        return None, f"{type(exc).__name__}: {str(exc)[:300]}"
    return reader, ""


# %%

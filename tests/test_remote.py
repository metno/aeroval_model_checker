# %%
"""Tests for bucket access: URL parsing, store listing and checks (local filesystem stands in for S3)."""

from pathlib import Path

import fsspec
import numpy as np
import pandas as pd
import pytest
import xarray as xr

from aeroval_model_checker.remote import (
    RemoteSource,
    allow_tenant_bucket_names,
    check_store,
    is_remote,
    list_stores,
    parse_remote_source,
)

NAME = "aerocom3_TEST_concpm10_Surface_2019_monthly.zarr"


def write_store(path: Path, n_time: int = 12) -> None:
    """Write a small valid monthly zarr store."""
    time = pd.date_range("2019-01-01", periods=n_time, freq="MS")
    lat = xr.DataArray(
        np.arange(-10.0, 10.0, 5.0), dims="lat", attrs={"standard_name": "latitude"}
    )
    lon = xr.DataArray(
        np.arange(0.0, 20.0, 5.0), dims="lon", attrs={"long_name": "longitude"}
    )
    var = xr.DataArray(
        np.zeros((n_time, 4, 4), dtype="float32"),
        coords={"time": time, "lat": lat, "lon": lon},
        dims=("time", "lat", "lon"),
        attrs={"units": "ug m-3"},
    )
    var.to_dataset(name="concpm10").to_zarr(path)


def test_is_remote() -> None:
    assert is_remote("s3://bucket/x") and is_remote("https://rgw.met.no/b")
    assert not is_remote("/lustre/data")


def test_parse_public_rgw_needs_no_credentials() -> None:
    remote = parse_remote_source("https://rgw.met.no/tenant:bucket/pre", {})
    assert remote.root == "tenant:bucket/pre" and remote.anonymous
    assert remote.storage_options["endpoint_url"] == "https://rgw.met.no"


def test_parse_s3_credentials_and_bucket_from_settings() -> None:
    settings = {
        "AWS_ACCESS_KEY_ID": "id",
        "AWS_SECRET_ACCESS_KEY": "secret",
        "S3_BUCKET": "mybucket",
    }
    remote = parse_remote_source("s3://", settings)
    assert remote.root == "mybucket" and not remote.anonymous
    assert "secret" not in remote.display
    with pytest.raises(ValueError, match="http"):
        parse_remote_source("s3://b", {**settings, "AWS_ENDPOINT_URL": "s3://b"})
    with pytest.raises(ValueError, match="AWS_ACCESS_KEY_ID"):
        parse_remote_source("s3://b", {})
    with pytest.raises(ValueError, match="bucket"):
        parse_remote_source(
            "s3://", {"AWS_ACCESS_KEY_ID": "i", "AWS_SECRET_ACCESS_KEY": "s"}
        )


def test_list_and_check_stores(tmp_path: Path) -> None:
    write_store(tmp_path / NAME)
    write_store(tmp_path / "aerocom3_TEST_concpm10_Surface_2019_daily.zarr", n_time=12)
    (tmp_path / "notes.txt").write_text("x")
    fs = fsspec.filesystem("file")
    remote = RemoteSource(str(tmp_path), {}, True, None, "test")
    stores, warnings = list_stores(fs, remote)
    assert len(stores) == 2 and len(warnings) == 1
    assert check_store(fs, str(tmp_path / NAME), strict=False) == []
    # 12 steps is wrong for a daily file
    assert check_store(
        fs,
        str(tmp_path / "aerocom3_TEST_concpm10_Surface_2019_daily.zarr"),
        strict=False,
    )


def test_single_store_as_source(tmp_path: Path) -> None:
    write_store(tmp_path / NAME)
    remote = RemoteSource(str(tmp_path / NAME), {}, True, None, "test")
    stores, warnings = list_stores(fsspec.filesystem("file"), remote)
    assert stores == [str(tmp_path / NAME)] and not warnings


def test_check_store_reports_unopenable(tmp_path: Path) -> None:
    errors = check_store(
        fsspec.filesystem("file"), str(tmp_path / "missing.zarr"), strict=False
    )
    assert errors and "Could not open" in errors[0]


def test_tenant_bucket_names_accepted() -> None:
    from botocore import handlers

    allow_tenant_bucket_names()
    assert all(
        getattr(h[1], "__name__", "") != "validate_bucket_name"
        for h in handlers.BUILTIN_HANDLERS
    )


# %%

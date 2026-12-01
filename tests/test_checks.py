# %%
"""Tests for the xarray-based aerocom3 checks, using small synthetic datasets."""

import numpy as np
import pandas as pd
import xarray as xr

from aeroval_model_checker.checks import (
    check_dim_order,
    check_lat_lon,
    check_no_level_dim,
    check_timesteps,
    check_units_attr,
)


def make_dataset(n_time: int = 12, year: int = 2019, freq: str = "MS") -> xr.Dataset:
    """Build a valid single-level monthly dataset."""
    time = pd.date_range(f"{year}-01-01", periods=n_time, freq=freq)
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
    return var.to_dataset(name="concpm25")


def test_valid_dataset_passes() -> None:
    data = make_dataset()
    assert check_no_level_dim(data) == []
    assert check_timesteps(data, 2019, "monthly") == []
    assert check_lat_lon(data) == []
    assert check_dim_order(data, "concpm25") == []
    assert check_units_attr(data, "concpm25") == []


def test_level_dimension_rejected_even_with_size_one() -> None:
    data = make_dataset().expand_dims(lev=[1.0]).transpose("time", "lev", "lat", "lon")
    assert check_no_level_dim(data)


def test_timesteps_exact_count_and_year() -> None:
    assert check_timesteps(make_dataset(n_time=11), 2019, "monthly")
    assert check_timesteps(make_dataset(n_time=13), 2019, "monthly")
    assert check_timesteps(make_dataset(), 2020, "monthly")
    # leap year: 366 daily steps expected
    assert check_timesteps(make_dataset(366, 2020, "D"), 2020, "daily") == []
    assert check_timesteps(make_dataset(365, 2020, "D"), 2020, "daily")
    assert check_timesteps(make_dataset(366, 2019, "D"), 2019, "daily")
    assert check_timesteps(make_dataset(365, 2019, "D"), 2019, "daily") == []


def test_lat_lon_problems_detected() -> None:
    data = make_dataset()
    assert check_lat_lon(data.assign_coords(lat=[0.0, 5.0, 3.0, 10.0]))  # not monotonic
    assert check_lat_lon(
        data.assign_coords(lat=[0.0, 30.0, 60.0, 95.0])
    )  # out of range
    assert check_lat_lon(data.drop_vars("lon"))  # missing


def test_dim_order_and_units() -> None:
    data = make_dataset()
    assert check_dim_order(data.transpose("lat", "lon", "time"), "concpm25")
    data["concpm25"].attrs.pop("units")
    assert check_units_attr(data, "concpm25")


# %%


def test_filename_without_frequency_fails() -> None:
    from aeroval_model_checker.utils import filename_checker

    meta, error = filename_checker(
        "aerocom3_MONARCH-cam-chem_concpm25_Surface_2019", False
    )
    assert meta is None and error
    meta, error = filename_checker(
        "aerocom3_MONARCH-cam-chem_concpm25_Surface_2019_daily", False
    )
    assert meta is not None and error == ""


def test_aerocom_cli_checks_all_files_and_reports_every_failure(tmp_path) -> None:
    from typer.testing import CliRunner

    from aeroval_model_checker.main import app

    good = make_dataset(365, 2019, "D").rename({"concpm25": "concfoo"})
    good["concfoo"].attrs["units"] = "ug m-3"
    good.to_netcdf(tmp_path / "aerocom3_MODEL_concfoo_Surface_2019_daily.nc")
    good.to_netcdf(tmp_path / "aerocom3_MODEL_concfoo_Surface_2019.nc")  # no frequency
    short = good.isel(time=slice(0, 300))
    short.to_netcdf(
        tmp_path / "aerocom3_MODEL_concbar_Surface_2019_daily.nc"
    )  # wrong var name and steps
    result = CliRunner().invoke(
        app, ["aerocom", str(tmp_path), "-f", "--report-dir", str(tmp_path / "rep")]
    )
    assert result.exit_code == 1, result.output
    assert "Traceback" not in result.output
    assert "aerocom3_MODEL_concfoo_Surface_2019.nc: File name is wrong" in result.output
    assert (
        "concbar_Surface_2019_daily.nc: Incorrect number of timesteps" in result.output
    )
    assert "Found 3 files" not in result.output  # only failures are printed


def test_aerocom_cli_single_file(tmp_path) -> None:
    from typer.testing import CliRunner

    from aeroval_model_checker.main import app

    good = make_dataset(365, 2019, "D").rename({"concpm25": "concfoo"})
    good["concfoo"].attrs["units"] = "ug m-3"
    bad = tmp_path / "aerocom3_MODEL_concfoo_Surface_2019_daily.nc"
    good.isel(time=slice(0, 300)).to_netcdf(bad)
    other = tmp_path / "aerocom3_MODEL_concbar_Surface_2019.nc"  # must be ignored
    good.to_netcdf(other)
    result = CliRunner().invoke(
        app, ["aerocom", str(bad), "--report-dir", str(tmp_path / "rep")]
    )
    assert result.exit_code == 1, result.output
    assert "Traceback" not in result.output
    assert "Incorrect number of timesteps" in result.output
    assert "concbar" not in result.output
    result = CliRunner().invoke(app, ["aerocom", str(tmp_path / "missing.nc")])
    assert result.exit_code == 1 and "Traceback" not in result.output


# %%

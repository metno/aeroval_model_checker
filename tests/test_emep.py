# %%
"""Tests for the EMEP checks on small synthetic EMEP-like trees."""

from pathlib import Path

import fsspec
import numpy as np
import pandas as pd
import xarray as xr
from typer.testing import CliRunner

from aeroval_model_checker.emep import (
    check_emep_file,
    find_emep_files,
    find_emep_stores,
)
from aeroval_model_checker.emep_checks import (
    check_emep_timesteps,
    check_same_grid,
    freq_code_from_filename,
    max_timesteps,
)
from aeroval_model_checker.main import app
from aeroval_model_checker.remote import RemoteSource

VAR = "SURF_ug_PM25_rh50"


def write_emep_file(
    folder: Path,
    name: str = "Base_month.nc",
    n_time: int = 12,
    units: str | None = "ug/m3",
) -> Path:
    """Write a tiny EMEP-like file with one variable (time, lat, lon)."""
    folder.mkdir(parents=True, exist_ok=True)
    time = pd.date_range("2019-01-01", periods=n_time, freq="MS") + pd.Timedelta(
        days=14
    )
    attrs = {} if units is None else {"units": units}
    var = xr.DataArray(
        np.ones((n_time, 3, 4), dtype="float32"),
        coords={"time": time, "lat": [50.0, 51.0, 52.0], "lon": [0.0, 1.0, 2.0, 3.0]},
        dims=("time", "lat", "lon"),
        attrs=attrs,
    )
    ds = var.to_dataset(name=VAR)
    ds["time"].attrs = {"long_name": "time at middle of period"}
    path = folder / name
    ds.to_netcdf(path, encoding={"time": {"units": "days since 1900-1-1 0:0:0"}})
    return path


def test_valid_file_passes(tmp_path: Path) -> None:
    errors, warnings, variables, grid = check_emep_file(
        write_emep_file(tmp_path / "2019")
    )
    assert errors == []
    assert warnings == []
    assert variables == [VAR]
    assert grid is not None


def test_fewer_timesteps_only_warns(tmp_path: Path) -> None:
    errors, warnings, _, _ = check_emep_file(
        write_emep_file(tmp_path / "2019", n_time=11)
    )
    assert errors == []
    assert any("Fewer timesteps" in w for w in warnings)


def test_too_many_timesteps_or_wrong_year_is_error(tmp_path: Path) -> None:
    errors, _, _, _ = check_emep_file(write_emep_file(tmp_path / "2019", n_time=13))
    assert any("Too many timesteps" in e for e in errors)
    errors, _, _, _ = check_emep_file(
        write_emep_file(tmp_path / "2020")
    )  # data are from 2019
    assert any("expected only 2020" in e for e in errors)


def test_leap_year_daily_counts() -> None:
    assert max_timesteps("day", 2020) == 366
    assert max_timesteps("hour", 2020) == 8784
    assert max_timesteps("day", 2019) == 365
    assert max_timesteps("month", 2020) == 12


def test_next_year_start_stamp_allowed_with_big_warning() -> None:
    def dataset(start: str) -> xr.Dataset:
        time = xr.cftime_range(start, periods=8760, freq="h")
        return xr.Dataset(coords={"time": time})

    errors, warnings = check_emep_timesteps(dataset("2019-01-01 01:00"), "hour", 2019)
    assert errors == []
    assert any("BIG WARNING" in w for w in warnings)
    # shifted one more hour: stamp 2020-01-01 01:00 is not the boundary instant -> error
    errors, _ = check_emep_timesteps(dataset("2019-01-01 02:00"), "hour", 2019)
    assert any("expected only 2019" in e for e in errors)


def test_missing_units(tmp_path: Path) -> None:
    errors, _, _, _ = check_emep_file(write_emep_file(tmp_path / "2019", units=None))
    assert any("units" in e for e in errors)


def test_discovery_requires_year_subfolders(tmp_path: Path) -> None:
    write_emep_file(tmp_path)  # flat layout
    _, _, errors = find_emep_files(tmp_path)
    assert any("year subfolders" in e for e in errors)


def test_discovery_warns_on_extra_files(tmp_path: Path) -> None:
    write_emep_file(tmp_path / "2019")
    write_emep_file(tmp_path / "2019", name="Base_omoc.nc")
    files, warnings, errors = find_emep_files(tmp_path)
    assert errors == []
    assert [p.name for p in files[tmp_path / "2019"]] == ["Base_month.nc"]
    assert any("Base_omoc.nc" in w for w in warnings)


def test_different_grids_detected() -> None:
    lat = np.array([1.0, 2.0])
    grids = {"a.nc": (lat, lat), "b.nc": (lat + 1, lat)}
    assert check_same_grid(grids)
    assert check_same_grid({"a.nc": (lat, lat), "b.nc": (lat, lat)}) == []


def test_cli_end_to_end(tmp_path: Path) -> None:
    write_emep_file(tmp_path / "data" / "2019")
    runner = CliRunner()
    ok = runner.invoke(
        app, ["emep", str(tmp_path / "data"), "--report-dir", str(tmp_path / "rep")]
    )
    assert ok.exit_code == 0, ok.output
    short = write_emep_file(tmp_path / "short" / "2019", n_time=11)
    assert short.exists()
    warned = runner.invoke(
        app, ["emep", str(tmp_path / "short"), "--report-dir", str(tmp_path / "rep")]
    )
    assert warned.exit_code == 0, warned.output
    assert len(list((tmp_path / "rep").glob("*_report.json"))) == 1

    write_emep_file(tmp_path / "bad" / "2020")  # 2019 data in a 2020 folder
    bad = runner.invoke(
        app, ["emep", str(tmp_path / "bad"), "--report-dir", str(tmp_path / "rep")]
    )
    assert bad.exit_code == 1


def test_emep_bucket_stores(tmp_path: Path) -> None:
    """Zarr stores in year folders are found and checked; a local filesystem stands in for S3."""
    nc_file = write_emep_file(tmp_path / "src")
    with xr.open_dataset(nc_file) as ds:
        ds.to_zarr(tmp_path / "2019" / "Base_month.zarr", consolidated=False)
    (tmp_path / "2019" / "Base_week.zarr").mkdir()
    (tmp_path / "notes").mkdir()
    fs = fsspec.filesystem("file")
    remote = RemoteSource(str(tmp_path / "2019" / ".."), {}, True, None, "test")
    stores, warnings, errors = find_emep_stores(fs, remote)
    assert not errors and len(warnings) >= 1
    (store,) = [s for ss in stores.values() for s in ss if s.name == "Base_month.zarr"]
    file_errors, _, variables, grid = check_emep_file(store, fs)
    assert file_errors == [] and variables == [VAR] and grid is not None


# %%


def test_emep_flat_bucket_stores(tmp_path: Path) -> None:
    """Flat <model>_<year>_<ts_type>.zarr stores: year and frequency come from the name."""
    nc_file = write_emep_file(tmp_path / "src")
    with xr.open_dataset(nc_file) as ds:
        ds.to_zarr(tmp_path / "Holiday_plus_2019_monthly.zarr", consolidated=False)
    (tmp_path / "Holiday_2019.zarr").mkdir()
    fs = fsspec.filesystem("file")
    remote = RemoteSource(str(tmp_path), {}, True, None, "test")
    stores, warnings, errors = find_emep_stores(fs, remote)
    assert not errors and len(warnings) == 2  # Holiday_2019.zarr and the src folder
    ((_, files),) = stores.items()
    assert [f.name for f in files] == ["Holiday_plus_2019_monthly.zarr"]
    assert freq_code_from_filename(files[0].name) == "month"
    assert check_emep_file(files[0], fs)[0] == []


def test_emep_unlistable_bucket_exits_cleanly(tmp_path: Path, monkeypatch) -> None:
    """Missing credentials give a one-line error and exit code 1, not a traceback."""
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # no .env here
    result = CliRunner().invoke(
        app, ["emep", "s3://some-bucket", "--report-dir", str(tmp_path)]
    )
    assert result.exit_code == 1 and "Could not list" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)

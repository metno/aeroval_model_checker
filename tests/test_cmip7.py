# %%
"""Tests for the CMIP7 checks on small synthetic CMIP7-like files."""

from pathlib import Path

import fsspec
import numpy as np
import pandas as pd
import xarray as xr
from typer.testing import CliRunner

from aeroval_model_checker.api import check_cmip7_file_dataset
from aeroval_model_checker.cmip7 import (
    check_cmip7_file,
    find_cmip7_files,
    find_cmip7_stores,
)
from aeroval_model_checker.cmip7_checks import (
    check_cmip7_simulations,
    check_cmip7_streams,
    parse_cmip7_name,
)
from aeroval_model_checker.detect import classify_names
from aeroval_model_checker.main import app
from aeroval_model_checker.remote import RemoteSource

NAME = (
    "od550aer_tavg-u-hxy-u_mon_glb_g025_NorESM3-LM_historical_r1i1p1f1_{start}-{end}.nc"
)


def write_cmip7_file(
    folder: Path,
    start: int = 2010,
    end: int = 2010,
    freq: str = "mon",
    dims: tuple[str, ...] = ("time", "lat", "lon"),
    units: str | None = "1",
    variable: str = "od550aer",
    name: str | None = None,
) -> Path:
    """Write a tiny CMIP7-like file of monthly data covering ``start``-``end``."""
    folder.mkdir(parents=True, exist_ok=True)
    time = pd.date_range(f"{start}-01-01", f"{end}-12-31", freq="MS") + pd.Timedelta(
        days=14
    )
    coords: dict[str, object] = {
        "time": time,
        "lat": ("lat", [50.0, 51.0, 52.0], {"standard_name": "latitude"}),
        "lon": ("lon", [0.0, 1.0, 2.0, 3.0], {"standard_name": "longitude"}),
    }
    shape = [{"time": len(time), "lat": 3, "lon": 4, "lev": 2}[d] for d in dims]
    attrs = {} if units is None else {"units": units}
    var = xr.DataArray(
        np.ones(shape, dtype="float32"), coords=coords, dims=dims, attrs=attrs
    )
    path = folder / (
        name or NAME.format(start=f"{start}01", end=f"{end}12").replace("mon", freq)
    )
    var.to_dataset(name=variable).to_netcdf(path)
    return path


def check(path: Path):
    """Parse the name of ``path`` and check the file."""
    name, errors = parse_cmip7_name(path.name)
    assert name is not None and errors == []
    return check_cmip7_file(path, name)


def test_valid_file_passes(tmp_path: Path) -> None:
    errors, warnings, grid = check(write_cmip7_file(tmp_path, 2010, 2011))
    assert errors == [] and warnings == []
    assert grid is not None


def test_name_errors() -> None:
    assert parse_cmip7_name("a_b.nc")[0] is None
    for bad in (
        "od550aer_b_3hr_glb_g1_S_e_r1_2010-2010.nc",  # frequency
        "od550aer_b_mon_glb_g1_S_e_r1_20101-2010.nc",  # digits
        "od550aer_b_mon_glb_g1_S_e_r1_2011-2010.nc",  # reversed
    ):
        name, errors = parse_cmip7_name(bad)
        assert name is None and len(errors) == 1


def test_data_problems_are_errors(tmp_path: Path) -> None:
    errors, _, _ = check(
        write_cmip7_file(tmp_path / "a", dims=("time", "lev", "lat", "lon"))
    )
    assert any("no levels" in e for e in errors)
    errors, _, _ = check(write_cmip7_file(tmp_path / "b", units=None))
    assert any("'units'" in e for e in errors)
    errors, _, _ = check(write_cmip7_file(tmp_path / "c", variable="wetso4"))
    assert any("not found in the file" in e for e in errors)
    # monthly data in a file that claims daily frequency
    errors, _, _ = check(write_cmip7_file(tmp_path / "d", freq="day"))
    assert any("not spaced as day" in e for e in errors)
    # 2010 data in a file named 2011
    path = write_cmip7_file(tmp_path / "e", 2010, 2010)
    wrong = path.rename(path.with_name(NAME.format(start="2011", end="2011")))
    errors, _, _ = check(wrong)
    assert any("outside the time range" in e for e in errors)


def test_fewer_years_than_named_only_warns(tmp_path: Path) -> None:
    path = write_cmip7_file(tmp_path, 2010, 2010)
    named = path.rename(path.with_name(NAME.format(start="2010", end="2012")))
    errors, warnings, _ = check(named)
    assert errors == [] and any("2010-2010" in w for w in warnings)


def test_streams_and_simulations() -> None:
    def names(*files: str) -> dict:
        return {f: parse_cmip7_name(f)[0] for f in files}

    base = "od550aer_{b}_mon_glb_g025_{s}_historical_r1i1p1f1_{a}-{z}.nc"
    ok = names(
        base.format(b="x", s="S", a=2010, z=2012),
        base.format(b="x", s="S", a=2013, z=2014),
    )
    assert check_cmip7_streams(ok) == ({}, [])
    overlap = names(
        base.format(b="x", s="S", a=2010, z=2012),
        base.format(b="x", s="S", a=2012, z=2014),
    )
    assert any("(time range)" in k for k in check_cmip7_streams(overlap)[0])
    gap = names(
        base.format(b="x", s="S", a=2010, z=2011),
        base.format(b="x", s="S", a=2014, z=2014),
    )
    assert check_cmip7_streams(gap)[0] == {} and len(check_cmip7_streams(gap)[1]) == 1
    brands = names(
        base.format(b="x", s="S", a=2010, z=2010),
        base.format(b="y", s="S", a=2011, z=2011),
    )
    assert any("(branding)" in k for k in check_cmip7_streams(brands)[0])
    mixed = names(
        base.format(b="x", s="S", a=2010, z=2010),
        base.format(b="x", s="T", a=2010, z=2010),
    )
    assert len(check_cmip7_simulations(mixed)) == 1
    assert check_cmip7_simulations(ok) == []


def test_find_files_and_bucket_stores(tmp_path: Path) -> None:
    nc_file = write_cmip7_file(tmp_path / "src")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "notes.txt").write_text("x")
    (tmp_path / "data" / nc_file.name).symlink_to(nc_file)
    names, warnings, errors = find_cmip7_files(tmp_path / "data")
    assert len(names) == 1 and len(warnings) == 1 and errors == []
    (tmp_path / "data" / "broken_name.nc").write_text("x")
    assert find_cmip7_files(tmp_path / "data")[2]

    with xr.open_dataset(nc_file) as ds:
        ds.to_zarr(
            tmp_path / "bucket" / nc_file.name.replace(".nc", ".zarr"),
            consolidated=False,
        )
    (tmp_path / "bucket" / nc_file.name).write_text("x")
    fs = fsspec.filesystem("file")
    remote = RemoteSource(str(tmp_path / "bucket"), {}, True, None, "test")
    stores, warnings, errors = find_cmip7_stores(fs, remote)
    assert errors == [] and len(warnings) == 1
    ((store, name),) = stores.items()
    assert check_cmip7_file(store, name, fs)[0] == []


def test_api(tmp_path: Path) -> None:
    path = write_cmip7_file(tmp_path)
    with xr.open_dataset(path, use_cftime=True) as ds:
        fields, errors, _ = check_cmip7_file_dataset(ds, path.name)
        assert errors == [] and fields is not None and fields["variable"] == "od550aer"
        assert check_cmip7_file_dataset(ds, "bad.nc")[1]


def test_classify_cmip7_names() -> None:
    assert classify_names([NAME.format(start=2010, end=2011)]) == {"cmip7"}
    assert classify_names([NAME.format(start=2010, end=2011), "Base_day.nc"]) == {
        "cmip7",
        "emep",
    }


def test_cli_end_to_end(tmp_path: Path) -> None:
    write_cmip7_file(tmp_path / "data")
    runner = CliRunner()
    args = ["--skip-read", "--report-dir", str(tmp_path / "rep")]
    ok = runner.invoke(app, ["cmip7", str(tmp_path / "data"), *args])
    assert ok.exit_code == 0, ok.output
    auto = runner.invoke(app, ["auto", str(tmp_path / "data"), *args])
    assert "Detected cmip7" in auto.output and auto.exit_code == 0, auto.output
    write_cmip7_file(tmp_path / "bad", units=None)
    bad = runner.invoke(app, ["cmip7", str(tmp_path / "bad"), *args])
    assert bad.exit_code == 1


# %%

# %%
"""Tests for guessing the checker (aerocom or EMEP) from file names."""

from pathlib import Path

import fsspec
from typer.testing import CliRunner

from aeroval_model_checker.detect import (
    classify_names,
    collect_local_names,
    collect_remote_names,
)
from aeroval_model_checker.main import app
from aeroval_model_checker.remote import RemoteSource
from tests.test_emep import write_emep_file


def test_classify_names() -> None:
    assert classify_names(["aerocom3_EMEP_concpm10_Surface_2024_daily.zarr"]) == {
        "aerocom"
    }
    assert classify_names(["Base_day.nc", "notes.txt"]) == {"emep"}
    assert classify_names(["Holiday_2021_daily.zarr"]) == {"emep"}
    assert classify_names(["aerocom3_A_b_Surface_2020_daily.nc", "Base_day.nc"]) == {
        "aerocom",
        "emep",
    }
    assert classify_names(["readme.txt", "x.nc"]) == set()


def test_collect_names_looks_into_year_folders(tmp_path: Path) -> None:
    write_emep_file(tmp_path / "2019")
    assert {"2019", "Base_month.nc"} <= set(collect_local_names(tmp_path))
    assert collect_local_names(tmp_path / "2019" / "Base_month.nc") == ["Base_month.nc"]
    assert collect_local_names(tmp_path / "missing") == []


def test_collect_remote_names(tmp_path: Path) -> None:
    (tmp_path / "2019").mkdir()
    (tmp_path / "2019" / "Base_day.zarr").mkdir()
    (tmp_path / "aerocom3_A_b_Surface_2020_daily.zarr").mkdir()
    remote = RemoteSource(str(tmp_path), {}, True, None, "test")
    names = collect_remote_names(fsspec.filesystem("file"), remote)
    assert classify_names(names) == {"aerocom", "emep"}
    single = RemoteSource(
        str(tmp_path / "aerocom3_A_b_Surface_2020_daily.zarr"), {}, True, None, "t"
    )
    assert collect_remote_names(fsspec.filesystem("file"), single) == [
        "aerocom3_A_b_Surface_2020_daily.zarr"
    ]


def test_auto_command_picks_checker_and_refuses_unclear(tmp_path: Path) -> None:
    runner = CliRunner()
    write_emep_file(tmp_path / "emep" / "2019")
    emep_run = runner.invoke(
        app,
        [
            "auto",
            str(tmp_path / "emep"),
            "--skip-read",
            "--report-dir",
            str(tmp_path / "r"),
        ],
    )
    assert "Detected emep" in emep_run.output and emep_run.exit_code == 0
    (tmp_path / "empty").mkdir()
    unclear = runner.invoke(app, ["auto", str(tmp_path / "empty")])
    assert unclear.exit_code == 1 and "Could not decide" in unclear.output
    (tmp_path / "aero").mkdir()
    (tmp_path / "aero" / "aerocom3_A_b_Surface_2020_daily.nc").write_text("x")
    aero_run = runner.invoke(
        app, ["auto", str(tmp_path / "aero"), "--report-dir", str(tmp_path / "r")]
    )
    assert "Detected aerocom" in aero_run.output and aero_run.exit_code == 1


# %%

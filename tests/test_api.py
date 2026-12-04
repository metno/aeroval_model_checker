# %%
"""The Python interface checks filenames before inspecting dataset structure."""

import numpy as np
import xarray as xr
from aeroval_model_checker.api import check_dataset, check_emep_dataset


def test_check_dataset_reports_bad_name_without_crashing():
    """Malformed filenames return useful failures without indexing missing parts."""
    metadata, errors = check_dataset(xr.Dataset(), "../unexpected.nc")
    assert metadata is None
    assert errors


def test_check_dataset_validates_an_opened_zarr_equivalent():
    """Opened local and remote data follow identical AeroCom checks."""
    data = xr.Dataset(
        {"od550aer": (("time", "lat", "lon"), np.ones((12, 2, 2)))},
        coords={
            "time": xr.date_range("2024-01-01", periods=12, freq="MS", use_cftime=True),
            "lat": [-10, 10],
            "lon": [0, 20],
        },
    )
    data.od550aer.attrs["units"] = "1"
    data.lat.attrs["standard_name"] = "latitude"
    data.lon.attrs["standard_name"] = "longitude"
    metadata, errors = check_dataset(
        data, "aerocom3_TEST_od550aer_Column_2024_monthly.zarr"
    )
    assert not errors
    assert metadata["model"] == "TEST"
    _, errors = check_dataset(
        data.isel(time=slice(0, 11)), "aerocom3_TEST_od550aer_Column_2024_monthly.nc"
    )
    assert errors


def _emep_data(steps: int) -> xr.Dataset:
    """Build a small monthly EMEP-like dataset with one supported variable."""
    data = xr.Dataset(
        {"SURF_ug_PM10_rh50": (("time", "lat", "lon"), np.ones((steps, 2, 2)))},
        coords={
            "time": xr.date_range("2024-01-01", periods=steps, freq="MS", use_cftime=True),
            "lat": [-10, 10],
            "lon": [0, 20],
        },
    )
    data.SURF_ug_PM10_rh50.attrs["units"] = "ug m-3"
    return data


def test_check_emep_dataset_accepts_and_flags_like_the_cli():
    """The dataset-level EMEP check matches the file-level checks: warn on partial, fail on excess."""
    variables, errors, warnings = check_emep_dataset(_emep_data(12), 2024, "monthly")
    assert (variables, errors, warnings) == (["SURF_ug_PM10_rh50"], [], [])
    _, errors, warnings = check_emep_dataset(_emep_data(11), 2024, "monthly")
    assert not errors and warnings
    _, errors, _ = check_emep_dataset(_emep_data(13), 2024, "monthly")
    assert errors
    _, errors, _ = check_emep_dataset(_emep_data(12).isel(time=slice(0, 0)), 2024, "monthly")
    assert any("empty" in e for e in errors)


def test_check_emep_dataset_rejects_unsupported_frequency_and_variables():
    """Weekly data and files without pyaerocom-readable variables are errors."""
    _, errors, _ = check_emep_dataset(_emep_data(12), 2024, "weekly")
    assert errors
    data = _emep_data(12).rename({"SURF_ug_PM10_rh50": "unknown_var"})
    _, errors, _ = check_emep_dataset(data, 2024, "monthly")
    assert any("supported by pyaerocom" in e for e in errors)


# %%

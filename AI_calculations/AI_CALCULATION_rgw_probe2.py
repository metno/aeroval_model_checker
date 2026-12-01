# %%
"""Probe workarounds for the tenant:bucket name rejected by botocore."""

import time

import fsspec
import s3fs
import xarray as xr
from botocore.handlers import validate_bucket_name

ENDPOINT = "https://rgw.met.no"
BUCKET = "6f4fcddae54549dbbe12044fa1dfda7c:my-aeroval.cams2-83"


def probe_s3fs_unregistered() -> str:
    """Try s3fs with the bucket name validator removed."""
    fs = s3fs.S3FileSystem(anon=True, endpoint_url=ENDPOINT)
    fs.s3.meta.events.unregister("before-parameter-build.s3", validate_bucket_name)
    t0 = time.perf_counter()
    top = fs.ls(BUCKET, detail=False)
    print(f"s3fs ls: {len(top)} entries in {time.perf_counter() - t0:.2f}s: {top[:4]}")
    store = [t for t in top if t.endswith(".zarr")][0]
    t0 = time.perf_counter()
    data = xr.open_zarr(fs.get_mapper(store))
    print(f"s3fs open_zarr {time.perf_counter() - t0:.2f}s sizes={dict(data.sizes)}")
    return store


def probe_http() -> None:
    """Try plain https zarr access."""
    url = f"{ENDPOINT}/{BUCKET}/aerocom3_EMEP_concpm10_Surface_2024_daily.zarr"
    mapper = fsspec.get_mapper(url)
    t0 = time.perf_counter()
    data = xr.open_zarr(mapper, consolidated=False)
    print(f"http open_zarr {time.perf_counter() - t0:.2f}s sizes={dict(data.sizes)}")


def main() -> None:
    """Run both probes, report failures."""
    for probe in (probe_s3fs_unregistered, probe_http):
        try:
            probe()
        except Exception as exc:  # noqa: BLE001 - probe script
            print(f"{probe.__name__} FAILED: {type(exc).__name__}: {str(exc)[:300]}")


if __name__ == "__main__":
    main()

# %%

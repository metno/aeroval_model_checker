# %%
"""Probe the public RGW bucket: listing cost (find vs ls) and zarr opening."""

import time

import s3fs
import xarray as xr

ENDPOINT = "https://rgw.met.no"
BUCKET = "6f4fcddae54549dbbe12044fa1dfda7c:my-aeroval.cams2-83"


def main() -> None:
    """Time listing strategies and open one store."""
    fs = s3fs.S3FileSystem(anon=True, endpoint_url=ENDPOINT)
    t0 = time.perf_counter()
    found = fs.find(BUCKET)
    print(f"find: {len(found)} keys in {time.perf_counter() - t0:.2f}s")
    t0 = time.perf_counter()
    top = fs.ls(BUCKET, detail=False)
    print(f"ls: {len(top)} entries in {time.perf_counter() - t0:.2f}s")
    for entry in top:
        print(entry)
    store = [t for t in top if t.endswith(".zarr")][0]
    t0 = time.perf_counter()
    data = xr.open_zarr(fs.get_mapper(store))
    print(f"open_zarr {time.perf_counter() - t0:.2f}s")
    print(data)
    print(data.time.values[[0, -1]], data.sizes)


if __name__ == "__main__":
    main()

# %%

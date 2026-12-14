"""
Phase 2 / Step 2E helper (run with QGIS/OSGeo4W Python - needs GDAL). READ-ONLY on the raw DEMs.
argv: out.npz W S E N (WGS84 bounds).  Writes FABDEM and Copernicus GLO-30 windows (native 1" grid, +2 cells)
with geotransforms [x0, dx, y0, dy] of the window corner; NoData -> NaN (none expected; checked in 2B).
"""
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal

gdal.UseExceptions()
gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")
P = Path(__file__).resolve().parents[1]
FILES = {"fabdem": P / "data/raw/dem/fabdem_v1-2/2026-12-13/N32E035_FABDEM_V1-2.tif",
         "copernicus": P / "data/raw/dem/copernicus_glo30/2026-12-13/Copernicus_DSM_COG_10_N32_00_E035_00_DEM.tif"}
out, W, S, E, N = sys.argv[1], *map(float, sys.argv[2:6])
arr = {}
for k, f in FILES.items():
    ds = gdal.Open(str(f))
    gt = ds.GetGeoTransform()
    b = ds.GetRasterBand(1)
    x0 = int(np.floor((W - gt[0]) / gt[1])) - 2
    x1 = int(np.ceil((E - gt[0]) / gt[1])) + 2
    y0 = int(np.floor((N - gt[3]) / gt[5])) - 2
    y1 = int(np.ceil((S - gt[3]) / gt[5])) + 2
    a = b.ReadAsArray(x0, y0, x1 - x0, y1 - y0).astype("float64")
    nd = b.GetNoDataValue()
    if nd is not None:
        a[a == nd] = np.nan
    arr[k] = a
    arr[k + "_gt"] = np.array([gt[0] + x0 * gt[1], gt[1], gt[3] + y0 * gt[5], gt[5]])
    arr[k + "_area_or_point"] = np.array([ds.GetMetadataItem("AREA_OR_POINT") or ""])
np.savez_compressed(out, **arr)
print("dem windows OK")

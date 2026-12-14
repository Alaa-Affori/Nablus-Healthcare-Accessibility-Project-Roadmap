"""
Phase 2 / Step 2B helper (run with QGIS Python - needs GDAL). READ-ONLY on raw rasters.
  argv[1] = output folder (staging).  Writes:
    pop_windows.npz      population grids cut to the study-area window (+1 cell), with geotransforms and NoData
    dem_audit.json       FABDEM / Copernicus GLO-30 metadata, coverage, extremes and FABDEM-COP differences
Called automatically by analysis/08_phase2_baseline_access.py.
"""
import json
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal, osr
from pyproj.transformer import TransformerGroup
import shapely
import pyogrio

gdal.UseExceptions()
gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")          # never write .aux.xml into raw folders
OUT = Path(sys.argv[1])
P = Path(__file__).resolve().parents[1]
R = P / "data/raw"
GPKG = P / "data/processed/nablus_health.gpkg"
POP = {
    "worldpop_2017": R / "population/worldpop_r2025a/2026-12-13/pse_pop_2017_CN_100m_R2025A_v1.tif",
    "worldpop_2020": R / "population/worldpop_r2025a/2026-12-13/pse_pop_2020_CN_100m_R2025A_v1.tif",
    "worldpop_2025": R / "population/worldpop_r2025a/2026-12-13/pse_pop_2025_CN_100m_R2025A_v1.tif",
    "worldpop_2026": R / "population/worldpop_r2025a/2026-12-13/pse_pop_2026_CN_100m_R2025A_v1.tif",
    "ghs_2020": "/vsizip/" + str(R / "population/ghs_pop_r2023a/2026-12-13/GHS_POP_E2020_GLOBE_R2023A_4326_3ss_V1_0_R6_C22.zip") + "/GHS_POP_E2020_GLOBE_R2023A_4326_3ss_V1_0_R6_C22.tif",
    "ghs_2025": "/vsizip/" + str(R / "population/ghs_pop_r2023a/2026-12-13/GHS_POP_E2025_GLOBE_R2023A_4326_3ss_V1_0_R6_C22.zip") + "/GHS_POP_E2025_GLOBE_R2023A_4326_3ss_V1_0_R6_C22.tif",
}
DEM = {"fabdem": R / "dem/fabdem_v1-2/2026-12-13/N32E035_FABDEM_V1-2.tif",
       "copernicus": R / "dem/copernicus_glo30/2026-12-13/Copernicus_DSM_COG_10_N32_00_E035_00_DEM.tif"}


def tr(src, dst):
    return [t for t in TransformerGroup(src, dst, always_xy=True).transformers if "Palestine 1923 to WGS 84 (1)" in t.description][0]


T28_4326, T4326_28 = tr("EPSG:28191", "EPSG:4326"), tr("EPSG:4326", "EPSG:28191")


def wgs_bounds(geom28, pad_m):
    g = shapely.transform(geom28.buffer(pad_m), lambda x, y: T28_4326.transform(x, y), interleaved=False)
    return g.bounds


def window(ds, W, S, E, N, extra=1):
    gt = ds.GetGeoTransform()
    x0 = int(np.floor((W - gt[0]) / gt[1])) - extra
    x1 = int(np.ceil((E - gt[0]) / gt[1])) + extra
    y0 = int(np.floor((N - gt[3]) / gt[5])) - extra
    y1 = int(np.ceil((S - gt[3]) / gt[5])) + extra
    return x0, y0, x1 - x0, y1 - y0


def main():
    sa = pyogrio.read_dataframe(GPKG, layer="study_area").geometry.union_all()
    ext = pyogrio.read_dataframe(GPKG, layer="network_extent").geometry.union_all()
    W, S, E, N = wgs_bounds(sa, 200)
    arrays = {}
    for k, f in POP.items():
        ds = gdal.Open(str(f)); b = ds.GetRasterBand(1); gt = ds.GetGeoTransform()
        x0, y0, nx_, ny_ = window(ds, W, S, E, N)
        a = b.ReadAsArray(x0, y0, nx_, ny_).astype("float64")
        nd = b.GetNoDataValue()
        arrays[k] = a
        arrays[k + "_gt"] = np.array([gt[0] + x0 * gt[1], gt[1], 0, gt[3] + y0 * gt[5], 0, gt[5]])
        arrays[k + "_nodata"] = np.array([np.nan if nd is None else nd])
        arrays[k + "_meta"] = np.array([json.dumps({"dtype": gdal.GetDataTypeName(b.DataType), "unit": b.GetUnitType(),
                                                     "desc": b.GetDescription(), "area_or_point": ds.GetMetadataItem("AREA_OR_POINT"),
                                                     "size": [ds.RasterXSize, ds.RasterYSize]})])
    np.savez_compressed(OUT / "pop_windows.npz", **arrays)

    # ---------------- DEM audit over the network extent (+300 m) -----------------------------------------------
    W, S, E, N = wgs_bounds(ext, 300)
    out, grids = {}, {}
    for k, f in DEM.items():
        ds = gdal.Open(str(f)); b = ds.GetRasterBand(1); gt = ds.GetGeoTransform()
        srs = osr.SpatialReference(wkt=ds.GetProjection())
        x0, y0, nx_, ny_ = window(ds, W, S, E, N, extra=2)
        a = b.ReadAsArray(x0, y0, nx_, ny_).astype("float64")
        nd = b.GetNoDataValue()
        valid = np.isfinite(a) & ((a != nd) if nd is not None else True)
        # pixel-centre coordinates (AREA_OR_POINT = Point -> geotransform origin is the pixel corner of a centred grid)
        cols, rows = np.meshgrid(np.arange(nx_), np.arange(ny_))
        lon = gt[0] + (x0 + cols + 0.5) * gt[1]
        lat = gt[3] + (y0 + rows + 0.5) * gt[5]
        X, Y = T4326_28.transform(lon, lat)
        inext = shapely.contains_xy(ext, X, Y); insa = shapely.contains_xy(sa, X, Y)
        av = np.where(valid & inext, a, np.nan)
        imin = np.nanargmin(av); imax = np.nanargmax(av)
        out[k] = {"file": str(f.relative_to(P)), "size": [ds.RasterXSize, ds.RasterYSize], "pixel_deg": [gt[1], gt[5]],
                  "pixel_m_at_32.2N": [round(abs(gt[1]) * 111320 * np.cos(np.radians(32.2)), 1), round(abs(gt[5]) * 110900, 1)],
                  "horizontal_crs": srs.GetAttrValue("GEOGCS"), "vertical_datum_in_file": srs.GetAttrValue("VERT_CS"),
                  "area_or_point": ds.GetMetadataItem("AREA_OR_POINT"), "nodata": nd, "dtype": gdal.GetDataTypeName(b.DataType),
                  "cells_in_extent": int(inext.sum()), "nodata_cells_in_extent": int((~valid & inext).sum()),
                  "min_in_extent": {"value": float(av.flat[imin]), "lon": float(lon.flat[imin]), "lat": float(lat.flat[imin]),
                                    "x": float(X.flat[imin]), "y": float(Y.flat[imin])},
                  "max_in_extent": {"value": float(av.flat[imax]), "lon": float(lon.flat[imax]), "lat": float(lat.flat[imax]),
                                    "x": float(X.flat[imax]), "y": float(Y.flat[imax])},
                  "min_in_study_area": float(np.nanmin(np.where(insa & valid, a, np.nan))),
                  "max_in_study_area": float(np.nanmax(np.where(insa & valid, a, np.nan)))}
        grids[k] = (a, valid, inext, insa, x0, y0, gt)
    fa, fv, inext, insa, fx0, fy0, fgt = grids["fabdem"]
    ca, cv, _, _, cx0, cy0, cgt = grids["copernicus"]
    same_grid = (fx0, fy0, fgt[:2], fgt[3:4]) == (cx0, cy0, cgt[:2], cgt[3:4]) and fa.shape == ca.shape
    d = np.where(fv & cv, fa - ca, np.nan)

    def st(mask):
        v = d[mask & np.isfinite(d)]
        return {"cells": int(v.size), "mean": float(v.mean()), "median": float(np.median(v)), "p05": float(np.percentile(v, 5)),
                "p95": float(np.percentile(v, 95)), "min": float(v.min()), "max": float(v.max()),
                "share_abs_gt_2m": float((np.abs(v) > 2).mean()), "share_abs_gt_5m": float((np.abs(v) > 5).mean())}
    out["fabdem_minus_copernicus"] = {"same_pixel_grid": bool(same_grid), "network_extent": st(inext),
                                      "study_area": st(insa), "extent_outside_study_area": st(inext & ~insa),
                                      "note": "FABDEM is derived from Copernicus GLO-30; agreement is NOT independent accuracy validation"}
    # elevation at the extreme location in both DEMs
    for k in ("fabdem", "copernicus"):
        for ext_k in ("min_in_extent", "max_in_extent"):
            lon_, lat_ = out[k][ext_k]["lon"], out[k][ext_k]["lat"]
            j = int((lon_ - fgt[0]) / fgt[1]) - fx0; i = int((lat_ - fgt[3]) / fgt[5]) - fy0
            out[k][ext_k]["fabdem_at_point"] = float(fa[i, j]); out[k][ext_k]["copernicus_at_point"] = float(ca[i, j])
    (OUT / "dem_audit.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("raster windows OK")


if __name__ == "__main__":
    main()

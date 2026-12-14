"""
Phase 4.1 - reproducible PCBS import + locality-code crosswalk (read-only on data/raw).

Input : data/raw/population/pcbs/2026-12-13/Nablus.xlsx  (PCBS "Projected Mid-Year Population for Nablus Governorate
        by Locality 2017-2021"; xlsx read with the standard library - no extra packages)
        data/raw/population/pcbs/2026-12-13/NablusE.html (same table, published rounded) - used as a cross-check
        data/processed/nablus_health.gpkg layer localities (LOCCODE = "11" + PCBS 6-digit code)
Output: data/processed/pcbs/pcbs_nablus_locality_population_2017_2021.csv   (all governorate localities)
        data/processed/pcbs/locality_crosswalk.csv                         (the 7 study localities)
        data/processed/pcbs/pcbs_import_report.json
Values: PCBS projections (mid-year, based on the 2017 census). The xlsx stores unrounded values; the published
        (HTML) table shows them rounded to whole persons. No year outside 2017-2021 is created (no extrapolation).
Run   : .venv\\Scripts\\python.exe analysis\\11_import_pcbs.py   (refuses to overwrite existing outputs)
"""
import hashlib
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import pyogrio

P = Path(__file__).resolve().parents[1]
RAW = P / "data/raw/population/pcbs/2026-12-13"
OUT = P / "data/processed/pcbs"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
YEARS = [2017, 2018, 2019, 2020, 2021]


def read_xlsx(path):
    with zipfile.ZipFile(path) as z:
        sst = [("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
               for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS)]
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    rows = []
    for r in sheet.find("m:sheetData", NS).findall("m:row", NS):
        cells = {}
        for c in r.findall("m:c", NS):
            col = re.match(r"[A-Z]+", c.get("r")).group()
            v = c.find("m:v", NS)
            if v is None:
                continue
            cells[col] = sst[int(v.text)] if c.get("t") == "s" else float(v.text)
        rows.append(cells)
    return rows, sst


def main():
    man = json.loads((RAW / "download_manifest.json").read_text(encoding="utf-8"))
    for f in ("Nablus.xlsx", "NablusE.html"):
        if hashlib.sha256((RAW / f).read_bytes()).hexdigest() != man["sha256"][f]:
            sys.exit(f"STOP: {f} differs from its download manifest")
    outs = [OUT / "pcbs_nablus_locality_population_2017_2021.csv", OUT / "locality_crosswalk.csv", OUT / "pcbs_import_report.json"]
    if any(o.exists() for o in outs):
        sys.exit("STOP: outputs exist - delete them deliberately before re-importing")
    rows, sst = read_xlsx(RAW / "Nablus.xlsx")
    hdr = next(r for r in rows if r.get("C") == 2017.0)
    if [hdr.get(c) for c in "CDEFG"] != [float(y) for y in YEARS]:
        sys.exit("STOP: unexpected year header")
    recs, nocode = [], []
    for r in rows:
        if isinstance(r.get("A"), str) and isinstance(r.get("C"), float):
            vals = [r.get(c) for c in "CDEFG"]
            if r.get("B") is None:      # governorate total and the PCBS residual row "Other Localities" (no code)
                nocode.append({"name_en": r["A"].strip(), **dict(zip(YEARS, vals))})
                continue
            recs.append({"pcbs_code": str(int(r["B"])), "name_en": r["A"].strip(), **{f"pop_{y}": v for y, v in zip(YEARS, vals)}})
    df = pd.DataFrame(recs)
    for y in YEARS:
        df[f"pop_{y}_published"] = df[f"pop_{y}"].round().astype(int)
    # cross-check with the published HTML table
    txt = re.sub(r"\s+", " ", re.sub(r"&nbsp;|&#160;", " ", re.sub(r"<[^>]+>", " ", (RAW / "NablusE.html").read_bytes().decode("utf-8", "replace"))))
    mism, found = [], 0
    for r in df.itertuples():
        m = re.search(r.pcbs_code + r" ((?:[\d,]+ ){5})", txt + " ")
        if not m:
            continue
        found += 1
        html = [int(v.replace(",", "")) for v in m.group(1).split()]
        if html != [getattr(r, f"pop_{y}_published") for y in YEARS]:
            mism.append(r.pcbs_code)
    df["loccode"] = "11" + df.pcbs_code
    df["value_type"] = "projection (PCBS mid-year projection based on the 2017 census)"
    df["source_url"] = man["files"][0]["url"]
    df["source_sha256"] = man["sha256"]["Nablus.xlsx"]
    loc = pyogrio.read_dataframe(P / "data/processed/nablus_health.gpkg", layer="localities", read_geometry=False)
    cw = loc[["LOCCODE", "NAMEEN", "NAMEAR"]].rename(columns={"LOCCODE": "loccode", "NAMEEN": "name_en_gpkg", "NAMEAR": "name_ar"})
    cw["pcbs_code"] = cw.loccode.str[2:]
    cw = cw.merge(df[["pcbs_code", "name_en"]].rename(columns={"name_en": "name_en_pcbs"}), on="pcbs_code", how="left")
    cw["camp"] = cw.name_en_gpkg.str.contains("Camp").astype(int)
    cw["rule"] = "loccode (8 digits, GPKG) = '11' + pcbs_code (6 digits, PCBS table)"
    cw["matched"] = cw.name_en_pcbs.notna().astype(int)
    if cw.matched.sum() != len(cw):
        sys.exit("STOP: crosswalk incomplete")
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(outs[0], index=False, encoding="utf-8-sig")
    cw.to_csv(outs[1], index=False, encoding="utf-8-sig")
    rep = {"localities_imported": len(df), "rows_without_code": nocode,
           "check_localities_plus_other_equals_governorate": {y: round(float(df[f"pop_{y}"].sum()) + nocode[1][y] - nocode[0][y], 6) for y in YEARS},
           "html_rows_found": found, "html_mismatches": mism, "study_localities_matched": int(cw.matched.sum()),
           "years_available": YEARS, "years_not_available": "2022-2026 not in the acquired table (not extrapolated)",
           "sheet_notes": [s for s in sst[60:] if s]}
    outs[2].write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("localities_imported", "html_rows_found", "html_mismatches", "study_localities_matched")}))
    print(cw.to_string())


if __name__ == "__main__":
    main()

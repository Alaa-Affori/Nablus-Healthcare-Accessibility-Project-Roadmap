"""
RAG step 1 - download the Nablus document collection WITHOUT modification.

Output: data/raw/documents/<DATE>/<file> + download_manifest.json (URL, HTTP headers, SHA-256, retrieval time).
The documents themselves are git-ignored (about 45 MB, and the copyright belongs to their publishers); the manifest is
committed. A teammate runs this script to get the same files: when the manifest already exists, every download is checked
against its SHA-256 and a file that changed at the source is reported instead of being accepted silently.
Files that already exist are never overwritten.

Run: .venv\\Scripts\\python.exe analysis\\14a_download_nablus_documents.py
"""
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import requests

P = Path(__file__).resolve().parents[1]
DATE = "2026-12-17"
OUT = P / "data/raw/documents" / DATE
MANIFEST = OUT / "download_manifest.json"
ARIJ = "http://vprofile.arij.org/nablus/pdfs/vprofile/"
DOCS = [
    {"doc_id": "nablus_municipality_plan_2023_2026", "file": "Nablus_Municipality_Local_Development_Plan_2023_2026_AR.pdf",
     "url": "https://www.nablus.org/images/%D8%A7%D9%84%D8%AE%D8%B7%D8%A9_%D8%A7%D9%84%D8%AA%D9%86%D9%85%D9%88%D9%8A%D8%A9_%D8%A7%D9%84%D9%85%D8%AD%D9%84%D9%8A%D8%A9_%D9%84%D9%85%D8%AF%D9%8A%D9%86%D8%A9_%D9%86%D8%A7%D8%A8%D9%84%D8%B3_2023_-_2026.pdf",
     "title": "وثيقة الخطة التنموية المحلية لمدينة نابلس 2023 - 2026", "publisher": "بلدية نابلس", "language": "ar",
     "year": "2023-2026", "kind": "plan"},
    {"doc_id": "nablus_urban_area_jssip_annex_2022", "file": "Nablus_Urban_Area_JSSIP_Annex1_Programs_2022_AR.pdf",
     "url": "https://molg.pna.ps/uploads/files/Nablus%20JSSIP_Annex_Programs.pdf",
     "title": "الخطة المكانية والاستثمارية الاستراتيجية المشتركة – منطقة نابلس الحضرية – ملحق 1: وثائق البرامج",
     "publisher": "وزارة الحكم المحلي", "language": "ar", "year": "2022", "kind": "plan",
     "warning": "Digits are scrambled in the text layer on some pages (p. 140 prints 632 beds, the text layer reads 621). "
                "Check every number against the page image before quoting it."},
    {"doc_id": "najah_accessibility_thesis_2007", "file": "Najah_Thesis_Accessibility_Public_Services_Nablus_2007_AR.pdf",
     "url": "https://repository.najah.edu/server/api/core/bitstreams/28022010-0999-44ae-b4bb-9790330cc7d3/content",
     "title": "مقاييس سهولة الوصول إلى الخدمات العامة في المدن الفلسطينية: حالة دراسية مدينة نابلس",
     "publisher": "جامعة النجاح الوطنية", "language": "ar", "year": "2007", "kind": "thesis",
     "landing_page": "https://repository.najah.edu/items/11218619-5f8f-4bba-8f73-78e00174fbdc"},
    {"doc_id": "najah_rafidia_walkability_thesis", "file": "Najah_Thesis_Walkability_Rafidia_Street_EN.pdf",
     "url": "https://repository.najah.edu/bitstreams/02e480cf-a0de-48cb-915f-8a39ebca5e8d/download",
     "title": "Walkability in Urban Areas and Influencing Factors; Rafidia Street - Nablus, as a Case Study",
     "publisher": "An-Najah National University", "language": "en", "year": "2024", "kind": "thesis",
     "landing_page": "https://repository.najah.edu/items/a9a994f1-3aa6-4446-b845-1367eb5f2797"},
    {"doc_id": "nablus_sidewalks_gis_study", "file": "Dawwas_Sidewalks_Nablus_GIS_EN.pdf",
     "url": "https://staff.najah.edu/media/conference/2025/12/29/Towards_a_Walkable_City_-_Emad_Dawwas.pdf",
     "title": "Towards a Walkable City: Evaluating the Design and the Physical Conditions of Urban Sidewalks in Nablus City Using GIS",
     "publisher": "An-Najah National University (conference paper)", "language": "en", "year": "2025", "kind": "study",
     "warning": "Year taken from the upload folder (2025/12/29), not from the paper itself."},
    {"doc_id": "camps_phc_access_study_2026", "file": "Taha_2026_BMJGH_PHC_Access_Nablus_Camps_EN.pdf",
     "url": "https://staff.najah.edu/media/published_research/2026/05/19/Factors.pdf",
     "title": "Factors influencing access to primary healthcare services for refugee children under five in the Palestinian West Bank: "
              "a qualitative study with female caregivers",
     "publisher": "BMJ Global Health", "language": "en", "year": "2026", "kind": "study",
     "licence": "CC BY-NC", "citation": "BMJ Glob Health 2026;11:e023124. doi:10.1136/bmjgh-2025-023124"},
    {"doc_id": "arij_zawata_profile", "file": "ARIJ_Zawata_Village_Profile_EN.pdf", "url": ARIJ + "Zawata_vp_en.pdf",
     "title": "Zawata Village Profile", "publisher": "Applied Research Institute - Jerusalem (ARIJ)", "language": "en",
     "year": "2014", "data_year": "2013", "kind": "profile"},
    {"doc_id": "arij_beit_wazan_profile", "file": "ARIJ_Beit_Wazan_Village_Profile_EN.pdf", "url": ARIJ + "Beit%20Wazan_vp_en.pdf",
     "title": "Beit Wazan Village Profile", "publisher": "Applied Research Institute - Jerusalem (ARIJ)", "language": "en",
     "year": "2014", "data_year": "2013", "kind": "profile"},
    {"doc_id": "who_west_bank_access_2022", "file": "WHO_West_Bank_Health_Access_2022_EN.pdf",
     "url": "https://www.emro.who.int/images/stories/palestine/WestBank_Health_Access_2022_infographic_003.pdf",
     "title": "West Bank Access 2022", "publisher": "World Health Organization", "language": "en", "year": "2022", "kind": "factsheet",
     "warning": "Covers the whole West Bank. Only the 'Nablus Closure' section is in scope."},
    {"doc_id": "unrwa_balata_camp", "file": "UNRWA_Balata_Camp_EN.html", "url": "https://www.unrwa.org/where-we-work/west-bank/balata-camp",
     "title": "Balata Camp", "publisher": "UNRWA", "language": "en", "year": "2025", "data_year": "2025", "kind": "web"},
    {"doc_id": "unrwa_askar_camp", "file": "UNRWA_Askar_Camp_EN.html", "url": "https://www.unrwa.org/where-we-work/west-bank/askar-camp",
     "title": "Askar Camp", "publisher": "UNRWA", "language": "en", "year": "2025", "data_year": "2025", "kind": "web"},
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    known = {}
    if MANIFEST.exists():
        known = {f["doc_id"]: f for f in json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]}
    files, problems = [], []
    for d in DOCS:
        path, old = OUT / d["file"], known.get(d["doc_id"])
        if path.exists():
            if not old:
                sys.exit(f"STOP: {path} exists but is not in the manifest (raw data are read-only)")
            if hashlib.sha256(path.read_bytes()).hexdigest() != old["sha256"]:
                problems.append(f"{d['file']}: local file differs from the manifest")
            files.append(old)
            print("exists ", d["file"])
            continue
        r = requests.get(d["url"], timeout=300, headers={"User-Agent": "Mozilla/5.0 (academic research download)"})
        r.raise_for_status()
        if d["file"].endswith(".pdf") and not r.content.startswith(b"%PDF"):
            sys.exit(f"STOP: {d['file']} is not a PDF")
        sha = hashlib.sha256(r.content).hexdigest()
        path.write_bytes(r.content)
        if old:
            files.append(old)
            if sha != old["sha256"]:
                # Web pages contain changing markup, so a different hash there is expected.
                problems.append(f"{d['file']}: the source changed since {old['retrieved_utc']}; re-check its page references")
        else:
            files.append({**d, "bytes": len(r.content), "sha256": sha, "http_last_modified": r.headers.get("Last-Modified"),
                          "http_content_type": r.headers.get("Content-Type"),
                          "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
        print("saved  ", d["file"], len(r.content))
    if not known:
        MANIFEST.write_text(json.dumps({"dataset": "Nablus documents for the RAG collection", "download_date": DATE, "files": files},
                                       ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(files)} documents")
    for p in problems:
        print("WARNING", p)


if __name__ == "__main__":
    main()

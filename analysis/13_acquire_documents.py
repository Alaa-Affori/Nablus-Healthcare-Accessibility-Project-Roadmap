"""
Phase 4.2 - acquire the RAG source documents (official Palestinian Ministry of Health PDFs) WITHOUT modification.
Output: data/raw/documents/<date>/<file>.pdf + download_manifest.json (URL, HTTP headers, SHA-256, retrieval time).
Refuses to overwrite an existing download folder. Run: .venv\\Scripts\\python.exe analysis\\13_acquire_documents.py
"""
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import requests

P = Path(__file__).resolve().parents[1]
DATE = "2026-12-14"
OUT = P / "data/raw/documents" / DATE
DOCS = [
    {"doc_id": "moh_annual_2021", "file": "MoH_Annual_Health_Report_2021_AR.pdf",
     "url": "https://www.moh.gov.ps/portal/wp-content/uploads/2022/05/%D8%A7%D9%84%D8%AA%D9%82%D8%B1%D9%8A%D8%B1-%D8%A7%D9%84%D8%B3%D9%86%D9%88%D9%8A-%D9%84%D9%88%D8%B2%D8%A7%D8%B1%D8%A9-%D8%A7%D9%84%D8%B5%D8%AD%D8%A9-%D8%A7%D9%84%D9%81%D9%84%D8%B3%D8%B7%D9%8A%D9%86%D9%8A%D8%A9-2021.pdf",
     "title_ar": "التقرير الصحي السنوي – فلسطين 2021", "title_en": "Palestine Health Annual Report 2021",
     "publisher": "Ministry of Health, State of Palestine (Palestinian Health Information Center)", "language": "ar",
     "reference_year": 2021, "publication_note": "Published 2022 (upload folder 2022/05); file Last-Modified header recorded below"},
    {"doc_id": "moh_strategy_2021_2025", "file": "MoH_National_Health_Strategy_2021_2025_EN.pdf",
     "url": "https://www.moh.gov.ps/mohStatL/E_Strategic_Plan_2021-2025.pdf",
     "title_ar": "الخطة الاستراتيجية الوطنية للصحة 2021–2025", "title_en": "National Health Strategy 2021-2025",
     "publisher": "Ministry of Health, State of Palestine", "language": "en",
     "reference_year": "2021-2025", "publication_note": "Planning document; linked from moh.gov.ps/strategic-plan"},
]


def main():
    if OUT.exists():
        sys.exit(f"STOP: {OUT} exists (raw data are read-only)")
    OUT.mkdir(parents=True)
    man = {"dataset": "Official MoH documents for the Phase 4.2 RAG index", "download_date": DATE, "files": []}
    for d in DOCS:
        r = requests.get(d["url"], timeout=120, headers={"User-Agent": "Mozilla/5.0 (academic research download)"})
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            sys.exit(f"STOP: {d['file']} is not a PDF")
        (OUT / d["file"]).write_bytes(r.content)
        man["files"].append({**d, "bytes": len(r.content), "sha256": hashlib.sha256(r.content).hexdigest(),
                             "http_last_modified": r.headers.get("Last-Modified"), "http_content_type": r.headers.get("Content-Type"),
                             "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
        print(d["file"], len(r.content))
    (OUT / "download_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

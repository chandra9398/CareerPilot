#!/usr/bin/env python3
"""
scan_station_f.py — Scans Station F job board / Station F startup ATS boards
and writes fresh matches to career-ops/data/fresh-station-f.json and AIHawk DB.
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.error

from job_hub import CAREER_OPS_DIR, fetch_text, now_iso, scan_ats_board, upsert_jobs_to_aihawk

STATION_F_URL = "https://jobs.stationf.co/search"
DEFAULT_STATION_F_BOARDS = [
    {"company": "Hugging Face", "ats": "workable", "slug": "huggingface"},
    {"company": "Koyeb", "ats": "ashby", "slug": "koyeb"},
    {"company": "Giskard", "ats": "ashby", "slug": "giskard"},
]


def scrape_station_f_links() -> list[dict[str, str]]:
    jobs = []
    try:
        html = fetch_text(STATION_F_URL, timeout=15)
    except (urllib.error.URLError, TimeoutError):
        return jobs

    for match in re.finditer(r'href="(https?://jobs\.stationf\.co/companies/[^"/]+/jobs/[^"]+)"[^>]*>([^<]+)<', html):
        url, title = match.group(1), match.group(2).strip()
        if not title:
            continue
        comp_match = re.search(r"/companies/([^/]+)/", url)
        company = comp_match.group(1).replace("-", " ").title() if comp_match else "Station F Startup"
        jobs.append({
            "company": company,
            "title": title,
            "location": "Paris, France (Station F)",
            "url": url,
            "apply_url": url,
            "ats": "station_f",
            "postedIso": now_iso(),
            "description": "",
        })
    return jobs


def load_boards() -> list[dict[str, str]]:
    custom = CAREER_OPS_DIR / "data" / "startup-boards-stationf.json"
    if custom.exists():
        return json.loads(custom.read_text(encoding="utf-8"))
    return DEFAULT_STATION_F_BOARDS


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan Station F startup jobs.")
    parser.add_argument("--hours", type=int, default=72)
    parser.add_argument("--query", default="")
    args = parser.parse_args()

    terms = [t.strip().lower() for t in args.query.split(",") if t.strip()]
    collected = scrape_station_f_links()
    for board in load_boards():
        collected.extend(scan_ats_board(board, hours=args.hours))

    matched = []
    for job in collected:
        hay = f"{job.get('title', '')} {job.get('company', '')} {job.get('location', '')}".lower()
        if terms and not any(t in hay for t in terms):
            continue
        matched.append(job)

    out_path = CAREER_OPS_DIR / "data" / "fresh-station-f.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"generatedAt": now_iso(), "count": len(matched), "jobs": matched}, indent=2) + "\n", encoding="utf-8")
    db_res = upsert_jobs_to_aihawk(matched)
    print(f"Station F: {len(matched)} job(s) found, {db_res['inserted']} added to AIHawk DB -> {out_path}")


if __name__ == "__main__":
    main()

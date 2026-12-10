#!/usr/bin/env python3
"""
scan_startups_france.py — Scans French startup ATS boards and writes fresh matches
to career-ops/data/fresh-startups-france.json and AIHawk jobs.db.
"""

from __future__ import annotations

import argparse
import json
import re

from job_hub import CAREER_OPS_DIR, now_iso, scan_ats_board, upsert_jobs_to_aihawk

DEFAULT_FRANCE_BOARDS = [
    {"company": "Mistral AI", "ats": "lever", "slug": "mistral"},
    {"company": "Alan", "ats": "ashby", "slug": "alan"},
    {"company": "Qonto", "ats": "lever", "slug": "qonto"},
    {"company": "Pigment", "ats": "greenhouse", "slug": "pigment"},
    {"company": "Doctolib", "ats": "greenhouse", "slug": "doctolib"},
    {"company": "Pennylane", "ats": "ashby", "slug": "pennylane"},
    {"company": "Dust", "ats": "ashby", "slug": "dust"},
]

FRANCE_LOC_RE = re.compile(r"\b(france|paris|lyon|marseille|toulouse|nice|nantes|bordeaux|lille|remote|emea|europe)\b", re.I)


def load_boards() -> list[dict[str, str]]:
    custom = CAREER_OPS_DIR / "data" / "startup-boards-france.json"
    if custom.exists():
        return json.loads(custom.read_text(encoding="utf-8"))
    return DEFAULT_FRANCE_BOARDS


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan French startups for fresh roles.")
    parser.add_argument("--hours", type=int, default=72)
    parser.add_argument("--query", default="")
    args = parser.parse_args()

    terms = [t.strip().lower() for t in args.query.split(",") if t.strip()]
    matched = []
    for board in load_boards():
        for job in scan_ats_board(board, hours=args.hours):
            loc = job.get("location") or ""
            if loc and not FRANCE_LOC_RE.search(loc):
                continue
            hay = f"{job.get('title', '')} {job.get('company', '')} {loc}".lower()
            if terms and not any(t in hay for t in terms):
                continue
            matched.append(job)

    out_path = CAREER_OPS_DIR / "data" / "fresh-startups-france.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"generatedAt": now_iso(), "count": len(matched), "jobs": matched}, indent=2) + "\n", encoding="utf-8")
    db_res = upsert_jobs_to_aihawk(matched)
    print(f"France startups: {len(matched)} job(s) found, {db_res['inserted']} added to AIHawk DB -> {out_path}")


if __name__ == "__main__":
    main()

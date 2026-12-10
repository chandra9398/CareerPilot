#!/usr/bin/env python3
"""
scan_startups_india.py — Scans verified Indian startups & India-hiring tech
companies across Hyderabad, Mumbai, Chennai, Pune, Bangalore/Bengaluru,
Delhi/NCR, and all other Indian cities, saving to career-ops/data/fresh-startups-india.json
and AIHawk jobs.db.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re

from job_hub import CAREER_OPS_DIR, now_iso, scan_ats_board, upsert_jobs_to_aihawk

DEFAULT_INDIA_BOARDS = [
    {"company": "Paytm", "ats": "lever", "slug": "paytm"},
    {"company": "Meesho", "ats": "lever", "slug": "meesho"},
    {"company": "Razorpay", "ats": "greenhouse", "slug": "razorpaysoftwareprivatelimited"},
    {"company": "CRED", "ats": "lever", "slug": "cred"},
    {"company": "Zeta", "ats": "lever", "slug": "zeta"},
    {"company": "InMobi", "ats": "greenhouse", "slug": "inmobi"},
    {"company": "Freshworks", "ats": "smartrecruiters", "slug": "Freshworks"},
    {"company": "Zenoti", "ats": "greenhouse", "slug": "zenoti"},
    {"company": "HighRadius", "ats": "greenhouse", "slug": "highradius"},
    {"company": "Druva", "ats": "greenhouse", "slug": "druva"},
    {"company": "Atlan", "ats": "ashby", "slug": "atlan"},
    {"company": "Observe.AI", "ats": "greenhouse", "slug": "observeai"},
    {"company": "Hasura", "ats": "ashby", "slug": "hasura"},
    {"company": "Postman", "ats": "greenhouse", "slug": "postman"},
    {"company": "BrowserStack", "ats": "greenhouse", "slug": "browserstack"},
    {"company": "MongoDB", "ats": "greenhouse", "slug": "mongodb"},
    {"company": "Databricks", "ats": "greenhouse", "slug": "databricks"},
    {"company": "Stripe", "ats": "greenhouse", "slug": "stripe"},
    {"company": "Rubrik", "ats": "greenhouse", "slug": "rubrik"},
    {"company": "Snowflake", "ats": "ashby", "slug": "snowflake"},
    {"company": "Celonis", "ats": "greenhouse", "slug": "celonis"},
    {"company": "Fivetran", "ats": "greenhouse", "slug": "fivetran"},
    {"company": "Netskope", "ats": "greenhouse", "slug": "netskope"},
    {"company": "Elastic", "ats": "greenhouse", "slug": "elastic"},
    {"company": "Twilio", "ats": "greenhouse", "slug": "twilio"},
]

INDIA_LOC_RE = re.compile(
    r"\b(india|hyderabad|mumbai|chennai|pune|bangalore|bengaluru|delhi|new delhi|ncr|gurugram|gurgaon|noida|kolkata|ahmedabad|kochi|cochin|jaipur|chandigarh|indore|coimbatore|thiruvananthapuram|trivandrum|bhubaneswar|nagpur|surat|vadodara)\b",
    re.I,
)

CITY_PATTERNS = {
    "hyderabad": re.compile(r"\bhyderabad\b", re.I),
    "mumbai": re.compile(r"\bmumbai\b|\bnavi mumbai\b|\bthane\b", re.I),
    "chennai": re.compile(r"\bchennai\b", re.I),
    "pune": re.compile(r"\bpune\b|\bpuney\b", re.I),
    "bangalore": re.compile(r"\bbangalore\b|\bbengaluru\b|\bbanglore\b", re.I),
    "delhi-ncr": re.compile(r"\bdelhi\b|\bncr\b|\bgurugram\b|\bgurgaon\b|\bnoida\b", re.I),
}


def load_boards() -> list[dict[str, str]]:
    custom = CAREER_OPS_DIR / "data" / "startup-boards-india.json"
    if custom.exists():
        return json.loads(custom.read_text(encoding="utf-8"))
    return DEFAULT_INDIA_BOARDS


def detect_city(loc: str) -> str:
    for city, pat in CITY_PATTERNS.items():
        if pat.search(loc):
            return city
    if INDIA_LOC_RE.search(loc):
        return "other-india"
    return ""


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan Indian companies across all Indian cities.")
    parser.add_argument("--hours", type=int, default=0, help="Lookback hours (0 = all open Indian roles)")
    parser.add_argument("--city", default="all", help="Filter city: all, hyderabad, mumbai, chennai, pune, bangalore, delhi-ncr")
    parser.add_argument("--query", default="", help="Comma-separated keyword filter")
    args = parser.parse_args()

    terms = [t.strip().lower() for t in args.query.split(",") if t.strip()]
    want_city = args.city.strip().lower()
    if want_city in ("banglore", "bengaluru"):
        want_city = "bangalore"
    elif want_city == "puney":
        want_city = "pune"

    boards = load_boards()
    raw_batches: list[list[dict]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futures = [ex.submit(scan_ats_board, b, args.hours) for b in boards]
        for fut in concurrent.futures.as_completed(futures):
            try:
                raw_batches.append(fut.result())
            except Exception:
                pass

    matched = []
    city_counts: dict[str, int] = {}
    for batch in raw_batches:
        for job in batch:
            loc = job.get("location") or ""
            if not INDIA_LOC_RE.search(loc):
                continue
            city = detect_city(loc)
            if want_city != "all" and city != want_city:
                continue
            hay = f"{job.get('title', '')} {job.get('company', '')} {loc}".lower()
            if terms and not any(t in hay for t in terms):
                continue
            job["city"] = city
            matched.append(job)
            city_counts[city] = city_counts.get(city, 0) + 1

    out_path = CAREER_OPS_DIR / "data" / "fresh-startups-india.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps({"generatedAt": now_iso(), "count": len(matched), "cityCounts": city_counts, "jobs": matched}, indent=2) + "\n",
        encoding="utf-8",
    )
    db_res = upsert_jobs_to_aihawk(matched)
    print(f"India companies: {len(matched)} job(s) found across {city_counts}, {db_res['inserted']} added to AIHawk DB -> {out_path}")


if __name__ == "__main__":
    main()

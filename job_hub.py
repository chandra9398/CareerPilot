#!/usr/bin/env python3
"""
job_hub.py — Connects career-ops with the AIHawk SQLite store (~/.aihawk/data/jobs.db)
and provides shared startup ATS scanning utilities.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
CAREER_OPS_DIR = BASE_DIR / "career-ops"
AIHAWK_DB_PATH = Path(os.environ.get("AIHAWK_DB_PATH", str(Path.home() / ".aihawk" / "data" / "jobs.db")))
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def job_id_for(url: str, company: str = "", title: str = "") -> str:
    basis = (url or f"{company}::{title}").strip().lower()
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]


def canonical_key(company: str, title: str, url: str = "") -> str:
    clean_url = (url or "").split("?")[0].rstrip("/").lower()
    if clean_url:
        return clean_url
    return f"{company.strip().lower()}::{title.strip().lower()}"


def ensure_db(db_path: Path = AIHAWK_DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            company TEXT NOT NULL,
            title TEXT NOT NULL,
            location TEXT NOT NULL,
            url TEXT NOT NULL,
            apply_url TEXT NOT NULL,
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'new',
            score REAL,
            lexical REAL NOT NULL DEFAULT 0,
            note TEXT,
            sent_at TEXT,
            final_url TEXT,
            verdict TEXT,
            verdict_evidence TEXT,
            page_text TEXT,
            screenshot TEXT,
            first_seen TEXT NOT NULL,
            updated TEXT NOT NULL,
            cost REAL,
            reason TEXT,
            key TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS answers (
            name TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            source TEXT NOT NULL,
            updated TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS accounts (
            host TEXT PRIMARY KEY,
            email TEXT NOT NULL,
            made_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS jobs_key ON jobs (key)")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "posted_at" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN posted_at TEXT")
    conn.commit()
    return conn


def fetch_json(url: str, timeout: int = 20) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def fetch_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def scan_ats_board(board: dict[str, str], hours: int = 72) -> list[dict[str, Any]]:
    """Query a public Greenhouse, Ashby, Lever, Workable, or SmartRecruiters board."""
    ats = board["ats"].lower()
    slug = board["slug"]
    company = board["company"]
    cutoff_ts = datetime.now(timezone.utc).timestamp() - hours * 3600
    jobs: list[dict[str, Any]] = []

    try:
        if ats == "greenhouse":
            data = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=false")
            for item in data.get("jobs", []):
                updated = item.get("updated_at") or ""
                ts = _parse_iso_ts(updated)
                if hours > 0 and ts is not None and ts < cutoff_ts:
                    continue
                jobs.append({
                    "company": company,
                    "title": item.get("title", ""),
                    "location": (item.get("location") or {}).get("name", ""),
                    "url": item.get("absolute_url", ""),
                    "apply_url": item.get("absolute_url", ""),
                    "ats": "greenhouse",
                    "postedIso": updated or None,
                    "description": "",
                })
        elif ats == "ashby":
            data = fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
            for item in data.get("jobs", []):
                pub = item.get("publishedAt") or ""
                ts = _parse_iso_ts(pub)
                if hours > 0 and ts is not None and ts < cutoff_ts:
                    continue
                jobs.append({
                    "company": company,
                    "title": item.get("title", ""),
                    "location": item.get("location", "") or (", ".join(item.get("secondaryLocations", []))),
                    "url": item.get("jobUrl") or item.get("applyUrl", ""),
                    "apply_url": item.get("applyUrl") or item.get("jobUrl", ""),
                    "ats": "ashby",
                    "postedIso": pub or None,
                    "description": item.get("descriptionPlain", "")[:2000],
                })
        elif ats == "lever":
            data = fetch_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
            for item in data if isinstance(data, list) else []:
                created_ms = item.get("createdAt")
                if hours > 0 and isinstance(created_ms, (int, float)) and (created_ms / 1000.0) < cutoff_ts:
                    continue
                loc = (item.get("categories") or {}).get("location", "")
                jobs.append({
                    "company": company,
                    "title": item.get("text", ""),
                    "location": loc,
                    "url": item.get("hostedUrl", ""),
                    "apply_url": item.get("applyUrl") or item.get("hostedUrl", ""),
                    "ats": "lever",
                    "postedIso": datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc).isoformat() if created_ms else None,
                    "description": item.get("descriptionPlain", "")[:2000],
                })
        elif ats == "smartrecruiters":
            data = fetch_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100")
            for item in data.get("content", []):
                rel = item.get("releasedDate") or ""
                ts = _parse_iso_ts(rel)
                if hours > 0 and ts is not None and ts < cutoff_ts:
                    continue
                loc_obj = item.get("location") or {}
                loc = ", ".join(p for p in [loc_obj.get("city"), loc_obj.get("country")] if p)
                pid = item.get("id", "")
                url = f"https://jobs.smartrecruiters.com/{slug}/{pid}" if pid else ""
                jobs.append({
                    "company": company,
                    "title": item.get("name", ""),
                    "location": loc,
                    "url": url,
                    "apply_url": url,
                    "ats": "smartrecruiters",
                    "postedIso": rel or None,
                    "description": "",
                })
        elif ats == "workable":
            data = fetch_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
            for item in data.get("jobs", []):
                pub = item.get("published_on") or ""
                ts = _parse_iso_ts(pub)
                if hours > 0 and ts is not None and ts < cutoff_ts:
                    continue
                loc = ", ".join(p for p in [item.get("city"), item.get("country")] if p)
                jobs.append({
                    "company": company,
                    "title": item.get("title", ""),
                    "location": loc,
                    "url": item.get("url") or item.get("shortlink", ""),
                    "apply_url": item.get("url") or item.get("shortlink", ""),
                    "ats": "workable",
                    "postedIso": pub or None,
                    "description": "",
                })
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return []
    return jobs


def _parse_iso_ts(val: str) -> float | None:
    if not val:
        return None
    try:
        return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def upsert_jobs_to_aihawk(jobs: list[dict[str, Any]], default_status: str = "new") -> dict[str, int]:
    conn = ensure_db()
    inserted = 0
    skipped = 0
    ts = now_iso()
    try:
        for job in jobs:
            url = job.get("url") or job.get("apply_url") or ""
            apply_url = job.get("apply_url") or url
            company = job.get("company") or ""
            title = job.get("title") or ""
            if not url or not title:
                continue
            jid = job_id_for(url, company, title)
            key = canonical_key(company, title, url)
            posted_at = job.get("postedIso") or ""
            existing = conn.execute("SELECT id, posted_at FROM jobs WHERE id = ? OR key = ?", (jid, key)).fetchone()
            if existing:
                if posted_at and not existing["posted_at"]:
                    conn.execute("UPDATE jobs SET posted_at = ? WHERE id = ?", (posted_at, existing["id"]))
                skipped += 1
                continue
            conn.execute(
                """
                INSERT INTO jobs (id, company, title, location, url, apply_url, description, status, first_seen, updated, key, posted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    jid,
                    company,
                    title,
                    job.get("location") or "",
                    url,
                    apply_url,
                    job.get("description") or "",
                    job.get("status") or default_status,
                    ts,
                    ts,
                    key,
                    posted_at,
                ),
            )
            inserted += 1
        conn.commit()
    finally:
        conn.close()
    return {"inserted": inserted, "skipped": skipped}


def sync_career_ops_and_aihawk() -> dict[str, Any]:
    conn = ensure_db()
    ts = now_iso()
    synced_jobs = 0
    synced_answers = 0

    try:
        dedup_path = CAREER_OPS_DIR / "data" / "applied-dedup.json"
        if dedup_path.exists():
            data = json.loads(dedup_path.read_text(encoding="utf-8"))
            for entry in (data.get("entries") or {}).values():
                url = entry.get("url") or ""
                if not url:
                    continue
                jid = job_id_for(url, entry.get("company", ""), entry.get("title", ""))
                key = canonical_key(entry.get("company", ""), entry.get("title", ""), url)
                status = entry.get("status") or "applied"
                existing = conn.execute("SELECT id, status FROM jobs WHERE id = ? OR key = ?", (jid, key)).fetchone()
                if existing:
                    if existing["status"] != status:
                        conn.execute("UPDATE jobs SET status = ?, updated = ? WHERE id = ?", (status, ts, existing["id"]))
                        synced_jobs += 1
                else:
                    conn.execute(
                        """
                        INSERT INTO jobs (id, company, title, location, url, apply_url, description, status, first_seen, updated, key)
                        VALUES (?, ?, ?, '', ?, ?, '', ?, ?, ?, ?)
                        """,
                        (jid, entry.get("company", ""), entry.get("title", ""), url, url, status, ts, ts, key),
                    )
                    synced_jobs += 1

        apply_cfg_path = CAREER_OPS_DIR / "local" / "apply-config.json"
        cfg = json.loads(apply_cfg_path.read_text(encoding="utf-8")) if apply_cfg_path.exists() else {}
        custom_answers = cfg.setdefault("customAnswers", {})

        for row in conn.execute("SELECT name, value FROM answers").fetchall():
            if row["name"] not in custom_answers:
                custom_answers[row["name"]] = row["value"]
                synced_answers += 1

        for q, a in custom_answers.items():
            conn.execute(
                """
                INSERT INTO answers (name, value, source, updated)
                VALUES (?, ?, 'career-ops', ?)
                ON CONFLICT(name) DO UPDATE SET value = excluded.value, updated = excluded.updated
                """,
                (str(q), str(a), ts),
            )

        if custom_answers:
            apply_cfg_path.parent.mkdir(parents=True, exist_ok=True)
            apply_cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

        conn.commit()
    finally:
        conn.close()

    subprocess.run(["node", "dedup_engine.mjs", "sync"], cwd=str(CAREER_OPS_DIR), check=False)
    return {"syncedJobs": synced_jobs, "syncedAnswers": synced_answers}


def import_fresh_files() -> dict[str, Any]:
    data_dir = CAREER_OPS_DIR / "data"
    files = [
        data_dir / "fresh-jobs.json",
        data_dir / "fresh-startups-india.json",
        data_dir / "fresh-startups-france.json",
        data_dir / "fresh-station-f.json",
        data_dir / "fresh-naukri.json",
        data_dir / "fresh-linkedin.json",
        data_dir / "fresh-indeed.json",
    ]
    total_inserted = 0
    total_skipped = 0
    for f in files:
        if not f.exists():
            continue
        parsed = json.loads(f.read_text(encoding="utf-8"))
        jobs = parsed if isinstance(parsed, list) else parsed.get("jobs", [])
        res = upsert_jobs_to_aihawk(jobs)
        total_inserted += res["inserted"]
        total_skipped += res["skipped"]
    return {"inserted": total_inserted, "skipped": total_skipped}


def run_hub_apply_for_next(limit: int = 5, france_only: bool = False) -> None:
    conn = ensure_db()
    try:
        rows = conn.execute(
            "SELECT id, company, title, apply_url, url FROM jobs WHERE status = 'new' ORDER BY first_seen DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    for row in rows:
        target = row["apply_url"] or row["url"]
        cmd = ["node", "hub_apply.mjs", target, "--company", row["company"], "--title", row["title"]]
        if france_only:
            cmd.append("--france")
        subprocess.run(cmd, cwd=str(CAREER_OPS_DIR), check=False)


def cmd_status() -> None:
    conn = ensure_db()
    try:
        counts = dict(conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
        answers_count = conn.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
    finally:
        conn.close()
    print(json.dumps({
        "careerOpsDir": str(CAREER_OPS_DIR),
        "aihawkDb": str(AIHAWK_DB_PATH),
        "jobsByStatus": counts,
        "savedAnswers": answers_count,
    }, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Connect career-ops with AIHawk.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Show hub status")
    sub.add_parser("sync", help="Sync dedup records and answers between career-ops and AIHawk")
    sub.add_parser("import-fresh", help="Import fresh career-ops and startup JSON files into AIHawk DB")
    sub.add_parser("scan-startups", help="Run India, France, and Station F startup scanners")
    apply_p = sub.add_parser("apply", help="Run hub_apply.mjs on pending AIHawk jobs")
    apply_p.add_argument("--limit", type=int, default=5)
    apply_p.add_argument("--france", action="store_true")

    args = parser.parse_args()
    if args.command == "status":
        cmd_status()
    elif args.command == "sync":
        print(json.dumps(sync_career_ops_and_aihawk(), indent=2))
    elif args.command == "import-fresh":
        print(json.dumps(import_fresh_files(), indent=2))
    elif args.command == "scan-startups":
        for script in ["scan_startups_india.py", "scan_startups_france.py", "scan_station_f.py"]:
            subprocess.run([sys.executable, str(BASE_DIR / script)], check=False)
        print(json.dumps(import_fresh_files(), indent=2))
    elif args.command == "apply":
        run_hub_apply_for_next(limit=args.limit, france_only=args.france)


if __name__ == "__main__":
    main()

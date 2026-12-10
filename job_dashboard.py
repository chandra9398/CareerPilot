#!/usr/bin/env python3
"""
job_dashboard.py — Generates and serves an interactive dashboard of applied,
queued, and discovered jobs across AIHawk (jobs.db) and career-ops, with
direct resume upload (.pdf, .docx, .md, .txt) and resume-based job matching.
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import io
import json
import re
import subprocess
import sys
import time
import urllib.request
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from job_hub import AIHAWK_DB_PATH, BASE_DIR, CAREER_OPS_DIR, canonical_key, ensure_db, now_iso
from profile_schema import (
    get_job_tracking,
    load_hub_profile,
    save_hub_profile,
    save_job_tracking,
    save_profile_document,
)

DATA_DIR = CAREER_OPS_DIR / "data"
LOCAL_DIR = CAREER_OPS_DIR / "local"
DASHBOARD_HTML_PATH = DATA_DIR / "dashboard.html"
ACTIVE_RESUME_PATH = LOCAL_DIR / "active-resume.json"

KNOWN_SKILLS = [
    "python", "sql", "mysql", "postgresql", "postgres", "sqlite", "mariadb", "mongodb",
    "etl", "elt", "data pipeline", "data pipelines", "data engineering", "data engineer",
    "data analyst", "analytics", "business intelligence", "power bi", "tableau", "looker",
    "azure", "azure data factory", "azure blob", "aws", "gcp", "bigquery", "snowflake",
    "databricks", "spark", "pyspark", "kafka", "airflow", "dbt", "pandas", "numpy",
    "linux", "bash", "shell", "automation", "scripting", "docker", "kubernetes",
    "git", "github", "ci/cd", "fastapi", "flask", "django", "node", "javascript",
    "typescript", "react", "java", "go", "rust", "c++", "machine learning", "ml", "ai",
    "llm", "nlp", "streamlit", "excel", "matplotlib", "seaborn", "software engineer",
    "backend", "full stack", "frontend", "devops", "cloud", "qa", "testing", "security",
]

ROLE_SYNONYMS = {
    "data engineer": ["data", "etl", "pipeline", "analytics engineer", "bi", "sql", "spark", "warehouse"],
    "data analyst": ["analyst", "analytics", "bi", "power bi", "sql", "reporting", "business intelligence"],
    "software engineer": ["software", "engineer", "developer", "backend", "python", "swe", "platform"],
    "automation": ["automation", "qa", "scripting", "devops", "sre", "workflow", "ai"],
    "cloud": ["azure", "aws", "gcp", "cloud", "infrastructure", "devops"],
}


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def extract_resume_text(filename: str, raw_bytes: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw_bytes))
        return "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    if ext == ".docx":
        from docx import Document
        doc = Document(io.BytesIO(raw_bytes))
        parts = [p.text for p in doc.paragraphs if p.text]
        for tbl in doc.tables:
            for row in tbl.rows:
                parts.append(" ".join(c.text.strip() for c in row.cells if c.text.strip()))
        return "\n".join(parts).strip()
    return raw_bytes.decode("utf-8", errors="replace").strip()


def extract_resume_profile(text: str, filename: str = "cv.md") -> dict[str, Any]:
    lower = text.lower()
    skills: list[str] = []
    for skill in KNOWN_SKILLS:
        pattern = r"(?<![a-z0-9])" + re.escape(skill) + r"(?![a-z0-9])"
        if re.search(pattern, lower):
            skills.append(skill)

    role_hints: list[str] = []
    for role_key in ROLE_SYNONYMS:
        if role_key in lower:
            role_hints.append(role_key)
    if not role_hints and any(s in skills for s in ("python", "sql", "etl", "azure")):
        role_hints.extend(["software engineer", "data engineer"])

    loc_hints: list[str] = []
    for loc in ("india", "bangalore", "bengaluru", "hyderabad", "pune", "mumbai", "delhi", "france", "paris", "remote"):
        if re.search(rf"\b{re.escape(loc)}\b", lower):
            loc_hints.append(loc)

    name_match = re.search(r"^#\s+(?:CV\s*[-–—]+\s*)?(.+)$", text, re.M)
    candidate_name = name_match.group(1).strip() if name_match else Path(filename).stem

    return {
        "filename": filename,
        "candidateName": candidate_name,
        "uploadedAt": now_iso(),
        "charCount": len(text),
        "skills": skills[:30],
        "roleHints": role_hints,
        "locationHints": loc_hints,
        "keywords": list(dict.fromkeys(skills)),
        "preview": text[:400],
    }


def load_active_resume() -> dict[str, Any] | None:
    saved = _read_json(ACTIVE_RESUME_PATH, None)
    if saved and isinstance(saved, dict) and saved.get("keywords"):
        return saved
    cv_path = CAREER_OPS_DIR / "cv.md"
    if cv_path.exists():
        return extract_resume_profile(cv_path.read_text(encoding="utf-8-sig"), "cv.md")
    return None


def score_job_against_resume(job: dict[str, Any], resume: dict[str, Any] | None) -> dict[str, Any]:
    if not resume:
        return {"matchScore": None, "matchTier": "none", "matchedTerms": []}

    title_l = (job.get("title") or "").lower()
    desc_l = (job.get("description") or "").lower()
    loc_l = (job.get("location") or "").lower()

    matched: list[str] = []
    title_score = 0
    desc_score = 0

    for kw in resume.get("keywords", []):
        pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
        if re.search(pattern, title_l):
            matched.append(kw)
            title_score += 28
        elif desc_l and re.search(pattern, desc_l):
            matched.append(kw)
            desc_score += 8

    # Role family boost against title primarily
    for role in resume.get("roleHints", []):
        if role in title_l:
            if role not in matched:
                matched.append(role)
            title_score += 40
        else:
            for syn in ROLE_SYNONYMS.get(role, []):
                if re.search(rf"(?<![a-z0-9]){re.escape(syn)}(?![a-z0-9])", title_l):
                    if syn not in matched:
                        matched.append(syn)
                    title_score += 18

    # Cap description-only contribution so company boilerplate doesn't inflate unrelated titles
    score = title_score + min(28, desc_score)

    # Location boost (only when there is at least some skill/role match)
    if score > 0 and ("remote" in loc_l or any(loc in loc_l for loc in resume.get("locationHints", []))):
        score += 10

    final_score = min(100, score)
    if final_score >= 65:
        tier = "strong"
    elif final_score >= 35:
        tier = "good"
    elif final_score > 0:
        tier = "partial"
    else:
        tier = "low"

    return {
        "matchScore": final_score,
        "matchTier": tier,
        "matchedTerms": matched[:6],
    }


INDIA_CITY_PATTERNS = {
    "hyderabad": re.compile(r"\bhyderabad\b", re.I),
    "mumbai": re.compile(r"\bmumbai\b|\bnavi mumbai\b|\bthane\b", re.I),
    "chennai": re.compile(r"\bchennai\b", re.I),
    "pune": re.compile(r"\bpune\b|\bpuney\b", re.I),
    "bangalore": re.compile(r"\bbangalore\b|\bbengaluru\b|\bbanglore\b", re.I),
    "delhi-ncr": re.compile(r"\bdelhi\b|\bncr\b|\bgurugram\b|\bgurgaon\b|\bnoida\b", re.I),
}
INDIA_ANY_RE = re.compile(
    r"\b(india|hyderabad|mumbai|chennai|pune|bangalore|bengaluru|delhi|new delhi|ncr|gurugram|gurgaon|noida|kolkata|ahmedabad|kochi|cochin|jaipur|chandigarh|indore|coimbatore|thiruvananthapuram|trivandrum|bhubaneswar|nagpur|surat|vadodara)\b",
    re.I,
)


def _infer_india_city(loc: str) -> str:
    for city, pat in INDIA_CITY_PATTERNS.items():
        if pat.search(loc or ""):
            return city
    if INDIA_ANY_RE.search(loc or ""):
        return "other-india"
    return ""


def _infer_ats(url: str) -> str:
    u = (url or "").lower()
    if "ashbyhq.com" in u:
        return "ashby"
    if "greenhouse.io" in u:
        return "greenhouse"
    if "lever.co" in u:
        return "lever"
    if "workable.com" in u:
        return "workable"
    if "smartrecruiters.com" in u:
        return "smartrecruiters"
    if "myworkday" in u:
        return "workday"
    if "stationf.co" in u:
        return "station_f"
    if "naukri.com" in u:
        return "naukri"
    if "linkedin.com" in u:
        return "linkedin"
    if "indeed.com" in u:
        return "indeed"
    return "other"


SENIOR_TITLE_RE = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|manager|mgr|director|vp|head|chief|architect|iii|iv|v|distinguished|fellow|executive|l[5-9])\b",
    re.I,
)
FRESHER_RE = re.compile(
    r"\b(fresher|freshers|entry[\s-]*level|junior|jr\.?|associate|intern|internship|graduate|new grad|trainee|apprentice|campus|0\s*(?:to|-)\s*[123]\s*(?:years?|yrs?)|(?:data|software)\s+engineer\s+i\b)\b",
    re.I,
)
EXP_HIGH_RE = re.compile(r"\b([3-9]|1\d)\s*(?:\+|to|-)\s*\d*\s*(?:years?|yrs?)\b", re.I)
EXP_RANGE_RE = re.compile(
    r"\b(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)(?:\s+of)?(?:\s+experience)?\b",
    re.I,
)
EXP_MIN_RE = re.compile(
    r"\b(\d{1,2})\s*\+\s*(?:years?|yrs?)|(?:at\s+least|minimum(?:\s+of)?|min\.?)\s+(\d{1,2})\s*\+?\s*(?:years?|yrs?)|(\d{1,2})\s+(?:years?|yrs?)\s+(?:of\s+)?experience\b",
    re.I,
)
DIR_VP_RE = re.compile(r"\b(director|vp|vice\s+president|head\s+of|chief|executive|distinguished|fellow|architect)\b", re.I)
LEAD_MGR_RE = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|mgr|iii|iv|v|l[5-9])\b", re.I)


def _infer_exp_level(title: str, description: str = "") -> str:
    t = title or ""
    d = description or ""
    if SENIOR_RE_HIT := SENIOR_TITLE_RE.search(t):
        return "experienced"
    if EXP_HIGH_RE.search(t):
        return "experienced"
    if FRESHER_RE.search(t) or FRESHER_RE.search(d):
        return "fresher"
    if EXP_HIGH_RE.search(d):
        return "experienced"
    return "entry-friendly"


def _extract_exp_info(title: str, description: str = "", exp_level: str = "") -> tuple[int | None, int | None, str]:
    text = f"{title or ''}\n{description or ''}"
    ranges: list[tuple[int, int]] = []
    for m in EXP_RANGE_RE.finditer(text):
        lo, hi = int(m.group(1)), int(m.group(2))
        if 0 <= lo <= hi <= 30:
            ranges.append((lo, hi))
    if ranges:
        lo = min(r[0] for r in ranges)
        hi = max(r[1] for r in ranges)
        return lo, hi, f"{lo}-{hi} yrs"

    mins: list[int] = []
    for m in EXP_MIN_RE.finditer(text):
        val = next((g for g in m.groups() if g is not None), None)
        if val is not None:
            v = int(val)
            if 0 <= v <= 30:
                mins.append(v)
    if mins:
        lo = min(mins)
        return lo, None, f"{lo}+ yrs"

    t = title or ""
    if DIR_VP_RE.search(t):
        return 10, None, "10+ yrs (Lead/Dir)"
    if LEAD_MGR_RE.search(t):
        return 5, None, "5+ yrs (Senior/Lead)"
    if FRESHER_RE.search(t):
        return 0, 2, "0-2 yrs (Fresher/Entry)"
    if exp_level == "fresher":
        return 0, 2, "0-2 yrs (Entry)"
    return None, None, ""


def build_naukri_links(active_resume: dict[str, Any] | None) -> dict[str, Any]:
    skills = (active_resume or {}).get("skills") or ["python", "sql", "etl", "data analyst"]
    top_kw = [s for s in skills if len(s) <= 20][:5]
    slug = re.sub(r"[^a-z0-9]+", "-", " ".join(top_kw).lower()).strip("-") or "python-sql"
    cities = [
        ("India (All)", f"https://www.naukri.com/{slug}-jobs"),
        ("Hyderabad", f"https://www.naukri.com/{slug}-jobs-in-hyderabad"),
        ("Bangalore", f"https://www.naukri.com/{slug}-jobs-in-bangalore"),
        ("Mumbai", f"https://www.naukri.com/{slug}-jobs-in-mumbai"),
        ("Chennai", f"https://www.naukri.com/{slug}-jobs-in-chennai"),
        ("Pune", f"https://www.naukri.com/{slug}-jobs-in-pune"),
        ("Delhi / NCR", f"https://www.naukri.com/{slug}-jobs-in-delhi-ncr"),
    ]
    return {"keywords": top_kw, "links": [{"label": c, "url": u} for c, u in cities]}


def build_linkedin_links(active_resume: dict[str, Any] | None) -> dict[str, Any]:
    from urllib.parse import quote
    skills = (active_resume or {}).get("skills") or ["python", "sql", "etl", "data analyst"]
    top_kw = [s for s in skills if len(s) <= 20][:4]
    kw_q = quote(" ".join(top_kw))
    cities = [
        ("India (All)", "India"),
        ("Hyderabad", "Hyderabad, Telangana, India"),
        ("Bangalore", "Bengaluru, Karnataka, India"),
        ("Mumbai", "Mumbai, Maharashtra, India"),
        ("Chennai", "Chennai, Tamil Nadu, India"),
        ("Pune", "Pune, Maharashtra, India"),
        ("Delhi / NCR", "Delhi, India"),
    ]
    return {
        "keywords": top_kw,
        "links": [
            {"label": label, "url": f"https://www.linkedin.com/jobs/search/?keywords={kw_q}&location={quote(loc)}"}
            for label, loc in cities
        ],
    }


def build_indeed_links(active_resume: dict[str, Any] | None) -> dict[str, Any]:
    from urllib.parse import quote
    skills = (active_resume or {}).get("skills") or ["python", "sql", "etl", "data analyst"]
    top_kw = [s for s in skills if len(s) <= 20][:4]
    kw_q = quote(" ".join(top_kw))
    cities = [
        ("India (All)", "India"),
        ("Hyderabad", "Hyderabad, Telangana"),
        ("Bangalore", "Bengaluru, Karnataka"),
        ("Mumbai", "Mumbai, Maharashtra"),
        ("Chennai", "Chennai, Tamil Nadu"),
        ("Pune", "Pune, Maharashtra"),
        ("Delhi / NCR", "Delhi"),
    ]
    return {
        "keywords": top_kw,
        "links": [
            {"label": label, "url": f"https://in.indeed.com/jobs?q={kw_q}&l={quote(loc)}"}
            for label, loc in cities
        ],
    }


def _read_applications_md() -> list[dict[str, Any]]:
    path = DATA_DIR / "applications.md"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.startswith("|") or line.startswith("| #") or line.startswith("|---"):
            continue
        cells = [c.strip() for c in line.split("|")[1:-1]]
        if len(cells) < 6:
            continue
        rows.append({
            "id": f"md-{cells[0]}",
            "date": cells[1],
            "company": cells[2],
            "title": cells[3],
            "score": cells[4],
            "status": cells[5].lower(),
            "location": "",
            "url": "",
            "apply_url": "",
            "source": "applications.md",
            "ats": "tracker",
            "notes": cells[8] if len(cells) > 8 else "",
        })
    return rows


def collect_dashboard_data(resume: dict[str, Any] | None = None) -> dict[str, Any]:
    active_resume = resume if resume is not None else load_active_resume()
    records_by_key: dict[str, dict[str, Any]] = {}

    def merge(item: dict[str, Any]) -> None:
        company = (item.get("company") or "").strip()
        title = (item.get("title") or "").strip()
        url = (item.get("apply_url") or item.get("url") or "").strip()
        if not company and not title:
            return
        k = canonical_key(company, title, url)
        existing = records_by_key.get(k)
        if not existing:
            records_by_key[k] = {
                "id": item.get("id") or k,
                "company": company,
                "title": title,
                "location": item.get("location") or "",
                "url": item.get("url") or url,
                "apply_url": url,
                "description": item.get("description") or "",
                "status": (item.get("status") or "new").lower(),
                "ats": item.get("ats") or _infer_ats(url),
                "source": item.get("source") or "unknown",
                "date": item.get("postedAt") or "",
                "postedAt": item.get("postedAt") or "",
                "score": item.get("score") or "",
                "notes": item.get("notes") or item.get("note") or "",
            }
        else:
            for field in ("location", "url", "apply_url", "description", "score", "notes", "date", "postedAt"):
                if not existing.get(field) and item.get(field):
                    existing[field] = item[field]
            if existing["status"] in ("new", "pending", "") and item.get("status"):
                existing["status"] = str(item["status"]).lower()
            src = item.get("source") or ""
            if src and src not in existing["source"]:
                existing["source"] = f"{existing['source']}, {src}"

    # 1. AIHawk SQLite DB
    answers_map: dict[str, dict[str, Any]] = {}
    conn = ensure_db()
    try:
        for row in conn.execute(
            "SELECT id, company, title, location, url, apply_url, description, status, score, note, posted_at FROM jobs ORDER BY updated DESC"
        ).fetchall():
            row_note = row["note"] or ""
            row_url = row["apply_url"] or row["url"] or ""
            inferred_ats = _infer_ats(row_url)
            row_src = "aihawk_db"
            for tag in ("naukri", "linkedin", "indeed"):
                if f"source:{tag}" in row_note:
                    row_src = f"aihawk_db, {tag}"
                    if inferred_ats == "other":
                        inferred_ats = tag
                    break
            merge({
                "id": row["id"],
                "company": row["company"],
                "title": row["title"],
                "location": row["location"],
                "url": row["url"],
                "apply_url": row["apply_url"],
                "description": row["description"],
                "status": row["status"],
                "ats": inferred_ats,
                "score": row["score"],
                "notes": row_note,
                "postedAt": row["posted_at"] or "",
                "source": row_src,
            })
        for arow in conn.execute("SELECT name, value, source, updated FROM answers ORDER BY updated DESC").fetchall():
            answers_map[arow["name"]] = {
                "name": arow["name"],
                "value": arow["value"],
                "source": arow["source"] or "aihawk",
                "updated": (arow["updated"] or "")[:19].replace("T", " "),
            }
    finally:
        conn.close()

    apply_cfg = _read_json(LOCAL_DIR / "apply-config.json", {})
    for q, val in (apply_cfg.get("customAnswers") or {}).items():
        if q not in answers_map:
            answers_map[q] = {
                "name": str(q),
                "value": str(val),
                "source": "apply-config.json",
                "updated": "",
            }
    answers_list = list(answers_map.values())
    answers_count = len(answers_list)

    # 2. career-ops dedup store
    dedup = _read_json(DATA_DIR / "applied-dedup.json", {})
    for entry in (dedup.get("entries") or {}).values():
        merge({
            "company": entry.get("company"),
            "title": entry.get("title"),
            "url": entry.get("url"),
            "apply_url": entry.get("url"),
            "status": entry.get("status") or "applied",
            "ats": entry.get("ats"),
            "date": entry.get("recordedAt") or "",
            "uploadedAt": entry.get("recordedAt") or "",
            "source": entry.get("source") or "applied-dedup",
        })

    # 3. apply-queue.json
    queue = _read_json(DATA_DIR / "apply-queue.json", [])
    if isinstance(queue, dict):
        queue = queue.get("items", [])
    for item in queue:
        merge({
            "company": item.get("company"),
            "title": item.get("title"),
            "location": item.get("location"),
            "url": item.get("url"),
            "apply_url": item.get("url"),
            "status": item.get("status") or "pending",
            "ats": item.get("ats"),
            "date": item.get("updatedAt") or item.get("enqueuedAt") or "",
            "uploadedAt": item.get("updatedAt") or item.get("enqueuedAt") or "",
            "notes": item.get("note") or "",
            "source": "apply-queue",
        })

    # 4. Fresh scan JSONs
    scan_sources = [
        ("fresh-jobs.json", "career-ops-scan"),
        ("fresh-startups-india.json", "startups-india"),
        ("fresh-startups-france.json", "startups-france"),
        ("fresh-station-f.json", "station-f"),
        ("fresh-naukri.json", "naukri"),
        ("fresh-linkedin.json", "linkedin"),
        ("fresh-indeed.json", "indeed"),
    ]
    for fname, label in scan_sources:
        parsed = _read_json(DATA_DIR / fname, {})
        jobs = parsed if isinstance(parsed, list) else parsed.get("jobs", [])
        for j in jobs:
            merge({
                "company": j.get("company"),
                "title": j.get("title"),
                "location": j.get("location"),
                "url": j.get("url"),
                "apply_url": j.get("apply_url") or j.get("url"),
                "description": j.get("description") or "",
                "status": "new",
                "ats": j.get("ats"),
                "postedAt": j.get("postedIso") or j.get("postedAt") or "",
                "source": label,
            })

    # 5. applications.md
    for row in _read_applications_md():
        merge(row)

    items = []
    status_counts: dict[str, int] = {}
    ats_counts: dict[str, int] = {}
    companies = set()

    for it in records_by_key.values():
        match_info = score_job_against_resume(it, active_resume)
        exp_level = _infer_exp_level(it.get("title") or "", it.get("description") or "")
        exp_min, exp_max, exp_label = _extract_exp_info(
            it.get("title") or "", it.get("description") or "", exp_level
        )
        it["expLevel"] = exp_level
        it["expMin"] = exp_min
        it["expMax"] = exp_max
        it["expLabel"] = exp_label
        it.pop("description", None)
        it["indiaCity"] = _infer_india_city(it.get("location") or "")
        it.update(match_info)
        items.append(it)
        st = it["status"] or "new"
        status_counts[st] = status_counts.get(st, 0) + 1
        ats_counts[it["ats"]] = ats_counts.get(it["ats"], 0) + 1
        if it["company"]:
            companies.add(it["company"])

    if active_resume:
        items.sort(key=lambda x: (x.get("matchScore") or 0), reverse=True)

    return {
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "aihawkDbPath": str(AIHAWK_DB_PATH),
        "totalJobs": len(items),
        "companiesCount": len(companies),
        "savedAnswers": answers_count,
        "answersList": answers_list,
        "statusCounts": status_counts,
        "atsCounts": ats_counts,
        "activeResume": active_resume,
        "naukriPlan": build_naukri_links(active_resume),
        "linkedinPlan": build_linkedin_links(active_resume),
        "indeedPlan": build_indeed_links(active_resume),
        "hubProfile": load_hub_profile(),
        "jobs": items,
    }


def save_uploaded_resume(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name or "resume.txt"
    ext = Path(safe_name).suffix.lower() or ".txt"
    saved_file = LOCAL_DIR / f"uploaded-resume{ext}"
    saved_file.write_bytes(raw_bytes)

    text = extract_resume_text(safe_name, raw_bytes)
    profile = extract_resume_profile(text, safe_name)
    profile["savedFile"] = str(saved_file)
    ACTIVE_RESUME_PATH.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")

    # Update apply-config.json with resumePath and extracted contact info
    cfg_path = LOCAL_DIR / "apply-config.json"
    cfg = _read_json(cfg_path, {})
    if ext in (".pdf", ".docx"):
        cfg["resumePath"] = str(saved_file)
    email_m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    if email_m and not cfg.get("email"):
        cfg["email"] = email_m.group(0)
    phone_m = re.search(r"(\+?\d[\d\s\-()]{8,16}\d)", text)
    if phone_m and not cfg.get("phone"):
        cfg["phone"] = phone_m.group(1).strip()
    li_m = re.search(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9._-]+", text, re.I)
    if li_m and not cfg.get("linkedin"):
        cfg["linkedin"] = li_m.group(0) if li_m.group(0).startswith("http") else f"https://{li_m.group(0)}"
    gh_m = re.search(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9._-]+", text, re.I)
    if gh_m and not cfg.get("github"):
        cfg["github"] = gh_m.group(0) if gh_m.group(0).startswith("http") else f"https://{gh_m.group(0)}"
    if profile.get("candidateName") and not cfg.get("fullName"):
        cfg["fullName"] = profile["candidateName"]
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    return profile


def _get_desktop_name() -> str:
    if sys.platform != "win32":
        return "Default"
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        h = user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
        needed = wintypes.DWORD()
        buf = ctypes.create_unicode_buffer(256)
        user32.GetUserObjectInformationW(h, 2, buf, 512, ctypes.byref(needed))
        return buf.value or "Default"
    except Exception:
        return "Default"


def _is_isolated_desktop() -> bool:
    name = _get_desktop_name().lower()
    return name.startswith("exebox") or (name not in ("", "default"))


def _focus_cdp_chrome(port: int = 9222) -> None:
    if sys.platform != "win32" or _is_isolated_desktop():
        return
    try:
        import ctypes
        from ctypes import wintypes

        tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1).read().decode("utf-8"))
        titles = [t.get("title", "") for t in tabs if t.get("type") == "page" and t.get("title")]
        user32 = ctypes.windll.user32
        matched: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd: int, _lp: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            if cls.value == "Chrome_WidgetWin_1":
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                if buf.value and (not titles or any(t[:20] in buf.value for t in titles)):
                    matched.append(hwnd)
            return True

        user32.EnumWindows(enum_cb, 0)
        for hwnd in matched[:2]:
            user32.ShowWindow(hwnd, 9)
            user32.SwitchToThisWindow(hwnd, True)
    except Exception:
        pass


def ensure_visible_browser(port: int = 9222) -> dict[str, Any]:
    cdp_url = f"http://127.0.0.1:{port}"
    try:
        urllib.request.urlopen(f"{cdp_url}/json/version", timeout=1).read()
        _focus_cdp_chrome(port)
        return {"ok": True, "alreadyRunning": True, "cdpUrl": cdp_url}
    except Exception:
        pass

    if _is_isolated_desktop():
        return {
            "ok": False,
            "isolatedDesktop": True,
            "error": f"Open {BASE_DIR / 'run_visible_chrome.bat'} on your desktop once (or launch via {BASE_DIR / 'run_dashboard.bat'}) so Auto Apply tabs open visibly on your screen.",
        }

    subprocess.Popen(
        ["node", "launch_visible_browser.mjs", "--port", str(port)],
        cwd=str(CAREER_OPS_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    deadline = time.time() + 8.0
    while time.time() < deadline:
        try:
            urllib.request.urlopen(f"{cdp_url}/json/version", timeout=1).read()
            _focus_cdp_chrome(port)
            return {"ok": True, "alreadyRunning": False, "cdpUrl": cdp_url}
        except Exception:
            time.sleep(0.35)
    return {"ok": False, "error": "Timed out waiting for visible Chrome CDP"}


def _sync_answers_to_apply_config() -> None:
    cfg_path = LOCAL_DIR / "apply-config.json"
    cfg = _read_json(cfg_path, {})
    custom = cfg.setdefault("customAnswers", {})
    conn = ensure_db()
    try:
        for row in conn.execute("SELECT name, value FROM answers").fetchall():
            if row["name"] and row["value"] is not None:
                custom[str(row["name"])] = str(row["value"])
    finally:
        conn.close()
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def run_auto_apply_job(job_id: str, url: str, company: str = "", title: str = "", submit: bool = False) -> dict[str, Any]:
    if not url:
        return {"ok": False, "error": "Missing job URL"}

    _sync_answers_to_apply_config()
    vis = ensure_visible_browser()
    if not vis.get("ok"):
        return {
            "ok": False,
            "needsDesktopBrowser": bool(vis.get("isolatedDesktop")),
            "error": vis.get("error") or "Visible Chrome is not running on CDP port 9222",
        }
    cmd = [
        "node",
        "universal_autoapply.mjs",
        url,
        "--company",
        company,
        "--title",
        title,
        "--allow-generic",
        "--wait-seconds",
        "30",
    ]
    if submit:
        cmd.append("--submit")
    else:
        cmd.append("--keep-open")

    proc = subprocess.run(
        cmd,
        cwd=str(CAREER_OPS_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    raw = (proc.stdout or "").strip()
    try:
        res = json.loads(raw[raw.find("{"):]) if "{" in raw else {"ok": proc.returncode == 0, "raw": raw}
    except Exception:
        res = {"ok": False, "error": proc.stderr or raw or "Auto-apply failed"}

    new_status = None
    total_filled = (res.get("filledCount") or 0) + (res.get("userFilledCount") or 0) + (res.get("naFilledCount") or 0)
    if res.get("submitted"):
        new_status = "applied"
    elif res.get("ok") and total_filled > 0:
        new_status = "filled"
    elif res.get("duplicate"):
        new_status = "applied"

    if new_status and job_id:
        conn = ensure_db()
        try:
            conn.execute(
                "UPDATE jobs SET status = ?, note = ?, updated = ? WHERE id = ?",
                (
                    new_status,
                    f"auto-apply: profile={res.get('filledCount', 0)}, manual={res.get('userFilledCount', 0)}, na={res.get('naFilledCount', 0)}, submitted={res.get('submitted', False)}",
                    now_iso(),
                    job_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        res["newStatus"] = new_status

    return res


def render_dashboard_html(data: dict[str, Any], live_api: bool = False) -> str:
    payload_json = json.dumps(data).replace("</", "<\\/")
    known_skills_json = json.dumps(KNOWN_SKILLS)
    role_synonyms_json = json.dumps(ROLE_SYNONYMS)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>CareerPilot — Jobs Apply Dashboard</title>
<style>
  :root {{
    --bg: #eef2f9;
    --panel: #ffffff;
    --panel-2: #f8fafc;
    --border: #e2e8f0;
    --text: #0f172a;
    --muted: #64748b;
    --blue: #2563eb;
    --accent: var(--blue);
    --green: #16a34a;
    --purple: #7c3aed;
    --violet: var(--purple);
    --orange: #f97316;
    --amber: var(--orange);
    --pink: #ec4899;
    --rose: #e11d48;
    --cyan: #0891b2;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: linear-gradient(180deg, #eff4fc 0%, #f1f5f9 100%);
    color: var(--text);
    line-height: 1.45;
  }}
  .wrap {{ max-width: 1360px; margin: 0 auto; padding: 24px; }}
  header {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
    background: linear-gradient(125deg, #ffffff 0%, #eff6ff 55%, #e0e7ff 82%, #f3e8ff 100%);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 12px 18px;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
  }}
  h1 {{ margin: 0; font-size: 20px; font-weight: 700; color: #0f172a; }}
  .sub {{ color: var(--muted); font-size: 12.5px; margin-top: 2px; }}
  #mode-badge {{
    background: #dcfce7;
    color: #15803d;
    border: 1px solid #86efac;
    border-radius: 999px;
    padding: 5px 12px;
    font-weight: 600;
    font-size: 12.5px;
    margin-top: 0;
  }}
  .resume-panel {{
    background: #ffffff;
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 14px;
    margin-bottom: 12px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  }}
  .resume-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
  }}
  .resume-title {{ font-weight: 700; font-size: 15px; margin-right: 6px; color: #0f172a; }}
  .btn-primary {{
    background: linear-gradient(135deg, #2563eb 0%, #4f46e5 100%);
    color: #fff;
    border: none;
    border-radius: 8px;
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    box-shadow: 0 3px 10px rgba(37, 99, 235, 0.25);
  }}
  .btn-secondary {{
    background: #ffffff;
    color: #1e293b;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
  }}
  .btn-tracker {{
    background: #ffffff;
    color: #6d28d9;
    border: 1px solid #d8b4fe;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
  }}
  .btn-tracker:hover {{ background: var(--purple); color: #fff; border-color: var(--purple); }}
  .btn-primary:hover {{ filter: brightness(1.08); }}
  .btn-secondary:hover {{ border-color: var(--blue); color: var(--blue); }}
  .btn-stop {{ border-color: #f97316; color: #c2410c; background: #fff7ed; }}
  .btn-continue {{ border-color: #16a34a; color: #15803d; background: #f0fdf4; }}
  button:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  body.dark .btn-stop {{ background: rgba(249,115,22,0.14); border-color: #fb923c; color: #fdba74; }}
  body.dark .btn-continue {{ background: rgba(34,197,94,0.14); border-color: #4ade80; color: #86efac; }}
  .skills-bar {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 10px;
    align-items: center;
  }}
  .skill-chip {{
    background: #e0edff;
    border: 1px solid #bfdbfe;
    color: #1d4ed8;
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 11.5px;
    font-weight: 500;
  }}
  .cards {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 10px;
    margin-bottom: 12px;
  }}
  .card {{
    background: #ffffff;
    border: 1px solid var(--border);
    border-top: 3px solid var(--blue);
    border-radius: 12px;
    padding: 10px 12px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  }}
  .card .label {{ font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; font-weight: 600; }}
  .card .val {{ font-size: 26px; font-weight: 700; margin-top: 4px; color: #0f172a; }}
  .card-blue {{ background: linear-gradient(180deg, #eff6ff 0%, #dbeafe 65%, #bae6fd 100%); border-color: #93c5fd; border-top-color: #2563eb; }}
  .card-blue .label {{ color: #1d4ed8; }}
  .card-blue .val {{ color: #0f172a; }}
  .card-green {{ background: linear-gradient(180deg, #f0fdf4 0%, #dcfce7 65%, #bbf7d0 100%); border-color: #86efac; border-top-color: #16a34a; }}
  .card-green .label {{ color: #15803d; }}
  .card-green .val {{ color: #0f172a; }}
  .card-purple {{ background: linear-gradient(180deg, #f5f3ff 0%, #ede9fe 65%, #ddd6fe 100%); border-color: #c4b5fd; border-top-color: #7c3aed; }}
  .card-purple .label {{ color: #6d28d9; }}
  .card-purple .val {{ color: #0f172a; }}
  .card-orange {{ background: linear-gradient(180deg, #fff7ed 0%, #ffedd5 65%, #fed7aa 100%); border-color: #fdba74; border-top-color: #f97316; }}
  .card-orange .label {{ color: #c2410c; }}
  .card-orange .val {{ color: #0f172a; }}
  .card-pink {{ background: linear-gradient(180deg, #fdf2f8 0%, #fce7f3 65%, #fbcfe8 100%); border-color: #f9a8d4; border-top-color: #ec4899; }}
  .card-pink .label {{ color: #be185d; }}
  .card-pink .val {{ color: #0f172a; }}
  .card-cyan {{ background: linear-gradient(180deg, #ecfeff 0%, #cffafe 65%, #a5f3fc 100%); border-color: #67e8f9; border-top-color: #0891b2; }}
  .card-cyan .label {{ color: #0e7490; }}
  .card-cyan .val {{ color: #0f172a; }}
  .controls {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    margin-bottom: 10px;
    background: #ffffff;
    border: 1px solid var(--border);
    padding: 9px 11px;
    border-radius: 12px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  }}
  input, select {{
    background: #ffffff;
    color: var(--text);
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 13px;
    max-width: 100%;
  }}
  input[type="file"] {{ width: auto; max-width: 100%; }}
  #company-filter {{ border-color: #67e8f9; color: #0e7490; background: #f0fdff; font-weight: 500; }}
  #role-filter {{ border-color: #d8b4fe; color: #6d28d9; background: #f5f3ff; font-weight: 500; }}
  input[type="search"] {{ flex: 1; min-width: 220px; }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }}
  .tab {{
    background: #ffffff;
    color: #334155;
    border: 1px solid #e2e8f0;
    border-radius: 999px;
    padding: 6px 13px;
    font-size: 12.5px;
    font-weight: 500;
    cursor: pointer;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
  }}
  .tab.active {{
    background: linear-gradient(135deg, #2563eb 0%, #3b82f6 100%);
    color: #fff;
    border-color: #2563eb;
    font-weight: 600;
  }}
  .tab-green {{ border-color: #bbf7d0; color: #15803d; background: #f0fdf4; }}
  .tab-green.active {{ background: #16a34a; border-color: #16a34a; color: #fff; }}
  .tab-purple {{ border-color: #ddd6fe; color: #6d28d9; background: #f5f3ff; }}
  .tab-purple.active {{ background: linear-gradient(135deg, #2563eb 0%, #4f46e5 100%); border-color: #2563eb; color: #fff; }}
  .tab-orange {{ border-color: #fed7aa; color: #c2410c; background: #fff7ed; }}
  .tab-orange.active {{ background: #f97316; border-color: #f97316; color: #fff; }}
  .tab-pink {{ border-color: #fbcfe8; color: #be185d; background: #fdf2f8; }}
  .tab-pink.active {{ background: #ec4899; border-color: #ec4899; color: #fff; }}
  .tab-cyan {{ border-color: #a5f3fc; color: #0e7490; background: #ecfeff; }}
  .tab-cyan.active {{ background: #0891b2; border-color: #0891b2; color: #fff; }}
  .table-wrap {{
    background: #ffffff;
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow-x: auto;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 11px 12px; border-bottom: 1px solid var(--border); vertical-align: middle; }}
  th {{ color: #475569; font-weight: 700; font-size: 11.5px; text-transform: uppercase; background: #f8fafc; }}
  tr:hover td {{ background: #f8faff; }}
  .comp-link {{ color: #0e7490; cursor: pointer; text-decoration: underline dotted; font-weight: 700; }}
  .pill {{
    display: inline-block;
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 600;
    text-transform: capitalize;
  }}
  .st-applied, .st-submitted, .st-sent {{ background: #dcfce7; color: #15803d; border-color: #86efac; }}
  .st-new, .st-pending, .st-filled {{ background: #ffedd5; color: #c2410c; border-color: #fdba74; }}
  .st-interview, .st-interviewing {{ background: #f3e8ff; color: #7e22ce; border-color: #d8b4fe; }}
  .st-saved, .st-bookmarked {{ background: #fce7f3; color: #be185d; border-color: #f9a8d4; }}
  .st-skipped, .st-rejected, .st-error {{ background: #ffe4e6; color: #be123c; border-color: #fda4af; }}
  .match-strong {{ background: #16a34a; color: #ffffff; }}
  .match-good {{ background: #f3e8ff; color: #7e22ce; }}
  .match-partial {{ background: #dbeafe; color: #1d4ed8; }}
  .match-low {{ background: #f1f5f9; color: #64748b; }}
  .ats {{ background: #ede9fe; border: 1px solid #ddd6fe; color: #4f46e5; }}
  .terms {{ font-size: 11px; color: var(--muted); margin-top: 3px; }}
  a.btn {{
    display: inline-block;
    background: linear-gradient(135deg, #2563eb 0%, #4f46e5 100%);
    color: #ffffff;
    text-decoration: none;
    padding: 5px 11px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 600;
  }}
  a.btn:hover {{ filter: brightness(1.08); }}
  select.row-status {{ padding: 4px 8px; font-size: 12px; font-weight: 600; }}
  .empty {{ padding: 28px; text-align: center; color: var(--muted); }}
  .wf-steps {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 16px; }}
  .wf-step {{
    background: #f8fafc; color: #475569; border: 1px solid var(--border);
    border-radius: 8px; padding: 7px 12px; font-size: 12.5px; cursor: pointer;
  }}
  .wf-step.active {{ background: linear-gradient(135deg, #2563eb 0%, #4f46e5 100%); color: #fff; border-color: #2563eb; font-weight: 600; }}
  .form-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 12px; }}
  .fg {{ display: flex; flex-direction: column; gap: 5px; }}
  .fg label {{ font-size: 12px; color: var(--muted); font-weight: 600; }}
  .fg input, .fg select, .fg textarea {{
    width: 100%; background: #ffffff; color: var(--text); border: 1px solid #cbd5e1;
    border-radius: 8px; padding: 8px 10px; font-size: 13px;
  }}
  .fg textarea {{ min-height: 76px; resize: vertical; }}
  .fg.span-2 {{ grid-column: 1 / -1; }}
  .check-row {{ display: flex; align-items: center; gap: 8px; padding: 6px 0; font-size: 13px; }}
  .check-row input[type="checkbox"] {{ width: auto; }}
  .modal-bg {{
    position: fixed; inset: 0; background: rgba(15, 23, 42, 0.52);
    display: none; align-items: center; justify-content: center; padding: 20px; z-index: 999;
  }}
  .modal-card {{
    background: #ffffff; border: 1px solid #d8b4fe; border-top: 3px solid var(--purple); border-radius: 14px;
    max-width: 880px; width: 100%; max-height: 90vh; overflow-y: auto; padding: 20px;
    box-shadow: 0 20px 45px rgba(15, 23, 42, 0.18);
  }}
  .theme-toggle-btn {{
    background: #0f172a;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 999px;
    padding: 5px 12px;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
  }}
  .theme-toggle-btn:hover {{ opacity: 0.9; }}
  body.dark {{
    --bg: #0b1020;
    --panel: #131a2e;
    --panel-2: #19223c;
    --border: #263255;
    --text: #e6ecff;
    --muted: #93a3c8;
    --blue: #3b82f6;
    --green: #22c55e;
    --purple: #a855f7;
    --orange: #f97316;
    --pink: #ec4899;
    --cyan: #06b6d4;
    background: #0b1020;
    color: #e6ecff;
  }}
  body.dark header {{
    background: linear-gradient(125deg, #131a2e 0%, #16213e 60%, #1e1b4b 100%);
    border-color: #263255;
  }}
  body.dark h1, body.dark .resume-title, body.dark .card .val {{ color: #e6ecff; }}
  body.dark #mode-badge {{ background: rgba(34,197,94,0.18); color: #4ade80; border-color: rgba(34,197,94,0.45); }}
  body.dark .theme-toggle-btn {{ background: #f8fafc; color: #0f172a; border-color: #cbd5e1; }}
  body.dark .resume-panel, body.dark .controls, body.dark .table-wrap, body.dark .modal-card {{
    background: #131a2e;
    border-color: #263255;
  }}
  body.dark .modal-card {{ border-color: rgba(168,85,247,0.45); border-top-color: #a855f7; }}
  body.dark .btn-secondary, body.dark .wf-step {{ background: #19223c; color: #e6ecff; border-color: #263255; }}
  body.dark .btn-tracker {{ background: rgba(168,85,247,0.16); color: #d8b4fe; border-color: rgba(168,85,247,0.45); }}
  body.dark .skill-chip {{ background: rgba(59,130,246,0.16); border-color: rgba(59,130,246,0.4); color: #bfdbfe; }}
  body.dark input, body.dark select, body.dark .fg input, body.dark .fg select, body.dark .fg textarea {{
    background: #19223c; color: #e6ecff; border-color: #263255;
  }}
  body.dark #company-filter {{ background: rgba(6,182,212,0.12); border-color: rgba(6,182,212,0.45); color: #67e8f9; }}
  body.dark #role-filter {{ background: rgba(168,85,247,0.14); border-color: rgba(168,85,247,0.45); color: #d8b4fe; }}
  body.dark th {{ background: #19223c; color: #93a3c8; }}
  body.dark tr:hover td {{ background: rgba(59,130,246,0.08); }}
  body.dark .comp-link {{ color: #22d3ee; }}
  body.dark .card-blue {{ background: linear-gradient(180deg, #131d38 0%, #172554 100%); border-color: #1d4ed8; border-top-color: #3b82f6; }}
  body.dark .card-blue .label {{ color: #93c5fd; }}
  body.dark .card-green {{ background: linear-gradient(180deg, #11241d 0%, #143627 100%); border-color: #15803d; border-top-color: #22c55e; }}
  body.dark .card-green .label {{ color: #86efac; }}
  body.dark .card-purple {{ background: linear-gradient(180deg, #1d1536 0%, #2e1065 100%); border-color: #7e22ce; border-top-color: #a855f7; }}
  body.dark .card-purple .label {{ color: #d8b4fe; }}
  body.dark .card-orange {{ background: linear-gradient(180deg, #271810 0%, #431407 100%); border-color: #c2410c; border-top-color: #f97316; }}
  body.dark .card-orange .label {{ color: #fdba74; }}
  body.dark .card-pink {{ background: linear-gradient(180deg, #2a1222 0%, #500724 100%); border-color: #be185d; border-top-color: #ec4899; }}
  body.dark .card-pink .label {{ color: #f9a8d4; }}
  body.dark .card-cyan {{ background: linear-gradient(180deg, #0f2530 0%, #083344 100%); border-color: #0e7490; border-top-color: #06b6d4; }}
  body.dark .card-cyan .label {{ color: #67e8f9; }}
  .guide-box {{
    background: linear-gradient(135deg, #eff6ff 0%, #f5f3ff 100%);
    border: 1px solid #bfdbfe;
    border-radius: 10px;
    padding: 9px 12px;
    margin-bottom: 10px;
    font-size: 12.5px;
    line-height: 1.5;
    color: var(--text);
  }}
  .guide-box summary {{
    cursor: pointer;
    font-weight: 700;
    color: #1d4ed8;
    list-style: none;
  }}
  .guide-box summary::-webkit-details-marker {{ display: none; }}
  .key-code {{
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 12px;
    padding: 3px 8px;
    border-radius: 6px;
    background: rgba(15, 23, 42, 0.06);
    border: 1px solid var(--border);
    user-select: all;
    word-break: break-all;
  }}
  body.dark .guide-box {{
    background: rgba(59, 130, 246, 0.10);
    border-color: rgba(59, 130, 246, 0.35);
    color: #dbeafe;
  }}
  body.dark .guide-box summary {{ color: #93c5fd; }}
  body.dark .key-code {{ background: rgba(255, 255, 255, 0.08); color: #e2e8f0; }}
  body.dark .tab {{ background: #131a2e; color: #93a3c8; border-color: #263255; }}
  body.dark .tab.active {{ background: linear-gradient(135deg, #2563eb 0%, #4f46e5 100%); color: #fff; border-color: #3b82f6; }}
  body.dark .tab-green {{ border-color: rgba(34,197,94,0.4); color: #86efac; background: rgba(34,197,94,0.08); }}
  body.dark .tab-green.active {{ background: #16a34a; border-color: #22c55e; color: #fff; }}
  body.dark .tab-purple {{ border-color: rgba(168,85,247,0.4); color: #e9d5ff; background: rgba(168,85,247,0.08); }}
  body.dark .tab-purple.active {{ background: #7c3aed; border-color: #a855f7; color: #fff; }}
  body.dark .tab-orange {{ border-color: rgba(249,115,22,0.45); color: #fdba74; background: rgba(249,115,22,0.08); }}
  body.dark .tab-orange.active {{ background: #f97316; border-color: #fb923c; color: #fff; }}
  body.dark .tab-pink {{ border-color: rgba(236,72,153,0.45); color: #f9a8d4; background: rgba(236,72,153,0.08); }}
  body.dark .tab-pink.active {{ background: #ec4899; border-color: #f472b6; color: #fff; }}
  body.dark .tab-cyan {{ border-color: rgba(6,182,212,0.45); color: #a5f3fc; background: rgba(6,182,212,0.08); }}
  body.dark .tab-cyan.active {{ background: #0891b2; border-color: #22d3ee; color: #fff; }}
  body.dark .st-applied, body.dark .st-submitted, body.dark .st-sent {{ background: rgba(34,197,94,0.18); color: #4ade80; border-color: rgba(34,197,94,0.45); }}
  body.dark .st-new, body.dark .st-pending, body.dark .st-filled {{ background: rgba(249,115,22,0.18); color: #fb923c; border-color: rgba(249,115,22,0.45); }}
  body.dark .st-interview, body.dark .st-interviewing {{ background: rgba(168,85,247,0.22); color: #d8b4fe; border-color: rgba(168,85,247,0.45); }}
  body.dark .st-saved, body.dark .st-bookmarked {{ background: rgba(236,72,153,0.2); color: #f472b6; border-color: rgba(236,72,153,0.45); }}
  body.dark .st-skipped, body.dark .st-rejected, body.dark .st-error {{ background: rgba(244,63,94,0.16); color: #fda4af; border-color: rgba(244,63,94,0.4); }}
  body.dark .match-good {{ background: rgba(168,85,247,0.2); color: #d8b4fe; }}
  body.dark .match-partial {{ background: rgba(59,130,246,0.18); color: #93c5fd; }}
  body.dark .match-low {{ background: #19223c; color: #93a3c8; }}
  body.dark .ats {{ background: rgba(168,85,247,0.16); border-color: rgba(168,85,247,0.4); color: #d8b4fe; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <div style="font-size:12px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;color:var(--blue);margin-bottom:2px;">CareerPilot &bull; AI-Powered Job Application Management</div>
      <h1>Jobs Apply Dashboard</h1>
      <div class="sub">Your Career. Your Next Opportunity. &bull; Generated <span id="gen-at"></span></div>
    </div>
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
      <div class="sub" id="mode-badge"></div>
      <button class="btn-primary" id="refresh-jobs-btn" type="button" style="border-radius:999px;padding:5px 13px;font-size:12.5px;">&#x21bb; Fresh Jobs</button>
      <button class="theme-toggle-btn" id="theme-toggle" type="button">Dark</button>
    </div>
  </header>

  <section class="resume-panel">
    <div class="resume-row" style="margin-bottom:10px;padding-bottom:10px;border-bottom:1px solid var(--border);">
      <span class="resume-title">Gemini API Key:</span>
      <input id="gemini-api-key" type="password" placeholder="Paste your GEMINI_API_KEY to unlock AI matching & all jobs" style="flex:1;min-width:210px;" />
      <button class="btn-primary" id="connect-gemini-btn" type="button">Access &amp; Show All Jobs</button>
      <button class="btn-secondary" id="clear-gemini-btn" type="button">Clear</button>
      <span class="sub" id="gemini-status">Enter your Gemini API key to load all live jobs &amp; AI skill matching.</span>
    </div>
    <details id="gemini-guide-box" class="guide-box" open>
      <summary>&#9432; Quick Start Instructions &amp; Free Gemini API Key Setup (Click to toggle)</summary>
      <div style="margin-top:6px;">
        <div><strong>1. Instant Live Jobs (No Key Needed):</strong> 766 public jobs load automatically on open. Click <strong>Load All Live Jobs</strong> (or <strong>&#x21bb; Fresh Jobs</strong>) anytime to sync <strong>3,700+</strong> live open roles across India &amp; global boards.</div>
        <div><strong>2. Add Your Own Free Gemini API Key (For AI Skill Extraction):</strong> Create a free key at <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener" style="color:var(--blue);font-weight:600;">aistudio.google.com/apikey</a>, paste it into <strong>Gemini API Key</strong> above (stored only in your browser), and click <strong>Access &amp; Show All Jobs</strong>.</div>
        <div><strong>3. Match Your Resume:</strong> Upload your <code>.pdf</code>, <code>.docx</code>, <code>.md</code>, or <code>.txt</code> resume below and click <strong>Upload &amp; Show Matching Jobs</strong>.</div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:8px;">
          <strong>Quick Actions:</strong>
          <code id="aistudio-url-code" class="key-code">https://aistudio.google.com/apikey</code>
          <button class="btn-secondary" id="copy-aistudio-btn" type="button" style="padding:4px 10px;font-size:12px;">Copy Key Link</button>
          <button class="btn-secondary" id="copy-entered-key-btn" type="button" style="padding:4px 10px;font-size:12px;">Copy Saved Key</button>
          <button class="btn-primary" id="load-all-live-btn" type="button" style="padding:4px 10px;font-size:12px;">Load All Live Jobs (3,700+)</button>
          <span class="sub" id="copy-key-status"></span>
        </div>
      </div>
    </details>
    <div class="resume-row">
      <span class="resume-title">Resume Matcher:</span>
      <input id="resume-file" type="file" accept=".pdf,.docx,.md,.txt" />
      <button class="btn-primary" id="upload-btn" type="button">Upload &amp; Show Matching Jobs</button>
      <button class="btn-secondary" id="use-cv-btn" type="button">Use cv.md</button>
      <span class="sub" id="resume-status"></span>
    </div>
    <div class="skills-bar" id="resume-skills"></div>
  </section>

  <section class="cards" id="kpi-cards"></section>

  <div class="tabs" id="source-tabs"></div>

  <div class="controls">
    <input id="search" type="search" placeholder="Search company, role, location, skill, or ATS..." />
    <select id="status-filter">
      <option value="all">All statuses</option>
      <option value="applied">Applied / Submitted</option>
      <option value="new">New / Pending</option>
      <option value="saved">Saved</option>
      <option value="interview">Interview / Shortlisted</option>
      <option value="skipped">Skipped / Rejected</option>
    </select>
    <select id="ats-filter">
      <option value="all">All ATS</option>
    </select>
    <select id="role-filter">
      <option value="all">All Roles</option>
    </select>
    <select id="company-filter">
      <option value="all">All Companies</option>
    </select>
    <select id="city-filter">
      <option value="all">All Locations</option>
      <option value="india-all">India (All Cities)</option>
      <option value="hyderabad">Hyderabad</option>
      <option value="mumbai">Mumbai</option>
      <option value="chennai">Chennai</option>
      <option value="pune">Pune</option>
      <option value="bangalore">Bangalore / Bengaluru</option>
      <option value="delhi-ncr">Delhi / NCR / Noida / Gurugram</option>
      <option value="other-india">Other Indian Cities</option>
    </select>
    <select id="time-filter">
      <option value="all">All Timings</option>
      <option value="24h">Last 24 Hours</option>
      <option value="3d">Last 3 Days</option>
      <option value="7d">Last 7 Days</option>
      <option value="30d">Last 30 Days</option>
    </select>
    <select id="exp-filter">
      <option value="all">All Experience</option>
      <option value="fresher">Fresher / Entry Only (0-2 yrs)</option>
      <option value="1">1 Year Experience</option>
      <option value="2">2 Years Experience</option>
      <option value="3">3 Years Experience</option>
      <option value="4">4 Years Experience</option>
      <option value="5+">5+ Years Experience</option>
      <option value="10+">10+ Years Experience</option>
      <option value="entry-friendly">Fresher + Non-Senior Roles</option>
      <option value="experienced">Experienced / Senior</option>
    </select>
    <select id="sort-by">
      <option value="match">Sort: Best Resume Match</option>
      <option value="date">Sort: Newest Posted</option>
      <option value="company">Sort: Company A-Z</option>
    </select>
    <select id="apply-mode">
      <option value="review">Auto Apply: Fill &amp; Review</option>
      <option value="submit">Auto Apply: Fill &amp; Submit</option>
    </select>
    <button class="btn-primary" id="auto-apply-start-btn" type="button">Start Auto Apply</button>
    <button class="btn-secondary btn-stop" id="auto-apply-stop-btn" type="button" disabled>Stop</button>
    <button class="btn-secondary btn-continue" id="auto-apply-continue-btn" type="button" disabled>Continue</button>
    <button class="btn-secondary" id="launch-browser-btn" type="button">Open Chrome</button>
    <span class="sub" id="shown-count"></span>
  </div>

  <div class="sub" id="apply-log" style="margin:0 0 12px 4px;"></div>

  <section id="naukri-panel" class="resume-panel" style="display:none;">
    <div class="resume-row" style="justify-content:space-between;margin-bottom:10px;">
      <div>
        <span class="resume-title">Naukri — Resume-Based Jobs &amp; Live Search</span>
        <div class="sub" id="naukri-kw-info"></div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;">
        <span class="sub" id="naukri-scan-msg"></span>
        <button class="btn-primary" id="scan-naukri-btn" type="button">Scan Naukri Live</button>
      </div>
    </div>
    <div class="skills-bar" id="naukri-city-links" style="margin-bottom:12px;"></div>
    <div class="resume-row" style="gap:8px;">
      <input id="nk-company" type="text" placeholder="Company" style="min-width:140px;" />
      <input id="nk-title" type="text" placeholder="Job Title" style="min-width:180px;" />
      <input id="nk-location" type="text" placeholder="City (e.g. Hyderabad)" style="min-width:140px;" />
      <input id="nk-url" type="url" placeholder="Naukri Job URL" style="flex:1;min-width:220px;" />
      <button class="btn-secondary" id="add-naukri-btn" type="button">+ Add Naukri Job</button>
    </div>
  </section>

  <section id="linkedin-panel" class="resume-panel" style="display:none;">
    <div class="resume-row" style="justify-content:space-between;margin-bottom:10px;">
      <div>
        <span class="resume-title">LinkedIn — Resume-Based Jobs &amp; Live Search</span>
        <div class="sub" id="linkedin-kw-info"></div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;">
        <span class="sub" id="linkedin-scan-msg"></span>
        <button class="btn-primary" id="scan-linkedin-btn" type="button">Scan LinkedIn Live</button>
      </div>
    </div>
    <div class="skills-bar" id="linkedin-city-links" style="margin-bottom:12px;"></div>
    <div class="resume-row" style="gap:8px;">
      <input id="li-company" type="text" placeholder="Company" style="min-width:140px;" />
      <input id="li-title" type="text" placeholder="Job Title" style="min-width:180px;" />
      <input id="li-location" type="text" placeholder="City (e.g. Hyderabad)" style="min-width:140px;" />
      <input id="li-url" type="url" placeholder="LinkedIn Job URL" style="flex:1;min-width:220px;" />
      <button class="btn-secondary" id="add-linkedin-btn" type="button">+ Add LinkedIn Job</button>
    </div>
  </section>

  <section id="indeed-panel" class="resume-panel" style="display:none;">
    <div class="resume-row" style="justify-content:space-between;margin-bottom:10px;">
      <div>
        <span class="resume-title">Indeed — Resume-Based Jobs &amp; Live Search</span>
        <div class="sub" id="indeed-kw-info"></div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;">
        <span class="sub" id="indeed-scan-msg"></span>
        <button class="btn-primary" id="scan-indeed-btn" type="button">Scan Indeed Live</button>
      </div>
    </div>
    <div class="skills-bar" id="indeed-city-links" style="margin-bottom:12px;"></div>
    <div class="resume-row" style="gap:8px;">
      <input id="in-company" type="text" placeholder="Company" style="min-width:140px;" />
      <input id="in-title" type="text" placeholder="Job Title" style="min-width:180px;" />
      <input id="in-location" type="text" placeholder="City (e.g. Hyderabad)" style="min-width:140px;" />
      <input id="in-url" type="url" placeholder="Indeed Job URL" style="flex:1;min-width:220px;" />
      <button class="btn-secondary" id="add-indeed-btn" type="button">+ Add Indeed Job</button>
    </div>
  </section>

  <section id="answers-panel" class="resume-panel" style="display:none;">
    <div class="resume-row" style="justify-content:space-between;margin-bottom:10px;">
      <span class="resume-title">Saved Form Answers (AIHawk + career-ops)</span>
      <span class="sub">Used automatically by hub_apply.mjs &amp; universal_autoapply.mjs</span>
    </div>
    <div class="resume-row" style="margin-bottom:12px;">
      <input id="ans-question" type="text" placeholder="Question / Field label (e.g. Notice period, Expected CTC)" style="flex:1;min-width:220px;" />
      <input id="ans-value" type="text" placeholder="Answer (e.g. Immediate / 30 days)" style="flex:1;min-width:200px;" />
      <button class="btn-primary" id="save-answer-btn" type="button">Save Answer</button>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Question / Field</th>
            <th>Saved Answer</th>
            <th>Source</th>
            <th>Updated</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody id="answers-tbody"></tbody>
      </table>
      <div class="empty" id="answers-empty" style="display:none;">No saved answers yet.</div>
    </div>
  </section>

  <section id="profile-panel" class="resume-panel" style="display:none;">
    <div class="resume-row" style="justify-content:space-between;margin-bottom:12px;">
      <div>
        <span class="resume-title">Candidate Profile Details (7-Step Workflow)</span>
        <div class="sub">Saved to hub-profile.json, apply-config.json &amp; AIHawk answers for Auto Apply</div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;">
        <span class="sub" id="profile-save-msg"></span>
        <button class="btn-primary" id="save-profile-btn" type="button">Save Profile</button>
      </div>
    </div>
    <div class="wf-steps" id="wf-steps"></div>
    <div id="profile-step-body"></div>
    <div class="resume-row" style="justify-content:space-between;margin-top:16px;">
      <button class="btn-secondary" id="prev-step-btn" type="button">&larr; Previous Step</button>
      <button class="btn-primary" id="next-step-btn" type="button">Next Step &rarr;</button>
    </div>
  </section>

  <div class="modal-bg" id="job-modal">
    <div class="modal-card">
      <div class="resume-row" style="justify-content:space-between;margin-bottom:14px;">
        <span class="resume-title" id="modal-title">Application Tracker Details</span>
        <button class="btn-secondary" type="button" onclick="closeJobModal()">Close</button>
      </div>
      <div class="form-grid" id="modal-fields"></div>
      <div class="resume-row" style="justify-content:flex-end;margin-top:16px;">
        <span class="sub" id="modal-save-msg"></span>
        <button class="btn-primary" id="save-job-details-btn" type="button">Save Tracker Details</button>
      </div>
    </div>
  </div>

  <div class="table-wrap" id="jobs-table-wrap">
    <table>
      <thead>
        <tr>
          <th>Match</th>
          <th>Company</th>
          <th>Role</th>
          <th>Location</th>
          <th>ATS</th>
          <th>Status</th>
          <th>Posted Date</th>
          <th>Source</th>
          <th>Actions</th>
        </tr>
      </thead>
      <tbody id="tbody"></tbody>
    </table>
    <div class="empty" id="empty-msg" style="display:none;">No matching jobs found.</div>
  </div>
</div>

<script>
const LIVE_API = {str(live_api).lower()};
let DATA = {payload_json};
const KNOWN_SKILLS = {known_skills_json};
const ROLE_SYNONYMS = {role_synonyms_json};
const ROLE_CATEGORIES = [
  ['Data Engineer', /\\b(data\\s+engineer|etl|data\\s+pipeline|analytics\\s+engineer|big\\s+data|spark|pyspark|snowflake|databricks|hadoop|kafka|data\\s+warehouse)\\b/i],
  ['Data Analyst / BI', /\\b(data\\s+analyst|business\\s+intelligence|bi\\s+(analyst|developer|engineer)|power\\s*bi|tableau|looker|reporting\\s+analyst|analytics\\s+specialist|product\\s+analyst|sql\\s+analyst)\\b/i],
  ['AI / ML / Data Science', /\\b(machine\\s+learning|ml\\s+engineer|ai\\s+engineer|generative\\s+ai|llm|nlp|data\\s+scien(tist|ce)|deep\\s+learning|computer\\s+vision|research\\s+scientist|applied\\s+scientist)\\b/i],
  ['Python / Automation', /\\b(python|automation\\s+engineer|rpa|workflow\\s+engineer|scripting)\\b/i],
  ['Full Stack Developer', /\\b(full[\\s-]*stack|mern|mean)\\b/i],
  ['Frontend Developer', /\\b(front[\\s-]*end|ui\\s+developer|react|angular|vue|javascript\\s+developer|web\\s+developer)\\b/i],
  ['Backend Developer', /\\b(back[\\s-]*end|api\\s+developer|java\\s+developer|node\\.?js|golang|go\\s+developer|ruby|dotnet|\\.net|c\\+\\+|microservices|distributed\\s+systems)\\b/i],
  ['Cloud / DevOps / SRE', /\\b(devops|devsecops|sre|site\\s+reliability|cloud\\s+(engineer|architect)|platform\\s+engineer|infrastructure|kubernetes|docker|terraform|aws|azure|gcp)\\b/i],
  ['QA / Testing Engineer', /\\b(qa|quality\\s+assurance|sdet|test\\s+engineer|software\\s+tester|qa\\s+automation|manual\\s+testing)\\b/i],
  ['Software Engineer', /\\b(software\\s+engineer|software\\s+developer|sde\\b|swe\\b|systems\\s+engineer|application\\s+developer|member\\s+of\\s+technical\\s+staff|mts\\b)\\b/i],
  ['Product / Project / Ops', /\\b(product\\s+manager|program\\s+manager|project\\s+manager|scrum\\s+master|business\\s+analyst|operations|technical\\s+writer|solutions\\s+architect|customer\\s+success)\\b/i],
];

function getJobRoles(j) {{
  const title = String(j?.title || '');
  const matched = [];
  for (const [label, re] of ROLE_CATEGORIES) {{
    if (re.test(title)) matched.push(label);
  }}
  return matched.length ? matched : ['Other Roles'];
}}
let activeTab = DATA.activeResume ? 'matched' : 'all';

function esc(s) {{
  return String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

function formatJobTiming(j) {{
  const posted = j.postedAt || '';
  if (!posted) return '<span class="sub">Not listed</span>';
  const ms = Date.parse(posted);
  if (Number.isNaN(ms)) return `<span class="sub">${{esc(posted.slice(0, 16))}}</span>`;
  const diffMin = Math.max(0, Math.floor((Date.now() - ms) / 60000));
  let rel = '';
  if (diffMin < 1) rel = 'Just now';
  else if (diffMin < 60) rel = `${{diffMin}}m ago`;
  else if (diffMin < 1440) rel = `${{Math.floor(diffMin / 60)}}h ago`;
  else rel = `${{Math.floor(diffMin / 1440)}}d ago`;
  const hasTime = /T\\d{{2}}:\\d{{2}}/.test(posted) && !/T00:00:00Z?$/.test(posted);
  const d = new Date(ms);
  const exact = hasTime
    ? d.toLocaleString([], {{ year: 'numeric', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' }})
    : d.toLocaleDateString([], {{ year: 'numeric', month: 'short', day: '2-digit' }});
  return `<div><strong>${{esc(rel)}}</strong></div><div class="terms">${{esc(exact)}}</div>`;
}}

function statusBucket(st) {{
  st = (st || '').toLowerCase();
  if (['applied','submitted','sent'].includes(st)) return 'applied';
  if (['saved','bookmarked'].includes(st)) return 'saved';
  if (['interview','interviewing','offer','shortlisted'].includes(st)) return 'interview';
  if (['skipped','rejected','error'].includes(st)) return 'skipped';
  return 'new';
}}

function renderResumePanel() {{
  const r = DATA.activeResume;
  const st = document.getElementById('resume-status');
  const skillsEl = document.getElementById('resume-skills');
  if (!r) {{
    st.textContent = 'No resume loaded yet. Upload PDF/DOCX/MD/TXT to match jobs.';
    skillsEl.innerHTML = '';
    return;
  }}
  const matchedCount = DATA.jobs.filter(j => (j.matchScore || 0) >= 35).length;
  st.innerHTML = `Active: <strong>${{esc(r.filename)}}</strong> (${{esc(r.candidateName)}}) &mdash; <strong>${{matchedCount}}</strong> matching job(s) found`;
  skillsEl.innerHTML = '<span class="sub" style="margin:0 4px 0 0;">Extracted skills:</span>' +
    (r.skills || []).slice(0, 18).map(s => `<span class="skill-chip">${{esc(s)}}</span>`).join('');
}}

function renderHeaderAndCards() {{
  document.getElementById('gen-at').textContent = DATA.generatedAt;
  document.getElementById('mode-badge').textContent = LIVE_API ? 'Live server mode' : 'Live Web Mode';
  renderResumePanel();

  const counts = {{ applied: 0, new: 0, saved: 0, interview: 0, skipped: 0 }};
  for (const j of DATA.jobs) counts[statusBucket(j.status)]++;
  const resumeMatched = DATA.jobs.filter(j => (j.matchScore || 0) >= 35).length;
  const fresherCount = DATA.jobs.filter(j => j.expLevel === 'fresher').length;

  const cards = [
    ['Resume Matched', resumeMatched, 'matched', 'card-purple'],
    ['Fresher Jobs Only', fresherCount, 'fresher', 'card-blue'],
    ['Total Tracked', DATA.totalJobs, 'all', 'card-purple'],
    ['Applied', counts.applied, 'applied', 'card-green'],
    ['New / In Queue', counts.new, 'new', 'card-orange'],
    ['Companies', DATA.companiesCount, 'all', 'card-cyan'],
    ['Saved Answers', (DATA.answersList || []).length, 'answers', 'card-pink'],
  ];
  document.getElementById('kpi-cards').innerHTML = cards.map(([label, val, targetTab, cls]) =>
    `<div class="card ${{cls}}" style="cursor:pointer;" onclick="activeTab='${{targetTab}}';renderHeaderAndCards();renderTable();"><div class="label">${{esc(label)}}</div><div class="val">${{esc(val)}}</div></div>`
  ).join('');

  const indiaCount = DATA.jobs.filter(j => Boolean(j.indiaCity)).length;
  const naukriCount = DATA.jobs.filter(j => j.ats === 'naukri' || (j.source || '').includes('naukri')).length;
  const linkedinCount = DATA.jobs.filter(j => j.ats === 'linkedin' || (j.source || '').includes('linkedin')).length;
  const indeedCount = DATA.jobs.filter(j => j.ats === 'indeed' || (j.source || '').includes('indeed')).length;
  const ansCount = (DATA.answersList || []).length;
  const tabs = [
    ['matched', `Resume Matched (${{resumeMatched}})`, 'tab-purple'],
    ['fresher', `Fresher Jobs Only (${{fresherCount}})`, ''],
    ['india', `India All Cities (${{indiaCount}})`, 'tab-cyan'],
    ['naukri', `Naukri (${{naukriCount}})`, ''],
    ['linkedin', `LinkedIn (${{linkedinCount}})`, ''],
    ['indeed', `Indeed (${{indeedCount}})`, ''],
    ['all', `All Jobs (${{DATA.jobs.length}})`, 'tab-purple'],
    ['applied', `Applied (${{counts.applied}})`, 'tab-green'],
    ['new', `New / To Apply (${{counts.new}})`, 'tab-orange'],
    ['startups-india', `India Companies (${{DATA.jobs.filter(j => j.source.includes('startups-india')).length}})`, 'tab-cyan'],
    ['startups-france', `France Startups (${{DATA.jobs.filter(j => j.source.includes('startups-france')).length}})`, 'tab-cyan'],
    ['career-ops-scan', `Career-Ops Scan (${{DATA.jobs.filter(j => j.source.includes('career-ops-scan')).length}})`, 'tab-purple'],
    ['answers', `Saved Answers (${{ansCount}})`, 'tab-pink'],
    ['profile', 'Profile Details', ''],
  ];
  document.getElementById('source-tabs').innerHTML = tabs.map(([id, label, cls]) =>
    `<button class="tab ${{cls}} ${{activeTab === id ? 'active' : ''}}" data-tab="${{id}}">${{esc(label)}}</button>`
  ).join('');

  document.querySelectorAll('.tab').forEach(btn => {{
    btn.onclick = () => {{ activeTab = btn.dataset.tab; renderHeaderAndCards(); renderTable(); }};
  }});

  const atsSel = document.getElementById('ats-filter');
  const currentAts = atsSel.value;
  const atsList = [...new Set(DATA.jobs.map(j => j.ats).filter(Boolean))].sort();
  atsSel.innerHTML = '<option value="all">All ATS</option>' + atsList.map(a => `<option value="${{esc(a)}}">${{esc(a)}}</option>`).join('');
  if (atsList.includes(currentAts)) atsSel.value = currentAts;

  const roleSel = document.getElementById('role-filter');
  if (roleSel) {{
    const currentRole = roleSel.value;
    const roleCounts = {{}};
    for (const j of DATA.jobs) {{
      for (const r of getJobRoles(j)) {{
        roleCounts[r] = (roleCounts[r] || 0) + 1;
      }}
    }}
    const roleList = Object.keys(roleCounts).sort((a, b) => {{
      if (a === 'Other Roles') return 1;
      if (b === 'Other Roles') return -1;
      return roleCounts[b] - roleCounts[a];
    }});
    roleSel.innerHTML = `<option value="all">All Roles (${{DATA.jobs.length}})</option>` +
      roleList.map(r => `<option value="${{esc(r)}}">${{esc(r)}} (${{roleCounts[r]}})</option>`).join('');
    if (roleList.includes(currentRole)) roleSel.value = currentRole;
  }}

  const compSel = document.getElementById('company-filter');
  const currentComp = compSel.value;
  const compCounts = {{}};
  for (const j of DATA.jobs) {{
    if (j.company) compCounts[j.company] = (compCounts[j.company] || 0) + 1;
  }}
  const compList = Object.keys(compCounts).sort((a, b) => a.localeCompare(b));
  compSel.innerHTML = `<option value="all">All Companies (${{compList.length}})</option>` +
    compList.map(c => `<option value="${{esc(c)}}">${{esc(c)}} (${{compCounts[c]}})</option>`).join('');
  if (compList.includes(currentComp)) compSel.value = currentComp;
}}

const WEB_STATE_KEY = 'careerpilot_web_state_v2';

function saveWebState() {{
  if (LIVE_API) return;
  try {{
    const statuses = {{}};
    for (const j of DATA.jobs) {{
      if (j.status && j.status !== 'new') statuses[j.id] = j.status;
    }}
    const basePayload = {{
      activeResume: DATA.activeResume || null,
      hubProfile: DATA.hubProfile || {{}},
      answersList: DATA.answersList || [],
      statuses,
      tracking: window._webTracking || {{}},
    }};
    const webExtra = (DATA.jobs || []).filter(j => String(j.id || '').startsWith('web-')).map(j => ({{
      id: j.id, company: j.company, title: j.title, location: j.location,
      url: j.url, apply_url: j.apply_url, status: j.status, ats: j.ats,
      source: j.source, postedAt: j.postedAt, indiaCity: j.indiaCity,
      expLevel: j.expLevel, expMin: j.expMin, expMax: j.expMax, expLabel: j.expLabel
    }}));
    try {{
      localStorage.setItem(WEB_STATE_KEY, JSON.stringify({{ ...basePayload, extraJobs: webExtra.slice(0, 2000) }}));
    }} catch (_) {{
      localStorage.setItem(WEB_STATE_KEY, JSON.stringify({{ ...basePayload, extraJobs: webExtra.slice(0, 400) }}));
    }}
  }} catch (_) {{}}
}}

function loadWebState() {{
  if (LIVE_API) return;
  try {{
    let raw = localStorage.getItem(WEB_STATE_KEY);
    if (!raw) {{
      const v1Raw = localStorage.getItem('careerpilot_web_state_v1');
      if (!v1Raw) return;
      const v1 = JSON.parse(v1Raw);
      if (v1.hubProfile) DATA.hubProfile = Object.assign({{}}, DATA.hubProfile || {{}}, v1.hubProfile);
      if (Array.isArray(v1.answersList)) DATA.answersList = v1.answersList;
      if (v1.activeResume) {{
        DATA.activeResume = normalizeResumeObj(v1.activeResume);
        scoreJobsInBrowser(DATA.activeResume);
      }}
      saveWebState();
      return;
    }}
    const st = JSON.parse(raw);
    if (Array.isArray(st.extraJobs) && st.extraJobs.length) {{
      const seen = new Set(DATA.jobs.map(j => `${{(j.company||'').toLowerCase()}}::${{(j.title||'').toLowerCase()}}`));
      const seenIds = new Set(DATA.jobs.map(j => j.id));
      for (const ej of st.extraJobs) {{
        if (!ej || !ej.id || seenIds.has(ej.id)) continue;
        const k = `${{(ej.company||'').toLowerCase()}}::${{(ej.title||'').toLowerCase()}}`;
        if (seen.has(k)) continue;
        seen.add(k);
        seenIds.add(ej.id);
        DATA.jobs.push(ej);
      }}
    }}
    if (st.statuses) {{
      for (const j of DATA.jobs) {{
        if (st.statuses[j.id]) j.status = st.statuses[j.id];
      }}
    }}
    if (st.hubProfile) DATA.hubProfile = Object.assign({{}}, DATA.hubProfile || {{}}, st.hubProfile);
    if (Array.isArray(st.answersList)) DATA.answersList = st.answersList;
    if (st.tracking) window._webTracking = st.tracking;
    if (st.activeResume) {{
      DATA.activeResume = normalizeResumeObj(st.activeResume);
      scoreJobsInBrowser(DATA.activeResume);
    }}
    DATA.totalJobs = DATA.jobs.length;
    DATA.companiesCount = new Set(DATA.jobs.map(j => j.company).filter(Boolean)).size;
  }} catch (_) {{}}
}}

async function updateJobStatus(id, newStatus) {{
  const job = DATA.jobs.find(j => j.id === id);
  if (!LIVE_API) {{
    if (job) job.status = newStatus;
    saveWebState();
    renderHeaderAndCards();
    renderTable();
    return;
  }}
  const res = await fetch('/api/status', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{
      id,
      status: newStatus,
      company: job?.company || '',
      title: job?.title || '',
      url: job?.apply_url || job?.url || '',
      location: job?.location || '',
      postedAt: job?.postedAt || ''
    }})
  }});
  if (res.ok) {{
    if (job) job.status = newStatus;
    renderHeaderAndCards();
    renderTable();
  }}
}}

function escapeRe(s) {{
  return String(s || '').replace(/[.*+?^${{}}()|[\\]\\\\]/g, '\\\\$&');
}}

function hasTermBoundary(hayLower, term) {{
  if (!hayLower || !term) return false;
  const t = String(term).toLowerCase();
  if (!hayLower.includes(t)) return false;
  try {{
    const re = new RegExp('(?<![a-z0-9])' + escapeRe(t) + '(?![a-z0-9])');
    return re.test(hayLower);
  }} catch (_) {{
    const reFallback = new RegExp('(?:^|[^a-z0-9])' + escapeRe(t) + '(?:$|[^a-z0-9])');
    return reFallback.test(hayLower);
  }}
}}

function normalizeResumeObj(resObj) {{
  if (Array.isArray(resObj)) resObj = {{ skills: resObj, keywords: resObj }};
  const r = Object.assign({{}}, resObj || {{}});
  const skills = Array.isArray(r.skills) ? r.skills : [];
  if (!Array.isArray(r.keywords) || !r.keywords.length) r.keywords = [...new Set(skills)];
  if (!Array.isArray(r.roleHints) || !r.roleHints.length) {{
    const hints = [];
    const skSet = new Set(skills);
    for (const rk of Object.keys(ROLE_SYNONYMS)) {{
      if (skSet.has(rk)) hints.push(rk);
    }}
    if (!hints.length && ['python', 'sql', 'etl', 'azure'].some(s => skSet.has(s))) {{
      hints.push('software engineer', 'data engineer');
    }}
    r.roleHints = hints;
  }}
  if (!Array.isArray(r.locationHints)) {{
    r.locationHints = ['india', 'bangalore', 'bengaluru', 'hyderabad', 'pune', 'mumbai', 'delhi', 'remote'];
  }}
  return r;
}}

function extractResumeProfileBrowser(text, filename) {{
  const lower = String(text || '').replace(/\\s+/g, ' ').toLowerCase();
  const skills = [];
  for (const sk of KNOWN_SKILLS) {{
    if (hasTermBoundary(lower, sk)) skills.push(sk);
  }}
  const roleHints = [];
  for (const rk of Object.keys(ROLE_SYNONYMS)) {{
    if (lower.includes(rk)) roleHints.push(rk);
  }}
  if (!roleHints.length && ['python', 'sql', 'etl', 'azure'].some(s => skills.includes(s))) {{
    roleHints.push('software engineer', 'data engineer');
  }}
  const locHints = [];
  for (const loc of ['india', 'bangalore', 'bengaluru', 'hyderabad', 'pune', 'mumbai', 'delhi', 'france', 'paris', 'remote']) {{
    if (hasTermBoundary(lower, loc)) locHints.push(loc);
  }}
  const cleanName = String(filename || 'Resume').replace(/\\.(pdf|docx?|md|txt)$/i, '');
  return {{
    filename,
    candidateName: cleanName,
    skills: skills.slice(0, 30),
    roleHints,
    locationHints: locHints,
    keywords: [...new Set(skills)],
  }};
}}

function scoreJobsInBrowser(resumeOrSkills) {{
  const resume = normalizeResumeObj(resumeOrSkills);
  const keywords = resume.keywords || [];
  const roleHints = resume.roleHints || [];
  const locHints = resume.locationHints || [];
  for (const j of DATA.jobs) {{
    const titleL = String(j.title || '').toLowerCase();
    const locL = String(j.location || '').toLowerCase();
    const matched = [];
    let titleScore = 0;
    for (const kw of keywords) {{
      if (hasTermBoundary(titleL, kw)) {{
        matched.push(kw);
        titleScore += 28;
      }}
    }}
    for (const role of roleHints) {{
      if (titleL.includes(role)) {{
        if (!matched.includes(role)) matched.push(role);
        titleScore += 40;
      }} else {{
        for (const syn of (ROLE_SYNONYMS[role] || [])) {{
          if (hasTermBoundary(titleL, syn)) {{
            if (!matched.includes(syn)) matched.push(syn);
            titleScore += 18;
          }}
        }}
      }}
    }}
    let score = titleScore;
    if (score > 0 && (locL.includes('remote') || locHints.some(loc => locL.includes(loc)))) {{
      score += 10;
    }}
    const finalScore = Math.min(100, score);
    j.matchScore = finalScore;
    j.matchTier = finalScore >= 65 ? 'strong' : (finalScore >= 35 ? 'good' : (finalScore > 0 ? 'partial' : 'low'));
    j.matchedTerms = matched.slice(0, 6);
  }}
}}

async function clientScoreText(text, filename) {{
  const profile = extractResumeProfileBrowser(text, filename);
  const geminiSkills = await extractSkillsWithGemini(text);
  if (geminiSkills.length) {{
    const set = new Set([...profile.skills, ...geminiSkills.map(s => s.toLowerCase())]);
    profile.skills = [...set].slice(0, 30);
    profile.keywords = [...set];
  }}
  DATA.activeResume = profile;
  scoreJobsInBrowser(profile);
  saveWebState();
  const guide = document.getElementById('gemini-guide-box');
  if (guide) guide.open = false;
  activeTab = 'matched';
  renderHeaderAndCards();
  renderTable();
  const wrap = document.getElementById('jobs-table-wrap');
  if (wrap) wrap.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
}}

async function extractDocxTextBrowser(buf) {{
  const view = new DataView(buf);
  const bytes = new Uint8Array(buf);
  const dec = new TextDecoder('utf-8');
  let eocd = -1;
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 65558); i--) {{
    if (view.getUint32(i, true) === 0x06054b50) {{ eocd = i; break; }}
  }}
  if (eocd < 0) return dec.decode(bytes);
  const cdSize = view.getUint32(eocd + 12, true);
  const cdOffset = view.getUint32(eocd + 16, true);
  let pos = cdOffset;
  while (pos < cdOffset + cdSize && pos + 46 <= bytes.length) {{
    if (view.getUint32(pos, true) !== 0x02014b50) break;
    const compMethod = view.getUint16(pos + 10, true);
    const compSize = view.getUint32(pos + 20, true);
    const fnLen = view.getUint16(pos + 28, true);
    const exLen = view.getUint16(pos + 30, true);
    const cmLen = view.getUint16(pos + 32, true);
    const lhOffset = view.getUint32(pos + 42, true);
    const name = dec.decode(bytes.subarray(pos + 46, pos + 46 + fnLen));
    pos += 46 + fnLen + exLen + cmLen;
    if (name === 'word/document.xml') {{
      const lFnLen = view.getUint16(lhOffset + 26, true);
      const lExLen = view.getUint16(lhOffset + 28, true);
      const dataStart = lhOffset + 30 + lFnLen + lExLen;
      const chunk = bytes.subarray(dataStart, dataStart + compSize);
      let xml = '';
      if (compMethod === 0) {{
        xml = dec.decode(chunk);
      }} else if (compMethod === 8 && typeof DecompressionStream !== 'undefined') {{
        const ds = new DecompressionStream('deflate-raw');
        const out = await new Response(new Blob([chunk]).stream().pipeThrough(ds)).arrayBuffer();
        xml = dec.decode(out);
      }}
      return xml.replace(/<w:p\\b[^>]*>/g, '\\n').replace(/<[^>]+>/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/\\s+/g, ' ').trim();
    }}
  }}
  return '';
}}

async function loadPdfJs() {{
  if (window.pdfjsLib) return window.pdfjsLib;
  await new Promise((resolve, reject) => {{
    const s = document.createElement('script');
    s.src = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.min.js';
    s.onload = resolve;
    s.onerror = () => reject(new Error('Could not load pdf.js'));
    document.head.appendChild(s);
  }});
  if (window.pdfjsLib && !window.pdfjsLib.GlobalWorkerOptions.workerSrc) {{
    try {{
      const wr = await fetch('https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.worker.min.js');
      if (wr.ok) {{
        const wText = await wr.text();
        window.pdfjsLib.GlobalWorkerOptions.workerSrc = URL.createObjectURL(new Blob([wText], {{ type: 'application/javascript' }}));
      }}
    }} catch (_) {{}}
  }}
  return window.pdfjsLib;
}}

async function extractPdfTextBrowser(buf) {{
  try {{
    const lib = await loadPdfJs();
    if (lib) {{
      const opts = {{ data: new Uint8Array(buf) }};
      if (!lib.GlobalWorkerOptions.workerSrc) opts.disableWorker = true;
      let pdf;
      try {{
        pdf = await lib.getDocument(opts).promise;
      }} catch (_) {{
        pdf = await lib.getDocument({{ data: new Uint8Array(buf), disableWorker: true }}).promise;
      }}
      let text = '';
      for (let i = 1; i <= pdf.numPages; i++) {{
        const page = await pdf.getPage(i);
        const content = await page.getTextContent();
        text += '\\n' + content.items.map(it => it.str || '').join(' ');
      }}
      const cleaned = text.replace(/\\s+/g, ' ').trim();
      if (cleaned.length > 20) return cleaned;
    }}
  }} catch (_) {{}}
  const raw = new TextDecoder('latin1').decode(new Uint8Array(buf));
  const parts = [];
  const tjRe = /\\(([^()\\\\]{{2,200}})\\)\\s*Tj/g;
  let m;
  while ((m = tjRe.exec(raw)) !== null) parts.push(m[1]);
  return (parts.join(' ') + ' ' + raw.replace(/[^A-Za-z0-9+#.\\s-]/g, ' ')).trim();
}}

document.getElementById('upload-btn').addEventListener('click', async () => {{
  const input = document.getElementById('resume-file');
  const file = input.files && input.files[0];
  if (!file) {{
    alert('Please select a resume file (.pdf, .docx, .md, or .txt) first.');
    return;
  }}
  const statusEl = document.getElementById('resume-status');
  statusEl.textContent = 'Parsing resume and matching jobs...';

  if (!LIVE_API) {{
    try {{
      let txt = '';
      if (/\\.(txt|md)$/i.test(file.name)) {{
        txt = await file.text();
      }} else if (/\\.docx$/i.test(file.name)) {{
        txt = await extractDocxTextBrowser(await file.arrayBuffer());
      }} else if (/\\.pdf$/i.test(file.name)) {{
        txt = await extractPdfTextBrowser(await file.arrayBuffer());
      }} else {{
        txt = await file.text();
      }}
      if (!txt || txt.trim().length < 5) {{
        statusEl.textContent = 'Could not extract text from this file. Try a text-based PDF, DOCX, MD, or TXT.';
        return;
      }}
      await clientScoreText(txt, file.name);
      return;
    }} catch (err) {{
      statusEl.textContent = 'Resume parse error: ' + err.message;
      return;
    }}
  }}

  const buf = await file.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let bin = '';
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  const contentBase64 = btoa(bin);

  const res = await fetch('/api/upload-resume', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ filename: file.name, contentBase64 }})
  }});
  if (!res.ok) {{
    const err = await res.text();
    statusEl.textContent = 'Upload failed: ' + err;
    return;
  }}
  DATA = await res.json();
  activeTab = 'matched';
  renderHeaderAndCards();
  renderTable();
}});

document.getElementById('use-cv-btn').addEventListener('click', async () => {{
  if (!LIVE_API) return;
  const res = await fetch('/api/use-cv', {{ method: 'POST' }});
  if (res.ok) {{
    DATA = await res.json();
    activeTab = 'matched';
    renderHeaderAndCards();
    renderTable();
  }}
}});

let currentFiltered = [];

async function autoApplyJob(id) {{
  const job = DATA.jobs.find(j => j.id === id);
  if (!job) return;
  if (!LIVE_API) {{
    const link = job.apply_url || job.url;
    if (link) window.open(link, '_blank', 'noopener');
    const logEl = document.getElementById('apply-log');
    logEl.textContent = `Opened ${{job.company}} application link! For full automatic Chrome profile-fill + 30s N/A fallback, run .\\run_dashboard.bat locally.`;
    return;
  }}
  const submit = document.getElementById('apply-mode').value === 'submit';
  const logEl = document.getElementById('apply-log');
  const btn = document.querySelector(`button[data-apply-id="${{CSS.escape(id)}}"]`);
  if (btn) {{ btn.disabled = true; btn.textContent = 'Applying...'; }}
  logEl.textContent = `Running Auto Apply (${{submit ? 'Fill & Submit' : 'Fill & Review'}}) for ${{job.company}} — ${{job.title}}...`;

  try {{
    const res = await fetch('/api/auto-apply', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{
        id: job.id,
        url: job.apply_url || job.url,
        company: job.company,
        title: job.title,
        submit
      }})
    }});
    const out = await res.json();
    if (out.newStatus) job.status = out.newStatus;
    if (out.skipped) {{
      logEl.textContent = `Skipped ${{job.company}}: ${{out.reason || 'unsupported or duplicate'}}`;
    }} else if (out.ok) {{
      logEl.textContent = `${{job.company}} (${{out.ats}}): filled ${{out.filledCount || 0}} from profile, ${{out.userFilledCount || 0}} manual, ${{out.naFilledCount || 0}} N/A after 30s wait, submitted=${{Boolean(out.submitted)}}`;
    }} else {{
      logEl.style.color = out.needsDesktopBrowser ? '#c2410c' : '';
      logEl.style.fontWeight = out.needsDesktopBrowser ? '600' : '';
      logEl.textContent = out.needsDesktopBrowser ? out.error : `Auto Apply error for ${{job.company}}: ${{out.error || 'unknown error'}}`;
    }}
    renderHeaderAndCards();
    renderTable();
  }} catch (err) {{
    logEl.textContent = 'Auto Apply request failed: ' + err.message;
  }} finally {{
    if (btn) {{ btn.disabled = false; btn.textContent = 'Auto Apply'; }}
  }}
}}

document.getElementById('launch-browser-btn').addEventListener('click', async () => {{
  if (!LIVE_API) return;
  const logEl = document.getElementById('apply-log');
  logEl.textContent = 'Opening visible Chrome window...';
  const res = await fetch('/api/launch-browser', {{ method: 'POST' }});
  const out = await res.json();
  logEl.textContent = out.ok ? `Visible Chrome ready at ${{out.cdpUrl}}` : `Failed to open Chrome: ${{out.error}}`;
}});

const autoApplyQueue = {{
  running: false,
  stopRequested: false,
  candidates: [],
  index: 0,
  processed: 0,
  submit: false,
}};

function syncQueueButtons() {{
  const startBtn = document.getElementById('auto-apply-start-btn');
  const stopBtn = document.getElementById('auto-apply-stop-btn');
  const contBtn = document.getElementById('auto-apply-continue-btn');
  if (!startBtn || !stopBtn || !contBtn) return;
  startBtn.disabled = autoApplyQueue.running;
  stopBtn.disabled = !autoApplyQueue.running;
  contBtn.disabled = autoApplyQueue.running || autoApplyQueue.index >= autoApplyQueue.candidates.length;
}}

async function runAutoApplyQueueLoop() {{
  const logEl = document.getElementById('apply-log');
  autoApplyQueue.running = true;
  autoApplyQueue.stopRequested = false;
  syncQueueButtons();

  while (autoApplyQueue.index < autoApplyQueue.candidates.length) {{
    if (autoApplyQueue.stopRequested) {{
      logEl.textContent = `Stopped at ${{autoApplyQueue.index}} of ${{autoApplyQueue.candidates.length}} job(s). Click Continue to resume.`;
      break;
    }}
    const job = autoApplyQueue.candidates[autoApplyQueue.index];
    logEl.textContent = `Running [${{autoApplyQueue.index + 1}}/${{autoApplyQueue.candidates.length}}]: ${{job.company}} — ${{job.title}}...`;
    try {{
      const res = await fetch('/api/auto-apply', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{
          id: job.id,
          url: job.apply_url || job.url,
          company: job.company,
          title: job.title,
          submit: autoApplyQueue.submit
        }})
      }});
      const out = await res.json();
      const target = DATA.jobs.find(x => x.id === job.id);
      if (target && out.newStatus) target.status = out.newStatus;
      autoApplyQueue.processed++;
    }} catch (err) {{
      logEl.textContent = `Error on ${{job.company}}: ${{err.message}}`;
    }}
    autoApplyQueue.index++;
    renderHeaderAndCards();
    renderTable();
  }}

  autoApplyQueue.running = false;
  if (!autoApplyQueue.stopRequested && autoApplyQueue.index >= autoApplyQueue.candidates.length && autoApplyQueue.candidates.length > 0) {{
    logEl.textContent = `Queue complete: processed ${{autoApplyQueue.processed}} job(s).`;
  }}
  syncQueueButtons();
}}

document.getElementById('auto-apply-start-btn').addEventListener('click', () => {{
  if (!LIVE_API) {{
    alert('Auto Apply requires live server mode (http://127.0.0.1:8787/).');
    return;
  }}
  const candidates = currentFiltered.filter(j => statusBucket(j.status) === 'new' && (j.apply_url || j.url));
  const logEl = document.getElementById('apply-log');
  if (candidates.length === 0) {{
    logEl.textContent = 'No new jobs with URLs in the current filtered view.';
    return;
  }}
  autoApplyQueue.candidates = candidates;
  autoApplyQueue.index = 0;
  autoApplyQueue.processed = 0;
  autoApplyQueue.submit = document.getElementById('apply-mode').value === 'submit';
  runAutoApplyQueueLoop();
}});

document.getElementById('auto-apply-stop-btn').addEventListener('click', () => {{
  if (!autoApplyQueue.running) return;
  autoApplyQueue.stopRequested = true;
  document.getElementById('apply-log').textContent = 'Stopping after the current job finishes...';
  syncQueueButtons();
}});

document.getElementById('auto-apply-continue-btn').addEventListener('click', () => {{
  if (!LIVE_API || autoApplyQueue.running || autoApplyQueue.index >= autoApplyQueue.candidates.length) return;
  autoApplyQueue.submit = document.getElementById('apply-mode').value === 'submit';
  runAutoApplyQueueLoop();
}});

async function deleteSavedAnswer(name) {{
  if (!LIVE_API) {{
    DATA.answersList = (DATA.answersList || []).filter(a => a.name !== name);
    saveWebState();
    renderHeaderAndCards();
    renderTable();
    return;
  }}
  const res = await fetch('/api/answers/delete', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ name }})
  }});
  if (res.ok) {{
    DATA = await res.json();
    renderHeaderAndCards();
    renderTable();
  }}
}}

document.getElementById('save-answer-btn').addEventListener('click', async () => {{
  const name = document.getElementById('ans-question').value.trim();
  const value = document.getElementById('ans-value').value.trim();
  if (!name || !value) {{
    alert('Please enter both Question and Answer.');
    return;
  }}
  if (!LIVE_API) {{
    DATA.answersList = (DATA.answersList || []).filter(a => a.name !== name);
    DATA.answersList.unshift({{ name, value, source: 'browser', updated: new Date().toISOString().slice(0, 19).replace('T', ' ') }});
    document.getElementById('ans-question').value = '';
    document.getElementById('ans-value').value = '';
    saveWebState();
    renderHeaderAndCards();
    renderTable();
    return;
  }}
  const res = await fetch('/api/answers', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ name, value }})
  }});
  if (res.ok) {{
    document.getElementById('ans-question').value = '';
    document.getElementById('ans-value').value = '';
    DATA = await res.json();
    renderHeaderAndCards();
    renderTable();
  }}
}});

function renderAnswersPanel() {{
  const list = DATA.answersList || [];
  const tbody = document.getElementById('answers-tbody');
  const empty = document.getElementById('answers-empty');
  if (list.length === 0) {{
    tbody.innerHTML = '';
    empty.style.display = 'block';
    return;
  }}
  empty.style.display = 'none';
  tbody.innerHTML = list.map(a => `<tr>
    <td><strong>${{esc(a.name)}}</strong></td>
    <td>${{esc(a.value)}}</td>
    <td><span class="pill ats">${{esc(a.source)}}</span></td>
    <td>${{esc(a.updated || '—')}}</td>
    <td><button class="btn-secondary" style="padding:4px 9px;font-size:12px;" data-name="${{esc(a.name)}}" onclick="deleteSavedAnswer(this.dataset.name)">Delete</button></td>
  </tr>`).join('');
}}

function renderNaukriPanel() {{
  const plan = DATA.naukriPlan || {{ keywords: [], links: [] }};
  document.getElementById('naukri-kw-info').textContent =
    'Resume keywords: ' + (plan.keywords || []).join(', ');
  document.getElementById('naukri-city-links').innerHTML =
    '<span class="sub" style="margin:0 6px 0 0;">Open Resume Search on Naukri:</span>' +
    (plan.links || []).map(l => `<a class="btn" href="${{esc(l.url)}}" target="_blank" rel="noopener">${{esc(l.label)}}</a>`).join('');
}}

document.getElementById('scan-naukri-btn').addEventListener('click', async () => {{
  if (!LIVE_API) {{ alert('Live server mode required.'); return; }}
  const msg = document.getElementById('naukri-scan-msg');
  msg.textContent = 'Scanning Naukri for resume-matched jobs...';
  try {{
    const res = await fetch('/api/scan-naukri', {{ method: 'POST' }});
    const out = await res.json();
    if (out.data) DATA = out.data;
    if ((out.errors || []).length > 0 && (out.count || 0) === 0) {{
      msg.textContent = `Could not reach naukri.com from this network (${{out.errors[0].error}}) — use the city links below or paste jobs.`;
    }} else {{
      msg.textContent = `Naukri scan complete: ${{out.count || 0}} job(s) matched.`;
    }}
    renderHeaderAndCards();
    renderTable();
  }} catch (err) {{
    msg.textContent = 'Naukri scan error: ' + err.message;
  }}
}});

document.getElementById('add-naukri-btn').addEventListener('click', async () => {{
  if (!LIVE_API) return;
  const company = document.getElementById('nk-company').value.trim();
  const title = document.getElementById('nk-title').value.trim();
  const location = document.getElementById('nk-location').value.trim() || 'India';
  const url = document.getElementById('nk-url').value.trim();
  if (!title || !url) {{ alert('Please enter Job Title and Naukri URL.'); return; }}
  const res = await fetch('/api/add-job', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ company: company || 'Naukri Employer', title, location, url, source: 'naukri' }})
  }});
  if (res.ok) {{
    document.getElementById('nk-company').value = '';
    document.getElementById('nk-title').value = '';
    document.getElementById('nk-location').value = '';
    document.getElementById('nk-url').value = '';
    DATA = await res.json();
    renderHeaderAndCards();
    renderTable();
  }}
}});

function renderLinkedInPanel() {{
  const plan = DATA.linkedinPlan || {{ keywords: [], links: [] }};
  document.getElementById('linkedin-kw-info').textContent =
    'Resume keywords: ' + (plan.keywords || []).join(', ');
  document.getElementById('linkedin-city-links').innerHTML =
    '<span class="sub" style="margin:0 6px 0 0;">Open Resume Search on LinkedIn:</span>' +
    (plan.links || []).map(l => `<a class="btn" href="${{esc(l.url)}}" target="_blank" rel="noopener">${{esc(l.label)}}</a>`).join('');
}}

document.getElementById('scan-linkedin-btn').addEventListener('click', async () => {{
  if (!LIVE_API) {{ alert('Live server mode required.'); return; }}
  const msg = document.getElementById('linkedin-scan-msg');
  msg.textContent = 'Scanning LinkedIn live for resume-matched jobs...';
  try {{
    const res = await fetch('/api/scan-linkedin', {{ method: 'POST' }});
    const out = await res.json();
    if (out.data) DATA = out.data;
    msg.textContent = `LinkedIn scan complete: ${{out.count || 0}} job(s) found across Indian cities.`;
    renderHeaderAndCards();
    renderTable();
  }} catch (err) {{
    msg.textContent = 'LinkedIn scan error: ' + err.message;
  }}
}});

document.getElementById('add-linkedin-btn').addEventListener('click', async () => {{
  if (!LIVE_API) return;
  const company = document.getElementById('li-company').value.trim();
  const title = document.getElementById('li-title').value.trim();
  const location = document.getElementById('li-location').value.trim() || 'India';
  const url = document.getElementById('li-url').value.trim();
  if (!title || !url) {{ alert('Please enter Job Title and LinkedIn URL.'); return; }}
  const res = await fetch('/api/add-job', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ company: company || 'LinkedIn Employer', title, location, url, source: 'linkedin' }})
  }});
  if (res.ok) {{
    document.getElementById('li-company').value = '';
    document.getElementById('li-title').value = '';
    document.getElementById('li-location').value = '';
    document.getElementById('li-url').value = '';
    DATA = await res.json();
    renderHeaderAndCards();
    renderTable();
  }}
}});

function renderIndeedPanel() {{
  const plan = DATA.indeedPlan || {{ keywords: [], links: [] }};
  document.getElementById('indeed-kw-info').textContent =
    'Resume keywords: ' + (plan.keywords || []).join(', ');
  document.getElementById('indeed-city-links').innerHTML =
    '<span class="sub" style="margin:0 6px 0 0;">Open Resume Search on Indeed:</span>' +
    (plan.links || []).map(l => `<a class="btn" href="${{esc(l.url)}}" target="_blank" rel="noopener">${{esc(l.label)}}</a>`).join('');
}}

document.getElementById('scan-indeed-btn').addEventListener('click', async () => {{
  if (!LIVE_API) {{ alert('Live server mode required.'); return; }}
  const msg = document.getElementById('indeed-scan-msg');
  msg.textContent = 'Scanning Indeed for resume-matched jobs...';
  try {{
    const res = await fetch('/api/scan-indeed', {{ method: 'POST' }});
    const out = await res.json();
    if (out.data) DATA = out.data;
    if ((out.errors || []).length > 0 && (out.count || 0) === 0) {{
      msg.textContent = `${{out.errors[0].error}} — use the city search links below or paste jobs.`;
    }} else {{
      msg.textContent = `Indeed scan complete: ${{out.count || 0}} job(s) found.`;
    }}
    renderHeaderAndCards();
    renderTable();
  }} catch (err) {{
    msg.textContent = 'Indeed scan error: ' + err.message;
  }}
}});

document.getElementById('add-indeed-btn').addEventListener('click', async () => {{
  if (!LIVE_API) return;
  const company = document.getElementById('in-company').value.trim();
  const title = document.getElementById('in-title').value.trim();
  const location = document.getElementById('in-location').value.trim() || 'India';
  const url = document.getElementById('in-url').value.trim();
  if (!title || !url) {{ alert('Please enter Job Title and Indeed URL.'); return; }}
  const res = await fetch('/api/add-job', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ company: company || 'Indeed Employer', title, location, url, source: 'indeed' }})
  }});
  if (res.ok) {{
    document.getElementById('in-company').value = '';
    document.getElementById('in-title').value = '';
    document.getElementById('in-location').value = '';
    document.getElementById('in-url').value = '';
    DATA = await res.json();
    renderHeaderAndCards();
    renderTable();
  }}
}});

let _renderSeq = 0;
function renderJobRowHtml(j) {{
  const link = j.apply_url || j.url;
  const score = j.matchScore ?? 0;
  const tier = j.matchTier || 'low';
  const terms = (j.matchedTerms || []).join(', ');
  const stBucket = statusBucket(j.status);
  const stCls = (j.status || '').toLowerCase() === 'saved' ? 'st-saved' : `st-${{stBucket}}`;
  const stCell = `<select class="row-status ${{stCls}}" onchange="updateJobStatus('${{esc(j.id)}}', this.value)">
        ${{['new','saved','filled','applied','shortlisted','interview','skipped','rejected'].map(s => `<option value="${{s}}" ${{j.status === s ? 'selected' : ''}}>${{s}}</option>`).join('')}}
       </select>`;
  const applyBtn = link
    ? `<button class="btn-primary" style="padding:4px 9px;font-size:12px;" data-apply-id="${{esc(j.id)}}" onclick="autoApplyJob('${{esc(j.id)}}')">${{LIVE_API ? 'Auto Apply' : 'Apply'}}</button>`
    : '';
  return `<tr>
    <td>
      <span class="pill match-${{esc(tier)}}">${{score}}%</span>
      ${{terms ? `<div class="terms">${{esc(terms)}}</div>` : ''}}
    </td>
    <td><strong class="comp-link" title="Filter by company" data-comp="${{esc(j.company)}}" onclick="selectCompanyFilter(this.dataset.comp)">${{esc(j.company)}}</strong></td>
    <td>${{esc(j.title)}}${{j.expLevel === 'fresher' ? ' <div><span class="pill st-applied" style="margin-top:3px;font-size:10.5px;">Fresher / Entry</span></div>' : ''}}${{j.expLabel ? ` <div><span class="pill match-partial" style="margin-top:3px;font-size:10.5px;">${{esc(j.expLabel)}}</span></div>` : ''}}</td>
    <td>${{esc(j.location || '—')}}</td>
    <td><span class="pill ats">${{esc(j.ats)}}</span></td>
    <td>${{stCell}}</td>
    <td style="white-space:nowrap;">${{formatJobTiming(j)}}</td>
    <td>${{esc(j.source)}}</td>
    <td style="white-space:nowrap;display:flex;gap:6px;align-items:center;">
      ${{applyBtn}}
      <button class="btn-tracker" style="padding:4px 8px;font-size:12px;" onclick="openJobDetails('${{esc(j.id)}}')">Details</button>
      ${{link ? `<a class="btn" href="${{esc(link)}}" target="_blank" rel="noopener">Open</a>` : '—'}}
    </td>
  </tr>`;
}}

function renderTable() {{
  const answersPanel = document.getElementById('answers-panel');
  const profilePanel = document.getElementById('profile-panel');
  const naukriPanel = document.getElementById('naukri-panel');
  const linkedinPanel = document.getElementById('linkedin-panel');
  const indeedPanel = document.getElementById('indeed-panel');
  const jobsWrap = document.getElementById('jobs-table-wrap');
  const controls = document.querySelector('.controls');
  if (activeTab === 'answers') {{
    answersPanel.style.display = 'block';
    profilePanel.style.display = 'none';
    naukriPanel.style.display = 'none';
    linkedinPanel.style.display = 'none';
    indeedPanel.style.display = 'none';
    jobsWrap.style.display = 'none';
    controls.style.display = 'none';
    renderAnswersPanel();
    return;
  }}
  if (activeTab === 'profile') {{
    answersPanel.style.display = 'none';
    profilePanel.style.display = 'block';
    naukriPanel.style.display = 'none';
    linkedinPanel.style.display = 'none';
    indeedPanel.style.display = 'none';
    jobsWrap.style.display = 'none';
    controls.style.display = 'none';
    renderProfilePanel();
    return;
  }}
  naukriPanel.style.display = activeTab === 'naukri' ? 'block' : 'none';
  if (activeTab === 'naukri') renderNaukriPanel();
  linkedinPanel.style.display = activeTab === 'linkedin' ? 'block' : 'none';
  if (activeTab === 'linkedin') renderLinkedInPanel();
  indeedPanel.style.display = activeTab === 'indeed' ? 'block' : 'none';
  if (activeTab === 'indeed') renderIndeedPanel();
  answersPanel.style.display = 'none';
  profilePanel.style.display = 'none';
  jobsWrap.style.display = 'block';
  controls.style.display = 'flex';
  const q = document.getElementById('search').value.trim().toLowerCase();
  const stFilter = document.getElementById('status-filter').value;
  const atsFilter = document.getElementById('ats-filter').value;
  const companyFilter = document.getElementById('company-filter').value;
  const roleFilter = document.getElementById('role-filter')?.value || 'all';
  const cityFilter = document.getElementById('city-filter').value;
  const timeFilter = document.getElementById('time-filter').value;
  const expFilter = document.getElementById('exp-filter').value;
  const sortBy = document.getElementById('sort-by').value;
  const timeCutoffs = {{ '24h': 86400000, '3d': 3*86400000, '7d': 7*86400000, '30d': 30*86400000 }};
  const nowMs = Date.now();

  const filtered = DATA.jobs.filter(j => {{
    if (activeTab === 'matched' && (j.matchScore || 0) < 35) return false;
    if (activeTab === 'fresher' && j.expLevel !== 'fresher') return false;
    if (activeTab === 'india' && !j.indiaCity) return false;
    if (activeTab === 'naukri' && j.ats !== 'naukri' && !(j.source || '').includes('naukri')) return false;
    if (activeTab === 'linkedin' && j.ats !== 'linkedin' && !(j.source || '').includes('linkedin')) return false;
    if (activeTab === 'indeed' && j.ats !== 'indeed' && !(j.source || '').includes('indeed')) return false;
    if (activeTab === 'applied' && statusBucket(j.status) !== 'applied') return false;
    if (activeTab === 'new' && statusBucket(j.status) !== 'new') return false;
    if (['startups-india', 'startups-france', 'career-ops-scan'].includes(activeTab) && !j.source.includes(activeTab)) return false;
    if (stFilter !== 'all' && statusBucket(j.status) !== stFilter) return false;
    if (atsFilter !== 'all' && j.ats !== atsFilter) return false;
    if (companyFilter !== 'all' && j.company !== companyFilter) return false;
    if (roleFilter !== 'all' && !getJobRoles(j).includes(roleFilter)) return false;
    if (cityFilter === 'india-all' && !j.indiaCity) return false;
    if (cityFilter !== 'all' && cityFilter !== 'india-all' && j.indiaCity !== cityFilter) return false;
    if (expFilter === 'fresher' && j.expLevel !== 'fresher') return false;
    if (expFilter === 'entry-friendly' && j.expLevel === 'experienced') return false;
    if (expFilter === 'experienced' && j.expLevel !== 'experienced') return false;
    if (['1', '2', '3', '4'].includes(expFilter)) {{
      const y = Number(expFilter);
      if (j.expMin === null || j.expMin === undefined) return false;
      if (!(j.expMin <= y && (j.expMax === null || j.expMax === undefined || j.expMax >= y))) return false;
    }}
    if (expFilter === '5+') {{
      if (j.expMin === null || j.expMin === undefined) return false;
      const ok5 = j.expMin >= 5 || (j.expMax !== null && j.expMax !== undefined && j.expMax >= 5 && j.expMin >= 3);
      if (!ok5) return false;
    }}
    if (expFilter === '10+') {{
      if (j.expMin === null || j.expMin === undefined) return false;
      const ok10 = j.expMin >= 10 || (j.expMax !== null && j.expMax !== undefined && j.expMax >= 10);
      if (!ok10) return false;
    }}
    if (timeFilter !== 'all' && timeCutoffs[timeFilter]) {{
      const ms = Date.parse(j.postedAt || '');
      if (Number.isNaN(ms) || (nowMs - ms) > timeCutoffs[timeFilter]) return false;
    }}
    if (q) {{
      const normQ = q.replace('banglore', 'bangalore').replace('puney', 'pune');
      const hay = `${{j.company}} ${{j.title}} ${{j.location}} ${{j.indiaCity || ''}} ${{j.ats}} ${{j.source}} ${{(j.matchedTerms || []).join(' ')}}`.toLowerCase();
      if (!hay.includes(q) && !hay.includes(normQ)) return false;
    }}
    return true;
  }});

  filtered.sort((a, b) => {{
    if (sortBy === 'match') return (b.matchScore || 0) - (a.matchScore || 0);
    if (sortBy === 'date') {{
      const tb = Date.parse(b.postedAt || '') || 0;
      const ta = Date.parse(a.postedAt || '') || 0;
      return tb - ta;
    }}
    return String(a.company || '').localeCompare(String(b.company || ''));
  }});

  currentFiltered = filtered;
  document.getElementById('shown-count').textContent = `Showing ${{filtered.length}} of ${{DATA.jobs.length}}`;
  const tbody = document.getElementById('tbody');
  const empty = document.getElementById('empty-msg');

  if (filtered.length === 0) {{
    tbody.innerHTML = '';
    empty.style.display = 'block';
    return;
  }}
  empty.style.display = 'none';

  const seq = ++_renderSeq;
  tbody.innerHTML = filtered.slice(0, 150).map(renderJobRowHtml).join('');
  if (filtered.length > 150) {{
    let pos = 150;
    function pumpRows() {{
      if (seq !== _renderSeq) return;
      const chunk = filtered.slice(pos, pos + 400).map(renderJobRowHtml).join('');
      if (chunk) tbody.insertAdjacentHTML('beforeend', chunk);
      pos += 400;
      if (pos < filtered.length) requestAnimationFrame(pumpRows);
    }}
    requestAnimationFrame(pumpRows);
  }}
}}

function selectCompanyFilter(name) {{
  const sel = document.getElementById('company-filter');
  sel.value = name || 'all';
  if (activeTab === 'answers' || activeTab === 'profile') activeTab = 'all';
  renderHeaderAndCards();
  renderTable();
}}

document.getElementById('search').addEventListener('input', renderTable);
document.getElementById('status-filter').addEventListener('change', renderTable);
document.getElementById('ats-filter').addEventListener('change', renderTable);
document.getElementById('company-filter').addEventListener('change', renderTable);
document.getElementById('role-filter')?.addEventListener('change', () => {{
  if (!DATA.activeResume && activeTab === 'matched') {{
    activeTab = 'all';
    renderHeaderAndCards();
  }}
  renderTable();
}});
document.getElementById('city-filter').addEventListener('change', renderTable);
document.getElementById('time-filter').addEventListener('change', renderTable);
document.getElementById('exp-filter').addEventListener('change', renderTable);
document.getElementById('sort-by').addEventListener('change', renderTable);

// ── Profile Details (7-Step Workflow, Sections 1-10) ─────────────────────────
let profileStep = 0;
const PROFILE_STEPS = [
  '1. Personal Details',
  '2. Education & Qualifications',
  '3. Work Experience',
  '4. Skills & Projects',
  '5. Preferences & Interview',
  '6. Resume & Documents',
  '7. Links, Consent & Review',
];

function pVal(k) {{
  const p = DATA.hubProfile || {{}};
  const v = p[k];
  return Array.isArray(v) ? v.join(', ') : (v ?? '');
}}

function fieldHtml(key, label, type = 'text', opts = []) {{
  const v = pVal(key);
  if (type === 'textarea') {{
    return `<div class="fg span-2"><label>${{esc(label)}}</label><textarea data-pf="${{key}}">${{esc(v)}}</textarea></div>`;
  }}
  if (type === 'select' || type === 'yesno') {{
    const choices = type === 'yesno' ? ['Yes', 'No'] : opts;
    return `<div class="fg"><label>${{esc(label)}}</label><select data-pf="${{key}}">
      <option value="">-- Select --</option>
      ${{choices.map(o => `<option value="${{esc(o)}}" ${{String(v) === String(o) ? 'selected' : ''}}>${{esc(o)}}</option>`).join('')}}
    </select></div>`;
  }}
  if (type === 'multi') {{
    return `<div class="fg"><label>${{esc(label)}} (comma-separated)</label><input type="text" data-pf-multi="${{key}}" value="${{esc(v)}}" placeholder="e.g. ${{esc(opts.join(', '))}}" /></div>`;
  }}
  return `<div class="fg"><label>${{esc(label)}}</label><input type="${{type}}" data-pf="${{key}}" value="${{esc(v)}}" /></div>`;
}}

function docUploadHtml(key, label, accept) {{
  const cur = pVal(key);
  return `<div class="fg">
    <label>${{esc(label)}}</label>
    <div style="display:flex;gap:6px;align-items:center;">
      <input type="file" accept="${{accept}}" onchange="uploadProfileDoc('${{key}}', this)" />
    </div>
    <div class="sub" style="margin:2px 0 0 0;">${{cur ? 'Uploaded: ' + esc(cur.split(/[\\\\/]/).pop()) : 'Not uploaded'}}</div>
  </div>`;
}}

function collectCurrentProfileStepInputs() {{
  DATA.hubProfile = DATA.hubProfile || {{}};
  document.querySelectorAll('#profile-step-body [data-pf]').forEach(el => {{
    DATA.hubProfile[el.dataset.pf] = el.type === 'checkbox' ? el.checked : el.value;
  }});
  document.querySelectorAll('#profile-step-body [data-pf-multi]').forEach(el => {{
    DATA.hubProfile[el.dataset.pfMulti] = el.value.split(',').map(s => s.trim()).filter(Boolean);
  }});
}}

function renderProfilePanel() {{
  document.getElementById('wf-steps').innerHTML = PROFILE_STEPS.map((title, idx) =>
    `<button type="button" class="wf-step ${{profileStep === idx ? 'active' : ''}}" onclick="collectCurrentProfileStepInputs();profileStep=${{idx}};renderProfilePanel();">${{esc(title)}}</button>`
  ).join('');

  const p = DATA.hubProfile || {{}};
  let html = '';
  if (profileStep === 0) {{
    html = '<div class="form-grid">' +
      fieldHtml('fullName', 'Full Name') +
      fieldHtml('firstName', 'First Name') +
      fieldHtml('middleName', 'Middle Name') +
      fieldHtml('lastName', 'Last Name') +
      fieldHtml('dob', 'Date of Birth', 'date') +
      fieldHtml('gender', 'Gender', 'select', ['Male', 'Female', 'Non-binary', 'Prefer not to say']) +
      fieldHtml('email', 'Email Address', 'email') +
      fieldHtml('alternateEmail', 'Alternate Email', 'email') +
      fieldHtml('phone', 'Mobile Number', 'tel') +
      fieldHtml('alternatePhone', 'Alternate Mobile Number', 'tel') +
      fieldHtml('country', 'Country', 'select', ['India', 'France', 'United States', 'United Kingdom', 'Germany', 'Canada', 'Singapore', 'Remote']) +
      fieldHtml('state', 'State', 'text') +
      fieldHtml('city', 'City', 'text') +
      fieldHtml('pinCode', 'PIN Code', 'number') +
      fieldHtml('nationality', 'Nationality', 'select', ['Indian', 'French', 'Other']) +
      fieldHtml('currentAddress', 'Current Address', 'textarea') +
      fieldHtml('permanentAddress', 'Permanent Address', 'textarea') +
      '</div>';
  }} else if (profileStep === 1) {{
    html = '<div class="form-grid">' +
      fieldHtml('highestQualification', 'Highest Qualification', 'select', ['Diploma', "Bachelor's", "Master's", 'PhD']) +
      fieldHtml('degree', 'Degree') +
      fieldHtml('specialization', 'Specialization') +
      fieldHtml('college', 'College / University') +
      fieldHtml('universityLocation', 'University Location') +
      fieldHtml('yearOfPassing', 'Year of Passing', 'number') +
      fieldHtml('cgpa', 'CGPA / Percentage', 'number') +
      fieldHtml('board12', '12th Board') +
      fieldHtml('pct12', '12th Percentage', 'number') +
      fieldHtml('board10', '10th Board') +
      fieldHtml('pct10', '10th Percentage', 'number') +
      fieldHtml('backlogs', 'Backlogs', 'yesno') +
      fieldHtml('activeBacklogs', 'Active Backlogs', 'number') +
      '</div>';
  }} else if (profileStep === 2) {{
    html = '<div class="form-grid">' +
      fieldHtml('employmentStatus', 'Current Employment Status', 'select', ['Employed', 'Fresher / Student', 'Notice Period', 'Unemployed', 'Freelancer']) +
      fieldHtml('currentCompany', 'Current Company Name') +
      fieldHtml('currentTitle', 'Current Job Title') +
      fieldHtml('previousCompany', 'Previous Company') +
      fieldHtml('totalExperience', 'Total Work Experience', 'select', ['0-1 years', '1-2 years', '2-3 years', '3-5 years', '5+ years']) +
      fieldHtml('relevantExperience', 'Relevant Experience', 'select', ['0-1 years', '1-2 years', '2-3 years', '3-5 years', '5+ years']) +
      fieldHtml('currentJobLocation', 'Current Job Location') +
      fieldHtml('preferredJobLocations', 'Preferred Job Location', 'multi', ['Hyderabad', 'Mumbai', 'Chennai', 'Pune', 'Bangalore']) +
      fieldHtml('currentCtc', 'Current CTC', 'number') +
      fieldHtml('expectedCtc', 'Expected CTC', 'number') +
      fieldHtml('salaryCurrency', 'Salary Currency', 'select', ['INR', 'EUR', 'USD', 'GBP']) +
      fieldHtml('noticePeriod', 'Notice Period', 'select', ['Immediate', '15 days', '30 days', '60 days', '90 days']) +
      fieldHtml('lastWorkingDay', 'Last Working Day', 'date') +
      fieldHtml('employmentType', 'Employment Type', 'select', ['Full-time', 'Contract', 'Internship', 'Part-time']) +
      fieldHtml('willingToRelocate', 'Willing to Relocate?', 'yesno') +
      fieldHtml('workModePreference', 'Work Mode Preference', 'select', ['Remote', 'Hybrid', 'Office']) +
      fieldHtml('reasonForChange', 'Reason for Job Change', 'textarea') +
      '</div>';
  }} else if (profileStep === 3) {{
    html = '<div class="form-grid">' +
      fieldHtml('primarySkills', 'Primary Skill', 'multi', ['SQL', 'Python', 'ETL', 'Power BI']) +
      fieldHtml('secondarySkills', 'Secondary Skills', 'multi', ['Excel', 'Data Cleaning', 'Data Visualization']) +
      fieldHtml('programmingLanguages', 'Programming Languages', 'multi', ['Python', 'SQL']) +
      fieldHtml('databaseSkills', 'Database Skills', 'multi', ['MySQL', 'PostgreSQL']) +
      fieldHtml('reportingTools', 'Reporting Tools', 'multi', ['Power BI', 'Tableau', 'Excel']) +
      fieldHtml('cloudTechnologies', 'Cloud Technologies', 'multi', ['Azure', 'Azure Data Factory', 'AWS']) +
      fieldHtml('operatingSystems', 'Operating Systems', 'multi', ['Linux', 'Windows']) +
      fieldHtml('automationSkills', 'Automation Skills', 'multi', ['Linux Scripting', 'Python Automation']) +
      fieldHtml('skillProficiency', 'Skill Proficiency', 'select', ['Beginner', 'Intermediate', 'Advanced']) +
      fieldHtml('yearsPerSkill', 'Years of Experience per Skill', 'number') +
      fieldHtml('projectName', 'Project Name') +
      fieldHtml('projectTechnologies', 'Project Technologies', 'multi', ['Python', 'Azure Data Factory', 'SQL']) +
      fieldHtml('projectDuration', 'Project Duration') +
      fieldHtml('projectUrl', 'Project URL', 'url') +
      fieldHtml('githubRepo', 'GitHub Repository', 'url') +
      fieldHtml('portfolioUrl', 'Portfolio Website', 'url') +
      fieldHtml('projectDescription', 'Project Description', 'textarea') +
      fieldHtml('certName', 'Certification Name') +
      fieldHtml('certProvider', 'Certification Provider') +
      fieldHtml('certDate', 'Certification Date', 'date') +
      fieldHtml('certUrl', 'Certificate URL', 'url') +
      '</div>';
  }} else if (profileStep === 4) {{
    html = '<div class="form-grid">' +
      fieldHtml('preferredRole', 'Preferred Job Role', 'select', ['Data Analyst', 'Data Engineer', 'Associate Software Engineer', 'Python Developer', 'BI Developer']) +
      fieldHtml('preferredIndustry', 'Preferred Industry', 'select', ['Information Technology', 'FinTech', 'SaaS', 'Analytics / AI', 'E-Commerce']) +
      fieldHtml('preferredCompanyType', 'Preferred Company Type', 'select', ['Product / Startup', 'MNC', 'Mid-size', 'Any']) +
      fieldHtml('preferredLocations', 'Preferred Location', 'multi', ['Hyderabad', 'Mumbai', 'Chennai', 'Pune', 'Bangalore']) +
      fieldHtml('preferredWorkMode', 'Preferred Work Mode', 'select', ['Remote', 'Hybrid', 'Office']) +
      fieldHtml('preferredEmploymentType', 'Preferred Employment Type', 'select', ['Full-time', 'Contract']) +
      fieldHtml('expectedJoiningDate', 'Expected Joining Date', 'date') +
      fieldHtml('minExpectedSalary', 'Minimum Expected Salary', 'number') +
      fieldHtml('maxExpectedSalary', 'Maximum Expected Salary', 'number') +
      fieldHtml('willingShifts', 'Willing to Work in Shifts?', 'yesno') +
      fieldHtml('willingWeekends', 'Willing to Work Weekends?', 'yesno') +
      fieldHtml('availableForInterview', 'Available for Interview', 'yesno') +
      fieldHtml('preferredInterviewMode', 'Preferred Interview Mode', 'select', ['Online', 'Offline']) +
      fieldHtml('availableInterviewDates', 'Available Interview Dates', 'date') +
      fieldHtml('preferredInterviewTime', 'Preferred Interview Time', 'time') +
      fieldHtml('previousInterviewExperience', 'Previous Interview Experience', 'yesno') +
      fieldHtml('pendingOffers', 'Any Pending Offers?', 'yesno') +
      fieldHtml('numberOfOffers', 'Number of Offers', 'number') +
      fieldHtml('interviewNotes', 'Interview Availability Notes', 'textarea') +
      '</div>';
  }} else if (profileStep === 5) {{
    html = '<div class="form-grid">' +
      docUploadHtml('resumePath', 'Upload Resume (PDF/DOCX)', '.pdf,.docx') +
      docUploadHtml('coverLetterPath', 'Upload Cover Letter (PDF/DOCX)', '.pdf,.docx') +
      docUploadHtml('photoPath', 'Profile Photograph (Image)', 'image/*') +
      docUploadHtml('eduCertsPath', 'Upload Educational Certificates (PDF)', '.pdf') +
      docUploadHtml('expLetterPath', 'Upload Experience Letter (PDF)', '.pdf') +
      docUploadHtml('salarySlipsPath', 'Upload Salary Slips (PDF)', '.pdf') +
      docUploadHtml('idProofPath', 'Upload ID Proof (PDF)', '.pdf') +
      '</div>';
  }} else {{
    html = '<div class="form-grid">' +
      fieldHtml('linkedin', 'LinkedIn Profile', 'url') +
      fieldHtml('github', 'GitHub Profile', 'url') +
      fieldHtml('portfolio', 'Portfolio URL', 'url') +
      fieldHtml('personalWebsite', 'Personal Website', 'url') +
      fieldHtml('languagesKnown', 'Languages Known', 'multi', ['English', 'Telugu', 'Hindi']) +
      fieldHtml('communicationSkills', 'Communication Skills', 'select', ['Basic', 'Conversational', 'Fluent', 'Native']) +
      fieldHtml('careerObjective', 'Career Objective', 'textarea') +
      fieldHtml('additionalComments', 'Additional Comments', 'textarea') +
      '</div><div style="margin-top:12px;">' +
      `<label class="check-row"><input type="checkbox" data-pf="confirmAccurate" ${{p.confirmAccurate ? 'checked' : ''}}> I confirm that the information provided is accurate.</label>` +
      `<label class="check-row"><input type="checkbox" data-pf="agreePrivacy" ${{p.agreePrivacy ? 'checked' : ''}}> I agree to the company's privacy policy.</label>` +
      `<label class="check-row"><input type="checkbox" data-pf="authorizeContact" ${{p.authorizeContact ? 'checked' : ''}}> I authorize the company to contact me regarding recruitment.</label>` +
      `<label class="check-row"><input type="checkbox" data-pf="agreeProcessing" ${{p.agreeProcessing ? 'checked' : ''}}> I agree to the processing of my application information.</label>` +
      '</div>';
  }}
  document.getElementById('profile-step-body').innerHTML = html;
  document.getElementById('prev-step-btn').disabled = profileStep === 0;
  document.getElementById('next-step-btn').disabled = profileStep === PROFILE_STEPS.length - 1;
}}

async function uploadProfileDoc(docKey, input) {{
  if (!LIVE_API || !input.files || !input.files[0]) return;
  const file = input.files[0];
  const buf = await file.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let bin = '';
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  const res = await fetch('/api/profile/upload-doc', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ docKey, filename: file.name, contentBase64: btoa(bin) }})
  }});
  if (res.ok) {{
    DATA.hubProfile = await res.json();
    document.getElementById('profile-save-msg').textContent = `Uploaded ${{file.name}}`;
    renderProfilePanel();
  }}
}}

document.getElementById('prev-step-btn').addEventListener('click', () => {{
  if (profileStep > 0) {{ collectCurrentProfileStepInputs(); profileStep--; renderProfilePanel(); }}
}});
document.getElementById('next-step-btn').addEventListener('click', () => {{
  if (profileStep < PROFILE_STEPS.length - 1) {{ collectCurrentProfileStepInputs(); profileStep++; renderProfilePanel(); }}
}});
document.getElementById('save-profile-btn').addEventListener('click', async () => {{
  collectCurrentProfileStepInputs();
  const msg = document.getElementById('profile-save-msg');
  if (!LIVE_API) {{
    saveWebState();
    msg.textContent = 'Profile saved in browser!';
    renderHeaderAndCards();
    renderProfilePanel();
    return;
  }}
  msg.textContent = 'Saving...';
  const res = await fetch('/api/profile', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify(DATA.hubProfile || {{}})
  }});
  if (res.ok) {{
    DATA = await res.json();
    msg.textContent = 'Profile saved & synced to Auto Apply!';
    renderHeaderAndCards();
    renderProfilePanel();
  }}
}});

// ── Section 11: Advanced Application Tracker Modal ───────────────────────────
let activeModalJobId = '';
function closeJobModal() {{ document.getElementById('job-modal').style.display = 'none'; }}

async function openJobDetails(jobId) {{
  activeModalJobId = jobId;
  const localJob = DATA.jobs.find(x => x.id === jobId) || {{}};
  let d = {{}};
  if (LIVE_API) {{
    const res = await fetch('/api/job-details?id=' + encodeURIComponent(jobId));
    if (!res.ok) return;
    d = await res.json();
  }} else {{
    const savedTr = (window._webTracking && window._webTracking[jobId]) || {{}};
    d = Object.assign({{
      job_id: jobId,
      application_id: String(jobId).slice(0, 8).toUpperCase(),
      status: localJob.status || 'new',
      offer_status: 'Pending',
    }}, savedTr);
  }}
  if (!d.company) d.company = localJob.company || '';
  if (!d.title) d.title = localJob.title || '';
  if (!d.url) d.url = localJob.apply_url || localJob.url || '';
  document.getElementById('modal-title').textContent = `${{d.company || 'Job'}} — ${{d.title || ''}}`;
  document.getElementById('modal-save-msg').textContent = '';
  const mf = (k, label, type = 'text', opts = []) => {{
    const v = d[k] ?? '';
    if (type === 'textarea') return `<div class="fg span-2"><label>${{esc(label)}}</label><textarea data-jf="${{k}}">${{esc(v)}}</textarea></div>`;
    if (type === 'select') return `<div class="fg"><label>${{esc(label)}}</label><select data-jf="${{k}}">${{opts.map(o => `<option value="${{esc(o)}}" ${{String(v).toLowerCase() === o.toLowerCase() ? 'selected' : ''}}>${{esc(o)}}</option>`).join('')}}</select></div>`;
    return `<div class="fg"><label>${{esc(label)}}</label><input type="${{type}}" data-jf="${{k}}" value="${{esc(v)}}" /></div>`;
  }};
  document.getElementById('modal-fields').innerHTML =
    mf('application_id', 'Application ID') +
    mf('company', 'Company Name') +
    mf('title', 'Job Title') +
    mf('url', 'Job URL', 'url') +
    mf('applied_date', 'Applied Date', 'date') +
    mf('status', 'Application Status', 'select', ['new', 'saved', 'filled', 'applied', 'shortlisted', 'interview', 'skipped', 'rejected']) +
    mf('recruiter_name', 'Recruiter Name') +
    mf('recruiter_email', 'Recruiter Email', 'email') +
    mf('hr_phone', 'HR Contact Number', 'tel') +
    mf('interview_round', 'Interview Round', 'select', ['', 'Screening', 'Technical', 'Managerial', 'HR', 'Final']) +
    mf('follow_up_date', 'Follow-up Date', 'date') +
    mf('offer_status', 'Offer Status', 'select', ['Pending', 'Received', 'Declined']) +
    mf('final_result', 'Final Result', 'select', ['', 'Pending', 'Selected', 'Rejected']) +
    mf('description', 'Job Description', 'textarea') +
    mf('interview_feedback', 'Interview Feedback', 'textarea') +
    mf('notes', 'Notes', 'textarea');
  document.getElementById('job-modal').style.display = 'flex';
}}

document.getElementById('save-job-details-btn').addEventListener('click', async () => {{
  if (!activeModalJobId) return;
  const payload = {{ id: activeModalJobId }};
  document.querySelectorAll('#modal-fields [data-jf]').forEach(el => {{
    payload[el.dataset.jf] = el.value;
  }});
  if (!LIVE_API) {{
    window._webTracking = window._webTracking || {{}};
    window._webTracking[activeModalJobId] = payload;
    const job = DATA.jobs.find(j => j.id === activeModalJobId);
    if (job) job.status = payload.status;
    document.getElementById('modal-save-msg').textContent = 'Saved in browser!';
    saveWebState();
    renderHeaderAndCards();
    renderTable();
    return;
  }}
  const res = await fetch('/api/job-details', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify(payload)
  }});
  if (res.ok) {{
    document.getElementById('modal-save-msg').textContent = 'Saved!';
    const job = DATA.jobs.find(j => j.id === activeModalJobId);
    if (job) job.status = payload.status;
    renderHeaderAndCards();
    renderTable();
  }}
}});

function applyTheme(theme) {{
  const isDark = theme === 'dark';
  document.body.classList.toggle('dark', isDark);
  const btn = document.getElementById('theme-toggle');
  if (btn) btn.textContent = isDark ? 'Light' : 'Dark';
  try {{ localStorage.setItem('careerops_theme', isDark ? 'dark' : 'light'); }} catch (_) {{}}
}}

document.getElementById('theme-toggle').addEventListener('click', () => {{
  applyTheme(document.body.classList.contains('dark') ? 'light' : 'dark');
}});

function inferBrowserCity(loc) {{
  const s = (loc || '').toLowerCase();
  if (/hyderabad/.test(s)) return 'hyderabad';
  if (/mumbai|thane/.test(s)) return 'mumbai';
  if (/chennai/.test(s)) return 'chennai';
  if (/pune|puney/.test(s)) return 'pune';
  if (/bangalore|bengaluru|banglore/.test(s)) return 'bangalore';
  if (/delhi|ncr|gurugram|gurgaon|noida/.test(s)) return 'delhi-ncr';
  if (/india|kolkata|ahmedabad|kochi|jaipur|chandigarh/.test(s)) return 'other-india';
  return '';
}}

function inferBrowserExp(title) {{
  const t = title || '';
  if (/\\b(director|vp|head|chief|architect|fellow)\\b/i.test(t)) return {{ expLevel: 'experienced', expMin: 10, expMax: null, expLabel: '10+ yrs (Lead/Dir)' }};
  if (/\\b(senior|sr\\.?|staff|principal|lead|manager)\\b/i.test(t)) return {{ expLevel: 'experienced', expMin: 5, expMax: null, expLabel: '5+ yrs (Senior/Lead)' }};
  if (/\\b(fresher|entry|junior|jr\\.?|associate|intern|graduate|trainee|engineer\\s+i\\b)\\b/i.test(t)) return {{ expLevel: 'fresher', expMin: 0, expMax: 2, expLabel: '0-2 yrs (Fresher/Entry)' }};
  return {{ expLevel: 'entry-friendly', expMin: null, expMax: null, expLabel: '' }};
}}

const GEMINI_KEY_STORAGE = 'careerpilot_gemini_key';

function getSavedGeminiKey() {{
  try {{ return (localStorage.getItem(GEMINI_KEY_STORAGE) || '').trim(); }} catch (_) {{ return ''; }}
}}

async function extractSkillsWithGemini(resumeText) {{
  const apiKey = getSavedGeminiKey();
  if (!apiKey || !resumeText || resumeText.length < 30) return [];
  const models = ['gemini-3.7-flash', 'gemini-flash-latest', 'gemini-3.5-flash', 'gemini-2.5-flash-lite'];
  const prompt = 'Extract up to 18 technical skills and target job titles (comma-separated lowercase keywords only, no extra text) from this resume:\\n\\n' + resumeText.slice(0, 4000);
  for (const model of models) {{
    try {{
      const res = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${{model}}:generateContent?key=${{encodeURIComponent(apiKey)}}`, {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ contents: [{{ parts: [{{ text: prompt }}] }}] }})
      }});
      if (!res.ok) continue;
      const out = await res.json();
      const raw = out?.candidates?.[0]?.content?.parts?.[0]?.text || '';
      if (raw) {{
        return raw.split(/[,\\n]+/).map(s => s.trim().toLowerCase()).filter(s => s.length >= 2 && s.length <= 36).slice(0, 18);
      }}
    }} catch (_) {{}}
  }}
  return [];
}}

function renderGeminiStatus(connected, msg) {{
  const stEl = document.getElementById('gemini-status');
  if (!stEl) return;
  if (connected) {{
    stEl.innerHTML = `<span class="pill st-applied">${{esc(msg || 'Gemini API Connected — All Jobs Unlocked')}}</span>`;
  }} else {{
    stEl.textContent = msg || 'Enter your Gemini API key to load all live jobs & AI skill matching.';
    stEl.style.color = msg && msg.toLowerCase().includes('invalid') ? '#dc2626' : '';
  }}
}}

async function connectGeminiAndLoadAllJobs() {{
  const input = document.getElementById('gemini-api-key');
  const btn = document.getElementById('connect-gemini-btn');
  const logEl = document.getElementById('apply-log');
  const key = (input?.value || getSavedGeminiKey() || '').trim();
  if (!key) {{
    renderGeminiStatus(false, 'Please paste your Gemini API key first.');
    return;
  }}
  btn.disabled = true;
  btn.textContent = 'Checking Key...';
  renderGeminiStatus(false, 'Verifying Gemini API key...');
  try {{
    const vr = await fetch(`https://generativelanguage.googleapis.com/v1beta/models?key=${{encodeURIComponent(key)}}`);
    if (!vr.ok) {{
      renderGeminiStatus(false, `Gemini key rejected/expired (HTTP ${{vr.status}}) — still loading public live jobs...`);
      if (!LIVE_API) {{
        await clientRefreshFreshJobs({{ includeGlobal: true, switchToAll: !DATA.activeResume }});
      }}
      renderGeminiStatus(false, `Invalid/expired Gemini key (HTTP ${{vr.status}}). Live jobs loaded (${{DATA.totalJobs}}); paste a fresh AIza... key from aistudio.google.com/apikey for AI matching.`);
      btn.disabled = false;
      btn.textContent = 'Access & Show All Jobs';
      return;
    }}
    try {{ localStorage.setItem(GEMINI_KEY_STORAGE, key); }} catch (_) {{}}
    if (LIVE_API) {{
      await fetch('/api/set-gemini-key', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ apiKey: key }})
      }}).catch(() => {{}});
    }}
    renderGeminiStatus(true, 'Gemini Connected — Loading All Jobs...');
    btn.textContent = 'Loading All Jobs...';
    if (!LIVE_API) {{
      await clientRefreshFreshJobs({{ includeGlobal: true, switchToAll: !DATA.activeResume }});
    }} else {{
      const r = await fetch('/api/refresh-jobs', {{ method: 'POST' }});
      const out = await r.json();
      if (out.data) DATA = out.data;
      if (!DATA.activeResume) activeTab = 'all';
      renderHeaderAndCards();
      renderTable();
      logEl.textContent = `Gemini connected! Loaded ${{DATA.totalJobs}} total job(s).`;
    }}
    renderGeminiStatus(true, `Gemini Connected (${{DATA.totalJobs}} jobs loaded)`);
  }} catch (err) {{
    renderGeminiStatus(false, 'Gemini check failed: ' + err.message);
  }} finally {{
    btn.disabled = false;
    btn.textContent = 'Access & Show All Jobs';
  }}
}}

document.getElementById('connect-gemini-btn').addEventListener('click', connectGeminiAndLoadAllJobs);
document.getElementById('gemini-api-key').addEventListener('keydown', (e) => {{
  if (e.key === 'Enter') connectGeminiAndLoadAllJobs();
}});
document.getElementById('clear-gemini-btn').addEventListener('click', () => {{
  try {{ localStorage.removeItem(GEMINI_KEY_STORAGE); }} catch (_) {{}}
  const inp = document.getElementById('gemini-api-key');
  if (inp) inp.value = '';
  renderGeminiStatus(false, 'Gemini key cleared from this browser.');
}});

function copyTextFallback(text) {{
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {{ ok = document.execCommand('copy'); }} catch (_) {{}}
  document.body.removeChild(ta);
  return ok;
}}

document.getElementById('copy-aistudio-btn')?.addEventListener('click', async () => {{
  const linkText = (document.getElementById('aistudio-url-code')?.textContent || 'https://aistudio.google.com/apikey').trim();
  const stEl = document.getElementById('copy-key-status');
  let copied = false;
  try {{
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      await navigator.clipboard.writeText(linkText);
      copied = true;
    }}
  }} catch (_) {{}}
  if (!copied) copied = copyTextFallback(linkText);
  if (stEl) {{
    stEl.textContent = copied ? 'AI Studio URL copied! Create a free key & paste above.' : 'Copy failed — open the link above.';
    stEl.style.color = copied ? '#15803d' : '';
  }}
}});

document.getElementById('copy-entered-key-btn')?.addEventListener('click', async () => {{
  const keyVal = (document.getElementById('gemini-api-key')?.value || getSavedGeminiKey() || '').trim();
  const stEl = document.getElementById('copy-key-status');
  if (!keyVal) {{
    if (stEl) {{
      stEl.textContent = 'No API key entered yet — paste yours above or get one from AI Studio.';
      stEl.style.color = '#c2410c';
    }}
    return;
  }}
  let copied = false;
  try {{
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      await navigator.clipboard.writeText(keyVal);
      copied = true;
    }}
  }} catch (_) {{}}
  if (!copied) copied = copyTextFallback(keyVal);
  if (stEl) {{
    stEl.textContent = copied ? 'Your entered Gemini API key is copied!' : 'Copy failed.';
    stEl.style.color = copied ? '#15803d' : '';
  }}
}});

document.getElementById('load-all-live-btn')?.addEventListener('click', () => {{
  if (!LIVE_API) {{
    clientRefreshFreshJobs({{ includeGlobal: true, switchToAll: !DATA.activeResume }});
  }} else {{
    document.getElementById('refresh-jobs-btn')?.click();
  }}
}});

async function clientRefreshFreshJobs(opts = {{}}) {{
  const includeGlobal = Boolean(opts.includeGlobal || getSavedGeminiKey());
  const btn = document.getElementById('refresh-jobs-btn');
  const logEl = document.getElementById('apply-log');
  btn.disabled = true;
  btn.textContent = 'Scanning Fresh Jobs...';
  logEl.textContent = includeGlobal
    ? 'Fetching ALL open jobs across India & Global boards...'
    : 'Fetching live open roles across Indian tech companies...';
  const ghBoards = [
    ['Razorpay', 'razorpaysoftwareprivatelimited'], ['Zenoti', 'zenoti'], ['Postman', 'postman'],
    ['BrowserStack', 'browserstack'], ['Druva', 'druva'], ['InMobi', 'inmobi'],
    ['HighRadius', 'highradius'], ['Observe.AI', 'observeai'], ['MongoDB', 'mongodb'], ['Databricks', 'databricks'],
    ['Stripe', 'stripe'], ['Rubrik', 'rubrik'], ['Celonis', 'celonis'], ['Fivetran', 'fivetran'],
    ['Netskope', 'netskope'], ['Elastic', 'elastic'], ['Twilio', 'twilio']
  ];
  const lvBoards = [['Paytm', 'paytm'], ['Meesho', 'meesho'], ['CRED', 'cred'], ['Zeta', 'zeta']];
  const abBoards = [['Atlan', 'atlan'], ['Hasura', 'hasura'], ['Snowflake', 'snowflake']];
  const srBoards = [['Freshworks', 'Freshworks'], ['Publicis Sapient', 'PublicisSapient']];

  const fetched = [];
  const tasks = [
    ...ghBoards.map(async ([comp, slug]) => {{
      const r = await fetch(`https://boards-api.greenhouse.io/v1/boards/${{slug}}/jobs`);
      if (!r.ok) return;
      const d = await r.json();
      for (const j of (d.jobs || [])) {{
        const loc = j.location?.name || '';
        const city = inferBrowserCity(loc);
        if (!includeGlobal && !city) continue;
        fetched.push({{ id: 'web-gh-' + j.id, company: comp, title: j.title || '', location: loc, url: j.absolute_url || '', apply_url: j.absolute_url || '', status: 'new', ats: 'greenhouse', source: city ? 'startups-india' : 'career-ops-scan', postedAt: j.updated_at || '', indiaCity: city, ...inferBrowserExp(j.title) }});
      }}
    }}),
    ...lvBoards.map(async ([comp, slug]) => {{
      const r = await fetch(`https://api.lever.co/v0/postings/${{slug}}?mode=json`);
      if (!r.ok) return;
      const arr = await r.json();
      for (const j of (Array.isArray(arr) ? arr : [])) {{
        const loc = j.categories?.location || '';
        const city = inferBrowserCity(loc);
        if (!includeGlobal && !city) continue;
        fetched.push({{ id: 'web-lv-' + j.id, company: comp, title: j.text || '', location: loc, url: j.hostedUrl || '', apply_url: j.applyUrl || j.hostedUrl || '', status: 'new', ats: 'lever', source: city ? 'startups-india' : 'career-ops-scan', postedAt: j.createdAt ? new Date(j.createdAt).toISOString() : '', indiaCity: city, ...inferBrowserExp(j.text) }});
      }}
    }}),
    ...abBoards.map(async ([comp, slug]) => {{
      const r = await fetch(`https://api.ashbyhq.com/posting-api/job-board/${{slug}}`);
      if (!r.ok) return;
      const d = await r.json();
      for (const j of (d.jobs || [])) {{
        const loc = j.location || '';
        const city = inferBrowserCity(loc);
        if (!includeGlobal && !city) continue;
        fetched.push({{ id: 'web-ab-' + (j.id || j.jobUrl), company: comp, title: j.title || '', location: loc, url: j.jobUrl || '', apply_url: j.applyUrl || j.jobUrl || '', status: 'new', ats: 'ashby', source: city ? 'startups-india' : 'career-ops-scan', postedAt: j.publishedAt || '', indiaCity: city, ...inferBrowserExp(j.title) }});
      }}
    }}),
    ...srBoards.map(async ([comp, slug]) => {{
      const r = await fetch(`https://api.smartrecruiters.com/v1/companies/${{slug}}/postings?limit=50`);
      if (!r.ok) return;
      const d = await r.json();
      for (const j of (d.content || [])) {{
        const loc = [j.location?.city, j.location?.region, j.location?.country].filter(Boolean).join(', ');
        const city = inferBrowserCity(loc);
        if (!includeGlobal && !city) continue;
        const jobUrl = `https://jobs.smartrecruiters.com/${{slug}}/${{j.id}}`;
        fetched.push({{ id: 'web-sr-' + j.id, company: comp, title: j.name || '', location: loc, url: jobUrl, apply_url: jobUrl, status: 'new', ats: 'smartrecruiters', source: city ? 'startups-india' : 'career-ops-scan', postedAt: j.releasedDate || '', indiaCity: city, ...inferBrowserExp(j.name) }});
      }}
    }}),
  ];
  if (includeGlobal) {{
    tasks.push((async () => {{
      const r = await fetch('https://remotive.com/api/remote-jobs?limit=60');
      if (!r.ok) return;
      const d = await r.json();
      for (const j of (d.jobs || [])) {{
        const loc = j.candidate_required_location || 'Remote';
        fetched.push({{ id: 'web-rem-' + j.id, company: j.company_name || 'Remote Co', title: j.title || '', location: loc, url: j.url || '', apply_url: j.url || '', status: 'new', ats: 'other', source: 'career-ops-scan', postedAt: j.publication_date || '', indiaCity: inferBrowserCity(loc), ...inferBrowserExp(j.title) }});
      }}
    }})());
  }}

  await Promise.allSettled(tasks);
  const existingKeys = new Set(DATA.jobs.map(j => `${{(j.company||'').toLowerCase()}}::${{(j.title||'').toLowerCase()}}`));
  let added = 0;
  for (const fj of fetched) {{
    const k = `${{fj.company.toLowerCase()}}::${{fj.title.toLowerCase()}}`;
    if (!existingKeys.has(k)) {{
      existingKeys.add(k);
      DATA.jobs.push(fj);
      added++;
    }}
  }}
  if (DATA.activeResume) scoreJobsInBrowser(DATA.activeResume);
  if (opts.switchToAll) activeTab = 'all';
  DATA.totalJobs = DATA.jobs.length;
  DATA.companiesCount = new Set(DATA.jobs.map(j => j.company).filter(Boolean)).size;
  saveWebState();
  renderHeaderAndCards();
  renderTable();
  logEl.textContent = `Fresh jobs synced live: +${{added}} role(s) added (${{DATA.totalJobs}} total across ${{DATA.companiesCount}} companies).`;
  btn.disabled = false;
  btn.innerHTML = '&#x21bb; Fresh Jobs';
}}

document.getElementById('refresh-jobs-btn').addEventListener('click', async () => {{
  if (!LIVE_API) {{
    await clientRefreshFreshJobs({{ includeGlobal: true, switchToAll: !DATA.activeResume }});
    return;
  }}
  const btn = document.getElementById('refresh-jobs-btn');
  const logEl = document.getElementById('apply-log');
  btn.disabled = true;
  btn.textContent = 'Scanning Fresh Jobs...';
  logEl.textContent = 'Scanning portals, Indian companies & LinkedIn for fresh jobs...';
  try {{
    const res = await fetch('/api/refresh-jobs', {{ method: 'POST' }});
    const out = await res.json();
    if (out.data) DATA = out.data;
    renderHeaderAndCards();
    renderTable();
    if (out.ok) {{
      logEl.textContent = `Fresh jobs synced: +${{out.inserted || 0}} new job(s) added (${{out.totalJobs || DATA.totalJobs}} total tracked).`;
    }} else {{
      logEl.textContent = `Fresh scan error: ${{out.error || 'unknown error'}}`;
    }}
  }} catch (err) {{
    logEl.textContent = 'Fresh scan request failed: ' + err.message;
  }} finally {{
    btn.disabled = false;
    btn.innerHTML = '&#x21bb; Fresh Jobs';
  }}
}});

applyTheme((() => {{ try {{ return localStorage.getItem('careerops_theme'); }} catch (_) {{ return 'light'; }} }})() || 'light');
if (!LIVE_API) {{
  ['use-cv-btn', 'launch-browser-btn', 'apply-mode', 'auto-apply-start-btn', 'auto-apply-stop-btn', 'auto-apply-continue-btn'].forEach(id => {{
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  }});
}}
loadWebState();
if (DATA.activeResume) activeTab = 'matched';
if ((getSavedGeminiKey() || DATA.activeResume) && document.getElementById('gemini-guide-box')) {{
  document.getElementById('gemini-guide-box').open = false;
}}
renderHeaderAndCards();
renderTable();
if (getSavedGeminiKey()) {{
  const gInp = document.getElementById('gemini-api-key');
  if (gInp) gInp.value = getSavedGeminiKey();
  renderGeminiStatus(true, `Gemini Connected (${{DATA.totalJobs}} jobs loaded)`);
  if (!LIVE_API && DATA.jobs.length <= 10) {{
    clientRefreshFreshJobs({{ includeGlobal: true, switchToAll: !DATA.activeResume }});
  }}
}}
</script>
</body>
</html>
"""


def write_static_dashboard() -> Path:
    data = collect_dashboard_data()
    DASHBOARD_HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    DASHBOARD_HTML_PATH.write_text(render_dashboard_html(data, live_api=False), encoding="utf-8")
    return DASHBOARD_HTML_PATH


def serve_dashboard(host: str = "127.0.0.1", port: int = 8787, open_browser: bool = False) -> None:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, code: int, content_type: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/jobs":
                data = collect_dashboard_data()
                self._send(200, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))
                return
            if parsed.path == "/api/profile":
                self._send(200, "application/json; charset=utf-8", json.dumps(load_hub_profile()).encode("utf-8"))
                return
            if parsed.path == "/api/job-details":
                qs = parse_qs(parsed.query)
                job_id = (qs.get("id") or [""])[0]
                self._send(200, "application/json; charset=utf-8", json.dumps(get_job_tracking(job_id)).encode("utf-8"))
                return
            if parsed.path == "/favicon.ico":
                self._send(204, "image/x-icon", b"")
                return
            if parsed.path in ("/", "/index.html"):
                data = collect_dashboard_data()
                page = render_dashboard_html(data, live_api=True).encode("utf-8")
                self._send(200, "text/html; charset=utf-8", page)
                return
            self._send(404, "application/json", b'{"error":"not found"}')

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"

            if path == "/api/set-gemini-key":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    api_key = (body.get("apiKey") or "").strip()
                    if not api_key:
                        self._send(400, "text/plain; charset=utf-8", b"apiKey required")
                        return
                    env_path = CAREER_OPS_DIR / ".env"
                    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
                    new_lines = [l for l in lines if not l.startswith("GEMINI_API_KEY=")]
                    new_lines.append(f"GEMINI_API_KEY={api_key}")
                    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
                    self._send(200, "application/json; charset=utf-8", json.dumps({"ok": True}).encode("utf-8"))
                except Exception as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return

            if path == "/api/upload-resume":
                try:
                    payload = json.loads(raw_body.decode("utf-8"))
                    filename = payload.get("filename") or "resume.txt"
                    raw_bytes = base64.b64decode(payload["contentBase64"])
                    profile = save_uploaded_resume(filename, raw_bytes)
                    data = collect_dashboard_data(profile)
                    write_static_dashboard()
                    self._send(200, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))
                except Exception as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return

            if path == "/api/use-cv":
                cv_path = CAREER_OPS_DIR / "cv.md"
                if not cv_path.exists():
                    self._send(404, "text/plain; charset=utf-8", b"cv.md not found")
                    return
                profile = save_uploaded_resume("cv.md", cv_path.read_bytes())
                data = collect_dashboard_data(profile)
                write_static_dashboard()
                self._send(200, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))
                return

            if path == "/api/launch-browser":
                res = ensure_visible_browser()
                self._send(200, "application/json; charset=utf-8", json.dumps(res).encode("utf-8"))
                return

            if path == "/api/auto-apply":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    res = run_auto_apply_job(
                        job_id=body.get("id", ""),
                        url=body.get("url", ""),
                        company=body.get("company", ""),
                        title=body.get("title", ""),
                        submit=bool(body.get("submit", False)),
                    )
                    write_static_dashboard()
                    self._send(200, "application/json; charset=utf-8", json.dumps(res).encode("utf-8"))
                except Exception as exc:
                    self._send(500, "application/json; charset=utf-8", json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                return

            if path == "/api/auto-apply-batch":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    submit = bool(body.get("submit", False))
                    results = []
                    for item in (body.get("jobs") or [])[:10]:
                        out = run_auto_apply_job(
                            job_id=item.get("id", ""),
                            url=item.get("url", ""),
                            company=item.get("company", ""),
                            title=item.get("title", ""),
                            submit=submit,
                        )
                        out["id"] = item.get("id", "")
                        results.append(out)
                    write_static_dashboard()
                    self._send(200, "application/json; charset=utf-8", json.dumps({"ok": True, "results": results}).encode("utf-8"))
                except Exception as exc:
                    self._send(500, "application/json; charset=utf-8", json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                return

            if path == "/api/scan-indeed":
                try:
                    proc = subprocess.run(
                        ["node", "scan_indeed.mjs"],
                        cwd=str(CAREER_OPS_DIR),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=120,
                    )
                    raw = (proc.stdout or "").strip()
                    res = json.loads(raw[raw.find("{"):]) if "{" in raw else {"ok": False, "count": 0, "errors": [{"error": proc.stderr or raw}]}
                    fresh_in = _read_json(DATA_DIR / "fresh-indeed.json", {})
                    in_jobs = fresh_in.get("jobs", []) if isinstance(fresh_in, dict) else []
                    from job_hub import upsert_jobs_to_aihawk
                    if in_jobs:
                        upsert_jobs_to_aihawk(in_jobs)
                    data = collect_dashboard_data()
                    write_static_dashboard()
                    res["data"] = data
                    self._send(200, "application/json; charset=utf-8", json.dumps(res).encode("utf-8"))
                except Exception as exc:
                    self._send(500, "application/json; charset=utf-8", json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                return

            if path == "/api/scan-linkedin":
                try:
                    proc = subprocess.run(
                        ["node", "scan_linkedin.mjs"],
                        cwd=str(CAREER_OPS_DIR),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=120,
                    )
                    raw = (proc.stdout or "").strip()
                    res = json.loads(raw[raw.find("{"):]) if "{" in raw else {"ok": False, "count": 0, "errors": [{"error": proc.stderr or raw}]}
                    fresh_li = _read_json(DATA_DIR / "fresh-linkedin.json", {})
                    li_jobs = fresh_li.get("jobs", []) if isinstance(fresh_li, dict) else []
                    from job_hub import upsert_jobs_to_aihawk
                    if li_jobs:
                        upsert_jobs_to_aihawk(li_jobs)
                    data = collect_dashboard_data()
                    write_static_dashboard()
                    res["data"] = data
                    self._send(200, "application/json; charset=utf-8", json.dumps(res).encode("utf-8"))
                except Exception as exc:
                    self._send(500, "application/json; charset=utf-8", json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                return

            if path == "/api/scan-naukri":
                try:
                    proc = subprocess.run(
                        ["node", "scan_naukri.mjs"],
                        cwd=str(CAREER_OPS_DIR),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=120,
                    )
                    raw = (proc.stdout or "").strip()
                    res = json.loads(raw[raw.find("{"):]) if "{" in raw else {"ok": False, "count": 0, "errors": [{"error": proc.stderr or raw}]}
                    from job_hub import upsert_jobs_to_aihawk
                    if res.get("jobs"):
                        upsert_jobs_to_aihawk(res["jobs"])
                    data = collect_dashboard_data()
                    write_static_dashboard()
                    res["data"] = data
                    self._send(200, "application/json; charset=utf-8", json.dumps(res).encode("utf-8"))
                except Exception as exc:
                    self._send(500, "application/json; charset=utf-8", json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                return

            if path == "/api/refresh-jobs":
                try:
                    def _run_cmd(name: str, cmd: list[str], cwd: Path) -> dict[str, Any]:
                        try:
                            p = subprocess.run(
                                cmd,
                                cwd=str(cwd),
                                capture_output=True,
                                text=True,
                                encoding="utf-8",
                                errors="replace",
                                timeout=90,
                            )
                            return {"name": name, "ok": p.returncode == 0, "rc": p.returncode}
                        except Exception as exc:
                            return {"name": name, "ok": False, "error": str(exc)}

                    tasks = [
                        ("fresh_portals", ["node", "find_fresh_jobs.mjs", "--hours", "24"], CAREER_OPS_DIR),
                        ("india_companies", [sys.executable, str(BASE_DIR / "scan_startups_india.py"), "--hours", "48"], BASE_DIR),
                        ("linkedin_india", ["node", "scan_linkedin.mjs"], CAREER_OPS_DIR),
                    ]
                    steps: list[dict[str, Any]] = []
                    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                        futs = [pool.submit(_run_cmd, n, c, d) for n, c, d in tasks]
                        for fut in futs:
                            steps.append(fut.result())

                    from job_hub import import_fresh_files
                    imp = import_fresh_files()
                    data = collect_dashboard_data()
                    write_static_dashboard()
                    res = {
                        "ok": True,
                        "inserted": imp.get("inserted", 0),
                        "skipped": imp.get("skipped", 0),
                        "totalJobs": data.get("totalJobs", 0),
                        "steps": steps,
                        "data": data,
                    }
                    self._send(200, "application/json; charset=utf-8", json.dumps(res).encode("utf-8"))
                except Exception as exc:
                    self._send(500, "application/json; charset=utf-8", json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                return

            if path == "/api/add-job":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    src = (body.get("source") or "").strip().lower()
                    from job_hub import upsert_jobs_to_aihawk
                    upsert_jobs_to_aihawk([{
                        "company": body.get("company") or "Employer",
                        "title": body.get("title") or "",
                        "location": body.get("location") or "India",
                        "url": body.get("url") or "",
                        "apply_url": body.get("url") or "",
                        "description": body.get("description") or "",
                        "postedIso": body.get("postedAt") or "",
                    }])
                    if src in ("naukri", "linkedin", "indeed"):
                        from job_hub import job_id_for
                        jid = job_id_for(body.get("url") or "", body.get("company") or "Employer", body.get("title") or "")
                        conn = ensure_db()
                        try:
                            conn.execute("UPDATE jobs SET note = ? WHERE id = ? AND (note IS NULL OR note = '')", (f"source:{src}", jid))
                            conn.commit()
                        finally:
                            conn.close()
                    data = collect_dashboard_data()
                    write_static_dashboard()
                    self._send(200, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))
                except Exception as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return

            if path == "/api/profile":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    save_hub_profile(body)
                    data = collect_dashboard_data()
                    write_static_dashboard()
                    self._send(200, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))
                except Exception as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return

            if path == "/api/profile/upload-doc":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    updated = save_profile_document(
                        body.get("docKey", ""),
                        body.get("filename", "doc.pdf"),
                        base64.b64decode(body["contentBase64"]),
                    )
                    self._send(200, "application/json; charset=utf-8", json.dumps(updated).encode("utf-8"))
                except Exception as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return

            if path == "/api/job-details":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    updated = save_job_tracking(body.get("id", ""), body)
                    self._send(200, "application/json; charset=utf-8", json.dumps(updated).encode("utf-8"))
                except Exception as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return

            if path == "/api/answers":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    name = (body.get("name") or "").strip()
                    value = (body.get("value") or "").strip()
                    if not name or not value:
                        self._send(400, "text/plain; charset=utf-8", b"name and value required")
                        return
                    ts = now_iso()
                    conn = ensure_db()
                    try:
                        conn.execute(
                            """
                            INSERT INTO answers (name, value, source, updated)
                            VALUES (?, ?, 'dashboard', ?)
                            ON CONFLICT(name) DO UPDATE SET value = excluded.value, source = 'dashboard', updated = excluded.updated
                            """,
                            (name, value, ts),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                    cfg_path = LOCAL_DIR / "apply-config.json"
                    cfg = _read_json(cfg_path, {})
                    cfg.setdefault("customAnswers", {})[name] = value
                    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
                    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
                    data = collect_dashboard_data()
                    write_static_dashboard()
                    self._send(200, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))
                except Exception as exc:
                    self._send(500, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return

            if path == "/api/answers/delete":
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                    name = (body.get("name") or "").strip()
                    conn = ensure_db()
                    try:
                        conn.execute("DELETE FROM answers WHERE name = ?", (name,))
                        conn.commit()
                    finally:
                        conn.close()
                    cfg_path = LOCAL_DIR / "apply-config.json"
                    cfg = _read_json(cfg_path, {})
                    if isinstance(cfg.get("customAnswers"), dict) and name in cfg["customAnswers"]:
                        cfg["customAnswers"].pop(name, None)
                        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
                    data = collect_dashboard_data()
                    write_static_dashboard()
                    self._send(200, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))
                except Exception as exc:
                    self._send(500, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return

            if path == "/api/status":
                body = json.loads(raw_body.decode("utf-8"))
                job_id = body.get("id", "")
                status = body.get("status", "new")
                ts = now_iso()
                conn = ensure_db()
                try:
                    cur = conn.execute("UPDATE jobs SET status = ?, updated = ? WHERE id = ?", (status, ts, job_id))
                    if cur.rowcount == 0 and (body.get("title") or body.get("url")):
                        key = canonical_key(body.get("company", ""), body.get("title", ""), body.get("url", ""))
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO jobs (id, company, title, location, url, apply_url, description, status, first_seen, updated, key, posted_at)
                            VALUES (?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?)
                            """,
                            (
                                job_id or key,
                                body.get("company", ""),
                                body.get("title", ""),
                                body.get("location", ""),
                                body.get("url", ""),
                                body.get("url", ""),
                                status,
                                ts,
                                ts,
                                key,
                                body.get("postedAt", ""),
                            ),
                        )
                    conn.commit()
                finally:
                    conn.close()
                if status in ("applied", "submitted", "sent"):
                    row_conn = ensure_db()
                    try:
                        row = row_conn.execute("SELECT company, title, url, apply_url FROM jobs WHERE id = ?", (job_id,)).fetchone()
                    finally:
                        row_conn.close()
                    if row:
                        subprocess.run(
                            [
                                "node",
                                "dedup_engine.mjs",
                                "record",
                                row["apply_url"] or row["url"],
                                "--company",
                                row["company"],
                                "--title",
                                row["title"],
                                "--status",
                                status,
                            ],
                            cwd=str(CAREER_OPS_DIR),
                            check=False,
                        )
                self._send(200, "application/json", b'{"ok":true}')
                return

            self._send(404, "application/json", b'{"error":"not found"}')

    url = f"http://{host}:{port}/"
    print(f"Dashboard server running at {url}")
    if open_browser:
        webbrowser.open(url)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate or serve the career-ops + AIHawk jobs dashboard.")
    parser.add_argument("--serve", action="store_true", help="Run a live local HTTP server with resume upload and status editing")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--open", action="store_true", help="Open the dashboard in the default browser")
    args = parser.parse_args()

    out = write_static_dashboard()
    data = collect_dashboard_data()
    print(f"Dashboard generated: {out}")
    print(json.dumps({
        "totalJobs": data["totalJobs"],
        "companiesCount": data["companiesCount"],
        "statusCounts": data["statusCounts"],
        "atsCounts": data["atsCounts"],
        "activeResume": (data.get("activeResume") or {}).get("filename"),
    }, indent=2))

    if args.serve:
        serve_dashboard(port=args.port, open_browser=args.open)
    elif args.open:
        webbrowser.open(out.as_uri())


if __name__ == "__main__":
    main()

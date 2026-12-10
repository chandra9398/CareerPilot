#!/usr/bin/env python3
"""
profile_schema.py — Persistent storage and AIHawk/career-ops synchronization for
candidate profile details (Sections 1-10) and advanced application tracker
fields (Section 11).
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from job_hub import CAREER_OPS_DIR, ensure_db, now_iso

DATA_DIR = CAREER_OPS_DIR / "data"
LOCAL_DIR = CAREER_OPS_DIR / "local"
HUB_PROFILE_PATH = DATA_DIR / "hub-profile.json"
APPLY_CONFIG_PATH = LOCAL_DIR / "apply-config.json"
DOCS_DIR = LOCAL_DIR / "documents"

DOC_KEYS = {
    "resumePath",
    "coverLetterPath",
    "photoPath",
    "eduCertsPath",
    "expLetterPath",
    "salarySlipsPath",
    "idProofPath",
}


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def _defaults_from_cv() -> dict[str, Any]:
    cv_path = CAREER_OPS_DIR / "cv.md"
    out: dict[str, Any] = {}
    if not cv_path.exists():
        return out
    text = cv_path.read_text(encoding="utf-8-sig")
    name_m = re.search(r"^#\s+(?:CV\s*[-–—]+\s*)?(.+)$", text, re.M)
    if name_m:
        full = name_m.group(1).strip()
        parts = full.split()
        out["fullName"] = full
        if len(parts) >= 2:
            out["firstName"] = parts[0]
            out["lastName"] = " ".join(parts[1:])
    phone_m = re.search(r"\*\*Phone:\*\*\s*(.+)", text, re.I)
    if phone_m:
        out["phone"] = phone_m.group(1).strip()
    email_m = re.search(r"\*\*Email:\*\*\s*([^\s|]+)", text, re.I)
    if email_m:
        out["email"] = email_m.group(1).strip()
    li_m = re.search(r"\*\*LinkedIn:\*\*\s*([^\s|]+)", text, re.I)
    if li_m:
        raw = li_m.group(1).strip()
        out["linkedin"] = raw if raw.startswith("http") else f"https://{raw}"
    gh_m = re.search(r"\*\*GitHub:\*\*\s*([^\s|]+)", text, re.I)
    if gh_m:
        raw = gh_m.group(1).strip()
        out["github"] = raw if raw.startswith("http") else f"https://{raw}"
    return out


DEFAULT_PROFILE: dict[str, Any] = {
    # 1. Personal Details
    "fullName": "",
    "firstName": "",
    "middleName": "",
    "lastName": "",
    "dob": "",
    "gender": "",
    "email": "",
    "alternateEmail": "",
    "phone": "",
    "alternatePhone": "",
    "currentAddress": "",
    "permanentAddress": "",
    "country": "India",
    "state": "",
    "city": "",
    "pinCode": "",
    "nationality": "Indian",
    # 2. Professional Information
    "employmentStatus": "Employed",
    "currentCompany": "",
    "currentTitle": "",
    "previousCompany": "",
    "totalExperience": "",
    "relevantExperience": "",
    "currentJobLocation": "",
    "preferredJobLocations": ["Hyderabad", "Bangalore", "Mumbai", "Chennai", "Pune"],
    "currentCtc": "",
    "expectedCtc": "",
    "salaryCurrency": "INR",
    "noticePeriod": "",
    "lastWorkingDay": "",
    "reasonForChange": "",
    "employmentType": "Full-time",
    "willingToRelocate": "Yes",
    "workModePreference": "Hybrid",
    # 3. Educational Details
    "highestQualification": "Bachelor's",
    "degree": "",
    "specialization": "",
    "college": "",
    "universityLocation": "",
    "yearOfPassing": "",
    "cgpa": "",
    "board12": "",
    "pct12": "",
    "board10": "",
    "pct10": "",
    "backlogs": "No",
    "activeBacklogs": "0",
    # 4. Technical Skills
    "primarySkills": ["SQL", "Python", "ETL", "Power BI"],
    "secondarySkills": ["Excel", "Data Cleaning", "Data Visualization", "Data Analysis"],
    "programmingLanguages": ["Python", "SQL"],
    "databaseSkills": ["MySQL", "PostgreSQL"],
    "reportingTools": ["Power BI", "Tableau", "Excel"],
    "cloudTechnologies": ["Azure", "Azure Data Factory"],
    "operatingSystems": ["Linux", "Windows"],
    "automationSkills": ["Linux Scripting", "Python Automation"],
    "skillProficiency": "Intermediate",
    "yearsPerSkill": "1",
    # 5. Projects & Certifications
    "projectName": "",
    "projectDescription": "",
    "projectTechnologies": [],
    "projectDuration": "",
    "projectUrl": "",
    "githubRepo": "",
    "portfolioUrl": "",
    "certName": "",
    "certProvider": "",
    "certDate": "",
    "certUrl": "",
    # 6. Resume & Documents
    "resumePath": "",
    "coverLetterPath": "",
    "photoPath": "",
    "eduCertsPath": "",
    "expLetterPath": "",
    "salarySlipsPath": "",
    "idProofPath": "",
    # 7. Job Preferences
    "preferredRole": "Data Analyst",
    "preferredIndustry": "Information Technology",
    "preferredCompanyType": "Product / Startup",
    "preferredLocations": ["Hyderabad", "Bangalore", "Mumbai", "Chennai", "Pune"],
    "preferredWorkMode": "Hybrid",
    "preferredEmploymentType": "Full-time",
    "expectedJoiningDate": "",
    "minExpectedSalary": "",
    "maxExpectedSalary": "",
    "willingShifts": "Yes",
    "willingWeekends": "No",
    # 8. Interview Information
    "availableForInterview": "Yes",
    "preferredInterviewMode": "Online",
    "availableInterviewDates": "",
    "preferredInterviewTime": "",
    "previousInterviewExperience": "No",
    "interviewNotes": "",
    "pendingOffers": "No",
    "numberOfOffers": "0",
    # 9. Additional Information
    "linkedin": "",
    "github": "",
    "portfolio": "",
    "personalWebsite": "",
    "languagesKnown": ["English", "Telugu", "Hindi"],
    "communicationSkills": "Fluent",
    "careerObjective": "",
    "additionalComments": "",
    # 10. Declaration & Consent
    "confirmAccurate": True,
    "agreePrivacy": True,
    "authorizeContact": True,
    "agreeProcessing": True,
}


def load_hub_profile() -> dict[str, Any]:
    saved = _read_json(HUB_PROFILE_PATH, {})
    apply_cfg = _read_json(APPLY_CONFIG_PATH, {})
    cv_defaults = _defaults_from_cv()

    merged = dict(DEFAULT_PROFILE)
    for k, v in cv_defaults.items():
        if v:
            merged[k] = v
    for k in ("fullName", "firstName", "lastName", "email", "phone", "linkedin", "github", "portfolio", "resumePath"):
        if apply_cfg.get(k):
            merged[k] = apply_cfg[k]
    if isinstance(saved, dict):
        merged.update(saved)
    return merged


def save_hub_profile(payload: dict[str, Any]) -> dict[str, Any]:
    current = load_hub_profile()
    for k, v in payload.items():
        if k in DEFAULT_PROFILE or k in ("workAuthorization", "customAnswers"):
            current[k] = v

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    HUB_PROFILE_PATH.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")

    # Sync key fields into local/apply-config.json for universal_autoapply / hub_apply
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    cfg = _read_json(APPLY_CONFIG_PATH, {})
    for key in ("fullName", "firstName", "lastName", "email", "phone", "linkedin", "github", "city", "country", "noticePeriod", "resumePath", "coverLetterPath"):
        if current.get(key):
            cfg[key] = current[key]
    if current.get("portfolio") or current.get("portfolioUrl") or current.get("personalWebsite"):
        cfg["portfolio"] = current.get("portfolio") or current.get("portfolioUrl") or current.get("personalWebsite")
    if current.get("currentJobLocation") or current.get("city"):
        cfg["location"] = current.get("currentJobLocation") or f"{current.get('city', '')}, {current.get('country', '')}".strip(", ")
    if current.get("expectedCtc"):
        cfg["salaryExpectation"] = str(current["expectedCtc"])
    if current.get("totalExperience"):
        cfg["yearsExperience"] = str(current["totalExperience"])
    APPLY_CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    # Sync useful quick answers to AIHawk answers table
    answer_pairs = {
        "Current Company": current.get("currentCompany"),
        "Current Job Title": current.get("currentTitle"),
        "Total Work Experience": current.get("totalExperience"),
        "Notice Period": current.get("noticePeriod"),
        "Current CTC": current.get("currentCtc"),
        "Expected CTC": current.get("expectedCtc"),
        "Willing to Relocate": current.get("willingToRelocate"),
        "Highest Qualification": current.get("highestQualification"),
        "College / University": current.get("college"),
        "CGPA / Percentage": current.get("cgpa"),
    }
    ts = now_iso()
    conn = ensure_db()
    try:
        for q, val in answer_pairs.items():
            if val is not None and str(val).strip() != "":
                conn.execute(
                    """
                    INSERT INTO answers (name, value, source, updated)
                    VALUES (?, ?, 'profile', ?)
                    ON CONFLICT(name) DO UPDATE SET value = excluded.value, source = 'profile', updated = excluded.updated
                    """,
                    (q, str(val), ts),
                )
        conn.commit()
    finally:
        conn.close()

    return current


def save_profile_document(doc_key: str, filename: str, raw_bytes: bytes) -> dict[str, Any]:
    if doc_key not in DOC_KEYS:
        raise ValueError(f"Unsupported document field: {doc_key}")
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name or f"{doc_key}.bin"
    dest = DOCS_DIR / f"{doc_key}_{safe_name}"
    dest.write_bytes(raw_bytes)
    return save_hub_profile({doc_key: str(dest)})


def ensure_tracking_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS job_tracking (
            job_id TEXT PRIMARY KEY,
            application_id TEXT,
            applied_date TEXT,
            recruiter_name TEXT,
            recruiter_email TEXT,
            hr_phone TEXT,
            interview_round TEXT,
            interview_feedback TEXT,
            follow_up_date TEXT,
            offer_status TEXT,
            final_result TEXT,
            notes TEXT,
            updated TEXT
        )
        """
    )
    conn.commit()


def get_job_tracking(job_id: str) -> dict[str, Any]:
    conn = ensure_db()
    try:
        ensure_tracking_table(conn)
        job_row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        tr_row = conn.execute("SELECT * FROM job_tracking WHERE job_id = ?", (job_id,)).fetchone()
        base = dict(job_row) if job_row else {"id": job_id}
        tracking = dict(tr_row) if tr_row else {}
        return {
            "job_id": job_id,
            "application_id": tracking.get("application_id") or (job_id[:8].upper() if job_id else ""),
            "company": base.get("company") or "",
            "title": base.get("title") or "",
            "description": base.get("description") or "",
            "url": base.get("apply_url") or base.get("url") or "",
            "applied_date": tracking.get("applied_date") or (base.get("sent_at") or "")[:10],
            "status": base.get("status") or "new",
            "recruiter_name": tracking.get("recruiter_name") or "",
            "recruiter_email": tracking.get("recruiter_email") or "",
            "hr_phone": tracking.get("hr_phone") or "",
            "interview_round": tracking.get("interview_round") or "",
            "interview_feedback": tracking.get("interview_feedback") or "",
            "follow_up_date": tracking.get("follow_up_date") or "",
            "offer_status": tracking.get("offer_status") or "Pending",
            "final_result": tracking.get("final_result") or "",
            "notes": tracking.get("notes") or base.get("note") or "",
        }
    finally:
        conn.close()


def save_job_tracking(job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    conn = ensure_db()
    try:
        ensure_tracking_table(conn)
        status = (payload.get("status") or "new").lower()
        conn.execute(
            """
            UPDATE jobs
            SET company = COALESCE(NULLIF(?, ''), company),
                title = COALESCE(NULLIF(?, ''), title),
                description = COALESCE(?, description),
                apply_url = COALESCE(NULLIF(?, ''), apply_url),
                status = ?,
                note = ?,
                sent_at = COALESCE(NULLIF(?, ''), sent_at),
                updated = ?
            WHERE id = ?
            """,
            (
                payload.get("company", ""),
                payload.get("title", ""),
                payload.get("description", ""),
                payload.get("url", ""),
                status,
                payload.get("notes", ""),
                payload.get("applied_date", ""),
                ts,
                job_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO job_tracking (
                job_id, application_id, applied_date, recruiter_name, recruiter_email,
                hr_phone, interview_round, interview_feedback, follow_up_date,
                offer_status, final_result, notes, updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                application_id = excluded.application_id,
                applied_date = excluded.applied_date,
                recruiter_name = excluded.recruiter_name,
                recruiter_email = excluded.recruiter_email,
                hr_phone = excluded.hr_phone,
                interview_round = excluded.interview_round,
                interview_feedback = excluded.interview_feedback,
                follow_up_date = excluded.follow_up_date,
                offer_status = excluded.offer_status,
                final_result = excluded.final_result,
                notes = excluded.notes,
                updated = excluded.updated
            """,
            (
                job_id,
                payload.get("application_id", ""),
                payload.get("applied_date", ""),
                payload.get("recruiter_name", ""),
                payload.get("recruiter_email", ""),
                payload.get("hr_phone", ""),
                payload.get("interview_round", ""),
                payload.get("interview_feedback", ""),
                payload.get("follow_up_date", ""),
                payload.get("offer_status", "Pending"),
                payload.get("final_result", ""),
                payload.get("notes", ""),
                ts,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return get_job_tracking(job_id)

# CareerPilot — Jobs Apply Dashboard
**Your Career. Your Next Opportunity.**  
*AI-Powered Job Application Management*

[![License: Personal Use Only](https://img.shields.io/badge/License-Personal%20Use%20Only-red.svg)](LICENSE)
[![Live Dashboard](https://img.shields.io/badge/Live%20Dashboard-mcor--online.in-2563eb?style=for-the-badge)](https://mcor-online.in/)

### Direct Dashboard Links
- **Live Website (Instant Open, No Setup):** **[https://mcor-online.in/](https://mcor-online.in/)**  
  *(Interactive Light/Dark UI, 766+ public roles + live job board sync, client-side `.pdf`/`.docx`/`.md`/`.txt` Resume Matcher, Saved Answers, and Profile preview — zero personal data stored; `chandra9398.github.io/CareerPilot` also redirects here.)*
- **Full Local Live Dashboard (After Running `.\run_dashboard.bat`):** **[http://127.0.0.1:8787/](http://127.0.0.1:8787/)**  
  *(Full `.pdf`/`.docx` resume matching, `↻ Fresh Jobs` live scanners, SQLite persistence, and visible-Chrome Auto Apply.)*

### Quick Instructions for Online Website (`https://mcor-online.in/`)
1. Open **[https://mcor-online.in/](https://mcor-online.in/)** — **766 public roles** across India cities, LinkedIn, Naukri, Indeed, and tech boards load immediately, and clicking **Load All Live Jobs (3,700+)** (or **↻ Fresh Jobs**) syncs additional live global & India boards with zero setup.
2. **Add Your Free Gemini API Key (Optional, for AI Skill Extraction):**
   - Get a free key at **[aistudio.google.com/apikey](https://aistudio.google.com/apikey)** (copyable URL inside the dashboard's Quick Start box).
   - Paste your key into the **Gemini API Key** bar at the top and click **Access & Show All Jobs** (stored only in your own browser's `localStorage`; never shared or committed to GitHub).
3. Upload your `.pdf`, `.docx`, `.md`, or `.txt` resume in **Resume Matcher** and click **Upload & Show Matching Jobs** to view matched roles and % scores.

CareerPilot is an all-in-one job discovery, resume matching, and automated application management platform. Anyone can clone this repository, upload their own resume, fill in their own profile details once, scan fresh roles across India and global career boards, and auto-fill applications in a visible Chrome window.

> **100% Privacy & Local Data Guarantee:**  
> This repository contains **zero** personal profile data, resumes, saved answers, or databases. Every piece of personal information you enter stays strictly in your browser or on your own computer in gitignored local files.

---

## Dashboard Preview

### Light Mode
![CareerPilot Dashboard Light Mode](docs/screenshots/dashboard-light.jpg)

### Dark Mode (Header Toggle)
![CareerPilot Dashboard Dark Mode](docs/screenshots/dashboard-dark.jpg)

---

## Single Command to Clone & Setup

### Windows PowerShell (Windows 10 / 11)
```powershell
git clone https://github.com/chandra9398/CareerPilot.git; if ($?) { cd CareerPilot; pip install -r requirements.txt; npm install --prefix career-ops; npx --prefix career-ops playwright install chromium; Copy-Item career-ops\.env.example career-ops\.env }
```

### Complete Quick-Start Flow (After Cloning)
1. **Add your Gemini API key** to `career-ops\.env` (optional for basic matching, used for AI evaluation):
   ```powershell
   notepad career-ops\.env
   ```
2. **Launch Visible Chrome + CareerPilot Dashboard** (`http://127.0.0.1:8787/`):
   ```powershell
   .\run_dashboard.bat
   ```
3. **Use the Dashboard (`http://127.0.0.1:8787/`):**
   - Upload your own `.pdf` / `.docx` resume in **Resume Matcher** -> click **Upload & Show Matching Jobs**.
   - Fill out **Profile Details** (7 steps) and click **Save Profile**.
   - Click **↻ Fresh Jobs** in the header to scan portals, Indian companies, and LinkedIn and load fresh roles.
   - Click **Auto Apply** (or **Start Auto Apply** / **Stop** / **Continue**) to open jobs in visible Chrome, fill your profile + attach your resume automatically, wait 30s if fields need input, and auto-fill `N/A` on any remaining blank fields.

### macOS / Linux
```bash
git clone https://github.com/chandra9398/CareerPilot.git && cd CareerPilot && pip install -r requirements.txt && npm install --prefix career-ops && npx --prefix career-ops playwright install chromium && cp career-ops/.env.example career-ops/.env
```

**Requirements:** Python 3.10+, Node.js 20+, Google Chrome (or Chromium installed via Playwright above).

---

## Step-by-Step User Data Setup (For Every New User)

When you clone CareerPilot on a new machine, configure **your own** credentials, resume, and profile data locally:

### 1. Add Your Gemini API Key (`career-ops/.env`)
Open `career-ops/.env` (created from `.env.example`) and set your key:
```env
GEMINI_API_KEY=your_gemini_api_key_here
```
- CareerPilot uses `gemini-3.7-flash` by default and automatically falls back to `gemini-flash-latest` and `gemini-3.5-flash` if overloaded or rate-limited.
- `career-ops/.env` is gitignored so your key is never committed.

### 2. Launch the Dashboard & Visible Chrome
- **Windows (1-Click):** Double-click `run_dashboard.bat`  
  This launches visible Chrome on CDP port `9222` (`run_visible_chrome.bat`) and starts the live dashboard at **`http://127.0.0.1:8787/`**.
- **Manual / Cross-Platform:**
  ```bash
  node career-ops/launch_visible_browser.mjs --port 9222
  python job_dashboard.py --serve --port 8787 --open
  ```

### 3. Upload Your Own Resume (`.pdf`, `.docx`, `.md`, or `.txt`)
1. Open **`http://127.0.0.1:8787/`**.
2. In **Resume Matcher** at the top, select your `.pdf` or `.docx` resume and click **Upload & Show Matching Jobs**.
3. CareerPilot automatically:
   - Extracts your technical skills and role keywords.
   - Scores and ranks all tracked jobs (`% Match`, matched skill chips).
   - Saves your resume path for automatic attachment on ATS forms (`career-ops/local/uploaded-resume.*` and `career-ops/local/active-resume.json`).

### 4. Fill Your 7-Step Profile Details (`Profile Details` Tab)
Click the **`Profile Details`** tab and complete the 7 sections once, then click **Save Profile**:
1. **Personal Details:** Full/First/Middle/Last name, DOB, gender, email, alternate email, phone, alternate phone, addresses, city, state, country, PIN code, nationality.
2. **Education & Qualifications:** Highest qualification, degree, specialization, college/university, location, passing year, CGPA/percentage, 12th/10th board & marks, backlogs.
3. **Work Experience:** Employment status, current/previous company, current title, total/relevant experience, current/preferred locations, current & expected CTC, notice period, last working day, relocation & work mode preference.
4. **Skills & Projects:** Primary/secondary skills, languages, databases, BI/reporting tools, cloud tech, OS, automation skills, project links, GitHub/portfolio URLs, certifications.
5. **Preferences & Interview:** Preferred role, industry, company type, work mode, employment type, expected joining date, salary range, shift/weekend availability, interview availability & pending offers.
6. **Resume & Documents:** Direct uploads for Resume, Cover Letter, Photograph, Educational Certificates, Experience Letter, Salary Slips, ID Proof (stored locally under `career-ops/local/documents/`).
7. **Links, Consent & Review:** LinkedIn, GitHub, Portfolio, Personal Website, languages known, communication skills, career objective, additional comments, and declaration checkboxes.

Where your profile is stored locally (all gitignored):
- `career-ops/data/hub-profile.json` — Full Sections 1–10 profile data.
- `career-ops/local/apply-config.json` — Synced ATS form-filler profile + custom answers.
- `~/.aihawk/data/jobs.db` — Local SQLite database storing jobs, statuses, saved answers, and Section 11 tracker details.

### 5. Add Custom Saved Answers (`Saved Answers` Tab)
Use **`Saved Answers`** to store answers to frequent screening questions (e.g., `Notice Period`, `Expected CTC`, `Work Authorization`, `Willing to Relocate`). These automatically sync between SQLite and `apply-config.json` for every Auto Apply run.

---

## Core Features

- **Fresh Job Discovery (`↻ Fresh Jobs` Button & CLI Scanners):**
  - Click **↻ Fresh Jobs** in the header to scan configured career portals (`find_fresh_jobs.mjs`), Indian tech companies (`scan_startups_india.py`), and live LinkedIn India results (`scan_linkedin.mjs`) in parallel, deduplicate via `dedup_engine.mjs`, and add new roles directly to your dashboard.
  - Supports **LinkedIn**, **Naukri**, **Indeed**, **Greenhouse**, **Lever**, **Ashby**, **Workable**, **SmartRecruiters**, and **Workday**.
- **Smart Filters & Real Posting Timings:**
  - Filter by **India All Cities** (`Hyderabad`, `Mumbai`, `Chennai`, `Pune`, `Bangalore`, `Delhi / NCR`), **Company** dropdown, **ATS**, **Status** (`new`, `saved`, `filled`, `applied`, `shortlisted`, `interview`, `skipped`, `rejected`), **Fresher Jobs Only**, **Experience in Years** (`1`, `2`, `3`, `4`, `5+`, `10+`), and **Posted Time** (`24h`, `3d`, `7d`, `30d`) using actual posting timestamps (`posted_at` / `postedIso`).
- **Visible-Browser Auto Apply (`universal_autoapply.mjs` + `ats-form-filler.mjs`):**
  - Click **Auto Apply** on any row (or use **Start Auto Apply** / **Stop** / **Continue** queue controls) to open the job application page in your visible Chrome window.
  - Automatically attaches your uploaded PDF/DOCX resume without overwriting empty Cover Letter fields unless a cover letter is provided.
  - Uses keyword & synonym matching across all Profile Details (including `Current Compensation`, `Expected CTC`, `Notice Period (In days)`, `Total Years of Experience`, Gender radios, Consent checkboxes, and Greenhouse React-Select dropdowns).
  - If required questions are missing from your profile, displays a live **30-second countdown banner** so you can type/select them manually; any still-empty fields after 30s are safely auto-filled with `N/A` (or `0` for numeric fields).
  - Supports **Fill & Review** (safe manual review before clicking submit) and **Fill & Submit**.
- **Application Tracker Modal (Section 11):**
  - Click **Details** on any row to track Application ID, Applied Date, Status, Recruiter Name/Email, HR Phone, Interview Round, Follow-up Date, Offer Status, Final Result, Feedback, and Notes.
- **Light & Dark Mode:**
  - Switch between Light Mode (clean pastel cards) and Dark Mode anytime using the **Dark / Light** toggle in the top right header.

---

## Local-Only Files (Never Pushed to Git)

The following paths are ignored in `.gitignore` so every user keeps their personal data private:

| Path | Purpose |
| :--- | :--- |
| `career-ops/.env` | Personal API keys (`GEMINI_API_KEY`) |
| `career-ops/cv.md`, `*.pdf`, `*.docx` | Personal resumes & cover letters |
| `career-ops/data/hub-profile.json` | 7-step candidate profile data |
| `career-ops/data/dashboard.html` | Locally generated dashboard snapshot |
| `career-ops/data/fresh-*.json`, `applied-dedup.json`, `apply-queue.json` | Local job scans & dedup history |
| `career-ops/local/*` (except `apply-queue.mjs`, `apply-tabs.mjs`) | Uploaded resumes, documents, `apply-config.json`, Chrome profile |
| `~/.aihawk/data/jobs.db` | Local SQLite job & answer database |

---

## License & Terms of Use

- **CareerPilot License — All Rights Reserved ([LICENSE](LICENSE)):** Copyright © 2026 **chandra9398** (`https://github.com/chandra9398/CareerPilot`).
  - **Allowed:** You may clone (`git clone`) and run CareerPilot locally **strictly for your own personal job search**.
  - **Not Allowed:** Do **not** re-upload, republish, redistribute, or host CareerPilot (or modified copies) on another GitHub account or external platform, and do not sell or commercialize it without written permission from `chandra9398`.
- **Upstream Notice:** Base `career-ops/` components retain their original MIT notice in [career-ops/LICENSE](career-ops/LICENSE).

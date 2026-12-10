# CareerPilot — Jobs Apply Dashboard
**Your Career. Your Next Opportunity.**
*AI-Powered Job Application Management*

CareerPilot combines an interactive Jobs Apply Dashboard with automated career-portal scanners and visible-browser Auto Apply across Greenhouse, Lever, Ashby, Workable, SmartRecruiters, LinkedIn, Naukri, and Indeed.

> **Privacy Note:** This repository contains no personal profile data, resumes, saved answers, or API keys. Your profile, uploaded resume, and database stay strictly local and gitignored.

---

## Single Command to Clone & Setup

**Windows (PowerShell / CMD):**
```powershell
git clone https://github.com/chandra9398/CareerPilot.git && cd CareerPilot && pip install -r requirements.txt && npm install --prefix career-ops && npx --prefix career-ops playwright install chromium && copy career-ops\.env.example career-ops\.env
```

**macOS / Linux:**
```bash
git clone https://github.com/chandra9398/CareerPilot.git && cd CareerPilot && pip install -r requirements.txt && npm install --prefix career-ops && npx --prefix career-ops playwright install chromium && cp career-ops/.env.example career-ops/.env
```

Add your Gemini API key to `career-ops/.env`:
```env
GEMINI_API_KEY=your_key_here
```

---

## Quick Start

1. **Windows 1-Click Launch:**
   Double-click `run_dashboard.bat` (starts visible Chrome on CDP port `9222` and opens the dashboard at `http://127.0.0.1:8787/`).
2. **Or start manually:**
   ```bash
   node career-ops/launch_visible_browser.mjs --port 9222
   python job_dashboard.py --serve --port 8787 --open
   ```
3. **Upload Resume & Complete Profile:**
   - Upload your `.pdf` or `.docx` resume in **Resume Matcher** to score and filter matching jobs immediately.
   - Fill out **Profile Details** (7-step form) and **Saved Answers**.
   - Click **↻ Fresh Jobs** to scan Indian companies, portals, and LinkedIn.
   - Click **Auto Apply** (or **Start Auto Apply** / **Stop** / **Continue**) to watch forms auto-fill from your profile in visible Chrome, wait 30s for any missing questions, and fall back to `N/A`.

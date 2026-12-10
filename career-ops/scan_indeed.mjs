#!/usr/bin/env node
/**
 * scan_indeed.mjs — Scans Indeed India (in.indeed.com) for jobs matching the
 * active resume across Hyderabad, Bangalore, Mumbai, Chennai, Pune, and India.
 * Stops cleanly if Indeed presents an anti-bot/CAPTCHA gate.
 */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { filterNewJobs } from './dedup_engine.mjs';
import { openApplyBrowser } from './lib/ats-form-filler.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { getRoots, loadCandidateProfile, loadDotenv } from './lib/profile-loader.mjs';

export function buildIndeedSearchPlan(dataRoot = getRoots().dataRoot) {
  const activePath = join(dataRoot, 'local', 'active-resume.json');
  let active = null;
  if (existsSync(activePath)) {
    try {
      active = JSON.parse(readFileSync(activePath, 'utf-8'));
    } catch {
      active = null;
    }
  }
  const profile = loadCandidateProfile();
  const rawSkills = active?.skills?.length
    ? active.skills
    : (profile.primarySkills?.length ? profile.primarySkills : ['python', 'sql', 'data analyst', 'etl']);
  const keywords = rawSkills.slice(0, 4);
  const query = keywords.join(' ');

  const cities = [
    { key: 'india', label: 'India (All)', location: 'India' },
    { key: 'hyderabad', label: 'Hyderabad', location: 'Hyderabad, Telangana' },
    { key: 'bangalore', label: 'Bangalore', location: 'Bengaluru, Karnataka' },
    { key: 'mumbai', label: 'Mumbai', location: 'Mumbai, Maharashtra' },
    { key: 'chennai', label: 'Chennai', location: 'Chennai, Tamil Nadu' },
    { key: 'pune', label: 'Pune', location: 'Pune, Maharashtra' },
    { key: 'delhi-ncr', label: 'Delhi / NCR', location: 'Delhi' },
  ];

  const links = cities.map((c) => ({
    city: c.key,
    label: c.label,
    url: `https://in.indeed.com/jobs?q=${encodeURIComponent(query)}&l=${encodeURIComponent(c.location)}`,
  }));

  return { resumeName: active?.filename || 'cv.md', keywords, query, links };
}

export async function scanIndeed({
  cities = ['hyderabad', 'bangalore', 'mumbai', 'chennai', 'pune', 'india'],
  visible = false,
  limitPerCity = 15,
} = {}) {
  await loadDotenv();
  const { dataRoot } = getRoots();
  const plan = buildIndeedSearchPlan(dataRoot);
  const targets = plan.links.filter((l) => cities.includes(l.city));

  const session = await openApplyBrowser({ visible, useCdp: false });
  const page = await session.context.newPage();
  const collected = [];
  const errors = [];

  try {
    for (const target of targets) {
      try {
        const resp = await page.goto(target.url, { waitUntil: 'domcontentloaded', timeout: 20_000 });
        await page.waitForTimeout(2000);
        const title = (await page.title()).toLowerCase();
        const bodySnippet = (await page.locator('body').innerText().catch(() => '')).slice(0, 500).toLowerCase();

        if (
          (resp && resp.status() === 403) ||
          title.includes('just a moment') ||
          title.includes('security check') ||
          bodySnippet.includes('verify you are human') ||
          bodySnippet.includes('additional verification required')
        ) {
          errors.push({ city: target.city, url: target.url, error: 'Blocked by Indeed anti-bot / Cloudflare verification gate' });
          break;
        }

        const rows = await page.evaluate(() => {
          return Array.from(document.querySelectorAll('.job_seen_beacon, td.resultContent')).map((card) => {
            const linkEl = card.querySelector('h2.jobTitle a, a.jcs-JobTitle');
            const compEl = card.querySelector('[data-testid="company-name"], .companyName');
            const locEl = card.querySelector('[data-testid="text-location"], .companyLocation');
            const snipEl = card.querySelector('.job-snippet, [data-testid="jobsnippet_footer"]');
            return {
              title: linkEl?.textContent?.trim() || '',
              url: linkEl?.href || '',
              company: compEl?.textContent?.trim() || 'Indeed Employer',
              location: locEl?.textContent?.trim() || '',
              description: snipEl?.textContent?.trim() || '',
            };
          }).filter((r) => r.title && r.url);
        });

        for (const r of rows.slice(0, limitPerCity)) {
          collected.push({
            ...r,
            apply_url: r.url,
            ats: 'indeed',
            postedIso: null,
          });
        }
      } catch (err) {
        errors.push({ city: target.city, url: target.url, error: err.message });
      }
    }
  } finally {
    await session.close();
  }

  const { fresh, duplicates } = filterNewJobs(collected);
  const outPath = join(dataRoot, 'data', 'fresh-indeed.json');
  mkdirSync(dirname(outPath), { recursive: true });
  writeFileSync(outPath, JSON.stringify({
    generatedAt: new Date().toISOString(),
    resumeName: plan.resumeName,
    keywords: plan.keywords,
    searchUrls: targets,
    count: fresh.length,
    duplicatesFiltered: duplicates.length,
    jobs: fresh,
    errors,
  }, null, 2) + '\n', 'utf-8');

  return { ok: fresh.length > 0 || errors.length === 0, outPath, plan, count: fresh.length, jobs: fresh, errors };
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.includes('--help') || args.includes('-h')) {
    console.log('Usage: node scan_indeed.mjs [--visible] [--cities hyderabad,bangalore,mumbai,chennai,pune,india]');
    process.exit(0);
  }
  const ci = args.indexOf('--cities');
  const cities = ci >= 0 && args[ci + 1]
    ? args[ci + 1].split(',').map((s) => s.trim().toLowerCase()).filter(Boolean)
    : ['hyderabad', 'bangalore', 'mumbai', 'chennai', 'pune', 'india'];
  const res = await scanIndeed({ visible: args.includes('--visible'), cities });
  console.log(JSON.stringify(res, null, 2));
}

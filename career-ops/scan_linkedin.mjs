#!/usr/bin/env node
/**
 * scan_linkedin.mjs — Fetches live LinkedIn job postings matching the active
 * resume (local/active-resume.json, data/hub-profile.json, cv.md) across
 * Hyderabad, Bangalore, Mumbai, Chennai, Pune, and India using LinkedIn's
 * public guest job-search endpoint.
 */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { filterNewJobs } from './dedup_engine.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { getRoots, loadCandidateProfile, loadDotenv } from './lib/profile-loader.mjs';
import { BROWSER_LIKE_USER_AGENT } from './user-agent.mjs';

function decodeHtml(str = '') {
  return String(str)
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&nbsp;/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

export function buildLinkedInSearchPlan(dataRoot = getRoots().dataRoot) {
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
  const keywords = rawSkills.slice(0, 5);
  const roleHints = active?.roleHints?.length
    ? active.roleHints
    : [profile.preferredRole || 'Data Analyst', 'Associate Software Engineer'];

  const queries = [...new Set([
    keywords.slice(0, 3).join(' '),
    `${roleHints[0]} ${keywords.slice(0, 2).join(' ')}`.trim(),
    keywords.includes('power bi') ? 'Power BI SQL' : '',
    keywords.includes('azure') || keywords.includes('etl') ? 'Azure Data Engineer ETL' : '',
  ].filter(Boolean))];

  const cities = [
    { key: 'india', label: 'India (All)', location: 'India' },
    { key: 'hyderabad', label: 'Hyderabad', location: 'Hyderabad, Telangana, India' },
    { key: 'bangalore', label: 'Bangalore', location: 'Bengaluru, Karnataka, India' },
    { key: 'mumbai', label: 'Mumbai', location: 'Mumbai, Maharashtra, India' },
    { key: 'chennai', label: 'Chennai', location: 'Chennai, Tamil Nadu, India' },
    { key: 'pune', label: 'Pune', location: 'Pune, Maharashtra, India' },
    { key: 'delhi-ncr', label: 'Delhi / NCR', location: 'Delhi, India' },
  ];

  const mainKw = encodeURIComponent(queries[0] || 'Python SQL Data Analyst');
  const links = cities.map((c) => ({
    label: c.label,
    city: c.key,
    url: `https://www.linkedin.com/jobs/search/?keywords=${mainKw}&location=${encodeURIComponent(c.location)}`,
  }));

  return {
    resumeName: active?.filename || 'cv.md',
    keywords,
    queries,
    cities,
    links,
  };
}

export function parseLinkedInGuestHtml(htmlText, queryHint = '') {
  const blocks = String(htmlText || '').split(/<li>/i).slice(1);
  const jobs = [];
  for (const block of blocks) {
    const urlMatch = block.match(/href="(https:\/\/[^"]*linkedin\.com\/jobs\/view\/[^"?]+)(?:\?[^"]*)?"/i);
    const titleMatch = block.match(/base-search-card__title[^>]*>([\s\S]*?)<\/h3>/i);
    const companyMatch = block.match(/base-search-card__subtitle[^>]*>([\s\S]*?)<\/h4>/i);
    const locMatch = block.match(/job-search-card__location[^>]*>([\s\S]*?)<\/span>/i);
    const timeMatch = block.match(/<time[^>]*datetime="([^"]+)"/i);

    const url = urlMatch ? urlMatch[1].trim() : '';
    const title = decodeHtml(titleMatch ? titleMatch[1] : '');
    const company = decodeHtml(companyMatch ? companyMatch[1] : '');
    const location = decodeHtml(locMatch ? locMatch[1] : '');
    if (!url || !title) continue;

    jobs.push({
      company: company || 'LinkedIn Employer',
      title,
      location: location || 'India',
      url,
      apply_url: url,
      ats: 'linkedin',
      description: queryHint ? `Matched search: ${queryHint}` : '',
      postedIso: timeMatch ? `${timeMatch[1]}T00:00:00Z` : null,
    });
  }
  return jobs;
}

export async function scanLinkedIn({
  cities = ['hyderabad', 'bangalore', 'mumbai', 'chennai', 'pune', 'india'],
  hours = 604800, // default 7 days (seconds for f_TPR=r<sec>)
  limitPerQuery = 15,
} = {}) {
  await loadDotenv();
  const { dataRoot } = getRoots();
  const plan = buildLinkedInSearchPlan(dataRoot);
  const targetCities = plan.cities.filter((c) => cities.includes(c.key));

  const collected = [];
  const errors = [];
  const tprParam = hours > 0 ? `&f_TPR=r${hours}` : '';

  for (const city of targetCities) {
    for (const q of plan.queries.slice(0, 2)) {
      const apiUrl = `https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=${encodeURIComponent(q)}&location=${encodeURIComponent(city.location)}${tprParam}&start=0`;
      try {
        let res = null;
        for (let attempt = 0; attempt < 2; attempt++) {
          res = await fetch(apiUrl, {
            headers: {
              'User-Agent': BROWSER_LIKE_USER_AGENT,
              Accept: 'text/html,application/xhtml+xml,*/*',
              'Accept-Language': 'en-US,en;q=0.9',
            },
            signal: AbortSignal.timeout(15_000),
          });
          if (res.status !== 429) break;
          await new Promise((r) => setTimeout(r, 1500));
        }
        if (!res.ok) {
          errors.push({ city: city.key, query: q, status: res.status });
          continue;
        }
        const htmlText = await res.text();
        const parsed = parseLinkedInGuestHtml(htmlText, q).slice(0, limitPerQuery);
        collected.push(...parsed);
      } catch (err) {
        errors.push({ city: city.key, query: q, error: err.message });
      }
      await new Promise((r) => setTimeout(r, 800));
    }
  }

  const { fresh, duplicates } = filterNewJobs(collected);
  const outPath = join(dataRoot, 'data', 'fresh-linkedin.json');
  mkdirSync(dirname(outPath), { recursive: true });
  writeFileSync(outPath, JSON.stringify({
    generatedAt: new Date().toISOString(),
    resumeName: plan.resumeName,
    keywords: plan.keywords,
    queries: plan.queries,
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
    console.log('Usage: node scan_linkedin.mjs [--cities hyderabad,bangalore,mumbai,chennai,pune,india] [--hours-sec 604800]');
    process.exit(0);
  }
  const ci = args.indexOf('--cities');
  const cities = ci >= 0 && args[ci + 1]
    ? args[ci + 1].split(',').map((s) => s.trim().toLowerCase()).filter(Boolean)
    : ['hyderabad', 'bangalore', 'mumbai', 'chennai', 'pune', 'india'];
  const hi = args.indexOf('--hours-sec');
  const hours = hi >= 0 && args[hi + 1] ? Number(args[hi + 1]) : 604800;
  const res = await scanLinkedIn({ cities, hours });
  console.log(JSON.stringify({ ok: res.ok, count: res.count, errors: res.errors, outPath: res.outPath, sample: res.jobs.slice(0, 5) }, null, 2));
}

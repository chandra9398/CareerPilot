#!/usr/bin/env node
/**
 * scan_naukri.mjs — Scans Naukri.com for jobs matching the active resume
 * (local/active-resume.json, data/hub-profile.json, cv.md) across Indian cities
 * using Playwright, saving results to data/fresh-naukri.json.
 */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { filterNewJobs } from './dedup_engine.mjs';
import { openApplyBrowser } from './lib/ats-form-filler.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { getRoots, loadCandidateProfile, loadDotenv } from './lib/profile-loader.mjs';

export function buildNaukriSearchPlan(dataRoot = getRoots().dataRoot) {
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
  const slugKw = keywords.join(' ').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'python-sql';

  const cities = ['india', 'hyderabad', 'mumbai', 'chennai', 'pune', 'bangalore'];
  const urls = cities.map((city) => ({
    city,
    url: city === 'india'
      ? `https://www.naukri.com/${slugKw}-jobs`
      : `https://www.naukri.com/${slugKw}-jobs-in-${city}`,
  }));

  return {
    resumeName: active?.filename || 'cv.md',
    keywords,
    urls,
  };
}

export async function scanNaukri({
  cities = ['india', 'hyderabad', 'mumbai', 'chennai', 'pune', 'bangalore'],
  visible = false,
  limitPerCity = 20,
} = {}) {
  await loadDotenv();
  const { dataRoot } = getRoots();
  const plan = buildNaukriSearchPlan(dataRoot);
  const targets = plan.urls.filter((u) => cities.includes(u.city));

  const session = await openApplyBrowser({ visible, useCdp: false });
  const page = await session.context.newPage();
  const collected = [];
  const errors = [];

  try {
    for (const target of targets) {
      let apiJobs = [];
      const onResp = async (res) => {
        if (res.url().includes('jobapi/v3/search') && res.status() === 200) {
          try {
            const json = await res.json();
            if (Array.isArray(json?.jobDetails)) apiJobs.push(...json.jobDetails);
          } catch {
            // ignore
          }
        }
      };
      page.on('response', onResp);

      try {
        await page.goto(target.url, { waitUntil: 'domcontentloaded', timeout: 20_000 });
        await page.waitForTimeout(3000);

        if (apiJobs.length > 0) {
          for (const j of apiJobs.slice(0, limitPerCity)) {
            const loc = (j.placeholders || []).find((p) => p.type === 'location')?.label || target.city;
            const jdUrl = j.jdURL?.startsWith('http') ? j.jdURL : `https://www.naukri.com${j.jdURL || ''}`;
            collected.push({
              company: j.companyName || 'Unknown',
              title: j.title || '',
              location: loc,
              url: jdUrl,
              apply_url: jdUrl,
              ats: 'naukri',
              description: `${j.tagsAndSkills || ''} ${j.jobDescription || ''}`.trim().slice(0, 1500),
              postedIso: j.createdDate || null,
            });
          }
        } else {
          const domRows = await page.evaluate(() => {
            return Array.from(document.querySelectorAll('.srp-jobtuple-wrapper, article.jobTuple')).map((card) => {
              const titleEl = card.querySelector('a.title');
              const compEl = card.querySelector('a.comp-name, .comp-name');
              const locEl = card.querySelector('.locWdth, .location');
              const skills = Array.from(card.querySelectorAll('.dot-gt, .tag-li')).map((e) => e.textContent.trim()).join(', ');
              return {
                title: titleEl?.textContent?.trim() || '',
                url: titleEl?.href || '',
                company: compEl?.textContent?.trim() || 'Unknown',
                location: locEl?.textContent?.trim() || '',
                description: skills,
              };
            }).filter((r) => r.title && r.url);
          });
          for (const row of domRows.slice(0, limitPerCity)) {
            collected.push({
              ...row,
              apply_url: row.url,
              ats: 'naukri',
              postedIso: null,
            });
          }
        }
      } catch (err) {
        errors.push({ city: target.city, url: target.url, error: err.message });
      } finally {
        page.off('response', onResp);
      }
    }
  } finally {
    await session.close();
  }

  const { fresh, duplicates } = filterNewJobs(collected);
  const outPath = join(dataRoot, 'data', 'fresh-naukri.json');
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
    console.log('Usage: node scan_naukri.mjs [--visible] [--cities india,hyderabad,mumbai,chennai,pune,bangalore]');
    process.exit(0);
  }
  const ci = args.indexOf('--cities');
  const cities = ci >= 0 && args[ci + 1]
    ? args[ci + 1].split(',').map((s) => s.trim().toLowerCase()).filter(Boolean)
    : ['india', 'hyderabad', 'mumbai', 'chennai', 'pune', 'bangalore'];
  const res = await scanNaukri({ visible: args.includes('--visible'), cities });
  console.log(JSON.stringify(res, null, 2));
}

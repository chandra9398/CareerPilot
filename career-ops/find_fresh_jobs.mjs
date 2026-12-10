#!/usr/bin/env node
/**
 * find_fresh_jobs.mjs — Finds jobs posted in the last 24 hours across
 * configured portals (portals.yml or templates/portals.example.yml) and
 * deduplicates them via dedup_engine.mjs.
 */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { filterNewJobs } from './dedup_engine.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { getRoots, loadDotenv } from './lib/profile-loader.mjs';
import { loadYaml } from './lib/yaml-document.mjs';
import { makeHttpCtx } from './providers/_http.mjs';
import { loadProviders, resolveProvider } from './providers/_registry.mjs';

function loadPortalEntries(dataRoot, codeRoot) {
  const candidates = [
    join(dataRoot, 'portals.yml'),
    join(codeRoot, 'portals.yml'),
    join(codeRoot, 'templates', 'portals.example.yml'),
  ];
  for (const file of candidates) {
    if (!existsSync(file)) continue;
    const parsed = loadYaml(readFileSync(file, 'utf-8'));
    const list = Array.isArray(parsed?.tracked_companies) ? parsed.tracked_companies : [];
    const enabled = list.filter((e) => e && e.enabled !== false && (e.careers_url || e.api));
    if (enabled.length > 0) return { source: file, entries: enabled };
  }
  return { source: null, entries: [] };
}

function matchesQuery(job, queryTerms, country) {
  const haystack = `${job.title || ''} ${job.company || ''} ${job.location || ''}`.toLowerCase();
  if (country && country.toLowerCase() !== 'all') {
    const loc = String(job.location || '').toLowerCase();
    const want = country.toLowerCase();
    if (loc && !loc.includes(want) && !loc.includes('remote') && !(want === 'france' && /\b(paris|lyon|fr)\b/.test(loc)) && !(want === 'india' && /\b(bangalore|bengaluru|hyderabad|pune|mumbai|delhi|chennai|noida|gurgaon)\b/.test(loc))) {
      return false;
    }
  }
  if (queryTerms.length === 0) return true;
  return queryTerms.some((term) => haystack.includes(term));
}

export async function findFreshJobs({
  hours = 24,
  includeUndated = false,
  country = '',
  query = '',
  company = '',
  limit = 100,
  concurrency = 5,
  writeOutput = true,
} = {}) {
  await loadDotenv();
  const { codeRoot, dataRoot } = getRoots();
  const cutoffMs = Date.now() - hours * 3600_000;
  const { source, entries } = loadPortalEntries(dataRoot, codeRoot);

  const selectedEntries = company
    ? entries.filter((e) => String(e.name || '').toLowerCase().includes(company.toLowerCase()))
    : entries;

  const providers = await loadProviders(join(codeRoot, 'providers'));
  const ctx = makeHttpCtx();
  ctx.sinceMs = cutoffMs;
  ctx.includeUndated = includeUndated;

  const queryTerms = String(query || '')
    .split(',')
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);

  const collected = [];
  const errors = [];

  let cursor = 0;
  async function worker() {
    while (cursor < selectedEntries.length) {
      const entry = selectedEntries[cursor++];
      const resolved = resolveProvider(entry, providers);
      if (!resolved?.provider) continue;
      try {
        const jobs = await resolved.provider.fetch(entry, ctx);
        for (const job of jobs) {
          const isFresh = typeof job.postedAt === 'number'
            ? job.postedAt >= cutoffMs
            : includeUndated;
          if (!isFresh) continue;
          if (!matchesQuery(job, queryTerms, country)) continue;
          collected.push({
            ...job,
            ats: resolved.provider.id,
            postedIso: typeof job.postedAt === 'number' ? new Date(job.postedAt).toISOString() : null,
          });
        }
      } catch (err) {
        errors.push({ company: entry.name, provider: resolved.provider.id, error: err.message });
      }
    }
  }

  const workers = Array.from({ length: Math.min(concurrency, Math.max(1, selectedEntries.length)) }, () => worker());
  await Promise.all(workers);

  collected.sort((a, b) => (b.postedAt || 0) - (a.postedAt || 0));
  const { fresh, duplicates } = filterNewJobs(collected);
  const limited = limit > 0 ? fresh.slice(0, limit) : fresh;

  const outPath = join(dataRoot, 'data', 'fresh-jobs.json');
  if (writeOutput) {
    mkdirSync(dirname(outPath), { recursive: true });
    writeFileSync(outPath, JSON.stringify({
      generatedAt: new Date().toISOString(),
      hours,
      portalSource: source,
      scannedCompanies: selectedEntries.length,
      totalMatched: collected.length,
      dedupFiltered: duplicates.length,
      count: limited.length,
      jobs: limited,
      errors,
    }, null, 2) + '\n', 'utf-8');
  }

  return { outPath, source, scannedCompanies: selectedEntries.length, totalMatched: collected.length, duplicates: duplicates.length, jobs: limited, errors };
}

function printHelp() {
  console.log(`Usage:
  node find_fresh_jobs.mjs [--hours 24] [--country India|France] [--query "data,python"] [--company Name] [--limit 100] [--include-undated] [--stdout]`);
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.includes('--help') || args.includes('-h')) {
    printHelp();
    process.exit(0);
  }
  const val = (name, fallback = '') => {
    const i = args.indexOf(`--${name}`);
    return i >= 0 && args[i + 1] ? args[i + 1] : fallback;
  };
  const res = await findFreshJobs({
    hours: Number(val('hours', '24')),
    includeUndated: args.includes('--include-undated'),
    country: val('country', ''),
    query: val('query', ''),
    company: val('company', ''),
    limit: Number(val('limit', '100')),
  });
  if (args.includes('--stdout')) {
    console.log(JSON.stringify(res.jobs, null, 2));
  } else {
    console.log(`Scanned ${res.scannedCompanies} portal(s) from ${res.source || 'none'}.`);
    console.log(`Found ${res.jobs.length} fresh new job(s) (filtered ${res.duplicates} duplicate(s), ${res.errors.length} portal error(s)).`);
    console.log(`Saved to: ${res.outPath}`);
  }
}

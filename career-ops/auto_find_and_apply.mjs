#!/usr/bin/env node
/**
 * auto_find_and_apply.mjs — Main end-to-end pipeline:
 *   1. Discover fresh jobs from the last 24 hours (find_fresh_jobs.mjs)
 *   2. Deduplicate against prior applications (dedup_engine.mjs)
 *   3. Enqueue & fill forms (batch-auto-apply.mjs / universal_autoapply.mjs)
 */

import { isSupportedAtsUrl } from './lib/ats-form-filler.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { loadCandidateProfile, loadDotenv } from './lib/profile-loader.mjs';
import { findFreshJobs } from './find_fresh_jobs.mjs';
import { enqueueJobs } from './local/apply-queue.mjs';
import { runBatchAutoApply } from './batch-auto-apply.mjs';

export async function runAutoFindAndApply({
  hours = 24,
  country = '',
  query = '',
  mode = 'sequential',
  limit = 10,
  batchSize = 5,
  franceOnly = false,
  submit = false,
  visible = true,
  dryRun = false,
} = {}) {
  await loadDotenv();
  const profile = loadCandidateProfile();
  console.log(`Pipeline candidate: ${profile.fullName || '(set data/hub-profile.json or cv.md)'}`);

  const scanRes = await findFreshJobs({
    hours,
    country: franceOnly ? 'France' : country,
    query,
    limit: Math.max(limit * 3, 50),
  });

  const supported = scanRes.jobs.filter((j) => isSupportedAtsUrl(j.url));
  console.log(`Fresh jobs: ${scanRes.jobs.length} total, ${supported.length} on supported ATS (Ashby/Greenhouse/Lever/Workable/SmartRecruiters).`);

  if (dryRun) {
    return { dryRun: true, scan: scanRes, supportedCount: supported.length, supported };
  }

  const enq = enqueueJobs(supported);
  console.log(`Enqueued ${enq.added} new job(s) (queue size: ${enq.total}).`);

  const batchRes = await runBatchAutoApply({
    mode,
    batchSize,
    limit,
    franceOnly,
    submit,
    visible,
  });
  return { scan: scanRes, enqueued: enq, batch: batchRes };
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.includes('--help') || args.includes('-h')) {
    console.log('Usage: node auto_find_and_apply.mjs [--hours 24] [--country India|France] [--query "data,python"] [--mode sequential|tabs] [--limit 10] [--batch 5] [--france] [--submit] [--headless] [--dry-run]');
    process.exit(0);
  }
  const val = (name, fb = '') => {
    const i = args.indexOf(`--${name}`);
    return i >= 0 && args[i + 1] ? args[i + 1] : fb;
  };
  const res = await runAutoFindAndApply({
    hours: Number(val('hours', '24')),
    country: val('country'),
    query: val('query'),
    mode: val('mode', 'sequential'),
    limit: Number(val('limit', '10')),
    batchSize: Number(val('batch', '5')),
    franceOnly: args.includes('--france'),
    submit: args.includes('--submit'),
    visible: !args.includes('--headless'),
    dryRun: args.includes('--dry-run'),
  });
  console.log(JSON.stringify(res, null, 2));
}

#!/usr/bin/env node
/**
 * universal_autoapply_france.mjs — France-only variant of universal_autoapply.mjs
 * for Ashby, Greenhouse, Lever, Workable, and SmartRecruiters postings in France.
 */

import { isMainModule } from './lib/is-main-module.mjs';
import { runUniversalApply } from './universal_autoapply.mjs';

export function isFranceJob(job = {}) {
  const hay = `${job.location || ''} ${job.title || ''} ${job.description || ''}`.toLowerCase();
  return /\b(france|paris|lyon|marseille|toulouse|nice|nantes|bordeaux|lille|sophia antipolis|ile-de-france|î-de-france|station f)\b/i.test(hay);
}

export async function runUniversalApplyFrance(options = {}) {
  if (options.job && !isFranceJob(options.job)) {
    return {
      ok: false,
      skipped: true,
      reason: `Skipped non-France job: ${options.job.title || ''} (${options.job.location || 'unknown location'})`,
    };
  }
  return runUniversalApply({ ...options, franceOnly: true });
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.length === 0 || args.includes('--help') || args.includes('-h')) {
    console.log('Usage: node universal_autoapply_france.mjs <url> [--company <name>] [--title <role>] [--headless] [--no-cdp] [--submit] [--skip-dedup]');
    process.exit(0);
  }
  const url = args.find((a) => /^https?:\/\//i.test(a));
  const val = (name, fb = '') => {
    const i = args.indexOf(`--${name}`);
    return i >= 0 && args[i + 1] ? args[i + 1] : fb;
  };
  const res = await runUniversalApplyFrance({
    url,
    company: val('company'),
    title: val('title'),
    visible: !args.includes('--headless'),
    useCdp: !args.includes('--no-cdp'),
    submit: args.includes('--submit'),
    skipDedup: args.includes('--skip-dedup'),
  });
  console.log(JSON.stringify(res, null, 2));
}

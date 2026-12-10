#!/usr/bin/env node
/**
 * universal_autoapply.mjs — Fills application forms on Ashby, Greenhouse,
 * Lever, Workable, and SmartRecruiters.
 */

import { isDuplicateJob, recordApplication } from './dedup_engine.mjs';
import {
  bringPageToFront,
  detectAtsFromUrl,
  fillFormFields,
  findSubmitButton,
  navigateToApplicationForm,
  openApplyBrowser,
  SUPPORTED_ATS,
  waitForUnansweredAndFillNA,
} from './lib/ats-form-filler.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { loadCandidateProfile, loadDotenv } from './lib/profile-loader.mjs';

export async function runUniversalApply({
  url,
  company = '',
  title = '',
  franceOnly = false,
  visible = true,
  useCdp = true,
  submit = false,
  skipDedup = false,
  keepOpen = false,
  allowGeneric = false,
  waitSeconds = 30,
  naFallback = true,
} = {}) {
  await loadDotenv();
  if (!url) throw new Error('url is required');

  const ats = detectAtsFromUrl(url);
  if (!allowGeneric && !SUPPORTED_ATS.has(ats)) {
    return { ok: false, skipped: true, reason: `Unsupported ATS for universal_autoapply (${ats}): ${url}` };
  }

  if (!skipDedup) {
    const dup = isDuplicateJob({ url, company, title });
    if (dup.duplicate) {
      return { ok: false, skipped: true, duplicate: true, reason: `Duplicate job skipped (${dup.matchedKey})` };
    }
  }

  const profile = loadCandidateProfile();
  const session = await openApplyBrowser({ visible, useCdp });
  const page = await session.context.newPage();
  await bringPageToFront(page);

  try {
    await navigateToApplicationForm(page, url, ats);
    await bringPageToFront(page);
    const result = await fillFormFields(page, profile, { ats, franceOnly });

    let fallback = { userFilled: [], naFilled: [], remaining: result.unanswered };
    if (result.unanswered.length > 0 && naFallback) {
      fallback = await waitForUnansweredAndFillNA(page, result.unanswered, {
        ats,
        waitSeconds,
        fallbackText: 'N/A',
        profile,
      });
    }

    let submitted = false;
    if (submit && fallback.remaining.length === 0 && result.skipped.length === 0) {
      const btn = await findSubmitButton(page);
      if (btn) {
        await btn.click();
        await page.waitForTimeout(2500);
        submitted = true;
        recordApplication({ url, company, title, ats }, { status: 'applied', source: franceOnly ? 'universal_autoapply_france' : 'universal_autoapply' });
      }
    }

    return {
      ok: true,
      ats,
      franceOnly,
      url: result.url,
      filledCount: result.filled.length,
      filled: result.filled,
      userFilledCount: fallback.userFilled.length,
      userFilled: fallback.userFilled,
      naFilledCount: fallback.naFilled.length,
      naFilled: fallback.naFilled,
      unanswered: fallback.remaining.map((f) => ({ label: f.label, type: f.type, required: f.required })),
      skipped: result.skipped.map((s) => ({ label: s.field.label, reason: s.reason })),
      submitted,
    };
  } finally {
    if (!keepOpen && !session.isCdp) {
      await session.close();
    }
  }
}

function printHelp() {
  console.log(`Usage:
  node universal_autoapply.mjs <url> [--company <name>] [--title <role>] [--france] [--headless] [--no-cdp] [--submit] [--skip-dedup] [--keep-open] [--allow-generic] [--wait-seconds 30] [--no-na-fallback]`);
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.length === 0 || args.includes('--help') || args.includes('-h')) {
    printHelp();
    process.exit(0);
  }
  const url = args.find((a) => /^https?:\/\//i.test(a));
  const val = (name, fb = '') => {
    const i = args.indexOf(`--${name}`);
    return i >= 0 && args[i + 1] ? args[i + 1] : fb;
  };
  const res = await runUniversalApply({
    url,
    company: val('company'),
    title: val('title'),
    franceOnly: args.includes('--france'),
    visible: !args.includes('--headless'),
    useCdp: !args.includes('--no-cdp'),
    submit: args.includes('--submit'),
    skipDedup: args.includes('--skip-dedup'),
    keepOpen: args.includes('--keep-open'),
    allowGeneric: args.includes('--allow-generic'),
    waitSeconds: Number(val('wait-seconds', '30')),
    naFallback: !args.includes('--no-na-fallback'),
  });
  console.log(JSON.stringify(res, null, 2));
}

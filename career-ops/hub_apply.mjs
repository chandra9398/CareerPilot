#!/usr/bin/env node
/**
 * hub_apply.mjs — Interactive form assistant:
 *   1. Opens the application form in a visible browser and fills known fields.
 *   2. Asks the user in the terminal for any unanswered required/custom fields.
 *   3. Asks for explicit confirmation before clicking Submit.
 *   4. After submit, checks for validation/form errors, lets the user fix them,
 *      and resubmits.
 */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';
import readline from 'node:readline/promises';
import { stdin as input, stdout as output } from 'node:process';
import { isDuplicateJob, recordApplication } from './dedup_engine.mjs';
import {
  applyValueToField,
  detectAtsFromUrl,
  detectFormErrors,
  fillFormFields,
  findSubmitButton,
  inspectFormFields,
  navigateToApplicationForm,
  openApplyBrowser,
} from './lib/ats-form-filler.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { loadCandidateProfile, loadDotenv } from './lib/profile-loader.mjs';

function saveCustomAnswer(applyConfigPath, question, answer) {
  if (!question || !answer) return;
  let cfg = {};
  if (existsSync(applyConfigPath)) {
    try {
      cfg = JSON.parse(readFileSync(applyConfigPath, 'utf-8'));
    } catch {
      cfg = {};
    }
  }
  cfg.customAnswers = cfg.customAnswers && typeof cfg.customAnswers === 'object' ? cfg.customAnswers : {};
  cfg.customAnswers[question] = answer;
  mkdirSync(dirname(applyConfigPath), { recursive: true });
  writeFileSync(applyConfigPath, JSON.stringify(cfg, null, 2) + '\n', 'utf-8');
}

export async function runHubApply({
  url,
  company = '',
  title = '',
  franceOnly = false,
  skipDedup = false,
} = {}) {
  await loadDotenv();
  if (!url) throw new Error('url is required');

  if (!skipDedup) {
    const dup = isDuplicateJob({ url, company, title });
    if (dup.duplicate) {
      console.log(`⚠️  Skipping duplicate job (${dup.matchedKey}). Use --skip-dedup to override.`);
      return { ok: false, skipped: true, duplicate: true };
    }
  }

  const profile = loadCandidateProfile();
  const ats = detectAtsFromUrl(url);
  const session = await openApplyBrowser({ visible: true, useCdp: true });
  const page = await session.context.newPage();
  const rl = readline.createInterface({ input, output });

  try {
    await navigateToApplicationForm(page, url, ats);
    const initial = await fillFormFields(page, profile, { ats, franceOnly });
    console.log(`\n✅ Auto-filled ${initial.filled.length} field(s) on ${ats} (${initial.url})`);

    for (const s of initial.skipped) {
      console.log(`⏭️  Skipped [${s.field.label}]: ${s.reason}`);
    }

    for (const field of initial.unanswered) {
      const optsHint = field.options?.length
        ? ` [options: ${field.options.slice(0, 8).map((o) => o.text).join(' | ')}]`
        : '';
      const ans = (await rl.question(`❓ ${field.label}${field.required ? ' *' : ''}${optsHint}: `)).trim();
      if (!ans) continue;
      await applyValueToField(page, field, ans, ats).catch((err) => {
        console.warn(`   Could not fill "${field.label}": ${err.message}`);
      });
      saveCustomAnswer(profile.applyConfigPath, field.label, ans);
    }

    while (true) {
      const confirm = (await rl.question('\n🚀 Review the browser form. Submit now? (y/n/r=rescan): ')).trim().toLowerCase();
      if (confirm === 'r') {
        const snap = await inspectFormFields(page);
        const emptyReq = snap.fields.filter((f) => f.required && !f.currentValue);
        console.log(`Found ${emptyReq.length} empty required field(s).`);
        for (const field of emptyReq) {
          const ans = (await rl.question(`❓ Fix [${field.label}]: `)).trim();
          if (ans) await applyValueToField(page, field, ans, ats).catch(() => {});
        }
        continue;
      }
      if (confirm !== 'y' && confirm !== 'yes') {
        console.log('⏹️  Stopped before submit. Browser stays open if using CDP.');
        return { ok: true, submitted: false };
      }

      const submitBtn = await findSubmitButton(page);
      if (!submitBtn) {
        console.log('⚠️  Could not find Submit button automatically. Please click Submit in the browser.');
        const done = (await rl.question('Did you submit manually? (y/n): ')).trim().toLowerCase();
        if (done === 'y' || done === 'yes') {
          recordApplication({ url, company, title, ats }, { status: 'applied', source: 'hub_apply' });
          return { ok: true, submitted: true };
        }
        return { ok: true, submitted: false };
      }

      await submitBtn.click();
      await page.waitForTimeout(2500);

      const errors = await detectFormErrors(page);
      if (errors.length === 0) {
        console.log('✅ No validation errors detected after submit!');
        recordApplication({ url, company, title, ats }, { status: 'applied', source: 'hub_apply' });
        return { ok: true, submitted: true };
      }

      console.log('\n⚠️  Validation errors detected after submit:');
      for (const e of errors) console.log(`   - ${e}`);

      const fixMore = (await rl.question('Fix empty/errored fields here and retry submit? (y/n): ')).trim().toLowerCase();
      if (fixMore !== 'y' && fixMore !== 'yes') {
        return { ok: false, submitted: false, errors };
      }

      const snap = await inspectFormFields(page);
      for (const field of snap.fields.filter((f) => f.required && !f.currentValue)) {
        const ans = (await rl.question(`❓ ${field.label}: `)).trim();
        if (ans) await applyValueToField(page, field, ans, ats).catch(() => {});
      }
    }
  } finally {
    rl.close();
    if (!session.isCdp) {
      await session.close();
    }
  }
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.length === 0 || args.includes('--help') || args.includes('-h')) {
    console.log('Usage: node hub_apply.mjs <url> [--company <name>] [--title <role>] [--france] [--skip-dedup]');
    process.exit(0);
  }
  const url = args.find((a) => /^https?:\/\//i.test(a));
  const val = (name, fb = '') => {
    const i = args.indexOf(`--${name}`);
    return i >= 0 && args[i + 1] ? args[i + 1] : fb;
  };
  await runHubApply({
    url,
    company: val('company'),
    title: val('title'),
    franceOnly: args.includes('--france'),
    skipDedup: args.includes('--skip-dedup'),
  });
}

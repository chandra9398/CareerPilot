#!/usr/bin/env node
/**
 * inspect_form.mjs — Debug utility that opens a job/application URL and prints
 * all detected form fields, types, select options, and buttons.
 */

import { detectAtsFromUrl, inspectFormFields, navigateToApplicationForm, openApplyBrowser } from './lib/ats-form-filler.mjs';
import { isMainModule } from './lib/is-main-module.mjs';

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  const url = args.find((a) => /^https?:\/\//i.test(a));
  if (!url || args.includes('--help') || args.includes('-h')) {
    console.log('Usage: node inspect_form.mjs <url> [--visible]');
    process.exit(0);
  }
  const ats = detectAtsFromUrl(url);
  const session = await openApplyBrowser({ visible: args.includes('--visible'), useCdp: args.includes('--visible') });
  try {
    const page = await session.context.newPage();
    await navigateToApplicationForm(page, url, ats);
    const info = await inspectFormFields(page);
    console.log(JSON.stringify({ ats, ...info }, null, 2));
  } finally {
    await session.close();
  }
}

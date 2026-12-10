#!/usr/bin/env node
/**
 * inspect_ats_links.mjs — Debug utility that loads a careers or job page and
 * lists detected ATS links (Ashby, Greenhouse, Lever, Workable, SmartRecruiters, Workday).
 */

import { detectAtsFromUrl, openApplyBrowser } from './lib/ats-form-filler.mjs';
import { isMainModule } from './lib/is-main-module.mjs';

const ATS_LINK_RE = /ashbyhq\.com|greenhouse\.io|lever\.co|workable\.com|smartrecruiters\.com|myworkday(jobs|site)\.com/i;

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  const url = args.find((a) => /^https?:\/\//i.test(a));
  if (!url || args.includes('--help') || args.includes('-h')) {
    console.log('Usage: node inspect_ats_links.mjs <url>');
    process.exit(0);
  }
  const session = await openApplyBrowser({ visible: false, useCdp: false });
  try {
    const page = await session.context.newPage();
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45_000 });
    await page.waitForTimeout(1000);
    const links = await page.evaluate(() => Array.from(document.querySelectorAll('a[href]')).map((a) => ({
      text: (a.innerText || '').trim().slice(0, 80),
      href: a.href,
    })));
    const atsLinks = links
      .filter((l) => ATS_LINK_RE.test(l.href))
      .map((l) => ({ ...l, ats: detectAtsFromUrl(l.href) }));
    console.log(JSON.stringify({ pageAts: detectAtsFromUrl(url), totalLinks: links.length, atsLinks }, null, 2));
  } finally {
    await session.close();
  }
}

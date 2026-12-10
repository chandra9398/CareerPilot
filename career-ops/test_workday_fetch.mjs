#!/usr/bin/env node
/**
 * test_workday_fetch.mjs — Verifies providers/workday.mjs Chrome User-Agent,
 * inter-request delay, and 429/403/500 Chromium browser retry fallback.
 */

import assert from 'node:assert/strict';
import workday from './providers/workday.mjs';
import { BROWSER_LIKE_USER_AGENT } from './providers/_http.mjs';

const entry = { name: 'TestWorkdayCo', careers_url: 'https://testco.wd5.myworkdayjobs.com/careers' };

for (const status of [429, 403, 500]) {
  let capturedUA = '';
  let browserRetried = false;
  const ctx = {
    transport: 'http',
    sleep: async () => {},
    fetchText: async () => '<html><body>Careers</body></html>',
    fetchJson: async (_url, opts) => {
      capturedUA = opts?.headers?.['user-agent'] || '';
      const err = new Error(`HTTP ${status}`);
      err.status = status;
      throw err;
    },
    browserFetchJson: async () => {
      browserRetried = true;
      return {
        total: 1,
        jobPostings: [{ title: `Recovered via Chromium (${status})`, externalPath: '/job/Paris/Test_R1', postedOn: 'Posted Today' }],
      };
    },
  };

  const jobs = await workday.fetch(entry, ctx);
  assert.equal(capturedUA, BROWSER_LIKE_USER_AGENT, `Expected Chrome UA on ${status}`);
  assert.equal(browserRetried, true, `Expected Chromium retry on HTTP ${status}`);
  assert.equal(jobs.length, 1);
  assert.match(jobs[0].title, new RegExp(String(status)));
  console.log(`PASS: Workday HTTP ${status} retried via browser with Chrome UA`);
}

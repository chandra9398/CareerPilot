#!/usr/bin/env node
/**
 * test_dedup_and_apply.mjs — Smoke tests dedup_engine.mjs, local/apply-queue.mjs,
 * ATS URL detection, and France job filtering in an isolated temp directory.
 */

import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { filterNewJobs, isDuplicateJob, loadDedupIndex, recordApplication } from './dedup_engine.mjs';
import { detectAtsFromUrl } from './lib/ats-form-filler.mjs';
import { enqueueJobs, getPendingBatch, markQueueItem } from './local/apply-queue.mjs';
import { isFranceJob } from './universal_autoapply_france.mjs';

const tmp = mkdtempSync(join(tmpdir(), 'co-dedup-test-'));
try {
  const job = { url: 'https://jobs.ashbyhq.com/acme/123?utm_source=test', company: 'Acme', title: 'Data Engineer' };
  recordApplication(job, { dataRoot: tmp, status: 'applied' });
  const idx = loadDedupIndex({ dataRoot: tmp, includeTracker: false, includeAihawk: false });
  const check = isDuplicateJob({ url: 'https://jobs.ashbyhq.com/acme/123', company: 'Acme', title: 'Data Engineer' }, idx);
  assert.equal(check.duplicate, true);

  const filtered = filterNewJobs([
    job,
    { url: 'https://boards.greenhouse.io/beta/jobs/456', company: 'Beta', title: 'Python Developer' },
  ], { index: idx });
  assert.equal(filtered.fresh.length, 1);
  assert.equal(filtered.duplicates.length, 1);

  const queuePath = join(tmp, 'queue.json');
  const enq = enqueueJobs(filtered.fresh, { queuePath, deduplicate: false });
  assert.equal(enq.added, 1);
  assert.equal(getPendingBatch(5, queuePath).length, 1);
  markQueueItem('https://boards.greenhouse.io/beta/jobs/456', 'applied', 'done', queuePath);
  assert.equal(getPendingBatch(5, queuePath).length, 0);

  assert.equal(detectAtsFromUrl('https://jobs.ashbyhq.com/acme/123'), 'ashby');
  assert.equal(detectAtsFromUrl('https://job-boards.greenhouse.io/acme/jobs/1'), 'greenhouse');
  assert.equal(detectAtsFromUrl('https://jobs.lever.co/acme/abc'), 'lever');
  assert.equal(detectAtsFromUrl('https://apply.workable.com/acme/j/123'), 'workable');
  assert.equal(detectAtsFromUrl('https://jobs.smartrecruiters.com/Acme/123'), 'smartrecruiters');

  assert.equal(isFranceJob({ location: 'Paris, France', title: 'Data Engineer' }), true);
  assert.equal(isFranceJob({ location: 'Bangalore, India', title: 'Data Engineer' }), false);

  console.log('PASS: dedup_engine, apply-queue, ATS detection, and France filter verified');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}

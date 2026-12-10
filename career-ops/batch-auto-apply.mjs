#!/usr/bin/env node
/**
 * batch-auto-apply.mjs — Runs auto-apply across queued or fresh jobs either
 * one-at-a-time (sequential) or in batches of browser tabs (tabs).
 */

import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { filterNewJobs } from './dedup_engine.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { getRoots, loadDotenv } from './lib/profile-loader.mjs';
import { enqueueJobs, getPendingBatch, markQueueItem } from './local/apply-queue.mjs';
import { openAndFillTabs } from './local/apply-tabs.mjs';
import { runUniversalApply } from './universal_autoapply.mjs';
import { runUniversalApplyFrance } from './universal_autoapply_france.mjs';

export async function runBatchAutoApply({
  inputFile = '',
  mode = 'sequential',
  batchSize = 5,
  limit = 10,
  franceOnly = false,
  submit = false,
  visible = true,
} = {}) {
  await loadDotenv();
  const { dataRoot } = getRoots();
  const defaultFresh = join(dataRoot, 'data', 'fresh-jobs.json');
  const targetFile = inputFile || (existsSync(defaultFresh) ? defaultFresh : '');

  if (targetFile && existsSync(targetFile)) {
    const parsed = JSON.parse(readFileSync(targetFile, 'utf-8'));
    const rawJobs = Array.isArray(parsed) ? parsed : (Array.isArray(parsed.jobs) ? parsed.jobs : []);
    const { fresh } = filterNewJobs(rawJobs);
    enqueueJobs(fresh);
  }

  if (mode === 'tabs') {
    return openAndFillTabs({ batchSize, franceOnly });
  }

  const pending = getPendingBatch(limit);
  const results = [];
  for (const item of pending) {
    const fn = franceOnly ? runUniversalApplyFrance : runUniversalApply;
    try {
      const res = await fn({
        url: item.url,
        company: item.company,
        title: item.title,
        job: item,
        visible,
        submit,
      });
      if (res.skipped) {
        markQueueItem(item.url, 'skipped', res.reason || '');
      } else {
        markQueueItem(item.url, res.submitted ? 'applied' : 'filled');
      }
      results.push({ url: item.url, ...res });
    } catch (err) {
      markQueueItem(item.url, 'error', err.message);
      results.push({ url: item.url, ok: false, error: err.message });
    }
  }
  return { mode, processed: results.length, results };
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.includes('--help') || args.includes('-h')) {
    console.log('Usage: node batch-auto-apply.mjs [--file path.json] [--mode sequential|tabs] [--batch 5] [--limit 10] [--france] [--submit] [--headless]');
    process.exit(0);
  }
  const val = (name, fb = '') => {
    const i = args.indexOf(`--${name}`);
    return i >= 0 && args[i + 1] ? args[i + 1] : fb;
  };
  const res = await runBatchAutoApply({
    inputFile: val('file'),
    mode: val('mode', 'sequential'),
    batchSize: Number(val('batch', '5')),
    limit: Number(val('limit', '10')),
    franceOnly: args.includes('--france'),
    submit: args.includes('--submit'),
    visible: !args.includes('--headless'),
  });
  console.log(JSON.stringify(res, null, 2));
}

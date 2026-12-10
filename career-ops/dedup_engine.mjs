#!/usr/bin/env node
/**
 * dedup_engine.mjs — Prevents applying to the same job twice across
 * career-ops (data/applied-dedup.json, data/applications.md) and AIHawk (~/.aihawk/data/jobs.db).
 */

import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { isMainModule } from './lib/is-main-module.mjs';
import { getAihawkDbPath, getRoots } from './lib/profile-loader.mjs';
import { renameSyncWithRetry } from './lib/rename-retry.mjs';
import { workdayDedupKey } from './providers/workday.mjs';
import { normalizeCompany } from './tracker-utils.mjs';
import { canonicalJobKey, normalizeUrl } from './url-key.mjs';

const APPLIED_STATUSES = new Set(['applied', 'submitted', 'sent', 'interview', 'interviewing', 'offer', 'rejected']);

export function normalizeRoleKey(title) {
  return String(title || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

export function jobDedupKeys(job = {}) {
  const keys = [];
  const rawUrl = job.apply_url || job.applyUrl || job.url || '';
  if (rawUrl) {
    const canon = canonicalJobKey(rawUrl);
    if (canon) keys.push(`url:${canon}`);
    const norm = normalizeUrl(rawUrl);
    if (norm && norm !== canon) keys.push(`norm:${norm}`);
    const wdKey = workdayDedupKey({ url: rawUrl });
    if (wdKey) keys.push(wdKey);
  }
  const comp = normalizeCompany(job.company || '');
  const role = normalizeRoleKey(job.title || job.role || '');
  if (comp && role) keys.push(`company_role:${comp}::${role}`);
  const reqId = String(job.requisitionId || job.reqId || '').trim().toLowerCase();
  if (comp && reqId) keys.push(`req:${comp}::${reqId}`);
  return [...new Set(keys)];
}

export function getDedupStorePath(dataRoot = getRoots().dataRoot) {
  return join(dataRoot, 'data', 'applied-dedup.json');
}

function readDedupStore(storePath) {
  if (!existsSync(storePath)) return { version: 1, entries: {}, keys: {} };
  try {
    const parsed = JSON.parse(readFileSync(storePath, 'utf-8').replace(/^\uFEFF/, ''));
    return {
      version: parsed.version || 1,
      entries: parsed.entries && typeof parsed.entries === 'object' ? parsed.entries : {},
      keys: parsed.keys && typeof parsed.keys === 'object' ? parsed.keys : {},
    };
  } catch {
    return { version: 1, entries: {}, keys: {} };
  }
}

function writeDedupStore(storePath, store) {
  mkdirSync(dirname(storePath), { recursive: true });
  const tmp = `${storePath}.tmp.${process.pid}`;
  writeFileSync(tmp, JSON.stringify(store, null, 2) + '\n', 'utf-8');
  renameSyncWithRetry(tmp, storePath);
}

export function readTrackerAppliedJobs(dataRoot = getRoots().dataRoot) {
  const trackerPath = join(dataRoot, 'data', 'applications.md');
  if (!existsSync(trackerPath)) return [];
  const lines = readFileSync(trackerPath, 'utf-8').split(/\r?\n/);
  const rows = [];
  for (const line of lines) {
    if (!line.startsWith('|') || line.startsWith('| #') || line.startsWith('|---')) continue;
    const cells = line.split('|').slice(1, -1).map((c) => c.trim());
    if (cells.length < 6) continue;
    const company = cells[2] || '';
    const title = cells[3] || '';
    const status = (cells[5] || '').toLowerCase();
    const notes = cells[8] || '';
    const urlMatch = (line.match(/https?:\/\/[^\s|)]+/i) || [])[0] || '';
    if (company && title && (APPLIED_STATUSES.has(status) || status === 'evaluated')) {
      rows.push({
        company,
        title,
        status,
        url: urlMatch,
        notes,
        source: 'applications.md',
        onlySkipIfApplied: !APPLIED_STATUSES.has(status),
      });
    }
  }
  return rows;
}

export function readAihawkAppliedJobs(dbPath = getAihawkDbPath()) {
  if (!existsSync(dbPath)) return [];
  try {
    const script = [
      'import json, sqlite3, sys',
      'conn = sqlite3.connect(sys.argv[1])',
      'cur = conn.execute("SELECT id, company, title, url, apply_url, status, updated FROM jobs")',
      'cols = [d[0] for d in cur.description]',
      'print(json.dumps([dict(zip(cols, r)) for r in cur.fetchall()]))',
    ].join('; ');
    const out = execFileSync('python', ['-c', script, dbPath], {
      encoding: 'utf-8',
      stdio: ['ignore', 'pipe', 'ignore'],
      timeout: 5000,
    });
    const rows = JSON.parse(out || '[]');
    return rows.filter((r) => APPLIED_STATUSES.has(String(r.status || '').toLowerCase()));
  } catch {
    return [];
  }
}

export function loadDedupIndex({ dataRoot = getRoots().dataRoot, includeTracker = true, includeAihawk = true } = {}) {
  const storePath = getDedupStorePath(dataRoot);
  const store = readDedupStore(storePath);
  const keyMap = new Map(Object.entries(store.keys));

  if (includeTracker) {
    for (const row of readTrackerAppliedJobs(dataRoot)) {
      if (row.onlySkipIfApplied) continue;
      for (const k of jobDedupKeys(row)) {
        if (!keyMap.has(k)) keyMap.set(k, { ...row, key: k });
      }
    }
  }

  if (includeAihawk) {
    for (const row of readAihawkAppliedJobs()) {
      for (const k of jobDedupKeys(row)) {
        if (!keyMap.has(k)) keyMap.set(k, { ...row, source: 'aihawk', key: k });
      }
    }
  }

  return { storePath, store, keyMap };
}

export function isDuplicateJob(job, index = loadDedupIndex()) {
  const keys = jobDedupKeys(job);
  for (const k of keys) {
    if (index.keyMap.has(k)) {
      return {
        duplicate: true,
        matchedKey: k,
        match: index.keyMap.get(k),
      };
    }
  }
  return { duplicate: false, keys };
}

export function filterNewJobs(jobs, options = {}) {
  const index = options.index || loadDedupIndex(options);
  const seenInBatch = new Set();
  const fresh = [];
  const duplicates = [];

  for (const job of jobs) {
    const check = isDuplicateJob(job, index);
    if (check.duplicate) {
      duplicates.push({ job, reason: `already recorded (${check.matchedKey})`, match: check.match });
      continue;
    }
    const batchDupKey = check.keys.find((k) => seenInBatch.has(k));
    if (batchDupKey) {
      duplicates.push({ job, reason: `duplicate in batch (${batchDupKey})` });
      continue;
    }
    for (const k of check.keys) seenInBatch.add(k);
    fresh.push(job);
  }

  return { fresh, duplicates };
}

export function recordApplication(job, { dataRoot = getRoots().dataRoot, status = 'applied', source = 'auto-apply' } = {}) {
  const storePath = getDedupStorePath(dataRoot);
  const store = readDedupStore(storePath);
  const keys = jobDedupKeys(job);
  const primaryKey = keys[0] || `manual:${Date.now()}`;
  const entry = {
    url: job.apply_url || job.applyUrl || job.url || '',
    company: job.company || '',
    title: job.title || job.role || '',
    requisitionId: job.requisitionId || job.reqId || '',
    status,
    source,
    ats: job.ats || job.provider || '',
    recordedAt: new Date().toISOString(),
  };

  store.entries[primaryKey] = entry;
  for (const k of keys) {
    store.keys[k] = {
      primaryKey,
      company: entry.company,
      title: entry.title,
      url: entry.url,
      status,
      recordedAt: entry.recordedAt,
    };
  }
  writeDedupStore(storePath, store);
  return { primaryKey, keys, entry };
}

export function syncDedupStore({ dataRoot = getRoots().dataRoot } = {}) {
  const storePath = getDedupStorePath(dataRoot);
  const store = readDedupStore(storePath);
  let added = 0;

  const ingest = (row, source) => {
    const keys = jobDedupKeys(row);
    if (keys.length === 0) return;
    if (keys.some((k) => store.keys[k])) return;
    const primaryKey = keys[0];
    const recordedAt = row.updated || new Date().toISOString();
    store.entries[primaryKey] = {
      url: row.apply_url || row.url || '',
      company: row.company || '',
      title: row.title || '',
      status: row.status || 'applied',
      source,
      recordedAt,
    };
    for (const k of keys) {
      store.keys[k] = { primaryKey, company: row.company || '', title: row.title || '', url: row.url || '', status: row.status || 'applied', recordedAt };
    }
    added++;
  };

  for (const row of readTrackerAppliedJobs(dataRoot)) {
    if (!row.onlySkipIfApplied) ingest(row, 'applications.md');
  }
  for (const row of readAihawkAppliedJobs()) {
    ingest(row, 'aihawk');
  }

  writeDedupStore(storePath, store);
  return { added, totalEntries: Object.keys(store.entries).length, totalKeys: Object.keys(store.keys).length };
}

function printHelp() {
  console.log(`Usage:
  node dedup_engine.mjs check <url> [--company <name>] [--title <role>]
  node dedup_engine.mjs record <url> --company <name> --title <role> [--status applied]
  node dedup_engine.mjs sync
  node dedup_engine.mjs stats`);
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  const cmd = args[0];
  if (!cmd || cmd === '--help' || cmd === '-h') {
    printHelp();
    process.exit(0);
  }
  const flag = (name) => {
    const idx = args.indexOf(`--${name}`);
    return idx >= 0 && args[idx + 1] ? args[idx + 1] : '';
  };

  if (cmd === 'check') {
    const url = args[1] && !args[1].startsWith('--') ? args[1] : flag('url');
    const result = isDuplicateJob({ url, company: flag('company'), title: flag('title') });
    console.log(JSON.stringify(result, null, 2));
    process.exit(result.duplicate ? 2 : 0);
  } else if (cmd === 'record') {
    const url = args[1] && !args[1].startsWith('--') ? args[1] : flag('url');
    const res = recordApplication(
      { url, company: flag('company'), title: flag('title') },
      { status: flag('status') || 'applied' },
    );
    console.log(JSON.stringify(res, null, 2));
  } else if (cmd === 'sync') {
    console.log(JSON.stringify(syncDedupStore(), null, 2));
  } else if (cmd === 'stats') {
    const idx = loadDedupIndex();
    console.log(JSON.stringify({
      storePath: idx.storePath,
      storedEntries: Object.keys(idx.store.entries).length,
      indexedKeys: idx.keyMap.size,
    }, null, 2));
  } else {
    printHelp();
    process.exit(1);
  }
}

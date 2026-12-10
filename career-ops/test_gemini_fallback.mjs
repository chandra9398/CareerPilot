#!/usr/bin/env node
/**
 * test_gemini_fallback.mjs — Verifies gemini-eval.mjs defaults to gemini-3.7-flash
 * and falls back to gemini-flash-latest and then gemini-3.5-flash on 503/429.
 */

import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = dirname(fileURLToPath(import.meta.url));
const dir = mkdtempSync(join(tmpdir(), 'co-gemini-fallback-'));

try {
  mkdirSync(join(dir, 'config'), { recursive: true });
  mkdirSync(join(dir, 'modes'), { recursive: true });
  writeFileSync(join(dir, 'cv.md'), '# Test Candidate\n\n## Experience\n');
  writeFileSync(join(dir, 'config', 'profile.yml'), 'candidate:\n  full_name: Test Candidate\n');
  writeFileSync(join(dir, 'modes', '_profile.md'), '# Profile\n');

  const reply = [
    '## A) Role Summary\nOK',
    '## B) Match with CV\nOK',
    '## C) Level and Strategy\nOK',
    '## D) Comp and Demand\nOK',
    '## E) Customization Plan\nOK',
    '## F) Interview Plan\nOK',
    '## G) Posting Legitimacy\nOK',
    '---SCORE_SUMMARY---',
    'COMPANY: Acme',
    'ROLE: Data Engineer',
    'SCORE: 4.0/5',
    'ARCHETYPE: Data Engineer',
    'LEGITIMACY: High Confidence',
    '---END_SUMMARY---',
  ].join('\n');

  const hook = join(dir, 'hook.mjs');
  writeFileSync(hook, `
const calls = [];
globalThis.fetch = async (url) => {
  const s = String(url);
  if (s.includes(':countTokens')) return Response.json({ totalTokens: 10 });
  calls.push(s);
  if (s.includes('gemini-3.7-flash')) {
    return new Response(JSON.stringify({ error: { code: 503, message: 'Model overloaded', status: 'UNAVAILABLE' } }), { status: 503 });
  }
  if (s.includes('gemini-flash-latest')) {
    return new Response(JSON.stringify({ error: { code: 429, message: 'Quota exceeded', status: 'RESOURCE_EXHAUSTED' } }), { status: 429 });
  }
  if (s.includes('gemini-3.5-flash')) {
    return Response.json({
      candidates: [{ index: 0, finishReason: 'STOP', content: { role: 'model', parts: [{ text: process.env.MODEL_REPLY }] } }],
      usageMetadata: { promptTokenCount: 100, candidatesTokenCount: 200, totalTokenCount: 300 },
    });
  }
  return new Response('unexpected model', { status: 400 });
};
process.on('beforeExit', () => {
  console.log('MODEL_CALLS=' + JSON.stringify(calls));
});
`);

  const res = spawnSync(process.execPath, [
    '--import',
    pathToFileURL(hook).href,
    join(ROOT, 'gemini-eval.mjs'),
    '--no-save',
    'Data Engineer at Acme',
  ], {
    cwd: dir,
    encoding: 'utf-8',
    timeout: 60_000,
    env: {
      PATH: process.env.PATH,
      HOME: dir,
      CAREER_OPS_ROOT: dir,
      GEMINI_API_KEY: 'test-key-not-real',
      DOTENV_CONFIG_QUIET: 'true',
      MODEL_REPLY: reply,
    },
  });

  assert.equal(res.status, 0, res.stderr || res.stdout);
  assert.match(res.stdout, /Calling Gemini \(gemini-3\.7-flash\)/);
  assert.match(res.stderr, /falling back to gemini-flash-latest/);
  assert.match(res.stderr, /falling back to gemini-3\.5-flash/);
  assert.match(res.stdout, /gemini-3\.5-flash/);
  console.log('PASS: gemini-eval.mjs fallback chain (gemini-3.7-flash -> gemini-flash-latest -> gemini-3.5-flash) verified');
} finally {
  rmSync(dir, { recursive: true, force: true, maxRetries: 5 });
}

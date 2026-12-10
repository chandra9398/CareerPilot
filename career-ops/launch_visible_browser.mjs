#!/usr/bin/env node
/**
 * launch_visible_browser.mjs — Opens a visible Chrome/Chromium window with a
 * persistent local profile and remote debugging port so interactive apply
 * scripts can attach to it via CDP.
 */

import { existsSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { chromium } from 'playwright';
import { browserLaunchOptions } from './lib/browser-launch.mjs';
import { isMainModule } from './lib/is-main-module.mjs';
import { getRoots } from './lib/profile-loader.mjs';

export function getCdpStatePath(dataRoot = getRoots().dataRoot) {
  return join(dataRoot, 'local', 'browser-cdp.json');
}

export async function launchVisibleBrowser({ port = 9222, url = 'about:blank' } = {}) {
  const { dataRoot } = getRoots();
  const profileDir = join(dataRoot, 'local', 'chrome-profile');
  const cdpStatePath = getCdpStatePath(dataRoot);
  mkdirSync(profileDir, { recursive: true });

  const baseOpts = browserLaunchOptions({
    headless: false,
    args: [
      `--remote-debugging-port=${port}`,
      '--start-maximized',
    ],
  });

  const context = await chromium.launchPersistentContext(profileDir, {
    ...baseOpts,
    viewport: null,
  });

  const page = context.pages()[0] || (await context.newPage());
  if (url && url !== 'about:blank') {
    await page.goto(url, { waitUntil: 'domcontentloaded' }).catch(() => {});
  }

  const cdpUrl = `http://127.0.0.1:${port}`;
  writeFileSync(cdpStatePath, JSON.stringify({
    cdpUrl,
    port,
    profileDir,
    pid: process.pid,
    startedAt: new Date().toISOString(),
  }, null, 2) + '\n', 'utf-8');

  const cleanup = () => {
    try {
      if (existsSync(cdpStatePath)) rmSync(cdpStatePath, { force: true });
    } catch {
      // ignore
    }
  };

  return { context, page, cdpUrl, cdpStatePath, cleanup };
}

if (isMainModule(import.meta.url)) {
  const args = process.argv.slice(2);
  if (args.includes('--help') || args.includes('-h')) {
    console.log('Usage: node launch_visible_browser.mjs [--port 9222] [--url https://example.com]');
    process.exit(0);
  }
  const val = (name, fallback) => {
    const i = args.indexOf(`--${name}`);
    return i >= 0 && args[i + 1] ? args[i + 1] : fallback;
  };
  const port = Number(val('port', '9222'));
  const url = val('url', 'about:blank');

  const session = await launchVisibleBrowser({ port, url });
  console.log(`Visible browser running at ${session.cdpUrl}`);
  console.log(`CDP info written to ${session.cdpStatePath}`);
  console.log('Press Ctrl+C to close the browser.');

  const shutdown = async () => {
    session.cleanup();
    await session.context.close().catch(() => {});
    process.exit(0);
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
  session.context.on('close', () => {
    session.cleanup();
    process.exit(0);
  });
}

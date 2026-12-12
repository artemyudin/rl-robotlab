// Turns the dashboard sign-in on or off by recreating the dashboard
// container. The host agent's AUTH_ENABLED is a different switch. This one
// writes DASHBOARD_AUTH_ENABLED, which docker-compose.yml passes to the
// container as AUTH_ENABLED.

import fs from 'node:fs';
import path from 'node:path';
import { z } from 'zod';
import { REPO_ROOT, run } from '../docker.js';
import { stackCompose } from './services.js';
import { defineTool } from '../util.js';

export const DASHBOARD_AUTH_KEY = 'DASHBOARD_AUTH_ENABLED';

export function writeEnvAssignment(text, key, value) {
  const line = `${key}=${value}`;
  const re = new RegExp(`^\\s*${key}\\s*=.*$`, 'm');
  const src = String(text ?? '');
  if (re.test(src)) return src.replace(re, line);
  const nl = src.includes('\r\n') ? '\r\n' : '\n';
  const sep = src.length === 0 || src.endsWith('\n') ? '' : nl;
  return src + sep + line + nl;
}

export function readDashboardAuthEnabled(envText) {
  const m = String(envText ?? '').match(new RegExp(`^\\s*${DASHBOARD_AUTH_KEY}\\s*=\\s*(\\S*)\\s*$`, 'm'));
  if (!m) return false;
  const flag = m[1].toLowerCase();
  return flag === '1' || flag === 'true' || flag === 'yes' || flag === 'on';
}

function setDashboardAuthFile(root, enabled) {
  const file = path.join(root, '.env');
  const prev = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '';
  const next = writeEnvAssignment(prev, DASHBOARD_AUTH_KEY, enabled ? '1' : '0');
  fs.writeFileSync(file, next);
  return prev;
}

/** Recreate the dashboard so the sign-in page follows DASHBOARD_AUTH_ENABLED. */
export async function applyDashboardAuth(enabled, root = REPO_ROOT) {
  const prev = setDashboardAuthFile(root, enabled);
  try {
    const compose = stackCompose(root);
    await run('docker', [...compose, 'up', '-d', '--no-deps', '--force-recreate', 'dashboard'], { timeoutMs: 180000 });
  } catch (e) {
    try { fs.writeFileSync(path.join(root, '.env'), prev); } catch { /* leave the failed write in place only if revert fails */ }
    throw e;
  }
  return { enabled: Boolean(enabled), dashboard: 'recreated' };
}

export function register(server) {
  defineTool(server, 'set_lab_auth', {
    title: 'Turn dashboard sign-in on or off',
    description: 'Recreates the dashboard container so the lab page shows Sign in (enabled true) or the current '
      + 'single-operator lab (enabled false). For testing the login page. Does not configure the identity provider. '
      + 'The host agent keeps its own AUTH_ENABLED and is not restarted.',
    destructive: true,
    input: {
      enabled: z.boolean().describe('true shows the sign-in page. false turns dashboard auth off.'),
    },
  }, async ({ enabled }) => applyDashboardAuth(enabled));
}

'use strict';

// Build dashboard/app into app/dist when the served bundle is missing.
//
// app/dist is a gitignored Vite output, so a fresh clone (and a fresh
// InstallZero / docker compose up) has nothing for Express to serve at
// /app. `npm start` runs this from prestart so the dashboard container
// produces the bundle itself; a Windows host is not required to have
// Node.js.
//
// The install + Vite build run in a container-local temp directory, not
// in dashboard/app. That tree is a bind mount: on Windows Docker Desktop
// npm's rename of packages onto NTFS can fail with EACCES, and a host
// node_modules tree (if present) is the wrong ABI for the Linux
// container. Dist is copied back onto the bind mount so Express can
// keep serving it from app/dist, including after a later host rebuild.

const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const APP_DIR = path.join(__dirname, 'app');
const DIST_DIR = path.join(APP_DIR, 'dist');
const INDEX = path.join(DIST_DIR, 'index.html');
const COPY_NAMES = [
  'package.json',
  'package-lock.json',
  'tsconfig.json',
  'vite.config.ts',
  'index.html',
  'src',
];

function workRoot() {
  // Compose mounts the trainer's tmpdata volume on /tmp, so prefer the
  // container filesystem at /var/tmp. Windows host `npm start` falls back
  // to the OS temp dir.
  for (const dir of ['/var/tmp', os.tmpdir()]) {
    try {
      fs.accessSync(dir, fs.constants.W_OK);
      return dir;
    } catch (e) { /* try the next candidate */ }
  }
  return os.tmpdir();
}

function run(command, args, cwd) {
  const result = spawnSync(command, args, {
    cwd,
    stdio: 'inherit',
    env: process.env,
    shell: process.platform === 'win32',
  });
  if (result.error) {
    throw result.error;
  }
  if (result.status !== 0) {
    throw new Error(`${command} ${args.join(' ')} failed with exit ${result.status}`);
  }
}

function copyAppSources(workDir) {
  for (const name of COPY_NAMES) {
    const from = path.join(APP_DIR, name);
    if (!fs.existsSync(from)) {
      throw new Error(`dashboard/app is missing ${name}; cannot build the app`);
    }
    fs.cpSync(from, path.join(workDir, name), { recursive: true });
  }
}

function ensureApp() {
  if (fs.existsSync(INDEX)) {
    return;
  }

  console.log('[dashboard] app/dist is missing; building dashboard/app');
  const workDir = fs.mkdtempSync(path.join(workRoot(), 'dashboard-app-'));
  try {
    copyAppSources(workDir);
    // Vite and tsc are devDependencies. --include=dev keeps them even if
    // NODE_ENV=production is set in the environment.
    run('npm', ['ci', '--include=dev'], workDir);
    run('npm', ['run', 'build'], workDir);
    const builtIndex = path.join(workDir, 'dist', 'index.html');
    if (!fs.existsSync(builtIndex)) {
      throw new Error('dashboard/app build finished without dist/index.html');
    }
    fs.rmSync(DIST_DIR, { recursive: true, force: true });
    fs.cpSync(path.join(workDir, 'dist'), DIST_DIR, { recursive: true });
    console.log('[dashboard] wrote dashboard/app/dist');
  } finally {
    fs.rmSync(workDir, { recursive: true, force: true });
  }
}

if (require.main === module) {
  try {
    ensureApp();
  } catch (err) {
    console.error('[dashboard] failed to build dashboard/app:', err && (err.stack || err.message || err));
    process.exit(1);
  }
}

module.exports = { ensureApp, INDEX, DIST_DIR };

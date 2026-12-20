// node --test: ensure-app.js is a start-time script, not compiled by tsc.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const { INDEX, DIST_DIR } = require('../ensure-app');

test('ensure-app leaves an existing app/dist/index.html untouched', () => {
  const existed = fs.existsSync(INDEX);
  const previous = existed ? fs.readFileSync(INDEX) : null;
  fs.mkdirSync(DIST_DIR, { recursive: true });
  const marker = '<!doctype html><title>ensure-app-skip</title>\n';
  fs.writeFileSync(INDEX, marker);
  try {
    const result = spawnSync(process.execPath, [path.join(__dirname, '..', 'ensure-app.js')], {
      encoding: 'utf8',
    });
    assert.equal(result.status, 0, result.stderr || result.stdout);
    assert.equal(fs.readFileSync(INDEX, 'utf8'), marker);
  } finally {
    if (existed) fs.writeFileSync(INDEX, previous);
    else fs.rmSync(DIST_DIR, { recursive: true, force: true });
  }
});

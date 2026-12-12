import assert from 'node:assert/strict';
import { test } from 'node:test';
import { runHostCommand, shell } from '../src/shell.js';
import { previewChange } from '../src/workspace.js';

test('run_command is listed as destructive and always asks', async () => {
  const tools = await shell.listTools();
  assert.equal(tools.length, 1);
  assert.equal(tools[0].name, 'run_command');
  assert.equal(tools[0].annotations.readOnlyHint, false);
  assert.equal(tools[0].annotations.destructiveHint, true);
  assert.equal(tools[0].alwaysAsk, true);
  assert.equal(previewChange('run_command', { command: 'echo hi' }), null);
});

test('runHostCommand runs in the repo and returns stdout', async () => {
  const isWin = process.platform === 'win32';
  const r = await runHostCommand({
    command: isWin ? 'Write-Output "shell-ok"' : 'echo shell-ok',
    timeout_ms: 15_000,
  });
  assert.equal(r.code, 0);
  assert.match(r.stdout, /shell-ok/);
  assert.equal(r.timedOut, false);
});

test('run_command rejects cwd outside the repo and empty commands', async () => {
  assert.equal((await shell.callTool('run_command', { command: '' })).isError, true);
  assert.match((await shell.callTool('run_command', { command: 'echo x', working_directory: '..' })).text, /outside the repo/);
});

test('run_command reports non-zero exit as isError', async () => {
  const isWin = process.platform === 'win32';
  const out = await shell.callTool('run_command', {
    command: isWin ? 'exit 7' : 'exit 7',
    timeout_ms: 15_000,
  });
  assert.equal(out.isError, true);
  assert.match(out.text, /exit 7/);
});

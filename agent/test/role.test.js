import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { test } from 'node:test';
import { pullRequestArgs } from '../src/pull_request.js';
import { roleFromRequest, toolsForRole } from '../src/role.js';


const SECRET = 'test-session-secret';

function sign(payload) {
  const body = Buffer.from(JSON.stringify(payload)).toString('base64url');
  const mac = crypto.createHmac('sha256', SECRET).update(body).digest('base64url');
  return `${body}.${mac}`;
}

const tools = [
  { name: 'edit_file' },
  { name: 'write_file' },
  { name: 'delete_file' },
  { name: 'run_command' },
  { name: 'create_pull_request' },
  { name: 'read_file' },
];

test('a user loses production tools and keeps the pull request tool', () => {
  const left = toolsForRole(tools, 'user').map((t) => t.name);
  assert.deepEqual(left, ['create_pull_request', 'read_file']);
  assert.equal(toolsForRole(tools, 'god').length, tools.length);
  const god = [...tools, { name: 'set_lab_auth' }];
  assert.equal(toolsForRole(god, 'god').some((t) => t.name === 'set_lab_auth'), false);
  assert.equal(toolsForRole(god, 'god', true).some((t) => t.name === 'set_lab_auth'), true);
});

test('auth off is god; auth on fails closed unless the token says god', () => {
  assert.equal(roleFromRequest({ headers: {} }, {}), 'god');
  const on = { AUTH_ENABLED: '1', AUTH_SESSION_SECRET: SECRET };
  assert.equal(roleFromRequest({ headers: {} }, on), 'user');
  assert.equal(roleFromRequest({ headers: { 'x-lab-token': 'nope' } }, on), 'user');
  const exp = Date.now() + 60_000;
  assert.equal(roleFromRequest({ headers: { 'x-lab-token': sign({ role: 'user', exp }) } }, on), 'user');
  assert.equal(roleFromRequest({ headers: { 'x-lab-token': sign({ role: 'god', exp }) } }, on), 'god');
});

test('create_pull_request only targets an existing non-production branch', () => {
  const argv = pullRequestArgs({ title: 'Fix', body: 'why', head: 'feature/auth' });
  assert.deepEqual(argv, ['pr', 'create', '--title', 'Fix', '--body', 'why', '--head', 'feature/auth', '--base', 'main']);
  assert.throws(() => pullRequestArgs({ title: 'Fix', body: 'why', head: 'main' }), /production/);
  assert.throws(() => pullRequestArgs({ title: '  ', body: 'why', head: 'feature/auth' }), /title/);
  assert.throws(() => pullRequestArgs({ title: 'Fix', body: 'why', head: 'feature;rm' }), /branch/);
});

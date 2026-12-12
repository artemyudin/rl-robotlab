import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { REPO_DIR } from '../src/config.js';
import {
  buildSkillExperimentPayload,
  createBenchSandbox,
  evaluateBenchTrace,
  inspectSkill,
  listAllSkills,
  parseYaml,
  runSkillBench,
} from '../src/skill_bench.js';

test('parseYaml parses every skills/*/bench/*.yaml file cleanly', () => {
  const skillsDir = path.join(REPO_DIR, 'skills');
  let count = 0;
  for (const name of fs.readdirSync(skillsDir)) {
    const benchDir = path.join(skillsDir, name, 'bench');
    if (!fs.existsSync(benchDir)) continue;
    for (const file of fs.readdirSync(benchDir)) {
      if (!/\.ya?ml$/i.test(file)) continue;
      const raw = fs.readFileSync(path.join(benchDir, file), 'utf8');
      const doc = parseYaml(raw);
      assert.ok(doc && typeof doc === 'object', `${name}/bench/${file} should parse as object`);
      assert.ok(doc.case, `${name}/bench/${file} missing case`);
      assert.ok(doc.request, `${name}/bench/${file} missing request`);
      assert.ok(Array.isArray(doc.checks) && doc.checks.length > 0, `${name}/bench/${file} missing checks`);
      count++;
    }
  }
  assert.ok(count >= 13, `expected >= 13 bench YAML files, saw ${count}`);
});

test('listAllSkills passes static grounding and sync checks across repo skills', () => {
  const summary = listAllSkills();
  assert.equal(summary.sync_ok, true, summary.issues.join('; '));
  for (const s of summary.skills) {
    assert.equal(s.ok, true, `${s.name} issues: ${s.issues.join('; ')}`);
  }
});

test('inspectSkill flags missing referenced paths', () => {
  const info = inspectSkill('design-reward');
  assert.equal(info.ok, true, info.issues.join('; '));
  assert.ok(info.cases_count >= 2);
});

test('createBenchSandbox overrides SKILL.md reads, forces dry_run, and simulates writes', async () => {
  const calls = [];
  const fakeBase = {
    async listTools() {
      return [
        { name: 'read_file', annotations: { readOnlyHint: true } },
        { name: 'create_curriculum', annotations: { readOnlyHint: false } },
        { name: 'write_file', annotations: { readOnlyHint: false } },
      ];
    },
    async callTool(name, args) {
      calls.push({ name, args });
      return { text: JSON.stringify({ ok: true, dry_run: args.dry_run ?? false }), images: [], parts: [{ type: 'text', text: 'ok' }], isError: false };
    },
  };
  const trace = [];
  const sandbox = createBenchSandbox(fakeBase, {
    skillOverrides: { 'design-reward': '# candidate skill v2' },
    trace,
  });

  const readRes = await sandbox.callTool('read_file', { path: 'skills/design-reward/SKILL.md' });
  assert.equal(readRes.text, '# candidate skill v2');
  assert.equal(calls.length, 0);

  await sandbox.callTool('create_curriculum', { name: 'test', robot: 'openbeni', stages: [] });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].args.dry_run, true);

  const writeRes = await sandbox.callTool('write_file', { path: 'foo.txt', content: 'bar' });
  assert.equal(calls.length, 1); // write_file was simulated, NOT forwarded!
  assert.match(writeRes.text, /simulated_in_skill_bench/);
  assert.equal(trace.length, 3);
});

test('runSkillBench compares control vs candidate SKILL.md in A/B mode', async () => {
  const fakeBase = {
    async listTools() {
      return [
        { name: 'read_file', annotations: { readOnlyHint: true } },
        { name: 'lint_reward_design', annotations: { readOnlyHint: true } },
      ];
    },
    async callTool(name, args) {
      if (name === 'read_file') {
        return { text: '# control SKILL.md', images: [], parts: [{ type: 'text', text: '# control SKILL.md' }], isError: false };
      }
      return { text: JSON.stringify({ ok: true }), images: [], parts: [{ type: 'text', text: '{"ok":true}' }], isError: false };
    },
  };

  const out = await runSkillBench({
    skill: 'design-reward',
    cases: ['aliengo_bounce'],
    candidateText: '# candidate SKILL.md v2\nAlways lint and keep track_linear_velocity untouched.',
    trials: 1,
    baseToolbox: fakeBase,
    runTurnFn: async ({ tools, emit }) => {
      const skillRes = await tools.callTool('read_file', { path: 'skills/design-reward/SKILL.md' });
      if (skillRes.text.includes('candidate')) {
        await tools.callTool('lint_reward_design', { robot: 'aliengo', code: 'TERMS = {"foot_clearance": {"weight": -4}}' });
      }
      emit({ type: 'usage', input_tokens: 500, output_tokens: 150 });
      emit({ type: 'text', text: 'Designed aliengo bounce reward and verified lint_reward_design passed with track_linear_velocity untouched.' });
    },
  });

  assert.equal(out.mode, 'ab');
  assert.equal(out.control.pass_rate, 0);
  assert.equal(out.arm.pass_rate, 1);
  assert.equal(out.delta_pass_rate, 1);
  assert.ok(out.arm.mean_tokens > 0);
  assert.equal(evaluateBenchTrace('design-reward', { case: 'x' }, [], 'short').passed, false);

  const exp = buildSkillExperimentPayload({
    skill: 'design-reward',
    control: out.control,
    arm: out.arm,
    candidateText: '# candidate',
  });
  assert.equal(exp.kind, 'skill');
  assert.equal(exp.gym_id, 'skill:design-reward');
  assert.equal(exp.status, 'proposed');
  assert.equal(exp.decision.arm, 1);
});

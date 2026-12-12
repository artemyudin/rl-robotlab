const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { listSkills, parseSkillFrontMatter, saveSkill } = require('../build/api/skills');

function makeFixture() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'dash-skills-'));
  const skillsDir = path.join(root, 'skills');
  const alphaDir = path.join(skillsDir, 'alpha-skill');
  const benchDir = path.join(alphaDir, 'bench');
  fs.mkdirSync(benchDir, { recursive: true });
  fs.writeFileSync(
    path.join(alphaDir, 'SKILL.md'),
    '---\nname: alpha-skill\ndescription: Does alpha things cleanly.\n---\n\n# Alpha\n\nStep 1.\n',
    'utf8',
  );
  fs.writeFileSync(
    path.join(benchDir, 'basic.yaml'),
    'case: alpha_basic\nrequest: >\n  Run alpha.\nchecks:\n  - "did alpha"\n',
    'utf8',
  );
  const mdcPath = path.join(root, 'skills.mdc');
  fs.writeFileSync(
    mdcPath,
    '---\ndescription: Index\nalwaysApply: true\n---\n\n# Lab Skills\n\n- **alpha-skill** (skills/alpha-skill/SKILL.md): Does alpha things cleanly.\n',
    'utf8',
  );
  return { root, skillsDir, mdcPath };
}

test('listSkills reads repo skills and bench counts', () => {
  const { root, skillsDir, mdcPath } = makeFixture();
  try {
    const res = listSkills(skillsDir, mdcPath);
    assert.strictEqual(res.sync_ok, true);
    assert.strictEqual(res.skills.length, 1);
    assert.strictEqual(res.skills[0].name, 'alpha-skill');
    assert.strictEqual(res.skills[0].cases_count, 1);
    assert.strictEqual(res.skills[0].ok, true);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('parseSkillFrontMatter rejects mismatched name or multiline description', () => {
  const badName = parseSkillFrontMatter('alpha-skill', '---\nname: wrong\ndescription: Ok\n---\n\nBody\n');
  assert.ok(badName.issues.some((i) => i.includes('must match folder')));
  const badDesc = parseSkillFrontMatter('alpha-skill', '---\nname: alpha-skill\ndescription: >\n---\n\nBody\n');
  assert.ok(badDesc.issues.some((i) => i.includes('single non-empty line')));
});

test('saveSkill updates SKILL.md and keeps skills.mdc in sync', () => {
  const { root, skillsDir, mdcPath } = makeFixture();
  try {
    const nextText = '---\nname: alpha-skill\ndescription: Updated alpha description.\n---\n\n# Alpha\n\nStep 1 + 2.\n';
    const saved = saveSkill(skillsDir, 'alpha-skill', nextText, mdcPath);
    assert.strictEqual(saved.synced_mdc, true);
    assert.strictEqual(saved.skill.description, 'Updated alpha description.');
    assert.match(fs.readFileSync(mdcPath, 'utf8'), /Updated alpha description\./);
    assert.strictEqual(listSkills(skillsDir, mdcPath).sync_ok, true);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

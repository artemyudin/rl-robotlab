// Skills under skills/<name>/SKILL.md + skills/<name>/bench/*.yaml.
// Mounted at /skills in the dashboard container (or repo/skills locally).
import * as express from 'express';
import * as fs from 'fs';
import * as path from 'path';
import { HttpError, route } from './http';

const SKILL_NAME_RE = /^[a-z0-9][a-z0-9-]*$/;
const MAX_SKILL_BYTES = 200_000;

export function defaultSkillsDir(): string {
  if (process.env.SKILLS_DIR) return process.env.SKILLS_DIR;
  if (fs.existsSync('/skills')) return '/skills';
  return path.resolve(__dirname, '../../../skills');
}

export function defaultSkillsMdcPath(): string {
  if (process.env.SKILLS_MDC_PATH) return process.env.SKILLS_MDC_PATH;
  if (fs.existsSync('/cursor_rules/skills.mdc')) return '/cursor_rules/skills.mdc';
  return path.resolve(__dirname, '../../../.cursor/rules/skills.mdc');
}

export interface SkillFrontMatter {
  name: string;
  description: string;
  body: string;
  issues: string[];
}

export interface BenchCaseSummary {
  file: string;
  path: string;
  case_name: string | null;
  request: string | null;
  yaml: string;
  issues: string[];
}

export interface SkillSummary {
  name: string;
  path: string;
  description: string;
  cases_count: number;
  lines: number;
  updated_at: string | null;
  ok: boolean;
  issues: string[];
}

export interface SkillDetail extends SkillSummary {
  text: string;
  body: string;
  cases: BenchCaseSummary[];
}

export function parseSkillFrontMatter(skillName: string, text: string): SkillFrontMatter {
  const normalized = String(text ?? '').replace(/\r\n/g, '\n');
  const issues: string[] = [];
  const m = /^---\n([\s\S]*?)\n---\n?([\s\S]*)$/.exec(normalized);
  if (!m) {
    return {
      name: '',
      description: '',
      body: normalized,
      issues: ['Missing YAML front matter (--- ... ---) at top of SKILL.md'],
    };
  }
  const front = m[1];
  const body = m[2].replace(/^\n+/, '');
  const fmName = (front.match(/^name:\s*(.*?)\s*$/m)?.[1] ?? '').replace(/^['"]|['"]$/g, '');
  const fmDesc = (front.match(/^description:\s*(.*?)\s*$/m)?.[1] ?? '').replace(/^['"]|['"]$/g, '');
  if (fmName !== skillName) {
    issues.push(`Front matter name ${JSON.stringify(fmName)} must match folder ${JSON.stringify(skillName)}`);
  }
  if (!fmDesc || /^[>|]/.test(fmDesc)) {
    issues.push('Front matter description must be a single non-empty line');
  }
  return { name: fmName, description: fmDesc, body, issues };
}

/** Lightweight extractor for top-level `case` and `request` fields in bench/*.yaml. */
function parseBenchCaseMeta(yamlText: string): { case_name: string | null; request: string | null; issues: string[] } {
  const normalized = yamlText.replace(/\r\n/g, '\n');
  const lines = normalized.split('\n');
  let caseName: string | null = null;
  let request: string | null = null;
  let hasChecks = false;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim() || /^\s*#/.test(line)) continue;
    const caseMatch = /^case:\s*(.+?)\s*$/.exec(line);
    if (caseMatch) {
      caseName = caseMatch[1].replace(/^['"]|['"]$/g, '');
      continue;
    }
    if (/^(?:checks|expected_checks):/.test(line)) {
      hasChecks = true;
      continue;
    }
    const reqMatch = /^request:\s*(.*)$/.exec(line);
    if (reqMatch) {
      const rest = reqMatch[1].trim();
      if (rest === '>' || rest === '|') {
        const parts: string[] = [];
        let j = i + 1;
        while (j < lines.length) {
          const next = lines[j];
          if (next.trim() && !/^\s+/.test(next)) break;
          if (next.trim()) parts.push(next.trim());
          j++;
        }
        request = rest === '>' ? parts.join(' ') : parts.join('\n');
        i = j - 1;
      } else if (rest) {
        request = rest.replace(/^['"]|['"]$/g, '');
      }
    }
  }

  const issues: string[] = [];
  if (!caseName) issues.push("missing 'case'");
  if (!request) issues.push("missing 'request'");
  if (!hasChecks) issues.push("missing 'checks'");
  return { case_name: caseName, request, issues };
}

function readBenchCases(skillDir: string, skillName: string): { cases: BenchCaseSummary[]; issues: string[] } {
  const benchDir = path.join(skillDir, 'bench');
  const issues: string[] = [];
  if (!fs.existsSync(benchDir)) {
    issues.push(`missing skills/${skillName}/bench/ directory`);
    return { cases: [], issues };
  }
  const files = fs.readdirSync(benchDir).filter((f) => /\.ya?ml$/i.test(f)).sort();
  if (!files.length) {
    issues.push(`no .yaml bench cases under skills/${skillName}/bench/`);
    return { cases: [], issues };
  }
  const cases: BenchCaseSummary[] = files.map((file) => {
    const rel = `skills/${skillName}/bench/${file}`;
    const yaml = fs.readFileSync(path.join(benchDir, file), 'utf8').replace(/\r\n/g, '\n');
    const meta = parseBenchCaseMeta(yaml);
    meta.issues.forEach((msg) => issues.push(`${rel}: ${msg}`));
    return { file, path: rel, case_name: meta.case_name, request: meta.request, yaml, issues: meta.issues };
  });
  return { cases, issues };
}

function readSkillDetail(skillsDir: string, skillName: string): SkillDetail {
  if (!SKILL_NAME_RE.test(skillName)) throw new HttpError(400, 'invalid skill name');
  const skillDir = path.join(skillsDir, skillName);
  const skillFile = path.join(skillDir, 'SKILL.md');
  if (!fs.existsSync(skillFile)) throw new HttpError(404, `skill ${skillName} not found`);

  const stat = fs.statSync(skillFile);
  const text = fs.readFileSync(skillFile, 'utf8').replace(/\r\n/g, '\n');
  const fm = parseSkillFrontMatter(skillName, text);
  const bench = readBenchCases(skillDir, skillName);
  const issues = [...fm.issues, ...bench.issues];
  return {
    name: skillName,
    path: `skills/${skillName}/SKILL.md`,
    description: fm.description,
    cases_count: bench.cases.length,
    lines: text ? text.split('\n').length : 0,
    updated_at: stat.mtime.toISOString(),
    ok: issues.length === 0,
    issues,
    text,
    body: fm.body,
    cases: bench.cases,
  };
}

export function listSkills(skillsDir: string, mdcPath?: string): { skills: SkillSummary[]; sync_ok: boolean; issues: string[] } {
  if (!fs.existsSync(skillsDir)) {
    return { skills: [], sync_ok: false, issues: [`skills directory not found (${skillsDir})`] };
  }
  const names = fs.readdirSync(skillsDir)
    .filter((n) => SKILL_NAME_RE.test(n) && fs.existsSync(path.join(skillsDir, n, 'SKILL.md')))
    .sort();
  const skills: SkillSummary[] = names.map((name) => {
    const d = readSkillDetail(skillsDir, name);
    return {
      name: d.name,
      path: d.path,
      description: d.description,
      cases_count: d.cases_count,
      lines: d.lines,
      updated_at: d.updated_at,
      ok: d.ok,
      issues: d.issues,
    };
  });

  let syncOk = true;
  const issues: string[] = [];
  if (mdcPath && fs.existsSync(mdcPath)) {
    const mdcLines = fs.readFileSync(mdcPath, 'utf8').split(/\r?\n/).filter((l) => l.startsWith('- **'));
    const expected = skills.map((s) => `- **${s.name}** (${s.path}): ${s.description}`);
    if (JSON.stringify(mdcLines) !== JSON.stringify(expected)) {
      syncOk = false;
      issues.push('.cursor/rules/skills.mdc is out of sync with skills/*/SKILL.md');
    }
  }
  return { skills, sync_ok: syncOk, issues };
}

export function syncSkillsMdc(skillsDir: string, mdcPath: string): boolean {
  if (!mdcPath || !fs.existsSync(mdcPath)) return false;
  const { skills } = listSkills(skillsDir);
  const current = fs.readFileSync(mdcPath, 'utf8').replace(/\r\n/g, '\n');
  const lines = current.split('\n');
  const firstBullet = lines.findIndex((l) => l.startsWith('- **'));
  const header = (firstBullet >= 0 ? lines.slice(0, firstBullet) : lines).join('\n').trimEnd();
  const bullets = skills.map((s) => `- **${s.name}** (${s.path}): ${s.description}`);
  const next = `${header}\n${bullets.join('\n')}\n`;
  if (next !== current) fs.writeFileSync(mdcPath, next, 'utf8');
  return true;
}

export function saveSkill(
  skillsDir: string,
  skillName: string,
  rawText: unknown,
  mdcPath?: string,
): { skill: SkillDetail; synced_mdc: boolean } {
  if (!SKILL_NAME_RE.test(skillName)) throw new HttpError(400, 'invalid skill name');
  const skillDir = path.join(skillsDir, skillName);
  const skillFile = path.join(skillDir, 'SKILL.md');
  if (!fs.existsSync(skillFile)) throw new HttpError(404, `skill ${skillName} not found`);
  if (typeof rawText !== 'string' || !rawText.trim()) throw new HttpError(400, 'text is required');
  if (Buffer.byteLength(rawText, 'utf8') > MAX_SKILL_BYTES) {
    throw new HttpError(400, `SKILL.md must be at most ${MAX_SKILL_BYTES} bytes`);
  }
  const normalized = rawText.replace(/\r\n/g, '\n');
  const fm = parseSkillFrontMatter(skillName, normalized);
  if (fm.issues.length) throw new HttpError(400, fm.issues.join('; '), { issues: fm.issues });

  const out = normalized.endsWith('\n') ? normalized : `${normalized}\n`;
  fs.writeFileSync(skillFile, out, 'utf8');
  const synced = mdcPath ? syncSkillsMdc(skillsDir, mdcPath) : false;
  return { skill: readSkillDetail(skillsDir, skillName), synced_mdc: synced };
}

export function mountSkills(api: express.Router, opts: { skillsDir?: string; mdcPath?: string } = {}) {
  const dir = () => opts.skillsDir || defaultSkillsDir();
  const mdc = () => opts.mdcPath || defaultSkillsMdcPath();

  api.get('/skills', route(async () => listSkills(dir(), mdc())));

  api.get('/skills/:name', route(async (req) => ({
    skill: readSkillDetail(dir(), String(req.params.name || '')),
  })));

  api.put('/skills/:name', route(async (req) => {
    const body = req.body || {};
    return saveSkill(dir(), String(req.params.name || ''), body.text, mdc());
  }));
}

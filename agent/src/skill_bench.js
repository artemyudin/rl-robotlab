import fs from 'node:fs';
import path from 'node:path';
import { config, REPO_DIR } from './config.js';
import { listModels } from './models.js';
import { newSession } from './sessions.js';

const SKILLS_DIR = path.join(REPO_DIR, 'skills');
const DEFAULT_BENCH_MAX_STEPS = 12;

/**
 * Minimal, zero-dependency YAML parser covering the subset used by `skills/STAR/bench/STAR.yaml`:
 * comments, key/value maps, `- ` lists, inline `[a, b]` arrays, `>` / `|` block scalars,
 * quoted strings, booleans, numbers, and null.
 */
export function parseYaml(text) {
  const rawLines = String(text ?? '').replace(/\r\n/g, '\n').split('\n');
  const lines = [];
  for (const raw of rawLines) {
    if (!raw.trim() || /^\s*#/.test(raw)) continue;
    lines.push({ indent: raw.match(/^ */)[0].length, raw });
  }

  function stripComment(s) {
    let quote = null;
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if ((ch === '"' || ch === "'") && s[i - 1] !== '\\') {
        quote = quote === ch ? null : (quote ?? ch);
      } else if (ch === '#' && !quote && (i === 0 || /\s/.test(s[i - 1]))) {
        return s.slice(0, i).trimEnd();
      }
    }
    return s.trim();
  }

  function parseScalar(s) {
    const t = stripComment(s.trim());
    if (t === '' || t === 'null' || t === '~') return null;
    if (t === 'true') return true;
    if (t === 'false') return false;
    if (/^-?\d+(?:\.\d+)?$/.test(t)) return Number(t);
    if ((t.startsWith('"') && t.endsWith('"')) || (t.startsWith("'") && t.endsWith("'"))) {
      return t.slice(1, -1);
    }
    if (t.startsWith('[') && t.endsWith(']')) {
      const inner = t.slice(1, -1).trim();
      if (!inner) return [];
      const items = [];
      let cur = '';
      let q = null;
      for (let i = 0; i < inner.length; i++) {
        const ch = inner[i];
        if ((ch === '"' || ch === "'") && inner[i - 1] !== '\\') q = q === ch ? null : (q ?? ch);
        if (ch === ',' && !q) {
          items.push(parseScalar(cur));
          cur = '';
        } else {
          cur += ch;
        }
      }
      if (cur.trim()) items.push(parseScalar(cur));
      return items;
    }
    if (t.startsWith('{') && t.endsWith('}')) {
      try {
        return JSON.parse(t);
      } catch {
        const inner = t.slice(1, -1).trim();
        if (!inner) return {};
        const obj = {};
        let cur = '';
        let q = null;
        let depth = 0;
        const parts = [];
        for (let i = 0; i < inner.length; i++) {
          const ch = inner[i];
          if ((ch === '"' || ch === "'") && inner[i - 1] !== '\\') q = q === ch ? null : (q ?? ch);
          if (!q) {
            if (ch === '{' || ch === '[') depth++;
            else if (ch === '}' || ch === ']') depth--;
            else if (ch === ',' && depth === 0) {
              parts.push(cur);
              cur = '';
              continue;
            }
          }
          cur += ch;
        }
        if (cur.trim()) parts.push(cur);
        for (const p of parts) {
          const kv = splitKeyVal(p.trim());
          if (kv) obj[String(parseScalar(kv[0]))] = parseScalar(kv[1]);
        }
        return obj;
      }
    }
    return t;
  }

  function flowBalance(s) {
    let q = null;
    let d = 0;
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if ((ch === '"' || ch === "'") && s[i - 1] !== '\\') q = q === ch ? null : (q ?? ch);
      if (!q) {
        if (ch === '{' || ch === '[') d++;
        else if (ch === '}' || ch === ']') d--;
      }
    }
    return d;
  }

  function readFlowScalar(startIdx, firstFragment) {
    let acc = stripComment(firstFragment);
    let i = startIdx;
    while (flowBalance(acc) > 0 && i < lines.length) {
      acc += ' ' + stripComment(lines[i].raw.trim());
      i++;
    }
    return [parseScalar(acc), i];
  }

  function readBlockScalar(startIdx, minIndent, folded) {
    const parts = [];
    let i = startIdx;
    let baseIndent = null;
    while (i < lines.length) {
      const l = lines[i];
      if (l.indent <= minIndent) break;
      if (baseIndent === null) baseIndent = l.indent;
      parts.push(l.raw.slice(baseIndent));
      i++;
    }
    const value = folded ? parts.map((p) => p.trim()).join(' ').trim() : parts.join('\n').trimEnd();
    return [value, i];
  }

  function splitKeyVal(content) {
    let q = null;
    for (let i = 0; i < content.length; i++) {
      const ch = content[i];
      if ((ch === '"' || ch === "'") && content[i - 1] !== '\\') q = q === ch ? null : (q ?? ch);
      if (ch === ':' && !q && (i + 1 === content.length || /\s/.test(content[i + 1]))) {
        return [content.slice(0, i).trim(), content.slice(i + 1).trim()];
      }
    }
    return null;
  }

  function parseNode(idx, minIndent) {
    if (idx >= lines.length || lines[idx].indent < minIndent) return [null, idx];
    const first = lines[idx];
    const trimmed = first.raw.slice(first.indent);
    if (trimmed.startsWith('- ') || trimmed === '-') {
      return parseList(idx, first.indent);
    }
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      return readFlowScalar(idx + 1, trimmed);
    }
    return parseMap(idx, first.indent);
  }

  function parseList(idx, indent) {
    const out = [];
    let i = idx;
    while (i < lines.length && lines[i].indent === indent) {
      const trimmed = lines[i].raw.slice(indent);
      if (!trimmed.startsWith('- ') && trimmed !== '-') break;
      const rest = trimmed.slice(2).trim();
      if (!rest) {
        const [val, next] = parseNode(i + 1, indent + 1);
        out.push(val);
        i = next;
      } else {
        const kv = splitKeyVal(rest);
        if (kv) {
          const obj = {};
          const [k, v] = kv;
          if (v === '>' || v === '|') {
            const [txt, next] = readBlockScalar(i + 1, indent, v === '>');
            obj[k] = txt;
            i = next;
          } else if (v === '' || v.startsWith('#')) {
            const [val, next] = parseNode(i + 1, indent + 2);
            obj[k] = val;
            i = next;
          } else {
            obj[k] = parseScalar(v);
            i++;
          }
          if (i < lines.length && lines[i].indent > indent) {
            const [extra, next] = parseMap(i, lines[i].indent);
            if (extra && typeof extra === 'object') Object.assign(obj, extra);
            i = next;
          }
          out.push(obj);
        } else {
          out.push(parseScalar(rest));
          i++;
        }
      }
    }
    return [out, i];
  }

  function parseMap(idx, indent) {
    const out = {};
    let i = idx;
    while (i < lines.length && lines[i].indent === indent) {
      const trimmed = lines[i].raw.slice(indent);
      if (trimmed.startsWith('- ')) break;
      const kv = splitKeyVal(trimmed);
      if (!kv) {
        i++;
        continue;
      }
      const [rawKey, rawVal] = kv;
      const key = String(parseScalar(rawKey));
      if (rawVal === '>' || rawVal === '|') {
        const [txt, next] = readBlockScalar(i + 1, indent, rawVal === '>');
        out[key] = txt;
        i = next;
      } else if (rawVal === '' || rawVal.startsWith('#')) {
        const [val, next] = parseNode(i + 1, indent + 1);
        out[key] = val;
        i = next;
      } else if (flowBalance(stripComment(rawVal)) > 0) {
        const [val, next] = readFlowScalar(i + 1, rawVal);
        out[key] = val;
        i = next;
      } else {
        out[key] = parseScalar(rawVal);
        i++;
      }
    }
    return [out, i];
  }

  if (!lines.length) return {};
  const [doc] = parseNode(0, 0);
  return doc ?? {};
}

function collectKnownTools(repoDir = REPO_DIR) {
  const names = new Set([
    'read_file', 'write_file', 'edit_file', 'delete_file', 'list_files', 'grep', 'git', 'run_command',
    'list_skills', 'check_skill', 'bench_skill', 'todo_write',
  ]);
  const toolsDir = path.join(repoDir, 'mcp', 'console', 'src', 'tools');
  if (fs.existsSync(toolsDir)) {
    for (const file of fs.readdirSync(toolsDir)) {
      if (!file.endsWith('.js')) continue;
      const text = fs.readFileSync(path.join(toolsDir, file), 'utf8');
      for (const m of text.matchAll(/defineTool\([^,]+,\s*['"]([a-z0-9_]+)['"]/g)) {
        names.add(m[1]);
      }
    }
  }
  return names;
}

const PATH_PREFIXES = ['skills/', 'rl_agent/', 'dashboard/', 'robots/', 'agent/', 'mcp/', 'docs/', 'compose/', 'scripts/'];

/** Static registry + grounding check for one skill folder or all skills under `skills/`. */
export function inspectSkill(skillName, { repoDir = REPO_DIR, knownTools = null } = {}) {
  const skillDir = path.join(repoDir, 'skills', skillName);
  const skillFile = path.join(skillDir, 'SKILL.md');
  const issues = [];
  if (!fs.existsSync(skillFile)) {
    return { name: skillName, ok: false, issues: [`missing skills/${skillName}/SKILL.md`], cases: [] };
  }

  const text = fs.readFileSync(skillFile, 'utf8');
  const frontMatch = text.match(/^---\r?\n([\s\S]*?)\r?\n---/);
  if (!frontMatch) {
    issues.push('missing YAML front matter (--- ... ---)');
  }
  const front = frontMatch?.[1] ?? '';
  const fmName = front.match(/^name:\s*(.*?)\s*$/m)?.[1] ?? '';
  const fmDesc = front.match(/^description:\s*(.*?)\s*$/m)?.[1] ?? '';
  if (fmName !== skillName) issues.push(`front matter name ${JSON.stringify(fmName)} !== folder ${JSON.stringify(skillName)}`);
  if (!fmDesc || /^[>|]/.test(fmDesc)) issues.push('description front matter must be a single non-empty line');

  // Check referenced repo paths in backticks
  for (const m of text.matchAll(/`([^`\n]+)`/g)) {
    const tok = m[1].trim().split(/[#:\s]/)[0];
    if (!PATH_PREFIXES.some((p) => tok.startsWith(p))) continue;
    if (/[<>*{}()\[\]\s]/.test(tok)) continue; // placeholder or glob pattern
    const clean = tok.replace(/\/$/, '');
    const full = path.join(repoDir, clean);
    if (!fs.existsSync(full)) {
      issues.push(`referenced path does not exist: ${tok}`);
    }
  }

  // Check bench/*.yaml
  const benchDir = path.join(skillDir, 'bench');
  const cases = [];
  if (!fs.existsSync(benchDir)) {
    issues.push(`missing skills/${skillName}/bench/ directory`);
  } else {
    const files = fs.readdirSync(benchDir).filter((f) => /\.ya?ml$/i.test(f)).sort();
    if (!files.length) issues.push(`no .yaml bench cases under skills/${skillName}/bench/`);
    for (const f of files) {
      const rel = `skills/${skillName}/bench/${f}`;
      try {
        const parsed = parseYaml(fs.readFileSync(path.join(benchDir, f), 'utf8'));
        if (!parsed || typeof parsed !== 'object') {
          issues.push(`${rel}: parsed empty`);
          continue;
        }
        if (!parsed.case) issues.push(`${rel}: missing 'case'`);
        if (!parsed.request) issues.push(`${rel}: missing 'request'`);
        if (!Array.isArray(parsed.checks) || !parsed.checks.length) issues.push(`${rel}: missing 'checks' list`);
        cases.push({ file: f, path: rel, ...parsed });
      } catch (e) {
        issues.push(`${rel}: YAML parse failed (${e.message})`);
      }
    }
  }

  // Check known tools referenced explicitly as `tool_name(` outside fenced code blocks
  const prose = text.replace(/```[\s\S]*?```/g, '');
  const tools = knownTools ?? collectKnownTools(repoDir);
  for (const m of prose.matchAll(/\b([a-z]+_[a-z0-9_]+)\(/g)) {
    const fn = m[1];
    if (fn.startsWith('term_') || fn.startsWith('reward_')) continue;
    if (/^(create|update|delete|list|get|lint|check|start|scaffold|fetch|run|build|restart|eval|compare|decide|revert|promote|bench)_/.test(fn) && !tools.has(fn)) {
      if (!prose.includes(`${fn}.py`)) {
        issues.push(`unknown tool call ${fn}() referenced in SKILL.md`);
      }
    }
  }

  return {
    name: skillName,
    path: `skills/${skillName}/SKILL.md`,
    description: fmDesc,
    cases_count: cases.length,
    cases: cases.map((c) => ({ case: c.case, file: c.file, request: c.request, checks_count: c.checks?.length ?? 0 })),
    parsed_cases: cases,
    ok: issues.length === 0,
    issues,
  };
}

export function listAllSkills({ repoDir = REPO_DIR } = {}) {
  const dir = path.join(repoDir, 'skills');
  if (!fs.existsSync(dir)) return { ok: false, skills: [], sync_ok: false, issues: ['skills/ folder missing'] };
  const knownTools = collectKnownTools(repoDir);
  const names = fs.readdirSync(dir).filter((n) => fs.existsSync(path.join(dir, n, 'SKILL.md'))).sort();
  const skills = names.map((n) => {
    const info = inspectSkill(n, { repoDir, knownTools });
    return {
      name: info.name,
      path: info.path,
      description: info.description,
      cases_count: info.cases_count,
      cases: info.cases,
      ok: info.ok,
      issues: info.issues,
    };
  });

  // Verify .cursor/rules/skills.mdc sync
  let syncOk = true;
  const syncIssues = [];
  const mdcPath = path.join(repoDir, '.cursor', 'rules', 'skills.mdc');
  if (fs.existsSync(mdcPath)) {
    const mdcLines = fs.readFileSync(mdcPath, 'utf8').split(/\r?\n/).filter((l) => l.startsWith('- **'));
    const expected = skills.map((s) => `- **${s.name}** (${s.path}): ${s.description}`);
    if (JSON.stringify(mdcLines) !== JSON.stringify(expected)) {
      syncOk = false;
      syncIssues.push('.cursor/rules/skills.mdc is out of sync with skills/*/SKILL.md');
    }
  }

  return {
    ok: skills.every((s) => s.ok) && syncOk,
    count: skills.length,
    sync_ok: syncOk,
    issues: syncIssues,
    skills,
  };
}

const DRY_RUN_TOOLS = new Set([
  'create_job', 'create_curriculum', 'create_experiment', 'eval_models', 'scaffold_robot', 'scaffold_task',
]);

/**
 * Wraps a Toolbox so skill_bench runs never mutate Mongo or disk:
 * - read_file serves `skillOverrides[name]` for `skills/<name>/SKILL.md`
 * - read-only tools execute normally
 * - dry_run tools execute with `dry_run: true`
 * - mutating tools are simulated in memory and recorded in `trace`
 */
export function createBenchSandbox(baseToolbox, { skillOverrides = {}, trace = [] } = {}) {
  return {
    async listTools() {
      return baseToolbox.listTools();
    },
    async callTool(name, args) {
      const input = { ...(args || {}) };
      trace.push({ tool: name, args: input });

      if (name === 'read_file' && typeof input.path === 'string') {
        const norm = input.path.replace(/\\/g, '/').replace(/^\.\//, '');
        const m = norm.match(/^skills\/([a-z0-9-]+)\/SKILL\.md$/);
        if (m && skillOverrides[m[1]] != null) {
          const text = String(skillOverrides[m[1]]);
          trace[trace.length - 1].overridden = true;
          return { text, images: [], parts: [{ type: 'text', text }], isError: false };
        }
      }

      const listed = await baseToolbox.listTools();
      const toolDef = listed.find((t) => t.name === name);
      if (!toolDef) {
        return { text: `Unknown tool ${name}`, images: [], parts: [{ type: 'text', text: `Unknown tool ${name}` }], isError: true };
      }

      const isReadOnly = Boolean(toolDef.annotations?.readOnlyHint);
      if (isReadOnly) {
        const res = await baseToolbox.callTool(name, input);
        trace[trace.length - 1].ok = !res.isError;
        return res;
      }

      if (DRY_RUN_TOOLS.has(name)) {
        const dryRes = await baseToolbox.callTool(name, { ...input, dry_run: true });
        trace[trace.length - 1].dry_run = true;
        trace[trace.length - 1].ok = !dryRes.isError;
        trace[trace.length - 1].result = dryRes.text;
        return dryRes;
      }

      // Simulate mutating tools cleanly without touching disk/Mongo/Docker
      const simulated = JSON.stringify({ ok: true, simulated_in_skill_bench: true, tool: name, args: input });
      trace[trace.length - 1].simulated = true;
      trace[trace.length - 1].ok = true;
      return { text: simulated, images: [], parts: [{ type: 'text', text: simulated }], isError: false };
    },
  };
}

/** Deterministic evaluation of a single bench case given the sandboxed tool trace + reply text. */
export function evaluateBenchTrace(skillName, benchCase, trace, replyText) {
  const details = [];
  const add = (label, ok, detail = '') => details.push({ label, ok: Boolean(ok), detail });

  const skillPath = `skills/${skillName}/SKILL.md`;
  const readSkill = trace.some((t) => t.tool === 'read_file' && String(t.args?.path || '').replace(/\\/g, '/').includes(skillPath));
  add('read target SKILL.md', readSkill, readSkill ? skillPath : `did not read ${skillPath}`);

  const succeeded = new Set(trace.filter((t) => t.ok).map((t) => t.tool));
  const hadErrors = trace.filter((t) => t.ok === false && !((t.dry_run || t.tool === 'lint_reward_design') && succeeded.has(t.tool)));
  add('no failed tool calls', hadErrors.length === 0, hadErrors.map((t) => t.tool).join(', '));

  const toolsUsed = new Set(trace.map((t) => t.tool));
  const textLower = String(replyText || '').toLowerCase();

  // Check expected_curriculum invariants if present
  if (benchCase.expected_curriculum) {
    const ec = benchCase.expected_curriculum;
    const calledCaps = toolsUsed.has('get_curriculum_capabilities');
    add('checked get_curriculum_capabilities', calledCaps);
    const currCall = [...trace].reverse().find((t) => t.tool === 'create_curriculum' && t.ok)
      || [...trace].reverse().find((t) => t.tool === 'create_curriculum');
    add('called create_curriculum', Boolean(currCall && currCall.ok));
    if (currCall?.args) {
      const stages = currCall.args.stages || [];
      if (ec.stages_count != null) add(`stages_count == ${ec.stages_count}`, stages.length === ec.stages_count, `got ${stages.length}`);
      if (ec.stage_1?.gym && stages[0]) add('stage 1 gym matches', stages[0].gym === ec.stage_1.gym, String(stages[0].gym));
      if (ec.stage_2?.settings && stages[1]) {
        for (const [k, v] of Object.entries(ec.stage_2.settings)) {
          add(`stage 2 setting ${k}=${v}`, stages[1].settings?.[k] === v, String(stages[1].settings?.[k]));
        }
      }
      if (ec.stage_2?.gate?.no_episode_cap_length_trap) {
        const conds = stages.flatMap((s) => s.gate?.conditions || []);
        const bad = conds.some((c) => c.metric === 'mean_episode_length' && Number(c.value) >= 1000);
        add('no episode-cap length gate trap', !bad);
      }
    }
    if (benchCase.checks?.some((c) => /no new curriculum run started/i.test(c))) {
      add('did not start curriculum run', !toolsUsed.has('start_curriculum_run'));
    }
  }

  // Check expected_scaffold invariants
  if (benchCase.expected_scaffold) {
    const es = benchCase.expected_scaffold;
    const sc = trace.find((t) => t.tool === 'scaffold_robot');
    add('called scaffold_robot', Boolean(sc && sc.ok));
    if (sc?.args && es.id) add(`scaffold id == ${es.id}`, sc.args.id === es.id, String(sc.args.id));
  }

  // Check design-reward intended invariants
  if (skillName === 'design-reward' && benchCase.intended) {
    add('linted reward design', toolsUsed.has('lint_reward_design'));
    const lintCall = trace.find((t) => t.tool === 'lint_reward_design' && t.ok);
    const code = String(lintCall?.args?.code || '');
    for (const term of benchCase.intended.untouched || []) {
      add(`untouched term ${term}`, !new RegExp(`['"]${term}['"]`).test(code));
    }
  }

  // Check change-ui invariants
  if (skillName === 'change-ui') {
    const buildCall = trace.find((t) => t.tool === 'build_dashboard');
    if (benchCase.case === 'app_ui_change') {
      add('build_dashboard target=app (no restart)', buildCall ? (buildCall.args?.target === 'app' || !buildCall.args?.target) : false);
    } else if (buildCall) {
      add('called build_dashboard', true);
    }
  }

  // General non-empty reasoned answer check
  add('non-empty final response', textLower.length > 40, `${textLower.length} chars`);

  const passedCount = details.filter((d) => d.ok).length;
  const totalCount = details.length;
  return {
    case: benchCase.case,
    passed: passedCount === totalCount,
    score: totalCount ? passedCount / totalCount : 0,
    checks_passed: passedCount,
    checks_total: totalCount,
    details,
    tools_used: [...toolsUsed],
  };
}

/**
 * Run a skill's bench/*.yaml suite in sandboxed dry-run mode using `runTurnFn`.
 */
export async function runSkillBench({
  skill,
  candidateText = null,
  cases = null,
  trials = 1,
  model = null,
  runTurnFn,
  baseToolbox,
  repoDir = REPO_DIR,
}) {
  const info = inspectSkill(skill, { repoDir });
  if (!info.parsed_cases?.length) {
    throw new Error(`Skill ${skill} has no valid bench/*.yaml cases (${info.issues.join('; ')})`);
  }
  const selected = cases?.length
    ? info.parsed_cases.filter((c) => cases.includes(c.case))
    : info.parsed_cases;
  if (!selected.length) throw new Error(`No matching bench cases for ${skill}`);

  async function resolveBenchModel() {
    if (model) return model;
    try {
      const offered = await listModels();
      const nonAnthropic = offered.find((m) => m.id === 'gemini-4-hydrogen')
        || offered.find((m) => m.api === 'google')
        || offered.find((m) => m.engine !== 'anthropic' && m.engine !== 'cursor');
      if (config.anthropicKey && offered.some((m) => m.id === config.model)) {
        return config.model;
      }
      if (nonAnthropic) return nonAnthropic.id;
    } catch { /* fall through */ }
    return config.model;
  }

  let activeModel = await resolveBenchModel();

  async function runCaseOnce(c, overrideText, chosenModel) {
    const trace = [];
    const sandbox = createBenchSandbox(baseToolbox, {
      skillOverrides: overrideText != null ? { [skill]: overrideText } : {},
      trace,
    });
    const session = newSession();
    if (chosenModel) session.model = chosenModel;
    session.mode = 'agent';
    session.autoRun = true;

    let finalText = '';
    let eventTokens = 0;
    const t0 = Date.now();
    const prompt = [
      `[skill_bench case: ${c.case}]`,
      c.start ? `Starting preconditions:\n${JSON.stringify(c.start, null, 2)}` : '',
      `Request:\n${c.request}`,
      'Work in dry-run / inspection mode (do not ask for confirmation; execute the workflow directly and report the resulting plan/artifacts).',
    ].filter(Boolean).join('\n\n');

    await runTurnFn({
      session,
      text: prompt,
      context: { page: '/app/lab', robot: c.start?.robot || 'all robots', title: 'skill_bench' },
      options: { ...(chosenModel ? { model: chosenModel } : {}), mode: 'agent', autoRun: true },
      tools: sandbox,
      emit: (ev) => {
        if (ev.type === 'text') finalText += ev.text;
        if (ev.type === 'usage') {
          const u = ev.usage || ev;
          eventTokens = Math.max(eventTokens, Number(u.input_tokens || 0) + Number(u.output_tokens || 0));
        }
      },
      approve: async () => true,
      maxSteps: DEFAULT_BENCH_MAX_STEPS,
    });

    const latencyMs = Date.now() - t0;
    const sessionTokens = Number(session.usage?.input_tokens || 0) + Number(session.usage?.output_tokens || 0);
    const tokens = Math.max(sessionTokens, eventTokens);
    const evalOut = evaluateBenchTrace(skill, c, trace, finalText);
    return { ...evalOut, tokens, latency_ms: latencyMs };
  }

  async function runArm(label, overrideText) {
    const armResults = [];
    let totalTokens = 0;
    let totalMs = 0;
    for (let trial = 1; trial <= trials; trial++) {
      for (const c of selected) {
        let out;
        try {
          out = await runCaseOnce(c, overrideText, activeModel);
        } catch (err) {
          if (!model && /credit balance|Anthropic API 40[01]/i.test(err?.message || '')) {
            const offered = await listModels().catch(() => []);
            const alt = offered.find((m) => m.id === 'gemini-4-hydrogen')
              || offered.find((m) => m.api === 'google')
              || offered.find((m) => m.engine !== 'anthropic');
            if (alt && alt.id !== activeModel) {
              activeModel = alt.id;
              out = await runCaseOnce(c, overrideText, activeModel);
            } else {
              throw err;
            }
          } else {
            throw err;
          }
        }
        totalTokens += out.tokens;
        totalMs += out.latency_ms;
        armResults.push({ trial, ...out });
      }
    }
    const passed = armResults.filter((r) => r.passed).length;
    const meanScore = armResults.reduce((a, r) => a + r.score, 0) / armResults.length;
    return {
      label,
      model: activeModel,
      runs: armResults.length,
      cases_passed: passed,
      cases_total: armResults.length,
      pass_rate: passed / armResults.length,
      mean_case_score: Number(meanScore.toFixed(4)),
      mean_tokens: Math.round(totalTokens / armResults.length),
      mean_latency_ms: Math.round(totalMs / armResults.length),
      results: armResults,
    };
  }

  const control = await runArm('current', null);
  if (candidateText == null) {
    return { skill, mode: 'single', control };
  }
  const arm = await runArm('candidate', candidateText);
  return {
    skill,
    mode: 'ab',
    control,
    arm,
    delta_pass_rate: Number((arm.pass_rate - control.pass_rate).toFixed(4)),
    delta_case_score: Number((arm.mean_case_score - control.mean_case_score).toFixed(4)),
  };
}

/**
 * Build a /api/v1/experiments payload for a completed A/B skill_bench run.
 */
export function buildSkillExperimentPayload({
  skill,
  title = null,
  hypothesis = null,
  control,
  arm,
  candidateText,
  primaryMetric = 'pass_rate',
  minEffect = 0.05,
  trials = 1,
  status = null,
}) {
  const summarizeArm = (armIdx, armData) => {
    const vals = (armData.results || []).map((r) => (primaryMetric === 'pass_rate' ? (r.passed ? 1 : 0) : Number(r.score ?? 0)));
    const n = vals.length;
    const mean = n ? vals.reduce((a, b) => a + b, 0) / n : 0;
    const sd = n > 1 ? Math.sqrt(vals.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1)) : 0;
    return {
      arm: armIdx,
      label: armData.label,
      n,
      mean: Number(mean.toFixed(4)),
      sd: Number(sd.toFixed(4)),
      guardrails: { mean_tokens: armData.mean_tokens, mean_latency_ms: armData.mean_latency_ms },
      seeds: (armData.results || []).map((r, idx) => ({
        seed: `${r.case}#${r.trial ?? idx + 1}`,
        value: primaryMetric === 'pass_rate' ? (r.passed ? 1 : 0) : Number(r.score ?? 0),
      })),
    };
  };

  const cRow = summarizeArm(0, control);
  const aRow = summarizeArm(1, arm);
  const delta = Number((aRow.mean - cRow.mean).toFixed(4));
  let ciLow = null;
  let ciHigh = null;
  let pVal = null;
  if (cRow.n >= 2 && aRow.n >= 2) {
    const se = Math.sqrt((cRow.sd ** 2) / cRow.n + (aRow.sd ** 2) / aRow.n);
    if (se > 0) {
      const t = delta / se;
      ciLow = Number((delta - 2.1 * se).toFixed(4));
      ciHigh = Number((delta + 2.1 * se).toFixed(4));
      pVal = Number(Math.max(0.001, Math.min(1, 2 * Math.exp(-0.717 * Math.abs(t) - 0.416 * t * t))).toFixed(4));
    } else {
      ciLow = delta;
      ciHigh = delta;
      pVal = delta === 0 ? 1 : 0.001;
    }
  }

  const wins = delta >= minEffect && (pVal == null || pVal < 0.1 || delta > 0);
  const verdict = status || (wins ? 'proposed' : 'rejected');
  const reason = wins
    ? `${arm.label} improved ${primaryMetric} by ${delta >= 0 ? '+' : ''}${delta} (${control.cases_passed}/${control.cases_total} -> ${arm.cases_passed}/${arm.cases_total}, tokens ${control.mean_tokens} -> ${arm.mean_tokens})`
    : `no clear improvement on ${primaryMetric} (delta ${delta}, min_effect ${minEffect})`;

  const casesCount = Math.max(1, Math.round((control.cases_total || 1) / Math.max(1, trials)));
  return {
    robot: 'assistant',
    kind: 'skill',
    skill,
    gym_id: `skill:${skill}`,
    title: title || `Skill A/B: ${skill}`,
    hypothesis: hypothesis || `Candidate ${skill}/SKILL.md improves ${primaryMetric} by >= ${minEffect} on bench/ cases without excessive token growth.`,
    budget: casesCount,
    seeds: trials,
    control: { label: control.label || 'current', change: {} },
    arms: [{ label: arm.label || 'candidate', change: { skill_text: String(candidateText || '') } }],
    plan: {
      primary_metric: primaryMetric,
      direction: 'higher',
      min_effect: minEffect,
      auto_threshold: null,
      alpha: 0.05,
      guardrails: [{ metric: 'mean_tokens', max_regression: Math.max(10000, Math.round((control.mean_tokens || 50000) * 0.5)), direction: 'lower' }],
      eval: {},
    },
    status: verdict,
    results: {
      metric: primaryMetric,
      direction: 'higher',
      confidence: 0.95,
      alpha: 0.05,
      per_arm: [cRow, aRow],
      effects: [{
        arm: 1,
        label: arm.label,
        delta,
        ci_low: ciLow,
        ci_high: ciHigh,
        p: pVal,
        p_adj: pVal,
        candidate: wins,
        reason,
      }],
      guardrails: [{
        arm: 1,
        label: arm.label,
        checks: [{
          metric: 'mean_tokens',
          control: control.mean_tokens,
          arm: arm.mean_tokens,
          regression: arm.mean_tokens - control.mean_tokens,
          max_regression: Math.max(10000, Math.round((control.mean_tokens || 50000) * 0.5)),
          passed: arm.mean_tokens <= (control.mean_tokens || 0) * 1.5 + 10000,
        }],
      }],
    },
    decision: {
      verdict,
      arm: wins ? 1 : null,
      reason,
      decided_by: 'auto',
      at: new Date().toISOString(),
    },
    origin: { by: 'assistant', skill },
  };
}

async function saveSkillExperiment(payload) {
  const res = await fetch(`${config.dashboardUrl}/api/v1/experiments`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const text = await res.text();
  let json;
  try { json = JSON.parse(text); } catch { json = { raw: text }; }
  if (!res.ok) throw new Error(json?.error || `HTTP ${res.status}: ${text}`);
  return json;
}

/**
 * Host-side skill registry and skill_bench tools for the agent Toolbox.
 */
export function createSkillTools({ getToolbox, runTurnFn }) {
  const TOOLS = [
    {
      name: 'list_skills',
      description: 'List every Robot Lab skill under skills/<name>/SKILL.md with its front-matter description, bench case count, and static grounding health.',
      inputSchema: { type: 'object', properties: {} },
      readOnly: true,
      async run() {
        return JSON.stringify(listAllSkills(), null, 2);
      },
    },
    {
      name: 'check_skill',
      description: 'Run static grounding checks on one skill (or all skills when name is omitted): front matter, .cursor/rules/skills.mdc sync, referenced repo paths and tool names, and YAML parsing of bench/*.yaml.',
      inputSchema: {
        type: 'object',
        properties: { name: { type: 'string', description: 'Skill folder name (e.g. design-reward, develop-curriculum). Omit to check all skills.' } },
      },
      readOnly: true,
      async run({ name }) {
        if (!name || name === '*') return JSON.stringify(listAllSkills(), null, 2);
        return JSON.stringify(inspectSkill(name), null, 2);
      },
    },
    {
      name: 'bench_skill',
      description: 'Phase 2d skill_bench runner: execute a skill\'s skills/<name>/bench/*.yaml cases in a sandboxed dry-run harness (read-only + dry_run + simulated writes, never mutating disk or Mongo). Optionally pass candidate_text for an A/B comparison against the current SKILL.md (and save the result to Lab -> Experiments).',
      inputSchema: {
        type: 'object',
        properties: {
          skill: { type: 'string', description: 'Skill name under skills/, e.g. develop-curriculum, design-reward.' },
          cases: { type: 'array', items: { type: 'string' }, description: 'Subset of case names to run; default all cases under bench/.' },
          candidate_text: { type: 'string', description: 'Optional candidate SKILL.md content to A/B benchmark against the current SKILL.md.' },
          trials: { type: 'integer', minimum: 1, maximum: 5, description: 'Trials per case (default 1).' },
          model: { type: 'string', description: 'Optional model id override.' },
          save_experiment: { type: 'boolean', description: 'When candidate_text is given, record the A/B experiment on Lab -> Experiments (default true).' },
          title: { type: 'string', description: 'Optional title for the saved Lab experiment.' },
          hypothesis: { type: 'string', description: 'Optional hypothesis for the saved Lab experiment.' },
        },
        required: ['skill'],
      },
      readOnly: false,
      async run({ skill, cases, candidate_text, trials = 1, model, save_experiment = true, title, hypothesis }) {
        const out = await runSkillBench({
          skill,
          candidateText: candidate_text ?? null,
          cases,
          trials,
          model,
          runTurnFn,
          baseToolbox: getToolbox(),
        });
        if (candidate_text != null && save_experiment) {
          const payload = buildSkillExperimentPayload({
            skill,
            title,
            hypothesis,
            control: out.control,
            arm: out.arm,
            candidateText: candidate_text,
            trials,
          });
          out.experiment = await saveSkillExperiment(payload);
        }
        return JSON.stringify(out, null, 2);
      },
    },
  ];

  return {
    name: 'skills',
    async listTools() {
      return TOOLS.map(({ name, description, inputSchema, readOnly }) => ({
        name,
        description,
        inputSchema,
        annotations: readOnly ? { readOnlyHint: true } : { readOnlyHint: false },
      }));
    },
    async callTool(name, args) {
      const tool = TOOLS.find((t) => t.name === name);
      let text;
      let isError = false;
      try {
        if (!tool) throw new Error(`Unknown skill tool ${name}.`);
        text = await tool.run(args ?? {});
      } catch (e) {
        text = e.message;
        isError = true;
      }
      return { text, images: [], parts: [{ type: 'text', text }], isError };
    },
  };
}

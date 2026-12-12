// Opens a pull request for a branch that already exists. It does not edit
// files and it does not run a shell the model wrote. User role is allowed
// to call this; edit_file and run_command are not.
import { spawn } from 'node:child_process';
import { REPO_DIR } from './config.js';

const BRANCH = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,120}$/;

export function pullRequestArgs(args) {
  const title = args?.title;
  const body = args?.body;
  const head = args?.head;
  const base = args?.base || 'main';
  if (typeof title !== 'string' || !title.trim()) throw new Error('title is required');
  if (typeof body !== 'string') throw new Error('body is required');
  if (!BRANCH.test(head || '')) throw new Error('head must be an existing branch name');
  if (!BRANCH.test(base)) throw new Error('base must be a branch name');
  if (head === 'main' || head === 'master' || head === base) throw new Error('head cannot be the production branch');
  return ['pr', 'create', '--title', title.trim().slice(0, 120), '--body', String(body).slice(0, 20000), '--head', head, '--base', base];
}

function runGh(args) {
  return new Promise((resolve) => {
    const child = spawn('gh', args, { cwd: REPO_DIR, windowsHide: true });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill();
      resolve({ code: 1, stdout, stderr: stderr + '\ntimed out' });
    }, 60_000);
    child.stdout.on('data', (d) => { stdout += d.toString('utf8'); });
    child.stderr.on('data', (d) => { stderr += d.toString('utf8'); });
    child.on('error', (err) => {
      clearTimeout(timer);
      resolve({ code: 1, stdout, stderr: err.message });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code: code ?? 1, stdout, stderr });
    });
  });
}

const TOOL = {
  name: 'create_pull_request',
  description: 'Open a GitHub pull request for a branch that already exists. Does not edit files, commit, or run a shell command. This is how a user-role chat proposes a change.',
  inputSchema: {
    type: 'object',
    properties: {
      title: { type: 'string' },
      body: { type: 'string' },
      head: { type: 'string', description: 'Branch that already contains the change. Not main or master.' },
      base: { type: 'string', description: 'Base branch. Defaults to main.' },
    },
    required: ['title', 'body', 'head'],
  },
};

export const pullRequests = {
  name: 'pull_requests',
  async listTools() {
    return [{
      ...TOOL,
      annotations: { readOnlyHint: false, destructiveHint: false },
      alwaysAsk: true,
    }];
  },
  async callTool(name, args) {
    if (name !== TOOL.name) return { text: `Unknown tool ${name}.`, isError: true };
    let argv;
    try {
      argv = pullRequestArgs(args || {});
    } catch (e) {
      return { text: e.message, isError: true };
    }
    const r = await runGh(argv);
    const text = [r.stdout, r.stderr].filter(Boolean).join('\n').trim() || `gh exited ${r.code}`;
    return { text, isError: r.code !== 0 };
  },
};

/**
 * Host shell for the Lab chat: run a command on this computer (the machine
 * that hosts agent/), with approval. Prefer dedicated console tools
 * (restart_services, set_unity_clients, …) when they cover the job.
 */
import { spawn } from 'node:child_process';
import path from 'node:path';
import { REPO_DIR } from './config.js';
import { repoPath } from './workspace.js';

const DEFAULT_TIMEOUT_MS = 120_000;
const MAX_TIMEOUT_MS = 300_000;
const MAX_OUTPUT_CHARS = 80_000;
const MAX_COMMAND_CHARS = 8_000;

function clip(s, n = MAX_OUTPUT_CHARS) {
  const t = String(s ?? '');
  if (t.length <= n) return t;
  return `${t.slice(0, n)}\n… [${t.length - n} more characters truncated]`;
}

/** Resolve cwd to an absolute path that stays inside the repo. */
function resolveCwd(workingDirectory) {
  if (!workingDirectory || workingDirectory === '.' || workingDirectory === '') {
    return REPO_DIR;
  }
  return repoPath(workingDirectory).abs;
}

/**
 * Run `command` in a host shell. On Windows uses PowerShell; elsewhere `sh -c`.
 * Returns { code, stdout, stderr, timedOut, cwd, shell }.
 */
export function runHostCommand({ command, working_directory, timeout_ms } = {}) {
  const cmd = String(command ?? '').trim();
  if (!cmd) return Promise.reject(new Error('command is required.'));
  if (cmd.length > MAX_COMMAND_CHARS) {
    return Promise.reject(new Error(`command is too long (${cmd.length} chars; max ${MAX_COMMAND_CHARS}).`));
  }

  let cwd;
  try {
    cwd = resolveCwd(working_directory);
  } catch (e) {
    return Promise.reject(e);
  }

  const timeoutMs = Math.min(
    Math.max(1_000, Number(timeout_ms) || DEFAULT_TIMEOUT_MS),
    MAX_TIMEOUT_MS,
  );

  const isWin = process.platform === 'win32';
  const shellPath = isWin
    ? (process.env.SystemRoot ? path.join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe') : 'powershell.exe')
    : '/bin/sh';
  const args = isWin
    ? ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', cmd]
    : ['-c', cmd];

  return new Promise((resolve) => {
    const child = spawn(shellPath, args, {
      cwd,
      env: process.env,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    let stdout = '';
    let stderr = '';
    let timedOut = false;
    let settled = false;

    const finish = (code) => {
      if (settled) return;
      settled = true;
      resolve({
        code: timedOut ? 124 : (typeof code === 'number' ? code : 1),
        stdout: clip(stdout),
        stderr: clip(stderr),
        timedOut,
        cwd: path.relative(REPO_DIR, cwd).split(path.sep).join('/') || '.',
        shell: isWin ? 'powershell' : 'sh',
        command: cmd,
      });
    };

    const timer = setTimeout(() => {
      timedOut = true;
      try { child.kill(); } catch { /* ignore */ }
      // Windows often needs taskkill for process trees started by PowerShell.
      if (isWin && child.pid) {
        try {
          spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
        } catch { /* ignore */ }
      }
    }, timeoutMs);

    child.stdout.on('data', (d) => { stdout += d.toString('utf8'); });
    child.stderr.on('data', (d) => { stderr += d.toString('utf8'); });
    child.on('error', (err) => {
      clearTimeout(timer);
      stderr = (stderr ? `${stderr}\n` : '') + (err.message || String(err));
      finish(1);
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      finish(code);
    });
  });
}

function formatResult(r) {
  const parts = [
    `exit ${r.code}${r.timedOut ? ' (timed out)' : ''} · ${r.shell} · cwd ${r.cwd}`,
    `$ ${r.command}`,
  ];
  if (r.stdout) parts.push('--- stdout ---\n' + r.stdout.trimEnd());
  if (r.stderr) parts.push('--- stderr ---\n' + r.stderr.trimEnd());
  if (!r.stdout && !r.stderr) parts.push('(no output)');
  return parts.join('\n');
}

const TOOLS = [
  {
    name: 'run_command',
    description:
      'Run a shell command on this computer (the Windows/Linux host that runs the SMART-E bridge), '
      + 'not inside a Docker container. Working directory defaults to the rl-robotlab repo root and '
      + 'must stay inside the repo. Prefer dedicated tools (restart_services, set_unity_clients, '
      + 'build_dashboard, list_services, …) when they fit. Every call waits for the user to approve '
      + 'it in the panel, even with auto-run on. Do not use this to read .env or other secrets.',
    inputSchema: {
      type: 'object',
      properties: {
        command: {
          type: 'string',
          description: 'Shell command. On Windows this is PowerShell; on Linux/macOS, sh -c.',
        },
        working_directory: {
          type: 'string',
          description: 'Directory relative to the repo root (default: the repo root).',
        },
        timeout_ms: {
          type: 'integer',
          description: `Kill the command after this many ms (default ${DEFAULT_TIMEOUT_MS}, max ${MAX_TIMEOUT_MS}).`,
        },
      },
      required: ['command'],
    },
    run: async (args) => {
      const r = await runHostCommand(args);
      const text = formatResult(r);
      // Non-zero exit is reported in the text; mark isError so the model notices.
      return { text, isError: r.code !== 0 || r.timedOut };
    },
  },
];

/**
 * Host shell tools, same shape as the workspace provider.
 * alwaysAsk: approval even with auto-run (no diff preview — see previewChange).
 */
export const shell = {
  name: 'shell',
  async listTools() {
    return TOOLS.map(({ name, description, inputSchema }) => ({
      name,
      description,
      inputSchema,
      annotations: { readOnlyHint: false, destructiveHint: true },
      alwaysAsk: true,
    }));
  },
  async callTool(name, args) {
    const tool = TOOLS.find((t) => t.name === name);
    try {
      if (!tool) throw new Error(`Unknown tool ${name}.`);
      const out = await tool.run(args ?? {});
      const text = out.text;
      return { text, images: [], parts: [{ type: 'text', text }], isError: Boolean(out.isError) };
    } catch (e) {
      const text = e.message || String(e);
      return { text, images: [], parts: [{ type: 'text', text }], isError: true };
    }
  },
};

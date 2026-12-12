// Clone a Unity gym scene, strip its ROS node, and drop an mjlab ONNX
// policy in for Sentis. Host-only: it runs Unity.exe against unity6.6.
// Procedure: skills/deploy-sentis-gym/SKILL.md. Contract: docs/jetracer-onnx-contract.md.

import { execFile } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { z } from 'zod';
import { list } from '../api.js';
import { REPO_ROOT, powershell } from '../docker.js';
import { confirmArg, currentRobotMeta, defineTool, requireConfirm, resolveRow } from '../util.js';

const PROJECT = path.join(REPO_ROOT, 'unity6.6');
const SAVED_MODELS = path.join(REPO_ROOT, '..', 'saved_models');
const SOURCE_SCENE = 'Assets/Scenes/real2sim-home-track-mujoco.unity';
const DEST_SCENE = 'Assets/Scenes/real2sim-home-track-mujoco-sentis.unity';
const HOME_TASK = 'Mjlab-Real2SimFences-Flat-JetRacer';

const WCOURSE_TASK = 'Mjlab-WCourse-Flat-JetRacer';
const SCENE_TASK = {
  'real2sim-home-track-mujoco': HOME_TASK,
  'w-course-jetracer': WCOURSE_TASK,
  'w-course': WCOURSE_TASK,
};

function taskForScene(sceneName) {
  if (SCENE_TASK[sceneName]) return SCENE_TASK[sceneName];
  if (/w-course/i.test(sceneName)) return WCOURSE_TASK;
  return HOME_TASK;
}

function mediaRoots() {
  const roots = Object.values(currentRobotMeta())
    .filter((r) => r.media_prefix && r.saved_models_subdir && r.media_prefix !== '/saved_models/')
    .map((r) => [r.media_prefix, path.join(SAVED_MODELS, r.saved_models_subdir)]);
  return [...roots, ['/saved_models/', SAVED_MODELS]];
}

function hostPath(stored) {
  if (!stored || typeof stored !== 'string') return null;
  if (path.isAbsolute(stored) && fs.existsSync(stored)) return stored;
  const root = mediaRoots().find(([prefix]) => stored.startsWith(prefix));
  if (!root) return null;
  return path.join(root[1], ...stored.slice(root[0].length).split('/').filter(Boolean));
}

function unityExe() {
  if (process.env.UNITY_EDITOR && fs.existsSync(process.env.UNITY_EDITOR)) return process.env.UNITY_EDITOR;
  const versionFile = path.join(PROJECT, 'ProjectSettings', 'ProjectVersion.txt');
  const text = fs.readFileSync(versionFile, 'utf8');
  const version = /^m_EditorVersion:\s*(\S+)/m.exec(text)?.[1];
  if (!version) throw new Error(`no m_EditorVersion in ${versionFile}`);
  const exe = path.join(process.env.ProgramFiles || 'C:\\Program Files', 'Unity', 'Hub', 'Editor', version, 'Editor', 'Unity.exe');
  if (!fs.existsSync(exe)) throw new Error(`Unity ${version} not found at ${exe}`);
  return exe;
}

function projectLocked() {
  const lock = path.join(PROJECT, 'Temp', 'UnityLockfile');
  if (!fs.existsSync(lock)) return false;
  try {
    const fd = fs.openSync(lock, 'r+');
    fs.closeSync(fd);
    return false;
  } catch {
    return true;
  }
}

function checkOnnxShapes(file) {
  const code = [
    'import sys',
    'try:',
    '    import onnx',
    'except Exception as e:',
    '    print("NO_ONNX", e)',
    '    sys.exit(0)',
    'm = onnx.load(sys.argv[1])',
    'def dims(v):',
    '    sh = v.type.tensor_type.shape.dim',
    '    return [d.dim_value if d.dim_value else -1 for d in sh]',
    'ins = [(i.name, dims(i)) for i in m.graph.input if i.type.tensor_type.shape.dim]',
    'outs = [(o.name, dims(o)) for o in m.graph.output if o.type.tensor_type.shape.dim]',
    'print("IN", ins)',
    'print("OUT", outs)',
    'ok = any(s and s[-1] == 31 for _, s in ins) and any(s and s[-1] == 2 for _, s in outs)',
    'sys.exit(0 if ok else 3)',
  ].join('\n');
  return new Promise((resolve, reject) => {
    execFile('python', ['-c', code, file], { windowsHide: true, timeout: 60000 }, (err, stdout, stderr) => {
      const out = `${stdout || ''}${stderr || ''}`.trim();
      if (err && err.code === 'ENOENT') {
        resolve({ checked: false, reason: 'python is not on PATH', output: out });
        return;
      }
      if (out.startsWith('NO_ONNX')) {
        resolve({ checked: false, reason: out, output: out });
        return;
      }
      if (err && err.code !== 3 && !/exit code 3/.test(String(err))) {
        // execFile sets err.code to the exit status number on Windows sometimes, or a string.
      }
      const status = err && typeof err.code === 'number' ? err.code : (err ? 1 : 0);
      if (status === 3) {
        reject(new Error(`ONNX is not 31 -> 2 (${out}). Refusing to copy it onto the gym.`));
        return;
      }
      if (status !== 0) {
        resolve({ checked: false, reason: err.message, output: out });
        return;
      }
      resolve({ checked: true, output: out });
    });
  });
}

async function pickModel(modelId, sceneName) {
  const models = await list('/get_models');
  if (modelId) return resolveRow(models, modelId, 'model');
  const task = taskForScene(sceneName);
  const candidates = models
    .filter((m) => m.task_id === task && m.onnx_location && (m.obs_dim == null || m.obs_dim === 31) && (m.act_dim == null || m.act_dim === 2))
    .sort((a, b) => String(b.updated_at || b.create_date || '').localeCompare(String(a.updated_at || a.create_date || '')));
  const onDisk = candidates.find((m) => {
    const p = hostPath(m.onnx_location);
    return p && fs.existsSync(p);
  });
  if (!onDisk) {
    throw new Error(`No ${task} model with a 31x2 onnx_location on this host. Pass model or onnx_path.`);
  }
  return onDisk;
}

function minWheelVel(taskId) {
  return /WCourse/i.test(String(taskId || '')) ? 6 : -10;
}

export async function deploySentisScene({ confirm, model, onnx_path, scene, overwrite = false, timeout_minutes = 15 }) {
    requireConfirm(confirm, 'Cloning a Sentis scene and replacing StreamingAssets/policy.onnx');
    if (!fs.existsSync(path.join(PROJECT, 'ProjectSettings', 'ProjectVersion.txt'))) {
      throw new Error(`Unity project not found at ${PROJECT}`);
    }
    if (projectLocked()) {
      throw new Error('unity6.6 is open in the Unity editor (Temp/UnityLockfile). Close it and retry.');
    }

    const sceneName = (scene || 'real2sim-home-track-mujoco').replace(/\.unity$/i, '').replace(/^.*[\\/]/, '');
    if (!/^[A-Za-z0-9._-]+$/.test(sceneName)) throw new Error(`unsafe scene name ${JSON.stringify(sceneName)}`);
    const sourceRel = `Assets/Scenes/${sceneName}.unity`;
    const destRel = `Assets/Scenes/${sceneName}-sentis.unity`;
    if (!fs.existsSync(path.join(PROJECT, sourceRel))) throw new Error(`source scene missing: ${sourceRel}`);
    const destAbs = path.join(PROJECT, destRel);
    if (fs.existsSync(destAbs) && !overwrite) {
      throw new Error(`${destRel} already exists. Pass overwrite: true to replace it.`);
    }

    const steps = [];
    let chosen = null;
    let srcOnnx = onnx_path ? path.resolve(onnx_path) : null;
    if (!srcOnnx) {
      chosen = await pickModel(model, sceneName);
      if (chosen.obs_dim != null && chosen.obs_dim !== 31) {
        throw new Error(`model ${chosen._id} obs_dim is ${chosen.obs_dim}, expected 31`);
      }
      if (chosen.act_dim != null && chosen.act_dim !== 2) {
        throw new Error(`model ${chosen._id} act_dim is ${chosen.act_dim}, expected 2`);
      }
      srcOnnx = hostPath(chosen.onnx_location);
      if (!srcOnnx || !fs.existsSync(srcOnnx)) {
        throw new Error(`onnx_location ${chosen.onnx_location} is not a file on this host (${srcOnnx || 'unmapped'}).`);
      }
      steps.push(`model ${chosen._id} task ${chosen.task_id || ''} onnx ${chosen.onnx_location}`);
    } else if (!fs.existsSync(srcOnnx)) {
      throw new Error(`onnx_path not found: ${srcOnnx}`);
    } else {
      steps.push(`onnx_path ${srcOnnx}`);
    }

    const shape = await checkOnnxShapes(srcOnnx);
    steps.push(shape.checked ? `onnx shape check 31 -> 2 (${shape.output})` : `onnx shape check skipped (${shape.reason})`);

    const streaming = path.join(PROJECT, 'Assets', 'StreamingAssets');
    fs.mkdirSync(streaming, { recursive: true });
    const policyOnnx = path.join(streaming, 'policy.onnx');
    fs.copyFileSync(srcOnnx, policyOnnx);
    steps.push(`copied ${srcOnnx} -> ${policyOnnx} (${fs.statSync(policyOnnx).size} bytes)`);

    const taskId = chosen?.task_id || taskForScene(sceneName) || '';
    const minVel = minWheelVel(taskId);
    const note = [
      chosen ? `model ${chosen._id}` : `file ${path.basename(srcOnnx)}`,
      taskId && `task ${taskId}`,
      `minReverseWheelVel ${minVel}`,
    ].filter(Boolean).join('; ');
    fs.writeFileSync(path.join(streaming, 'policy.source.txt'), `${note}\nsource: ${srcOnnx}\n`, 'utf8');

    const logFile = path.join(PROJECT, 'Logs', 'sentis-scene.log');
    const stepsFile = path.join(PROJECT, 'Logs', 'sentis-scene-steps.log');
    fs.mkdirSync(path.dirname(logFile), { recursive: true });
    const exe = unityExe();
    const envPrefix = [
      `$env:SENTIS_SOURCE_SCENE = ${ps(sourceRel)}`,
      `$env:SENTIS_DEST_SCENE = ${ps(destRel)}`,
      `$env:SENTIS_ONNX = ${ps(srcOnnx)}`,
      `$env:SENTIS_MIN_WHEEL_VEL = '${minVel}'`,
      `$env:SENTIS_POLICY_NOTE = ${ps(note)}`,
      `$env:SENTIS_OVERWRITE = '${overwrite ? '1' : '0'}'`,
    ].join('; ');
    const args = ['-batchmode', '-nographics', '-quit', '-projectPath', PROJECT, '-executeMethod', 'BuildSentisScene.Run', '-logFile', logFile];
    const argList = args.map(ps).join(', ');
    steps.push(`Unity ${exe} -executeMethod BuildSentisScene.Run`);
    const output = await powershell(
      ['-Command', `${envPrefix}; $p = Start-Process -FilePath ${ps(exe)} -ArgumentList @(${argList}) -PassThru -Wait; exit $p.ExitCode`],
      { timeoutMs: (timeout_minutes + 2) * 60 * 1000, okCodes: [0] },
    );

    const editorSteps = fs.existsSync(stepsFile) ? fs.readFileSync(stepsFile, 'utf8').trim() : '';
    if (!fs.existsSync(destAbs)) {
      throw new Error(`Unity exited but ${destRel} is missing. Log: ${logFile}\n${editorSteps}`);
    }
    const sentis = path.join(streaming, 'policy.sentis');
    if (!fs.existsSync(sentis)) {
      throw new Error(`Unity exited but policy.sentis is missing. Log: ${logFile}\n${editorSteps}`);
    }
    steps.push('editor steps follow');
    return {
      scene: destRel,
      source_scene: sourceRel,
      onnx: policyOnnx,
      sentis,
      model: chosen ? { id: String(chosen._id), task_id: chosen.task_id || null, onnx_location: chosen.onnx_location } : null,
      min_reverse_wheel_vel: minVel,
      steps,
      editor_log: editorSteps,
      unity_stdout: String(output).trim().slice(-500),
      note: 'Play the -sentis scene in the editor. A player uses policy.sentis. The source scene still has RosNode. This does not build a gym exe.',
    };
}

export function register(server) {
  defineTool(server, 'deploy_sentis_scene', {
    title: 'Clone a gym scene onto Sentis',
    description: 'Host-only. Clones a Unity scene (default real2sim-home-track-mujoco), deletes its RosNode / SimController, '
      + 'adds SentisCarDriver, and copies an mjlab ONNX (31 inputs, 2 outputs) to unity6.6/Assets/StreamingAssets/policy.onnx '
      + 'plus policy.sentis for a player. Binds the graph in the editor. Does not start training and does not edit the source scene. '
      + 'Follow skills/deploy-sentis-gym/SKILL.md. The destination scene name must end with -sentis so play mode does not open ROS. '
      + 'Requires confirm: true. Close the Unity editor on unity6.6 first.',
    destructive: true,
    input: {
      confirm: confirmArg,
      model: z.string().optional().describe('Model id (full or the last 8+ characters). Default: newest on-disk 31x2 export for the scene task.'),
      onnx_path: z.string().optional().describe('Host path to an .onnx file. Overrides model.'),
      scene: z.string().optional().describe('Source scene file name under Assets/Scenes, without .unity. Default real2sim-home-track-mujoco.'),
      overwrite: z.boolean().optional().describe('Replace the destination scene and StreamingAssets policy if they exist. Default false.'),
      timeout_minutes: z.number().int().min(2).max(40).optional().describe('Editor batch time. Default 15.'),
    },
  }, (args) => deploySentisScene(args));
}

function ps(value) {
  return `'${String(value).replace(/'/g, "''")}'`;
}

export const __test = { hostPath, minWheelVel, SOURCE_SCENE, DEST_SCENE };

"""SMART-E Skill-Improvement A/B Proposer.

Replaces the arXiv-paper proposal loop with continuous, evidence-driven A/B
experimentation across the lab's critical robot skills (velocity tracking,
standing/recovery, jump landings, camera/lidar driving, etc.).

Each cycle:
  1. Records outcome summaries from any newly finished `db.experiments` into
     `db.research_notes` so future cycles build on real results.
  2. Checks active-experiment depth (default max 1 active experiment so the
     single GPU's idle queue stays clean), daily rate limit, and monthly LLM
     budget.
  3. Inspects live lab state: robot manifests, online workers, gyms + their
     current defaults, recent EVAL/TRAIN performance, reward-term catalogs /
     reward code, and prior A/B experiment outcomes.
  4. Asks Claude to pick ONE high-leverage skill gap and design ONE isolated
     A/B experiment (`control` = current gym defaults; `arm` = one concrete
     reward-design, stage-setting, or experiment-design change), with
     pre-registered `primary_metric`, `min_effect`, and `guardrails`.
  5. Validates the candidate (including static/AST linting of reward code and
     schema checks on settings) with up to 2 self-revision retries, saves any
     candidate design version, and queues the experiment (`status="queued"`,
     `auto_threshold=None`) for `experiment-engine` to run at idle priority and
     propose winners on the Lab -> Experiments tab.
"""
from __future__ import annotations

import ast
import datetime
import json
import math
import os
import re
import time
import traceback
from typing import Any, Dict, List, Optional, Tuple

from bson import ObjectId

from rl_agent import job_queue, reward_designs, robots_registry
from rl_agent.experiments import model as exp_model

from . import constants, researcher

AGENT_SKILL_PROPOSER = "madscientist.skill_proposer"
DEFAULT_MAX_ACTIVE_EXPERIMENTS = 1
DEFAULT_SKILL_CYCLE_INTERVAL_SECONDS = 2 * 60 * 60  # 2h
ALLOWED_LEVERS = ("reward_design", "stage_settings", "experiment_design")

_RESTRICTED_CALLS = {"eval", "exec", "compile", "__import__", "open", "input"}


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _id_filter(value: Any) -> Dict[str, Any]:
    s = str(value)
    return {"_id": {"$in": [ObjectId(s), s]}} if ObjectId.is_valid(s) else {"_id": s}


def _robot_filter(robot: str) -> Dict[str, Any]:
    return {"robot": {"$in": [None, "roboracer"]}} if robot == "roboracer" else {"robot": robot}


def _strip_prefix(robot: str, task: Any) -> str:
    s = str(task or "")
    return s[len(robot) + 1:] if s.startswith(f"{robot}:") else s


def _catalog_func_names(catalog_doc: Dict[str, Any]) -> List[str]:
    raw = (catalog_doc or {}).get("functions")
    if isinstance(raw, dict):
        return sorted(str(k) for k in raw.keys())
    if isinstance(raw, list):
        names = [str(item["name"]) for item in raw if isinstance(item, dict) and item.get("name")]
        return sorted(set(names))
    return []


def _gym_reward_defaults_map(gym: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = (gym or {}).get("reward_defaults")
    out: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw, dict):
        items = raw.items()
    elif isinstance(raw, list):
        items = ((item.get("name"), item) for item in raw if isinstance(item, dict) and item.get("name"))
    else:
        return out
    for tname, tcfg in items:
        if not isinstance(tcfg, dict):
            continue
        params = {}
        for pk, pv in (tcfg.get("params") or {}).items():
            if pk == "asset_cfg":
                continue
            params[pk] = pv
        out[str(tname)] = {"weight": tcfg.get("weight"), "func": tcfg.get("func"), "params": params}
    return out


# ---- Outcome ingestion into research_notes -------------------------------


def record_finished_experiment_notes(db) -> int:
    """Summarize newly finished experiments into `research_notes`."""
    recorded = 0
    cursor = db.experiments.find({
        "status": {"$in": ["proposed", "applied", "rejected", "reverted", "failed"]},
        "research_note_recorded": {"$ne": True},
    }).sort("ended_at", 1)

    for exp in cursor:
        exp_id = str(exp["_id"])
        res = exp.get("results") or {}
        dec = exp.get("decision") or {}
        plan = exp.get("plan") or {}
        lines = [
            f"Experiment {exp_id} ({exp.get('robot')} / {exp.get('gym_id')}) -> {exp.get('status')}",
            f"Title: {exp.get('title')}",
            f"Hypothesis: {exp.get('hypothesis')}",
            f"Metric: {plan.get('primary_metric')} ({plan.get('direction', 'higher')} is better, min_effect={plan.get('min_effect')})",
        ]
        for row in res.get("per_arm") or []:
            lines.append(
                f"  Arm {row.get('arm')} ({row.get('label')}): mean={row.get('mean')} sd={row.get('sd')} n={row.get('n')}"
            )
        for eff in res.get("effects") or []:
            lines.append(
                f"  Effect ({eff.get('label')} vs control): delta={eff.get('delta')} "
                f"CI=[{eff.get('ci_low')}, {eff.get('ci_high')}] p_adj={eff.get('p_adj')} -> {eff.get('reason')}"
            )
        if dec.get("reason"):
            lines.append(f"Decision: {dec.get('verdict')} ({dec.get('reason')})")
        if exp.get("error"):
            lines.append(f"Error: {exp.get('error')}")

        db[constants.COLL_RESEARCH_NOTES].insert_one({
            "at": _now(),
            "cycle_id": (exp.get("origin") or {}).get("cycle_id") or exp_id,
            "source_type": "experiment_outcome",
            "source_ref": exp_id,
            "robot": exp.get("robot"),
            "gym_id": exp.get("gym_id"),
            "text": "\n".join(lines)[:8000],
            "embedding": None,
            "tokens_used": 0,
            "cost_usd": 0.0,
        })
        db.experiments.update_one({"_id": exp["_id"]}, {"$set": {"research_note_recorded": True}})
        recorded += 1
    return recorded


# ---- Budget & rate-limit status ------------------------------------------


def fetch_skill_budget_status(
    db, *, monthly_budget_usd: float, max_proposals_per_day: int,
) -> Dict[str, Any]:
    now = _now()
    month_start = datetime.datetime(now.year, now.month, 1, tzinfo=datetime.timezone.utc)
    day_start = datetime.datetime(now.year, now.month, now.day, tzinfo=datetime.timezone.utc)

    base = researcher.fetch_budget_status(
        db, monthly_budget_usd=monthly_budget_usd, max_proposals_per_day=max_proposals_per_day,
    )
    spent_exp = 0.0
    try:
        agg = list(db.experiments.aggregate([
            {"$match": {"created_at": {"$gte": month_start}, "origin.by": "madscientist"}},
            {"$group": {"_id": None, "total": {"$sum": {"$ifNull": ["$cost_usd", 0.0]}}}},
        ]))
        if agg:
            spent_exp = float(agg[0].get("total") or 0.0)
    except Exception:  # noqa: BLE001
        spent_exp = 0.0

    exps_today = 0
    try:
        exps_today = db.experiments.count_documents({
            "created_at": {"$gte": day_start}, "origin.by": "madscientist",
        })
    except Exception:  # noqa: BLE001
        exps_today = 0

    spent_total = base["spent_this_month_usd"] + spent_exp
    return {
        "monthly_budget_usd": monthly_budget_usd,
        "spent_this_month_usd": spent_total,
        "remaining_this_month_usd": max(0.0, monthly_budget_usd - spent_total),
        "max_proposals_per_day": max_proposals_per_day,
        "experiments_today": exps_today,
        "can_propose_today": exps_today < max_proposals_per_day,
    }


# ---- Lab skill-gap context -----------------------------------------------


def _load_manifests() -> Dict[str, Dict[str, Any]]:
    try:
        return robots_registry.load_manifests()
    except Exception:  # noqa: BLE001
        return {}


def _experiment_design_schema_for(db, robot_id: str) -> Dict[str, Any]:
    if robot_id == "roboracer":
        try:
            from rl_agent.experiment_designs import SCHEMA as car_schema
            return {
                k: {"type": v.get("type"), "default": v.get("default"), "min": v.get("min"),
                    "max": v.get("max"), "doc": (v.get("doc") or "")[:160]}
                for k, v in car_schema.items()
                if not k.startswith("_section_") and isinstance(v, dict)
            }
        except Exception:  # noqa: BLE001
            return {}
    doc = db.experiment_design_schemas.find_one({"_id": robot_id}) or {}
    schema = doc.get("schema") or {}
    return {
        k: {"type": v.get("type"), "default": v.get("default"), "min": v.get("min"),
            "max": v.get("max"), "doc": (v.get("doc") or "")[:160]}
        for k, v in schema.items()
        if not k.startswith("_section_") and isinstance(v, dict)
    }


def _recent_eval_summary(db, robot_id: str, gym: Dict[str, Any]) -> List[Dict[str, Any]]:
    gym_id = str(gym["_id"])
    task_id = _strip_prefix(robot_id, gym.get("task_id") or gym_id)
    query: Dict[str, Any] = {**_robot_filter(robot_id), "status": "DONE", "job_type": "EVAL"}
    if robot_id == "roboracer":
        query["$or"] = [{"gym_id": gym_id}, {"gym_name": gym.get("name")}]
    else:
        query["$or"] = [{"gym_id": gym_id}, {"task_id": task_id}]
    rows = []
    for j in db.jobs.find(query, {
        "name": 1, "course_type": 1, "eval_results": 1, "mean_reward": 1,
        "mean_episode_length": 1, "reward_design_id": 1, "experiment_design_id": 1, "ended_at": 1,
    }).sort([("ended_at", -1), ("_id", -1)]).limit(3):
        rows.append({
            "job_id": str(j["_id"]),
            "course_type": j.get("course_type"),
            "eval_results": j.get("eval_results"),
            "mean_reward": j.get("mean_reward"),
            "reward_design_id": j.get("reward_design_id"),
            "experiment_design_id": j.get("experiment_design_id"),
        })
    if robot_id == "roboracer" and not rows:
        # Fall back to latest leaderboard_scores on models from this gym
        for m in db.models.find({"robot_type": "robotaxi", "course_type": gym.get("default_course_type") or "donut_camera"},
                                {"_id": 1, "avg_return": 1, "reward_design_name": 1}).sort("_id", -1).limit(3):
            rows.append({"model_id": str(m["_id"]), "avg_return": m.get("avg_return"),
                         "reward_design_name": m.get("reward_design_name")})
    return rows


def fetch_lab_skill_context(db, manifests: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Build a compact snapshot of robots, gyms, skill metrics, and past experiments."""
    manifests = manifests if manifests is not None else _load_manifests()
    live = set(job_queue.live_robots(db))

    robots_out = []
    gyms_by_id: Dict[str, Dict[str, Any]] = {}
    for rid, m in sorted(manifests.items()):
        engine = m.get("engine")
        if engine not in ("mjlab_rsl_rl", "tf_agents_unity"):
            continue
        cap = m.get("curriculum") or {}
        if not cap.get("budget_field") or not cap.get("checkpoint_field"):
            continue
        gate_metrics = list(cap.get("gate_metrics") or [])
        if not gate_metrics:
            continue
        if not robots_registry.experiments_enabled(m):
            continue

        gyms_list = list(db.gyms.find({**_robot_filter(rid), "archived": {"$ne": True}})
                         .sort([("updated_at", -1), ("_id", -1)]).limit(6))
        if not gyms_list:
            continue

        catalog_doc = db.reward_term_catalog.find_one({"_id": rid}) or {}
        term_names = _catalog_func_names(catalog_doc)[:35]
        ed_schema = _experiment_design_schema_for(db, rid)

        gym_summaries = []
        for g in gyms_list:
            gid = str(g["_id"])
            gyms_by_id[gid] = g
            default_rd = None
            if g.get("default_reward_design_id"):
                rd = db.reward_designs.find_one(_id_filter(g["default_reward_design_id"]),
                                                {"name": 1, "version": 1, "code": 1})
                if rd:
                    default_rd = {
                        "id": str(rd["_id"]), "name": rd.get("name"), "version": rd.get("version"),
                        "code": (rd.get("code") or "")[:1800],
                    }
            default_ed = None
            if g.get("default_experiment_design_id"):
                ed = db.experiment_designs.find_one(_id_filter(g["default_experiment_design_id"]),
                                                    {"name": 1, "version": 1, "fields": 1})
                if ed:
                    default_ed = {
                        "id": str(ed["_id"]), "name": ed.get("name"), "version": ed.get("version"),
                        "fields": ed.get("fields") or {},
                    }
            g_summary: Dict[str, Any] = {
                "gym_id": gid,
                "name": g.get("name"),
                "skill": g.get("skill") or g.get("default_course_type") or "driving",
                "task_id": g.get("task_id"),
                "default_reward_design": default_rd,
                "default_experiment_design": default_ed,
                "default_stage_settings": g.get("default_stage_settings") or {},
                "recent_evals": _recent_eval_summary(db, rid, g),
            }
            if engine == "mjlab_rsl_rl":
                rd_defaults = _gym_reward_defaults_map(g)
                g_summary["reward_defaults"] = dict(list(rd_defaults.items())[:35])
            else:
                g_summary["default_course_type"] = g.get("default_course_type")
                demos = list(db.demos.find(
                    {"archived": {"$ne": True}, "gym_name": g.get("name"), "num_steps": {"$gt": 0}},
                    {"_id": 1, "course": 1, "num_demos": 1, "num_steps": 1},
                ).sort([("collected_at", -1), ("_id", -1)]).limit(3))
                g_summary["matching_demos"] = [
                    {"demo_id": str(d["_id"]), "course": d.get("course"),
                     "num_demos": d.get("num_demos"), "num_steps": d.get("num_steps")}
                    for d in demos
                ]
                if not default_rd:
                    ex_rd = db.reward_designs.find_one(
                        {**_robot_filter(rid), "archived": {"$ne": True}},
                        {"name": 1, "code": 1},
                        sort=[("updated_at", -1), ("_id", -1)],
                    )
                    if ex_rd and ex_rd.get("code"):
                        g_summary["example_reward_code"] = {
                            "name": ex_rd.get("name"),
                            "code": (ex_rd.get("code") or "")[:1500],
                        }
            gym_summaries.append(g_summary)

        robots_out.append({
            "robot": rid,
            "display_name": m.get("display_name") or rid,
            "engine": engine,
            "worker_online": rid in live,
            "budget_field": cap.get("budget_field"),
            "gate_metrics": gate_metrics,
            "stage_settings_schema": cap.get("stage_settings") or {},
            "reward_term_functions": term_names,
            "experiment_design_schema": {k: ed_schema[k] for k in list(ed_schema)[:25]},
            "gyms": gym_summaries,
        })

    recent_experiments = []
    for e in db.experiments.find({}, {
        "title": 1, "robot": 1, "gym_id": 1, "status": 1, "hypothesis": 1,
        "arms": 1, "control": 1, "decision": 1, "results.effects": 1, "error": 1,
    }).sort([("created_at", -1), ("_id", -1)]).limit(15):
        recent_experiments.append({
            "id": str(e["_id"]),
            "robot": e.get("robot"),
            "gym_id": e.get("gym_id"),
            "title": e.get("title"),
            "status": e.get("status"),
            "hypothesis": e.get("hypothesis"),
            "verdict": (e.get("decision") or {}).get("verdict"),
            "reason": (e.get("decision") or {}).get("reason"),
            "effects": (e.get("results") or {}).get("effects"),
            "error": e.get("error"),
        })

    recent_notes = [
        {"at": str(n.get("at")), "source_type": n.get("source_type"), "text": (n.get("text") or "")[:600]}
        for n in db[constants.COLL_RESEARCH_NOTES].find(
            {"source_type": {"$in": ["experiment_outcome", "experiment_proposed"]}}
        ).sort("at", -1).limit(10)
    ]

    return {
        "robots": robots_out,
        "gyms_by_id": gyms_by_id,
        "recent_experiments": recent_experiments,
        "recent_notes": recent_notes,
    }


# ---- Reward & field validation -------------------------------------------


def validate_mjlab_reward_code(db, robot_id: str, gym: Dict[str, Any], code: str) -> List[str]:
    """Static + AST + catalog check for mjlab `TERMS = {...}` code."""
    errors: List[str] = []
    if not isinstance(code, str) or not code.strip():
        return ["reward_design_code must be a non-empty Python string"]
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"SyntaxError at line {e.lineno}: {e.msg}"]

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                mod = (alias.name or "").split(".")[0]
                if mod not in ("math",):
                    errors.append(f"disallowed import {alias.name!r}; only math or built-in terms allowed")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _RESTRICTED_CALLS:
            errors.append(f"restricted call {node.func.id}()")

    ns: Dict[str, Any] = {"__builtins__": reward_designs.REWARD_DESIGN_NAMESPACE_BUILTINS, "math": math}
    try:
        exec(compile(tree, "<smart-e-reward>", "exec"), ns, ns)  # noqa: S102
    except Exception as e:  # noqa: BLE001
        return errors + [f"compile/exec failed: {type(e).__name__}: {e}"]

    terms = ns.get("TERMS")
    if not isinstance(terms, dict):
        return errors + ["code must define a top-level TERMS dict"]
    if not terms:
        return errors + ["TERMS must change at least one term (non-empty dict)"]

    catalog_doc = db.reward_term_catalog.find_one({"_id": robot_id}) or {}
    catalog_funcs = set(_catalog_func_names(catalog_doc))
    custom_funcs = {k[5:] for k, v in ns.items() if k.startswith("term_") and callable(v)}
    default_terms = set(_gym_reward_defaults_map(gym)) or set(gym.get("reward_terms") or [])

    for name, spec in terms.items():
        if not isinstance(name, str):
            errors.append(f"TERMS key {name!r} must be a string")
            continue
        if spec is None:
            if default_terms and name not in default_terms:
                errors.append(f"TERMS[{name!r}]=None drops an unknown term (not in task reward_defaults)")
            continue
        if not isinstance(spec, dict):
            errors.append(f"TERMS[{name!r}] must be None or a dict")
            continue
        bad_keys = set(spec) - {"weight", "params", "func"}
        if bad_keys:
            errors.append(f"TERMS[{name!r}] has unknown keys {sorted(bad_keys)}; use weight, params, func")
        if "weight" in spec:
            w = spec["weight"]
            if isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(w):
                errors.append(f"TERMS[{name!r}].weight must be a finite number")
        if "params" in spec and not isinstance(spec["params"], dict):
            errors.append(f"TERMS[{name!r}].params must be a dict")
        if "func" in spec:
            fn = spec["func"]
            if not isinstance(fn, str) or (fn not in catalog_funcs and fn not in custom_funcs):
                errors.append(f"TERMS[{name!r}].func={fn!r} not in reward_term_catalog or term_<name>()")
        elif default_terms and name not in default_terms:
            errors.append(f"TERMS[{name!r}] adds a new term without specifying 'func'")
    return errors


def validate_candidate(
    db, candidate: Dict[str, Any], context: Dict[str, Any], manifests: Dict[str, Dict[str, Any]],
) -> List[str]:
    errors: List[str] = []
    if not isinstance(candidate, dict):
        return ["response must be a JSON object"]

    robot_id = str(candidate.get("robot") or "").strip()
    manifest = manifests.get(robot_id)
    if not manifest or manifest.get("engine") not in ("mjlab_rsl_rl", "tf_agents_unity"):
        return [f"unknown or unsupported robot {robot_id!r}"]
    if not robots_registry.experiments_enabled(manifest):
        return [f"{robot_id} experiments are held (experiments.enabled: false)"]
    cap = manifest.get("curriculum") or {}
    gate_metrics = set(cap.get("gate_metrics") or [])

    gym_id = str(candidate.get("gym_id") or "").strip()
    gym = context["gyms_by_id"].get(gym_id)
    if not gym:
        return [f"gym_id {gym_id!r} not found in active gyms for {robot_id}"]

    title = str(candidate.get("title") or "").strip()
    hypothesis = str(candidate.get("hypothesis") or "").strip()
    if not title:
        errors.append("title is required")
    if not hypothesis:
        errors.append("hypothesis is required")

    budget = candidate.get("budget")
    if isinstance(budget, bool) or not isinstance(budget, int) or not (100 <= budget <= 100000):
        errors.append("budget must be an integer between 100 and 100000")
    seeds = candidate.get("seeds", 3)
    if isinstance(seeds, bool) or not isinstance(seeds, int) or not (2 <= seeds <= 5):
        errors.append("seeds must be an integer between 2 and 5")

    primary = str(candidate.get("primary_metric") or "").strip()
    if primary not in gate_metrics:
        errors.append(f"primary_metric {primary!r} must be one of {sorted(gate_metrics)}")
    direction = candidate.get("direction")
    if direction is not None and direction not in ("higher", "lower"):
        errors.append("direction must be 'higher' or 'lower'")
    min_effect = candidate.get("min_effect", 0.0)
    if isinstance(min_effect, bool) or not isinstance(min_effect, (int, float)) or min_effect < 0:
        errors.append("min_effect must be a number >= 0")

    for i, g in enumerate(candidate.get("guardrails") or []):
        if not isinstance(g, dict) or g.get("metric") not in gate_metrics:
            errors.append(f"guardrails[{i}].metric must be one of {sorted(gate_metrics)}")
        elif isinstance(g.get("max_regression"), bool) or not isinstance(g.get("max_regression"), (int, float)) or g["max_regression"] < 0:
            errors.append(f"guardrails[{i}].max_regression must be >= 0")

    lever = str(candidate.get("lever") or "").strip()
    if lever not in ALLOWED_LEVERS:
        errors.append(f"lever must be one of {ALLOWED_LEVERS}")

    arm_label = str(candidate.get("arm_label") or "").strip()
    if not arm_label:
        errors.append("arm_label is required")

    if lever == "reward_design":
        code = candidate.get("reward_design_code")
        if manifest.get("engine") == "tf_agents_unity":
            res = reward_designs.lint_reward_design_code(code or "")
            if not res.get("ok"):
                errors.extend(res.get("errors") or ["roboracer reward_design_code failed lint"])
        else:
            errors.extend(validate_mjlab_reward_code(db, robot_id, gym, code or ""))
    elif lever == "stage_settings":
        settings = candidate.get("stage_settings")
        schema = cap.get("stage_settings") or {}
        if not schema:
            errors.append(f"{robot_id} has no stage_settings; pick reward_design or experiment_design")
        elif not isinstance(settings, dict) or not settings:
            errors.append("stage_settings must be a non-empty object")
        else:
            for k, v in settings.items():
                spec = schema.get(k)
                if not spec:
                    errors.append(f"unknown stage_setting {k!r} (valid: {sorted(schema)})")
                elif isinstance(v, bool) or not isinstance(v, (int, float)):
                    errors.append(f"stage_settings.{k} must be numeric")
                else:
                    if spec.get("integer") and not isinstance(v, int):
                        errors.append(f"stage_settings.{k} must be an integer")
                    if spec.get("min") is not None and v < spec["min"]:
                        errors.append(f"stage_settings.{k} must be >= {spec['min']}")
                    if spec.get("max") is not None and v > spec["max"]:
                        errors.append(f"stage_settings.{k} must be <= {spec['max']}")
            if settings == (gym.get("default_stage_settings") or {}):
                errors.append("stage_settings must differ from the gym's current default_stage_settings")
    elif lever == "experiment_design":
        fields = candidate.get("experiment_design_fields")
        schema = _experiment_design_schema_for(db, robot_id)
        if not isinstance(fields, dict) or not fields:
            errors.append("experiment_design_fields must be a non-empty object")
        elif schema:
            bad = [k for k in fields if k not in schema]
            if bad:
                errors.append(f"unknown experiment_design_fields keys {bad}")

    if robot_id == "roboracer":
        course = candidate.get("course_type") or gym.get("default_course_type") or "donut"
        if course in ("donut", "donut_no_hint", "donut_camera", "donut_camera_no_rays"):
            demo_id = candidate.get("demo_id") or gym.get("default_demo_id")
            if not demo_id:
                demo = db.demos.find_one({"archived": {"$ne": True}, "gym_name": gym.get("name"),
                                         "course": course, "num_steps": {"$gt": 0}})
                if not demo:
                    errors.append(f"no matching demos found for roboracer gym {gym.get('name')!r} on course {course!r}")
    return errors


# ---- Prompting & creation ------------------------------------------------


_SYSTEM_PROMPT = """You are SMART-E, the continuous skill-improvement engineer for rl-robotlab.
Instead of paper proposals, you drive continuous measurable improvement of critical robot skills via controlled A/B experiments (`control` vs 1 `arm`), executed at idle priority by `experiment-engine`.

CRITICAL RULES:
1. Pick ONE `(robot, gym_id)` with clear room for improvement on a critical skill (e.g., reducing `fall_rate`, raising `jump_landing_rate`, raising `mean_return` / velocity tracking, raising `score` or `goals_per_episode` on roboracer). Prefer robots where `worker_online` is true, and avoid repeating ideas already rejected/applied in `recent_experiments` or `recent_notes`.
2. Isolate ONE variable (`lever`):
   - `"reward_design"`: write a new `reward_design_code` (`TERMS = {...}` dict for `mjlab_rsl_rl` robots modifying/adding terms from `reward_defaults` / `reward_term_functions`; or `reward_standard` / `reward_success` / `reward_failure` Python functions for `roboracer`).
   - `"stage_settings"`: tune one or two keys in the robot's `stage_settings_schema` (only when `stage_settings_schema` is non-empty).
   - `"experiment_design"`: tune one or two hyperparameters from `experiment_design_schema` (e.g. learning rate, entropy coef, AWAC/demo ratio, batch size).
3. `control` is always the gym's current defaults; do not fabricate fields.
4. Keep idle budgets practical: e.g. `1500`–`4000` PPO iterations for `mjlab_rsl_rl`, `5000`–`15000` SAC iterations for `roboracer`, with `seeds: 3`.
5. Choose `primary_metric` and `guardrails` strictly from that robot's `gate_metrics`. Set `min_effect` realistically (> 0).

Return ONLY a single JSON object (no markdown fences, no commentary) with:
{
  "robot": "<robot id>",
  "gym_id": "<gym_id>",
  "skill": "<short skill name, e.g. jump_landing, flat_trot_stability, camera_cornering>",
  "title": "<short title, <= 80 chars>",
  "hypothesis": "<one falsifiable sentence: changing X improves Y by >= Z without hurting W>",
  "lever": "reward_design" | "stage_settings" | "experiment_design",
  "arm_label": "<short label for the variant arm>",
  "arm_name": "<saved design name if lever is reward_design or experiment_design>",
  "arm_description": "<short description of what changed and why>",
  "reward_design_code": "<required when lever == reward_design, else null>",
  "stage_settings": {"<key>": <number>} | null,
  "experiment_design_fields": {"<key>": <value>} | null,
  "course_type": "<optional roboracer course, e.g. donut_camera>",
  "demo_id": "<optional roboracer demo_id from matching_demos>",
  "budget": 3000,
  "seeds": 3,
  "primary_metric": "<metric from gate_metrics>",
  "direction": "higher" | "lower",
  "min_effect": 0.05,
  "guardrails": [{"metric": "<metric from gate_metrics>", "max_regression": 0.02}]
}"""


def _materialize_experiment(
    db, candidate: Dict[str, Any], context: Dict[str, Any],
    *, cycle_id: Any, cost_usd: float,
) -> Dict[str, Any]:
    now = _now()
    robot_id = candidate["robot"]
    gym_id = candidate["gym_id"]
    gym = context["gyms_by_id"][gym_id]
    lever = candidate["lever"]

    control_change: Dict[str, Any] = {}
    if gym.get("default_reward_design_id"):
        control_change["reward_design_id"] = str(gym["default_reward_design_id"])
    if gym.get("default_experiment_design_id"):
        control_change["experiment_design_id"] = str(gym["default_experiment_design_id"])
    if gym.get("default_stage_settings"):
        control_change["stage_settings"] = dict(gym["default_stage_settings"])

    arm_change = dict(control_change)
    if lever == "reward_design":
        rd_ins = db.reward_designs.insert_one({
            "robot": robot_id,
            "name": (candidate.get("arm_name") or candidate["title"])[:120],
            "description": (candidate.get("arm_description") or candidate["hypothesis"])[:1000],
            "code": candidate["reward_design_code"],
            "version": 1,
            "author": "smart-e",
            "archived": False,
            "created_at": now,
            "updated_at": now,
        })
        arm_change["reward_design_id"] = str(rd_ins.inserted_id)
    elif lever == "stage_settings":
        merged = dict(control_change.get("stage_settings") or {})
        merged.update(candidate["stage_settings"])
        arm_change["stage_settings"] = merged
    elif lever == "experiment_design":
        base_fields = {}
        if gym.get("default_experiment_design_id"):
            ed_doc = db.experiment_designs.find_one(_id_filter(gym["default_experiment_design_id"]))
            if ed_doc and isinstance(ed_doc.get("fields"), dict):
                base_fields = dict(ed_doc["fields"])
        base_fields.update(candidate["experiment_design_fields"])
        ed_ins = db.experiment_designs.insert_one({
            "robot": robot_id,
            "name": (candidate.get("arm_name") or candidate["title"])[:120],
            "description": (candidate.get("arm_description") or candidate["hypothesis"])[:1000],
            "fields": base_fields,
            "version": 1,
            "author": "smart-e",
            "archived": False,
            "created_at": now,
            "updated_at": now,
        })
        arm_change["experiment_design_id"] = str(ed_ins.inserted_id)

    primary = candidate["primary_metric"]
    direction = exp_model.direction(primary, candidate.get("direction"))
    plan: Dict[str, Any] = {
        "primary_metric": primary,
        "direction": direction,
        "min_effect": float(candidate.get("min_effect") or 0.0),
        "auto_threshold": None,  # propose winners for operator accept/reject on Lab -> Experiments
        "alpha": exp_model.DEFAULT_ALPHA,
        "guardrails": [
            {"metric": g["metric"], "max_regression": float(g["max_regression"]),
             **({"direction": g["direction"]} if g.get("direction") in ("higher", "lower") else {})}
            for g in (candidate.get("guardrails") or [])
        ],
        "eval": {"num_trials": 10} if robot_id == "roboracer" else {},
        "evaluator": "train_eval",
    }
    if robot_id == "roboracer":
        course = candidate.get("course_type") or gym.get("default_course_type") or "donut"
        plan["course_type"] = course
        demo_id = candidate.get("demo_id") or gym.get("default_demo_id")
        if not demo_id:
            demo = db.demos.find_one(
                {"archived": {"$ne": True}, "gym_name": gym.get("name"), "course": course, "num_steps": {"$gt": 0}},
                sort=[("collected_at", -1), ("_id", -1)],
            )
            if demo:
                demo_id = str(demo["_id"])
        if demo_id:
            plan["demo_id"] = str(demo_id)

    doc = {
        "title": candidate["title"][:200],
        "robot": robot_id,
        "kind": "design",
        "hypothesis": candidate["hypothesis"][:2000],
        "gym_id": gym_id,
        "budget": int(candidate["budget"]),
        "seeds": int(candidate.get("seeds") or exp_model.DEFAULT_SEEDS),
        "control": {"label": "current default", "change": control_change},
        "arms": [{"label": candidate["arm_label"][:80], "change": arm_change}],
        "plan": plan,
        "status": "queued",
        "jobs": [],
        "results": None,
        "decision": None,
        "apply": None,
        "error": None,
        "origin": {"by": "madscientist", "cycle_id": str(cycle_id), "skill": candidate.get("skill")},
        "cost_usd": cost_usd,
        "created_at": now,
        "updated_at": now,
    }
    ins = db.experiments.insert_one(doc)
    doc["_id"] = ins.inserted_id

    db[constants.COLL_RESEARCH_NOTES].insert_one({
        "at": now,
        "cycle_id": cycle_id,
        "source_type": "experiment_proposed",
        "source_ref": str(ins.inserted_id),
        "robot": robot_id,
        "gym_id": gym_id,
        "text": f"Queued A/B experiment {ins.inserted_id} ({robot_id}/{gym_id}): {doc['title']} — {doc['hypothesis']}",
        "embedding": None,
        "tokens_used": 0,
        "cost_usd": cost_usd,
    })
    db.audit_events.insert_one({
        "at": now,
        "by_agent": AGENT_SKILL_PROPOSER,
        "event": "experiment_queued",
        "experiment_id": str(ins.inserted_id),
        "detail": {"robot": robot_id, "gym_id": gym_id, "lever": lever, "title": doc["title"], "cost_usd": cost_usd},
    })
    return doc


def propose_one_cycle(
    db,
    anthropic_client,
    *,
    monthly_budget_usd: float = 250.0,
    max_proposals_per_day: int = 1,
    max_active_experiments: int = DEFAULT_MAX_ACTIVE_EXPERIMENTS,
    max_revisions: int = 2,
    manifests: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Run one skill-improvement A/B proposer cycle."""
    cycle_id = ObjectId()
    recorded = record_finished_experiment_notes(db)
    if recorded:
        print(f"skill_proposer: recorded {recorded} finished experiment outcome note(s).", flush=True)

    active = db.experiments.count_documents({"status": {"$in": list(exp_model.ACTIVE)}})
    if active >= max_active_experiments:
        print(
            f"skill_proposer: cycle skipped - {active} active experiment(s) "
            f">= max_active_experiments={max_active_experiments}.",
            flush=True,
        )
        return None

    budget = fetch_skill_budget_status(
        db, monthly_budget_usd=monthly_budget_usd, max_proposals_per_day=max_proposals_per_day,
    )
    if not budget["can_propose_today"]:
        print(
            f"skill_proposer: cycle skipped - experiments_today={budget['experiments_today']} "
            f">= max_proposals_per_day={max_proposals_per_day}.",
            flush=True,
        )
        return None
    if budget["remaining_this_month_usd"] <= 0.50:
        print(
            f"skill_proposer: cycle skipped - remaining_this_month_usd=${budget['remaining_this_month_usd']:.2f} too low.",
            flush=True,
        )
        return None

    loaded = manifests if manifests is not None else _load_manifests()
    context = fetch_lab_skill_context(db, manifests=loaded)
    if not context["robots"]:
        print("skill_proposer: cycle skipped - no eligible robots/gyms found.", flush=True)
        return None

    payload = {
        "robots": context["robots"],
        "recent_experiments": context["recent_experiments"],
        "recent_notes": context["recent_notes"],
    }
    user_prompt = (
        "Inspect the lab's robots, gyms, current defaults, recent eval metrics, and past experiments below. "
        "Pick the single highest-impact skill gap and return ONE A/B experiment JSON object.\n\n"
        + json.dumps(payload, indent=2, default=str)
    )
    messages: List[Dict[str, Any]] = [{"role": "user", "content": user_prompt}]
    total_in, total_out = 0, 0
    candidate: Optional[Dict[str, Any]] = None
    last_error = ""

    for attempt in range(max_revisions + 1):
        resp = researcher.call_anthropic_researcher(
            anthropic_client, _SYSTEM_PROMPT, messages, max_tokens=3000,
        )
        total_in += resp["input_tokens"]
        total_out += resp["output_tokens"]
        try:
            parsed = researcher.parse_proposal_response(resp["text"])
        except ValueError as exc:
            last_error = str(exc)
            if attempt >= max_revisions:
                break
            messages.append({"role": "assistant", "content": resp["text"]})
            messages.append({
                "role": "user",
                "content": f"Response was not valid JSON ({exc}). Return ONLY one raw JSON object.",
            })
            continue

        errs = validate_candidate(db, parsed, context, loaded)
        if not errs:
            candidate = parsed
            break
        last_error = "; ".join(errs)
        if attempt >= max_revisions:
            print(f"skill_proposer: aborted after {attempt + 1} attempts: {last_error}", flush=True)
            break
        messages.append({"role": "assistant", "content": resp["text"]})
        messages.append({
            "role": "user",
            "content": "Fix these validation errors and return ONLY the corrected JSON object:\n"
            + "\n".join(f"- {e}" for e in errs),
        })

    cost_usd = researcher._estimate_cost_usd(total_in, total_out)
    if candidate is None:
        print(f"skill_proposer: cycle aborted (cost=${cost_usd:.4f}): {last_error}", flush=True)
        return None

    exp_doc = _materialize_experiment(db, candidate, context, cycle_id=cycle_id, cost_usd=cost_usd)
    print(
        f"skill_proposer: queued A/B experiment {exp_doc['_id']} "
        f"({exp_doc['robot']}/{exp_doc['gym_id']}) title={exp_doc['title']!r} cost=${cost_usd:.4f}.",
        flush=True,
    )
    return exp_doc


def skill_loop(
    db,
    anthropic_client,
    *,
    poll_interval_seconds: int = DEFAULT_SKILL_CYCLE_INTERVAL_SECONDS,
    monthly_budget_usd: float = 250.0,
    max_proposals_per_day: int = 1,
    max_active_experiments: int = DEFAULT_MAX_ACTIVE_EXPERIMENTS,
    should_stop_fn=None,
):
    print(
        f"skill_proposer: starting loop, cycle interval={poll_interval_seconds}s, "
        f"max_proposals_per_day={max_proposals_per_day}, monthly_budget=${monthly_budget_usd:.2f}, "
        f"max_active_experiments={max_active_experiments}",
        flush=True,
    )
    while True:
        if should_stop_fn is not None and should_stop_fn():
            print("skill_proposer: stop signal received; exiting.", flush=True)
            return
        try:
            propose_one_cycle(
                db,
                anthropic_client,
                monthly_budget_usd=monthly_budget_usd,
                max_proposals_per_day=max_proposals_per_day,
                max_active_experiments=max_active_experiments,
            )
        except Exception as e:  # noqa: BLE001
            print(f"skill_proposer: uncaught cycle error: {type(e).__name__}: {e}\n{traceback.format_exc()}",
                  flush=True)
        slept = 0
        while slept < poll_interval_seconds:
            if should_stop_fn is not None and should_stop_fn():
                print("skill_proposer: stop signal received during sleep; exiting.", flush=True)
                return
            chunk = min(5, poll_interval_seconds - slept)
            time.sleep(chunk)
            slept += chunk

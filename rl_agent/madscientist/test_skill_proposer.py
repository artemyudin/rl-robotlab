"""Unit tests for SMART-E's skill-improvement A/B proposer (no Mongo, no network)."""
from __future__ import annotations

import copy
import datetime
import json
import pathlib
import sys
from types import SimpleNamespace

import pytest

_REPO = str(pathlib.Path(__file__).resolve().parents[2])
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from bson import ObjectId  # noqa: E402

from rl_agent.madscientist import constants, skill_proposer  # noqa: E402


def _matches(doc, query):
    for k, v in (query or {}).items():
        if k == "$and":
            if not all(_matches(doc, sub) for sub in v):
                return False
        elif k == "$or":
            if not any(_matches(doc, sub) for sub in v):
                return False
        else:
            val = doc
            for part in k.split("."):
                val = val.get(part) if isinstance(val, dict) else None
            if isinstance(v, dict):
                if "$in" in v and val not in v["$in"]:
                    return False
                if "$ne" in v and val == v["$ne"]:
                    return False
                if "$gt" in v and not (isinstance(val, (int, float)) and val > v["$gt"]):
                    return False
                if "$gte" in v and not (val is not None and val >= v["$gte"]):
                    return False
            elif val != v:
                return False
    return True


class _Cursor:
    def __init__(self, rows):
        self._rows = list(rows)

    def sort(self, key, direction=None):
        if isinstance(key, list):
            for k, d in reversed(key):
                self._rows.sort(key=lambda r: str(r.get(k) or ""), reverse=(d < 0))
        else:
            self._rows.sort(key=lambda r: str(r.get(key) or ""), reverse=(direction is not None and direction < 0))
        return self

    def limit(self, n):
        self._rows = self._rows[:n]
        return self

    def __iter__(self):
        return iter(copy.deepcopy(self._rows))


class _Collection:
    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def find(self, query=None, projection=None):
        return _Cursor([r for r in self.rows if _matches(r, query)])

    def find_one(self, query=None, projection=None, sort=None):
        cur = self.find(query)
        if sort:
            cur.sort(sort)
        rows = list(cur)
        return copy.deepcopy(rows[0]) if rows else None

    def count_documents(self, query=None):
        return sum(1 for r in self.rows if _matches(r, query))

    def insert_one(self, doc):
        row = copy.deepcopy(doc)
        if "_id" not in row:
            row["_id"] = ObjectId()
        self.rows.append(row)
        return SimpleNamespace(inserted_id=row["_id"])

    def update_one(self, query, update, upsert=False):
        for r in self.rows:
            if _matches(r, query):
                for k, v in (update.get("$set") or {}).items():
                    r[k] = copy.deepcopy(v)
                return SimpleNamespace(matched_count=1)
        return SimpleNamespace(matched_count=0)

    def aggregate(self, pipeline):
        return []


class _FakeDB:
    def __init__(self):
        self.gyms = _Collection()
        self.jobs = _Collection()
        self.models = _Collection()
        self.demos = _Collection()
        self.workers = _Collection()
        self.reward_designs = _Collection()
        self.experiment_designs = _Collection()
        self.experiment_design_schemas = _Collection()
        self.reward_term_catalog = _Collection()
        self.experiments = _Collection()
        self.proposals = _Collection()
        self.spec_compile_runs = _Collection()
        self.research_notes = _Collection()
        self.audit_events = _Collection()

    def __getitem__(self, name):
        return getattr(self, name)


class _FakeAnthropic:
    def __init__(self, payloads):
        self._payloads = list(payloads)
        self.calls = 0

        class _Messages:
            def __init__(self, outer):
                self._outer = outer

            def create(self, **kwargs):
                idx = min(self._outer.calls, len(self._outer._payloads) - 1)
                self._outer.calls += 1
                text = json.dumps(self._outer._payloads[idx])
                return SimpleNamespace(
                    content=[SimpleNamespace(text=text)],
                    usage=SimpleNamespace(input_tokens=1000, output_tokens=300),
                )

        self.messages = _Messages(self)


MANIFESTS = {
    "openbeni": {
        "id": "openbeni",
        "display_name": "OpenBeni",
        "engine": "mjlab_rsl_rl",
        "curriculum": {
            "budget_field": "max_iterations",
            "checkpoint_field": "openbeni_checkpoint",
            "gate_metrics": ["fall_rate", "mean_return", "jump_landing_rate"],
            "stage_settings": {"jump_start_by_update": {"type": "number", "integer": True, "min": 1, "max": 100000}},
        },
    },
    "roboracer": {
        "id": "roboracer",
        "display_name": "Roboracer (car)",
        "engine": "tf_agents_unity",
        "curriculum": {
            "budget_field": "num_iterations",
            "checkpoint_field": "location",
            "gate_metrics": ["score", "goals_per_episode", "speed", "episode_length"],
        },
    },
}


def _seed_db():
    db = _FakeDB()
    now = datetime.datetime.now(datetime.timezone.utc)
    db.workers.insert_one({"_id": "openbeni", "last_seen": now})
    db.workers.insert_one({"_id": "roboracer", "last_seen": now})
    db.reward_term_catalog.insert_one({
        "_id": "openbeni",
        "functions": [{"name": "track_lin_vel_xy_exp"}, {"name": "flat_orientation_l2"}],
    })
    db.gyms.insert_one({
        "_id": "openbeni:Beni-Jump-Flat",
        "robot": "openbeni",
        "name": "OpenBeni Jump",
        "skill": "Jump",
        "task_id": "Beni-Jump-Flat",
        "reward_defaults": [
            {"name": "track_lin_vel", "weight": 1.5, "func": "track_lin_vel_xy_exp", "params": {}},
        ],
    })
    db.gyms.insert_one({
        "_id": "car_gym_1",
        "robot": "roboracer",
        "name": "real2sim-v1",
        "default_course_type": "donut_camera",
    })
    db.demos.insert_one({
        "_id": "demo_1",
        "course": "donut_camera",
        "gym_name": "real2sim-v1",
        "num_demos": 340,
        "num_steps": 50000,
    })
    return db


def test_record_finished_experiment_notes_is_idempotent():
    db = _seed_db()
    db.experiments.insert_one({
        "_id": ObjectId(),
        "robot": "openbeni",
        "gym_id": "openbeni:Beni-Jump-Flat",
        "title": "Early jumps",
        "hypothesis": "Start jumps earlier",
        "status": "rejected",
        "plan": {"primary_metric": "jump_landing_rate", "direction": "higher", "min_effect": 0.05},
        "results": {
            "per_arm": [{"arm": 0, "label": "control", "mean": 0.1, "sd": 0.02, "n": 3}],
            "effects": [{"label": "early", "delta": 0.02, "ci_low": -0.04, "ci_high": 0.08, "p_adj": 0.5, "reason": "not significant"}],
        },
        "decision": {"verdict": "rejected", "reason": "not significant"},
    })
    assert skill_proposer.record_finished_experiment_notes(db) == 1
    assert db.research_notes.count_documents({"source_type": "experiment_outcome"}) == 1
    assert skill_proposer.record_finished_experiment_notes(db) == 0


def test_held_robot_is_left_out_of_skill_context_and_not_proposed():
    db = _seed_db()
    manifests = copy.deepcopy(MANIFESTS)
    manifests["roboracer"]["experiments"] = {"enabled": False}
    ctx = skill_proposer.fetch_lab_skill_context(db, manifests=manifests)
    assert [r["robot"] for r in ctx["robots"]] == ["openbeni"]
    assert "car_gym_1" not in ctx["gyms_by_id"]
    held = copy.deepcopy(manifests)
    held["openbeni"]["experiments"] = {"enabled": False}
    client = _FakeAnthropic([{
        "robot": "roboracer", "gym_id": "car_gym_1", "title": "nope", "hypothesis": "nope",
        "lever": "experiment_design", "arm_label": "x", "budget": 1000, "seeds": 2,
        "primary_metric": "score", "experiment_design_fields": {"gamma": 0.99},
    }])
    assert skill_proposer.propose_one_cycle(db, client, manifests=held) is None
    assert client.calls == 0


def test_propose_skips_when_active_experiment_exists():
    db = _seed_db()
    db.experiments.insert_one({"_id": ObjectId(), "status": "running"})
    client = _FakeAnthropic([])
    assert skill_proposer.propose_one_cycle(db, client, manifests=MANIFESTS) is None
    assert client.calls == 0


def test_propose_queues_mjlab_reward_ab_and_retries_lint():
    db = _seed_db()
    bad = {
        "robot": "openbeni",
        "gym_id": "openbeni:Beni-Jump-Flat",
        "skill": "jump_stability",
        "title": "Stronger tracking during jump",
        "hypothesis": "Raising track_lin_vel weight improves jump_landing_rate by >= 0.05.",
        "lever": "reward_design",
        "arm_label": "track-2.5",
        "arm_name": "beni-track-2.5",
        "arm_description": "Raise track_lin_vel weight from 1.5 to 2.5",
        "reward_design_code": 'TERMS = {"unknown_term": {"weight": 2.5}}',
        "budget": 2000,
        "seeds": 3,
        "primary_metric": "jump_landing_rate",
        "direction": "higher",
        "min_effect": 0.05,
        "guardrails": [{"metric": "fall_rate", "max_regression": 0.02}],
    }
    good = dict(bad, reward_design_code='TERMS = {"track_lin_vel": {"weight": 2.5}}')
    client = _FakeAnthropic([bad, good])

    exp = skill_proposer.propose_one_cycle(db, client, manifests=MANIFESTS)
    assert client.calls == 2
    assert exp is not None
    assert exp["status"] == "queued"
    assert exp["plan"]["auto_threshold"] is None
    assert exp["origin"]["by"] == "madscientist"
    assert db.reward_designs.count_documents({"author": "smart-e"}) == 1
    assert db.audit_events.count_documents({"by_agent": skill_proposer.AGENT_SKILL_PROPOSER}) == 1


def test_propose_queues_roboracer_reward_ab():
    db = _seed_db()
    car_code = (
        "def reward_standard(course, step_cost, job_id, data, data_arr, step_costs, position_history):\n"
        "    return -0.005\n"
        "def reward_success(course, step_cost, job_id, data, data_arr, step_costs, position_history):\n"
        "    return 1.2\n"
        "def reward_failure(course, step_cost, job_id, data, data_arr, step_costs, position_history):\n"
        "    return -1.0\n"
    )
    payload = {
        "robot": "roboracer",
        "gym_id": "car_gym_1",
        "skill": "cornering_speed",
        "title": "Higher goal reward on camera course",
        "hypothesis": "Raising goal reward to 1.2 raises score by >= 3 without losing goals_per_episode.",
        "lever": "reward_design",
        "arm_label": "goal-1.2",
        "arm_name": "car-goal-1.2",
        "arm_description": "Goal reward 1.2 with -0.005 step cost",
        "reward_design_code": car_code,
        "course_type": "donut_camera",
        "budget": 10000,
        "seeds": 3,
        "primary_metric": "score",
        "direction": "higher",
        "min_effect": 3.0,
        "guardrails": [{"metric": "goals_per_episode", "max_regression": 2.0}],
    }
    client = _FakeAnthropic([payload])
    exp = skill_proposer.propose_one_cycle(db, client, manifests=MANIFESTS)
    assert exp is not None
    assert exp["robot"] == "roboracer"
    assert exp["plan"]["course_type"] == "donut_camera"
    assert exp["plan"]["demo_id"] == "demo_1"
    assert exp["plan"]["eval"]["num_trials"] == 10

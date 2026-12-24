import copy
import unittest
from pathlib import Path

import yaml

from scripts import check_production_deploy_approval as gate
from scripts.release_ci_evidence import REQUIRED_STEPS


SHA = "a" * 40
HEALTH = {"status": "ok", "database": "connected", "trading_mode": "paper"}
ENV = {
    "GITHUB_REPOSITORY": gate.REPOSITORY,
    "GITHUB_EVENT_NAME": "workflow_dispatch",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_ACTOR": gate.OWNER,
    "GITHUB_ACTOR_ID": gate.OWNER_ID,
    "GITHUB_TRIGGERING_ACTOR": gate.OWNER,
    "GITHUB_RUN_ATTEMPT": "1",
    "PAPER_DEPLOY_APPROVED": "true",
    "GITHUB_SHA": SHA,
    "APPROVED_SHA": SHA,
}
ROOT = Path(__file__).resolve().parents[2]


class FakeGitHub:
    def __init__(self):
        self.main = SHA
        self.main_reads = 0
        self.runs = {}
        self.jobs = {}
        for index, (workflow, names) in enumerate(gate.REQUIRED_JOBS.items(), 1):
            workflow_name = gate.WORKFLOW_NAMES[workflow]
            self.runs[workflow] = [{
                "id": index, "run_number": 1, "run_attempt": 1,
                "name": workflow_name, "path": gate.WORKFLOW_PATHS[workflow_name],
                "repository": {"full_name": gate.REPOSITORY},
                "head_sha": SHA, "head_branch": "main", "event": "push",
                "status": "completed", "conclusion": "success",
            }]
            self.jobs[index] = [
                {"name": name, "status": "completed", "conclusion": "success",
                 "id": index * 100 + i, "run_id": index, "run_attempt": 1,
                 "head_sha": SHA, "workflow_name": workflow_name,
                 "steps": [{"name": step, "number": j, "status": "completed", "conclusion": "success"}
                           for j, step in enumerate(sorted(REQUIRED_STEPS[workflow_name][name]), 1)]}
                for i, name in enumerate(sorted(names), 1)
            ]

    def __call__(self, endpoint):
        prefix = f"repos/{gate.REPOSITORY}/"
        if endpoint == prefix + "git/ref/heads/main":
            self.main_reads += 1
            return {"object": {"sha": self.main}}
        for workflow, runs in self.runs.items():
            if endpoint == (
                prefix + f"actions/workflows/{workflow}/runs"
                f"?head_sha={SHA}&branch=main&event=push&per_page=100"
            ):
                return {"total_count": len(runs), "workflow_runs": runs}
        for run_id, jobs in self.jobs.items():
            if endpoint == prefix + f"actions/runs/{run_id}/attempts/1/jobs?per_page=100":
                return {"total_count": len(jobs), "jobs": jobs}
        raise AssertionError(f"Unexpected API call: {endpoint}")


class TestProductionDeployApproval(unittest.TestCase):
    def test_authorized_exact_head_with_all_jobs_and_paper_health(self):
        api = FakeGitHub()
        self.assertEqual(gate.preflight(ENV, api, lambda: HEALTH), SHA)
        self.assertEqual(api.main_reads, 2)

    def test_unauthorized_requests_never_call_github_or_health(self):
        invalid = {
            "GITHUB_REPOSITORY": "other/repo",
            "GITHUB_EVENT_NAME": "workflow_run",
            "GITHUB_REF": "refs/heads/feature",
            "GITHUB_ACTOR": "other",
            "GITHUB_ACTOR_ID": "123",
            "GITHUB_TRIGGERING_ACTOR": "other",
            "GITHUB_RUN_ATTEMPT": "2",
            "PAPER_DEPLOY_APPROVED": "false",
            "GITHUB_SHA": "not-a-sha",
            "APPROVED_SHA": "b" * 40,
        }

        def unexpected(*args):
            raise AssertionError("Unauthorized request must not read external state")

        for key, value in invalid.items():
            for remove in (False, True):
                with self.subTest(key=key, remove=remove):
                    env = dict(ENV, **{key: value})
                    if remove:
                        del env[key]
                    with self.assertRaises(gate.DeploymentRefused):
                        gate.preflight(env, unexpected, unexpected)

    def test_main_advance_before_or_during_preflight_is_refused(self):
        api = FakeGitHub()
        api.main = "b" * 40
        with self.assertRaises(gate.DeploymentRefused):
            gate.preflight(ENV, api, lambda: HEALTH)
        api = FakeGitHub()

        def main_advances():
            api.main = "b" * 40
            return HEALTH

        with self.assertRaises(gate.DeploymentRefused):
            gate.preflight(ENV, api, main_advances)

    def test_missing_failed_pending_wrong_event_branch_or_sha_runs_refused(self):
        for workflow in gate.REQUIRED_JOBS:
            for change in (
                None, {"conclusion": "failure"}, {"status": "in_progress"},
                {"head_sha": "b" * 40}, {"head_branch": "feature"},
                {"event": "pull_request"},
            ):
                with self.subTest(workflow=workflow, change=change):
                    api = FakeGitHub()
                    if change is None:
                        api.runs[workflow].clear()
                    else:
                        api.runs[workflow][0].update(change)
                    with self.assertRaises(gate.DeploymentRefused):
                        gate.preflight(ENV, api, lambda: HEALTH)

    def test_newer_failed_run_cannot_use_old_success(self):
        api = FakeGitHub()
        old = api.runs["ci.yml"][0]
        api.runs["ci.yml"].append(dict(old, id=99, run_number=2, conclusion="failure"))
        with self.assertRaises(gate.DeploymentRefused):
            gate.preflight(ENV, api, lambda: HEALTH)

    def test_ambiguous_workflow_run_ordering_is_refused(self):
        # A successful result first in the API list must not hide an equally
        # ranked failed record. A run_number must identify one workflow run.
        for attempt in (1, 2):
            for conclusion in ("failure", "success"):
                for reverse in (False, True):
                    with self.subTest(attempt=attempt, conclusion=conclusion, reverse=reverse):
                        api = FakeGitHub()
                        old = api.runs["ci.yml"][0]
                        duplicate = dict(old, id=999, run_attempt=attempt, conclusion=conclusion)
                        api.runs["ci.yml"].append(duplicate)
                        if reverse:
                            api.runs["ci.yml"].reverse()
                        with self.assertRaises(gate.DeploymentRefused):
                            gate.preflight(ENV, api, lambda: HEALTH)

    def test_run_id_reused_in_nonselected_workflow_record_is_refused(self):
        api = FakeGitHub()
        first = api.runs["ci.yml"][0]
        second = api.runs["security.yml"][0]
        second["run_number"] = 2
        api.runs["security.yml"].insert(0, dict(second, id=first["id"], run_number=1))
        with self.assertRaises(gate.DeploymentRefused):
            gate.preflight(ENV, api, lambda: HEALTH)

    def test_missing_or_skipped_required_job_refused(self):
        for change in ("missing", "skipped", "duplicate"):
            with self.subTest(change=change):
                api = FakeGitHub()
                if change == "missing":
                    api.jobs[1].pop()
                elif change == "skipped":
                    api.jobs[1][0]["conclusion"] = "skipped"
                else:
                    api.jobs[1].append(copy.deepcopy(api.jobs[1][0]))
                with self.assertRaises(gate.DeploymentRefused):
                    gate.preflight(ENV, api, lambda: HEALTH)

    def test_incomplete_api_page_refused(self):
        api = FakeGitHub()

        def incomplete(endpoint):
            result = api(endpoint)
            if "workflow_runs" in result:
                result["total_count"] += 1
            return result

        with self.assertRaises(gate.DeploymentRefused):
            gate.preflight(ENV, incomplete, lambda: HEALTH)

    def test_api_failure_is_not_success(self):
        def unavailable(endpoint):
            raise TimeoutError("simulated API timeout")

        with self.assertRaises(TimeoutError):
            gate.preflight(ENV, unavailable, lambda: HEALTH)

    def test_unhealthy_live_or_unknown_production_refused(self):
        for health in (
            {}, dict(HEALTH, status="error"), dict(HEALTH, database="disconnected"),
            dict(HEALTH, trading_mode="live"), dict(HEALTH, trading_mode=None),
        ):
            with self.subTest(health=health):
                with self.assertRaises(gate.DeploymentRefused):
                    gate.preflight(ENV, FakeGitHub(), lambda: health)

    def test_all_seven_required_workflows_run_on_every_main_push(self):
        expected = {
            "ci.yml", "security.yml", "codeql.yml", "ethical-hacker-agent.yml",
            "ai-readiness.yml", "postgres-reservations.yml",
            "independent-review-contract.yml",
        }
        self.assertEqual(set(gate.REQUIRED_JOBS), expected)
        for filename in expected:
            with self.subTest(workflow=filename):
                workflow = yaml.load(
                    (ROOT / ".github/workflows" / filename).read_text(),
                    Loader=yaml.BaseLoader,
                )
                self.assertIn("pull_request", workflow["on"])
                self.assertIn("push", workflow["on"])
                push = workflow["on"]["push"] or {}
                if "branches" in push:
                    self.assertIn("main", push["branches"])
                self.assertFalse(set(push) & {
                    "branches-ignore", "paths", "paths-ignore",
                })

    def test_each_additional_gate_rejects_missing_or_failed_job(self):
        for filename in ("ethical-hacker-agent.yml", "ai-readiness.yml",
                         "postgres-reservations.yml"):
            for conclusion in (None, "failure", "skipped"):
                with self.subTest(workflow=filename, conclusion=conclusion):
                    api = FakeGitHub()
                    run_id = api.runs[filename][0]["id"]
                    if conclusion is None:
                        api.jobs[run_id].clear()
                    else:
                        api.jobs[run_id][0]["conclusion"] = conclusion
                    with self.assertRaises(gate.DeploymentRefused):
                        gate.preflight(ENV, api, lambda: HEALTH)

    def test_missing_or_skipped_step_refused_even_if_job_and_run_are_green(self):
        for workflow in gate.REQUIRED_JOBS:
            api = FakeGitHub()
            run_id = api.runs[workflow][0]["id"]
            for index, job in enumerate(api.jobs[run_id]):
                for step_index, step in enumerate(job["steps"]):
                    for change in ("missing", "skipped", "failure", "pending", "duplicate", "missing_metadata"):
                        with self.subTest(workflow=workflow, job=job["name"], step=step["name"], change=change):
                            fresh = FakeGitHub()
                            steps = fresh.jobs[run_id][index]["steps"]
                            if change == "missing":
                                steps.pop(step_index)
                            elif change == "pending":
                                steps[step_index]["status"] = "in_progress"
                            elif change == "duplicate":
                                steps.append(dict(step, number=len(steps) + 1))
                            elif change == "missing_metadata":
                                del fresh.jobs[run_id][index]["steps"]
                            else:
                                steps[step_index]["conclusion"] = change
                            with self.assertRaises(gate.DeploymentRefused):
                                gate.preflight(ENV, fresh, lambda: HEALTH)

    def test_reordered_unique_step_numbers_are_refused(self):
        api = FakeGitHub()
        backend = next(job for job in api.jobs[1] if job["name"] == "Backend quality gates")
        self.assertGreaterEqual(len(backend["steps"]), 3)
        backend["steps"][1]["number"] = 3
        backend["steps"][2]["number"] = 2
        with self.assertRaises(gate.DeploymentRefused):
            gate.preflight(ENV, api, lambda: HEALTH)

    def test_wrong_run_and_job_provenance_refused(self):
        for field, value in (("name", "other"), ("path", ".github/workflows/other.yml"),
                             ("repository", {"full_name": "another/repo"})):
            api = FakeGitHub()
            api.runs["ci.yml"][0][field] = value
            with self.subTest(field=field), self.assertRaises(gate.DeploymentRefused):
                gate.preflight(ENV, api, lambda: HEALTH)
        for field, value in (("head_sha", "b" * 40), ("run_id", 99), ("run_attempt", 2),
                             ("workflow_name", "other"), ("id", False)):
            api = FakeGitHub()
            api.jobs[1][0][field] = value
            with self.subTest(field=field), self.assertRaises(gate.DeploymentRefused):
                gate.preflight(ENV, api, lambda: HEALTH)

    def test_every_named_mandatory_ci_step_is_pinned_to_its_job(self):
        workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
        actual = {}
        for job_id, job in workflow["jobs"].items():
            name = job.get("name", job_id)
            actual[name] = {step["name"] for step in job["steps"]
                            if step.get("name", "").startswith("Mandatory ")}
        expected = {name: {step for step in steps if step.startswith("Mandatory ")}
                    for name, steps in REQUIRED_STEPS["CI"].items()}
        self.assertEqual(actual, expected, "New/removed mandatory checks require a reviewed policy update")

    def test_contract_workflow_is_required(self):
        api = FakeGitHub()
        api.runs["independent-review-contract.yml"].clear()
        with self.assertRaises(gate.DeploymentRefused):
            gate.preflight(ENV, api, lambda: HEALTH)

    def test_workflow_only_manual_and_aws_requires_preflight(self):
        workflow = yaml.load(
            (ROOT / ".github/workflows/production-deploy.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch"})
        inputs = workflow["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["approved_sha"]["required"], "true")
        self.assertEqual(inputs["approve_paper_deploy"]["default"], "false")
        self.assertEqual(workflow["permissions"], {})
        self.assertEqual(set(workflow["jobs"]), {"preflight", "deploy"})
        preflight = workflow["jobs"]["preflight"]
        deploy = workflow["jobs"]["deploy"]
        self.assertNotIn("id-token", preflight["permissions"])
        self.assertEqual(deploy["needs"], "preflight")
        self.assertIn("needs.preflight.result == 'success'", deploy["if"])
        for condition in (
            "github.event_name == 'workflow_dispatch'",
            "github.ref == 'refs/heads/main'",
            "github.actor_id == '216573508'",
            "github.triggering_actor == 'chandudevop86'",
            "github.run_attempt == '1'",
        ):
            self.assertIn(condition, preflight["if"])
            self.assertIn(condition, deploy["if"])
        self.assertEqual(deploy["env"]["DEPLOY_SHA"], "${{ github.sha }}")
        self.assertTrue(any(
            step.get("run") == "python3 scripts/check_production_deploy_approval.py"
            for step in preflight["steps"]
        ))
        self.assertEqual(deploy["permissions"]["id-token"], "write")
        remote = next(
            step["run"] for step in deploy["steps"] if "aws ssm send-command" in step.get("run", "")
        )
        self.assertLess(
            remote.index("current production is not healthy paper mode"),
            remote.index('git reset --hard "__DEPLOY_SHA__"'),
        )
        self.assertIn('payload.get("trading_mode") != "paper"', remote)


if __name__ == "__main__":
    unittest.main()

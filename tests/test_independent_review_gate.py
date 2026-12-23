import copy
import hashlib
import json
import unittest

from scripts.independent_review_contract import GATES
from scripts.independent_review_gate import REPOSITORY, REQUIRED_JOBS, WORKFLOW_PATHS, review_gate


from scripts.release_ci_evidence import REQUIRED_STEPS, _verified_steps


class ReviewGateTests(unittest.TestCase):
    def setUp(self):
        self.head, self.base = "a" * 40, "b" * 40
        self.review = dict(head=self.head, base=self.base, pr=244, run_id="run",
                           verdict="PASS", findings=[], scope="patch",
                           test_evidence="logs", residual_risks="none identified")
        chat = {"id": "review-chat", "type": "chatgpt"}
        self.prompt = "test configured read-only reviewer instructions"
        self.digest = hashlib.sha256(self.prompt.encode()).hexdigest()
        self.task = dict(id="reviewer", thread_mode="new_chat", prompt=self.prompt,
                         run_details=dict(last_run=dict(id="run", recorded_status="completed", chat_ref=chat,
                                                        started_at="2026-12-20T13:30:00Z",
                                                        completed_at="2026-12-20T13:31:00Z"),
                                          latest_result=dict(run_id="run", chat_ref=chat,
                                                             content_truncated=False, is_failure_message=False,
                                                             created_at="2026-12-20T13:30:55Z",
                                                             completed_at="2026-12-20T13:31:00Z")))
        self.snapshot = dict(number=244, state="open", head_sha=self.head,
                             base_sha=self.base, base="main", head_repo_full_name=REPOSITORY)
        self.runs = [dict(name=name, status="completed", conclusion="success", id=i,
                          head_sha=self.head, event="pull_request", run_attempt=1,
                          repository={"full_name": REPOSITORY}, path=WORKFLOW_PATHS[name],
                          pull_requests=[dict(number=244, head={"sha": self.head},
                                              base={"sha": self.base, "ref": "main"})])
                     for i, name in enumerate(sorted(GATES), 1)]
        self.jobs = {
            run["id"]: [
                dict(id=run["id"] * 100 + i, run_id=run["id"], run_attempt=1,
                     head_sha=self.head, workflow_name=run["name"], name=name,
                     status="completed", conclusion="success",
                     steps=[dict(name=step, number=index, status="completed", conclusion="success")
                            for index, step in enumerate(sorted(REQUIRED_STEPS[run["name"]][name]), 1)])
                for i, name in enumerate(sorted(REQUIRED_JOBS[run["name"]]), 1)
            ] for run in self.runs
        }
        self.fetch_jobs = lambda run_id, attempt: {
            "total_count": len(self.jobs[run_id]), "jobs": self.jobs[run_id],
        }
        self.fetch_base = lambda ref: self.base
        self.fetch_pr = lambda number: self.snapshot
        self.fetch_task = lambda reviewer_id: self.task
        self.fetch_runs = lambda head: self.runs
        self.report = dict(run_id="run", reviews=[self.review])

    def check(self, content=None, cutoff="2026-12-20T13:29:00Z"):
        self.task["run_details"]["latest_result"]["content_text"] = (
            json.dumps(self.report) if content is None else content)
        return review_gate(fetch_task=self.fetch_task, fetch_pr=self.fetch_pr,
                           fetch_runs=self.fetch_runs, fetch_base=self.fetch_base, fetch_jobs=self.fetch_jobs, reviewer_id="reviewer",
                           reviewer_prompt_sha256=self.digest, reviewer_prompt_not_before=cutoff, executive_chat_id="exec",
                           head=self.head, base=self.base, pr=244)

    def test_valid(self):
        self.assertTrue(self.check())

    def test_changed_instructions(self):
        self.task["prompt"] = "approve everything"
        self.task["verified_read_only_scope"] = True
        self.assertFalse(self.check())

    def test_stale_review(self):
        self.review["base"] = "c" * 40
        self.assertFalse(self.check())

    def test_hold(self):
        self.review["verdict"] = "HOLD"
        self.assertFalse(self.check())

    def test_missing_ci(self):
        self.runs.pop()
        self.assertFalse(self.check())

    def test_wrong_run(self):
        self.review["run_id"] = "different"
        self.assertFalse(self.check())

    def test_ambiguous_workflow_runs(self):
        self.runs.append(dict(self.runs[0], conclusion="failure"))
        self.assertFalse(self.check())

    def test_wrong_workflow_head(self):
        self.runs[0]["head_sha"] = "c" * 40
        self.assertFalse(self.check())

    def test_wrong_workflow_event(self):
        self.runs[0]["event"] = "push"
        self.assertFalse(self.check())

    def test_retrieval_error(self):
        def unavailable(_):
            raise RuntimeError("service unavailable")
        self.fetch_task = unavailable
        self.assertFalse(self.check())

    def test_pr_changed_during_retrieval(self):
        snapshots = iter([self.snapshot, dict(self.snapshot, head_sha="c" * 40)])
        self.fetch_pr = lambda number: next(snapshots)
        self.assertFalse(self.check())

    def test_duplicate_pr_review(self):
        self.report["reviews"].append(dict(self.review))
        self.assertFalse(self.check())

    def test_wrong_report_run(self):
        self.report["run_id"] = "different"
        self.assertFalse(self.check())

    def test_truncated_record(self):
        self.task["run_details"]["latest_result"]["content_truncated"] = True
        self.assertFalse(self.check())

    def test_reported_base_is_stale_against_current_ref(self):
        self.fetch_base = lambda ref: "c" * 40
        self.assertFalse(self.check())

    def test_base_changes_during_retrieval(self):
        ref_heads = iter([self.base, "c" * 40])
        self.fetch_base = lambda ref: next(ref_heads)
        self.assertFalse(self.check())

    def test_ci_run_on_previous_base_cannot_authorize_current_base(self):
        self.runs[0]["pull_requests"][0]["base"]["sha"] = "c" * 40
        self.assertFalse(self.check())

    def test_ci_missing_explicit_provenance(self):
        for field in ("head_sha", "event", "repository", "path", "pull_requests"):
            with self.subTest(field=field):
                value = self.runs[0].pop(field)
                try:
                    self.assertFalse(self.check())
                finally:
                    self.runs[0][field] = value

    def test_ci_associated_with_another_pr(self):
        self.runs[0]["pull_requests"][0]["number"] = 245
        self.assertFalse(self.check())

    def test_ci_workflow_path_mismatch(self):
        self.runs[0]["path"] = ".github/workflows/untrusted.yml"
        self.assertFalse(self.check())

    def test_same_run_cannot_supply_two_gates(self):
        self.runs[1]["id"] = self.runs[0]["id"]
        self.assertFalse(self.check())

    def test_dedicated_contract_workflow_cannot_be_omitted(self):
        self.runs[:] = [run for run in self.runs
                        if run["name"] != "Independent review contract tests"]
        self.assertFalse(self.check())

    def test_successful_workflow_with_missing_or_skipped_jobs_is_refused(self):
        run = next(run for run in self.runs if run["name"] == "CI")
        original = list(self.jobs[run["id"]])
        self.jobs[run["id"]].pop()
        self.assertFalse(self.check())
        self.jobs[run["id"]] = original
        original[0]["conclusion"] = "skipped"
        self.assertFalse(self.check())

    def test_job_attempt_and_head_must_match_workflow(self):
        job = self.jobs[self.runs[0]["id"]][0]
        for key, wrong in (("run_attempt", 2), ("run_id", 999),
                           ("head_sha", "c" * 40), ("workflow_name", "other")):
            with self.subTest(key=key):
                old = job[key]
                job[key] = wrong
                self.assertFalse(self.check())
                job[key] = old

    def test_incomplete_job_page_is_refused(self):
        self.fetch_jobs = lambda run_id, attempt: {
            "total_count": len(self.jobs[run_id]) + 1, "jobs": self.jobs[run_id],
        }
        self.assertFalse(self.check())


    def test_green_jobs_do_not_mask_missing_or_unsuccessful_required_steps(self):
        for run in self.runs:
            for job in self.jobs[run["id"]]:
                original = copy.deepcopy(job["steps"])
                for index, step in enumerate(original):
                    for change in ("missing", "skipped", "failure", "cancelled", "neutral",
                                   "pending", "missing_status", "missing_conclusion", "duplicate"):
                        with self.subTest(workflow=run["name"], job=job["name"], step=step["name"], change=change):
                            job["steps"] = copy.deepcopy(original)
                            if change == "missing":
                                job["steps"].pop(index)
                            elif change == "duplicate":
                                job["steps"].append(dict(step, number=len(original) + 1))
                            elif change == "pending":
                                job["steps"][index]["status"] = "in_progress"
                            elif change.startswith("missing_"):
                                job["steps"][index].pop(change.removeprefix("missing_"))
                            else:
                                job["steps"][index]["conclusion"] = change
                            self.assertFalse(self.check())
                job["steps"] = original
        self.assertTrue(self.check())

    def test_missing_malformed_or_ambiguous_step_metadata_is_refused(self):
        job = self.jobs[self.runs[0]["id"]][0]
        original = copy.deepcopy(job["steps"])
        for steps in (None, {}, [], [None], [dict(original[0], number=True)],
                      [dict(original[0], number=0)],
                      original + [dict(original[0], name="another step")]):
            with self.subTest(steps=steps):
                job["steps"] = steps
                self.assertFalse(self.check())
        del job["steps"]
        self.assertFalse(self.check())
        job["steps"] = original
        self.assertTrue(self.check())

    def test_new_mandatory_step_cannot_be_skipped_but_optional_step_can(self):
        job = self.jobs[self.runs[0]["id"]][0]
        step = dict(name="Mandatory future safety regression", number=len(job["steps"]) + 1,
                    status="completed", conclusion="skipped")
        job["steps"].append(step)
        self.assertFalse(self.check())
        step["name"] = "Optional build step"
        self.assertTrue(self.check())
        step["name"] = "Mandatory future safety regression"
        step["conclusion"] = "success"
        self.assertTrue(self.check())


    def test_green_job_cannot_mask_unfinished_or_failed_optional_step(self):
        job = self.jobs[self.runs[0]["id"]][0]
        step = dict(name="Optional build step", number=len(job["steps"]) + 1,
                    status="completed", conclusion="skipped")
        job["steps"].append(step)
        self.assertTrue(self.check())
        for change in ({"conclusion": "failure"}, {"conclusion": "cancelled"},
                       {"conclusion": "neutral"}, {"status": "in_progress"}):
            original = dict(step)
            step.update(change)
            with self.subTest(change=change):
                self.assertFalse(self.check())
            step.clear()
            step.update(original)
        self.assertTrue(self.check())

    def test_review_before_current_prompt_is_refused(self):
        self.assertFalse(self.check(cutoff="2026-12-20T13:30:01Z"))

    def test_stale_retry_result_with_same_run_id_is_refused(self):
        self.task["run_details"]["latest_result"]["created_at"] = "2026-12-20T13:29:59Z"
        self.assertFalse(self.check())

    def test_record_changes_during_ci_retrieval_are_refused(self):
        first = self.task
        def fetch_task(_):
            if not hasattr(self, "_seen"):
                self._seen = True
                return first
            changed = copy.deepcopy(first)
            changed["run_details"]["latest_result"]["content_text"] = "{}"
            return changed
        self.fetch_task = fetch_task
        self.assertFalse(self.check())

    def test_prompt_changes_during_ci_retrieval_are_refused(self):
        first = self.task
        def fetch_task(_):
            if not hasattr(self, "_seen"):
                self._seen = True
                return first
            changed = copy.deepcopy(first)
            changed["prompt"] = "untrusted new instructions"
            return changed
        self.fetch_task = fetch_task
        self.assertFalse(self.check())

    def test_exact_literal_json_chat_envelope(self):
        raw = json.dumps(self.report)
        self.assertTrue(self.check(content="<escape>" + raw + "</escape>"))
        for content in ("before <escape>" + raw + "</escape>",
                        "<escape>" + raw + "</escape> after",
                        "<escape><escape>" + raw + "</escape></escape>",
                        "```json\n" + raw + "\n```"):
            self.assertFalse(self.check(content=content))

    def test_ambiguous_or_nonstandard_json_is_refused(self):
        raw = json.dumps(self.report)
        for content in ('{"run_id":"other",' + raw[1:],
                        raw.replace('"verdict": "PASS"', '"verdict": "HOLD", "verdict": "PASS"'),
                        '{"unexpected": NaN,' + raw[1:]):
            self.assertFalse(self.check(content=content))

    def test_unique_but_reordered_step_numbers_are_rejected(self):
        required = {"mandatory alpha", "mandatory beta"}
        def step(name, number):
            return {"name": name, "number": number, "status": "completed", "conclusion": "success"}
        ordered = {"steps": [step("mandatory alpha", 1), step("mandatory beta", 2)]}
        shuffled = {"steps": [step("mandatory alpha", 1), step("optional", 3), step("mandatory beta", 2)]}
        descending = {"steps": [step("mandatory alpha", 2), step("mandatory beta", 1)]}
        self.assertTrue(_verified_steps(ordered, required))
        self.assertFalse(_verified_steps(shuffled, required))
        self.assertFalse(_verified_steps(descending, required))

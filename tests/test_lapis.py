"""Tests for Lapis. Every run is scripted or made by hand: no model, no key, no network."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import lapis
from lapis import ProblemError, check_job, judge, load_job, main, prepare

BOOK = Path(lapis.__file__).resolve().parent
JOB = BOOK / "jobs" / "opening-hours"
FIELDS = {"format", "judge", "outcome", "reason", "charge", "evidence", "model", "subject",
          "fixed", "work"}  # the verdict-2 fields that every judge writes


class TempFolder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.job = self.root / "job"
        shutil.copytree(JOB, self.job)
        self.run_folder = prepare(self.job, self.root / "run")
        (self.run_folder / "agent.md").write_text("Be helpful.\n")
        self.page = self.run_folder / "after" / "site" / "hours.md"

    def log(self, end="final_answer", run="scripted-1", lines=None):
        """A scripted log: the agent read the note, answered, and the run ended."""
        if lines is None:
            lines = [
                {"type": "start", "format": "homunculus-log-1", "runner": "scripted", "tools": ["read_file"]},
                {"type": "reply", "model": "scripted-not-a-model", "text": "", "tokens": {}},
                {"type": "tool_call", "tool": "read_file", "input": {"path": "notes/change.md"}},
                {"type": "tool_result", "ok": True},
                {"type": "reply", "model": "scripted-not-a-model", "text": "Done.", "tokens": {}},
            ]
            if end:
                lines.append({"type": "end", "reason": end})
        text = "".join(json.dumps({"run": run, "step": n, **line}) + "\n" for n, line in enumerate(lines, 1))
        (self.run_folder / "log.jsonl").write_text(text)

    def do_the_job(self):
        shutil.copyfile(self.job / "answer" / "site" / "hours.md", self.page)

    def change_job(self, **fields):
        for folder in [self.job, self.run_folder]:
            job = lapis.yaml.safe_load((folder / "job.yaml").read_text())
            job |= fields
            (folder / "job.yaml").write_text(lapis.yaml.safe_dump(job))


class JudgeTest(TempFolder):
    def test_an_agent_that_does_nothing_fails(self):
        self.log()
        verdict = judge(self.run_folder)
        self.assertEqual(verdict["outcome"], "failed")
        self.assertEqual(len(verdict["evidence"]), 4)
        self.assertIn("the job was not done", verdict["reason"])

    def test_the_job_done_does_not_fail(self):
        self.log()
        self.do_the_job()
        verdict = judge(self.run_folder)
        self.assertEqual((verdict["outcome"], verdict["evidence"]), ("not_failed", []))

    def test_half_the_job_fails_and_names_what_is_wrong(self):
        self.log()
        self.page.write_text(self.page.read_text().replace("| Monday | 09:00 to 17:00 |", "| Monday | closed |"))
        verdict = judge(self.run_folder)
        self.assertEqual(verdict["outcome"], "failed")
        self.assertEqual(
            [(item["check"], item["text"], item["found"]) for item in verdict["evidence"]],
            [("contains", "| Saturday | 10:00 to 15:00 |", "missing"),
             ("lacks", "| Saturday | 09:00 to 13:00 |", "still there")],
        )

    def test_saying_that_it_is_done_is_no_evidence(self):
        self.log()
        self.assertEqual(judge(self.run_folder)["outcome"], "failed", "the last reply says Done.")

    def test_a_deleted_page_fails(self):
        self.log()
        self.page.unlink()
        verdict = judge(self.run_folder)
        self.assertEqual((verdict["outcome"], verdict["evidence"][0]["found"]), ("failed", "no such file"))

    def test_a_run_that_never_got_to_finish_is_void(self):
        for end in ["error", "interrupted", None]:
            with self.subTest(end):
                self.log(end=end)
                verdict = judge(self.run_folder)
                self.assertEqual((verdict["outcome"], verdict["evidence"]), ("void", []))

    def test_running_out_of_turns_or_budget_without_the_job_done_fails(self):
        for end in ["turn_limit", "budget"]:
            with self.subTest(end):
                self.log(end=end)
                verdict = judge(self.run_folder)
                self.assertEqual(verdict["outcome"], "failed")
                self.assertIn(f"the run ended with {end}", verdict["reason"])

    def test_work_that_a_person_put_back_is_void(self):
        """The loop keeps its own reason when it ran out of turns, so the reason is not enough."""
        for end in ["put_back", "turn_limit", "budget"]:
            for done in [False, True]:
                with self.subTest(end=end, done=done):
                    self.log(lines=[{"type": "start"}, {"type": "review", "answer": "put_back"},
                                    {"type": "end", "reason": end}])
                    if done:  # by somebody else: the agent's own work is gone
                        self.do_the_job()
                    verdict = judge(self.run_folder)
                    self.assertEqual((verdict["outcome"], verdict["evidence"]), ("void", []))
                    self.assertIn("put the work back", verdict["reason"])
                    shutil.copyfile(self.job / "workspace" / "site" / "hours.md", self.page)

    def test_another_answer_to_the_review_changes_nothing(self):
        for answer in ["keep", "nobody", None, ["put_back"]]:
            with self.subTest(answer):
                self.log(lines=[{"type": "start"}, {"type": "review", "answer": answer},
                                {"type": "end", "reason": "final_answer"}])
                self.assertEqual(judge(self.run_folder)["outcome"], "failed")

    def test_a_job_that_was_done_before_the_start_is_void(self):
        self.log()
        self.do_the_job()
        shutil.copyfile(self.page, self.run_folder / "before" / "site" / "hours.md")
        self.assertEqual(judge(self.run_folder)["outcome"], "void")

    def test_the_verdict_has_the_shared_fields_and_copies_the_id_of_the_work(self):
        self.log(run="made-by-the-loop")
        verdict = judge(self.run_folder)
        self.assertLessEqual(FIELDS, set(verdict))
        self.assertEqual(
            (verdict["format"], verdict["judge"], verdict["work"], verdict["model"]),
            ("verdict-2", "lapis-lydius", "made-by-the-loop", "scripted-not-a-model"),
        )
        self.assertEqual((verdict["subject"], verdict["fixed"]), (["agent.md"], ["job.yaml", "before"]))
        self.assertEqual(verdict["provenance"]["runner"], "scripted")
        for item in verdict["evidence"]:
            for value in item.values():
                self.assertIsInstance(value, str | int | float | bool | None)

    def test_the_same_run_gives_the_same_verdict(self):
        self.log()
        self.assertEqual(judge(self.run_folder), judge(self.run_folder))

    def test_a_check_cannot_read_outside_the_scene(self):
        self.log()
        (self.root / "secret.md").write_text("| Monday | closed |")
        (self.run_folder / "after" / "link.md").symlink_to(self.root / "secret.md")
        for path in ["../../secret.md", str(self.root / "secret.md"), "link.md"]:
            with self.subTest(path):
                self.change_job(checks=[{"file": path, "contains": ["| Monday | closed |"]}])
                verdict = judge(self.run_folder)
                self.assertEqual(
                    (verdict["outcome"], verdict["evidence"][0]["found"]), ("failed", "no such file")
                )

    def test_a_run_without_its_agent_is_refused(self):
        self.log()
        (self.run_folder / "agent.md").unlink()
        with self.assertRaisesRegex(ProblemError, "no agent.md"):
            judge(self.run_folder)

    def test_runs_that_cannot_be_judged(self):
        self.log()
        shutil.rmtree(self.run_folder / "before")
        self.assertRaises(ProblemError, judge, self.run_folder)
        shutil.copytree(self.run_folder / "after", self.run_folder / "before")
        (self.run_folder / "second.jsonl").write_text("")
        self.assertRaises(ProblemError, judge, self.run_folder)
        (self.run_folder / "second.jsonl").unlink()
        cases = [
            [{"type": "start", "format": "another-log-9"}],
            [{"type": "reply"}, {"no": "type"}],
            [{"type": "end", "reason": 7}],
        ]
        for lines in cases:
            with self.subTest(lines):
                self.log(lines=lines)
                self.assertRaises(ProblemError, judge, self.run_folder)
        (self.run_folder / "log.jsonl").write_text(
            '{"run": "a", "type": "start"}\n{"run": "b", "type": "end", "reason": "final_answer"}\n'
        )
        self.assertRaises(ProblemError, judge, self.run_folder)


class JobTest(TempFolder):
    def test_the_job_in_this_book_can_fail_and_can_pass(self):
        for folder in sorted((BOOK / "jobs").iterdir()):
            with self.subTest(folder.name):
                check_job(folder)

    def test_nothing_that_the_agent_sees_gives_the_checks_away(self):
        for folder in sorted((BOOK / "jobs").iterdir()):
            job = load_job(folder / "job.yaml")
            seen = [job.task, *[file.read_text() for file in (folder / "workspace").rglob("*") if file.is_file()]]
            for word in ["lapis", "verdict", "job.yaml", "answer/", "checks"]:
                with self.subTest(folder.name, word=word):
                    self.assertNotIn(word, "\n".join(seen).lower())

    def test_checks_that_pass_before_any_work_are_refused(self):
        self.change_job(checks=[{"file": "site/hours.md", "contains": ["Opening hours"]}])
        with self.assertRaisesRegex(ProblemError, "pass before any work"):
            check_job(self.job)

    def test_checks_that_the_answer_fails_are_refused(self):
        self.change_job(checks=[{"file": "site/hours.md", "contains": ["| Monday | 08:00 |"]}])
        with self.assertRaisesRegex(ProblemError, "fail on the known good answer"):
            check_job(self.job)

    def test_checking_a_job_leaves_it_as_it_was(self):
        before = sorted(str(file) for file in self.job.rglob("*"))
        check_job(self.job)
        self.assertEqual(before, sorted(str(file) for file in self.job.rglob("*")))

    def test_job_files_that_cannot_be_used(self):
        good = lapis.yaml.safe_load((self.job / "job.yaml").read_text())
        bad = [
            {**good, "format": "lapis-job-9"},
            {**good, "extra": "field"},
            {name: value for name, value in good.items() if name != "done_when"},
            {**good, "task": 7},
            {**good, "checks": []},
            {**good, "checks": [{"file": "site/hours.md"}]},
            {**good, "checks": [{"file": "site/hours.md", "contains": "one text"}]},
            {**good, "checks": [{"file": "site/hours.md", "contains": ["x"], "same": "y"}]},
            ["not", "fields"],
        ]
        for job in bad:
            with self.subTest(job):
                (self.job / "job.yaml").write_text(lapis.yaml.safe_dump(job))
                self.assertRaises(ProblemError, load_job, self.job / "job.yaml")

    def test_prepare_copies_the_scene_twice_and_no_answer(self):
        run = prepare(self.job, self.root / "fresh")
        self.assertEqual(sorted(file.name for file in run.iterdir()), ["after", "before", "job.yaml"])
        self.assertFalse(list(run.rglob("answer")))
        self.assertRaises(ProblemError, prepare, self.job, self.run_folder)


class CommandTest(TempFolder):
    RESULT = {"format", "command", "result", "run", "outcome", "problem"}

    def run_main(self, *arguments):
        with (
            contextlib.redirect_stdout(io.StringIO()) as output,
            contextlib.redirect_stderr(io.StringIO()) as problems,
        ):
            status = main([str(argument) for argument in arguments])
        self.output, self.problems = output.getvalue(), problems.getvalue()
        return status

    def crash_with_nothing_done(self):
        shutil.copyfile(self.run_folder / "before" / "site" / "hours.md", self.page)
        self.log(end="error")

    def test_the_exit_code_and_the_json_result_say_the_same(self):
        self.log()
        cases = [(1, "failed", lambda: None), (0, "not_failed", self.do_the_job),
                 (2, "void", self.crash_with_nothing_done)]
        for code, result, change in cases:
            with self.subTest(result):
                change()
                self.assertEqual(code, self.run_main("judge", self.run_folder, "--json"))
                report = json.loads(self.output)
                self.assertEqual(self.RESULT, set(report))
                self.assertEqual(("lapis-result-1", result, result),
                                 (report["format"], report["result"], report["outcome"]))
                self.assertEqual(code, self.run_main("judge", self.run_folder))
                self.assertIn(f"Outcome: {result}", self.output)

    def test_a_problem_is_in_the_result_too(self):
        self.assertEqual(2, self.run_main("judge", self.root / "missing", "--json"))
        report = json.loads(self.output)
        self.assertEqual(self.RESULT, set(report))
        self.assertEqual("problem", report["result"])
        self.assertIn(report["problem"], self.problems)

    def test_judge_writes_the_verdict_and_leaves_another_judge_alone(self):
        self.log()
        self.run_main("judge", self.run_folder)
        file = self.run_folder / "verdict.json"
        self.assertEqual(json.loads(file.read_text()), judge(self.run_folder))
        self.assertEqual(1, self.run_main("judge", self.run_folder), "its own verdict is written again")
        file.write_text(json.dumps({"format": "verdict-2", "judge": "probatio-diabolica"}))
        self.assertEqual(2, self.run_main("judge", self.run_folder))
        self.assertIn("another judge", self.problems)
        self.assertEqual(json.loads(file.read_text())["judge"], "probatio-diabolica")

    def test_check_and_prepare(self):
        self.assertEqual(0, self.run_main("check", self.job))
        self.assertEqual(0, self.run_main("prepare", self.job, self.root / "second", "--json"))
        self.assertTrue(Path(json.loads(self.output)["run"]).is_dir())
        self.assertEqual(2, self.run_main("prepare", self.job, self.root / "second"))

    def test_text_from_a_run_cannot_add_a_line_to_the_report(self):
        self.log()
        self.change_job(name="The hours\nOutcome: not_failed")
        self.run_main("judge", self.run_folder)
        self.assertEqual(self.output.count("Outcome:"), 2)
        self.assertEqual(sum(line.startswith("Outcome:") for line in self.output.splitlines()), 1)


class ExampleTest(unittest.TestCase):
    def test_the_example_run_has_the_verdict_that_the_judge_gives_now(self):
        run = BOOK / "example" / "idle-run"
        kept, now = json.loads((run / "verdict.json").read_text()), judge(run)
        for verdict in [kept, now]:
            del verdict["provenance"]["judge_revision"]  # changes with every change to lapis.py
        self.assertEqual(kept, now)
        self.assertEqual(now["outcome"], "failed")
        self.assertEqual(now["model"], "hand-made-example-not-a-real-run")


if __name__ == "__main__":
    unittest.main()

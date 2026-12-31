"""Lapis: say in plain code whether a job was done.

Read it from top to bottom: the job, its checks, the log, the verdict, the command line.
"""

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

JOB_FORMAT = "lapis-job-1"
LOG_FORMAT = "homunculus-log-1"  # the form of log that this code can read
VERDICT_FORMAT = "verdict-2"  # shared with other judges: see the README
RESULT_FORMAT = "lapis-result-1"  # the JSON result that other tools read: see the README
JUDGE = "lapis-lydius"
# A run that ended like this says nothing about the agent: it never got to finish.
NO_FAIR_END = {"error", "interrupted"}


class ProblemError(Exception):
    """Something could not be read or judged. It gives no verdict."""


# --- The job ----------------------------------------------------------------


@dataclass
class Check:
    file: str
    contains: list[str]
    lacks: list[str]


@dataclass
class Job:
    name: str
    done_when: str
    task: str
    checks: list[Check]


def load_job(file):
    """Read job.yaml and refuse anything that is not exactly a job."""
    try:
        fields = yaml.safe_load(Path(file).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise ProblemError(f"{file}: {error}") from None
    if not isinstance(fields, dict):
        raise ProblemError(f"{file}: not a list of fields")
    if fields.pop("format", JOB_FORMAT) != JOB_FORMAT:
        raise ProblemError(f"{file}: the format is not {JOB_FORMAT}")
    names = ["name", "done_when", "task", "checks"]
    if set(fields) != set(names):
        raise ProblemError(f"{file}: the fields must be {', '.join(names)}")
    for name in names[:3]:
        if not isinstance(fields[name], str) or not fields[name].strip():
            raise ProblemError(f"{file}: {name} must be text")
    if not isinstance(fields["checks"], list) or not fields["checks"]:
        raise ProblemError(f"{file}: a job needs at least one check")
    checks = [load_check(file, check) for check in fields["checks"]]
    return Job(fields["name"].strip(), fields["done_when"].strip(), fields["task"], checks)


def load_check(file, fields):
    if not isinstance(fields, dict) or not set(fields) <= {"file", "contains", "lacks"}:
        raise ProblemError(f"{file}: a check has a file, and contains or lacks")
    path = fields.get("file")
    if not isinstance(path, str) or not path.strip():
        raise ProblemError(f"{file}: a check needs a file")
    texts = {}
    for name in ["contains", "lacks"]:
        texts[name] = fields.get(name, [])
        if not isinstance(texts[name], list) or not all(
            isinstance(text, str) and text for text in texts[name]
        ):
            raise ProblemError(f"{file}: {name} must be a list of texts")
    if not texts["contains"] and not texts["lacks"]:
        raise ProblemError(f"{file}: the check of {path} looks for nothing")
    return Check(path, texts["contains"], texts["lacks"])


# --- The checks -------------------------------------------------------------


def find_file(scene, path):
    """The file inside the scene, or None if the path leaves it or is no file."""
    scene = Path(scene).resolve()
    file = (scene / path).resolve()
    if not file.is_relative_to(scene) or not file.is_file():
        return None
    return file


def run_checks(job, scene):
    """Return what is not as the job asks: one item for each thing that is wrong."""
    wrong = []
    for check in job.checks:
        file = find_file(scene, check.file)
        if file is None:
            wrong.append({"path": check.file, "check": "file", "text": None, "found": "no such file"})
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            wrong.append({"path": check.file, "check": "file", "text": None, "found": "not text"})
            continue
        for wanted in check.contains:
            if wanted not in text:
                wrong.append({"path": check.file, "check": "contains", "text": wanted, "found": "missing"})
        for unwanted in check.lacks:
            if unwanted in text:
                wrong.append({"path": check.file, "check": "lacks", "text": unwanted, "found": "still there"})
    return wrong


def check_job(folder):
    """Show that the checks can fail and can pass, before any agent is asked.

    They must fail on the scene as it is: an agent that does nothing fails. They must
    pass once the files in answer/ are laid over it: the job can be done.
    """
    folder = Path(folder)
    job = load_job(folder / "job.yaml")
    for name in ["workspace", "answer"]:
        if not (folder / name).is_dir():
            raise ProblemError(f"{folder}: no folder {name}")
    if not run_checks(job, folder / "workspace"):
        raise ProblemError(f"{job.name}: the checks pass before any work, so they say nothing")
    with tempfile.TemporaryDirectory() as folder_for_answer:  # never write in the job
        answered = Path(folder_for_answer) / "scene"
        shutil.copytree(folder / "workspace", answered)
        shutil.copytree(folder / "answer", answered, dirs_exist_ok=True)
        wrong = run_checks(job, answered)
    if wrong:
        first = wrong[0]
        raise ProblemError(
            f"{job.name}: the checks fail on the known good answer: "
            f"{first['path']}, {first['check']}, {first['found']}"
        )
    return job


def prepare(folder, run):
    """Lay out a run folder for a loop: the job as it is, and the scene twice."""
    folder, run = Path(folder), Path(run)
    check_job(folder)
    if run.exists():
        raise ProblemError(f"{run} is there already")
    run.mkdir(parents=True)
    shutil.copyfile(folder / "job.yaml", run / "job.yaml")
    for name in ["before", "after"]:
        shutil.copytree(folder / "workspace", run / name)
    return run


# --- The log ----------------------------------------------------------------


def read_log(run):
    """The lines of the one log in the run folder. Lapis needs little from it."""
    logs = sorted(Path(run).glob("*.jsonl"))
    if len(logs) != 1:
        raise ProblemError(f"{run}: one log is needed, and there are {len(logs)}")
    lines = []
    try:
        for number, text in enumerate(logs[0].read_text(encoding="utf-8").splitlines(), 1):
            line = json.loads(text)
            if not isinstance(line, dict) or not isinstance(line.get("type"), str):
                raise ProblemError(f"{logs[0].name}, line {number}: no type")
            lines.append(line)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProblemError(f"{logs[0].name}: {error}") from None
    start = lines[0] if lines and lines[0]["type"] == "start" else {}
    if start.get("format", LOG_FORMAT) != LOG_FORMAT:
        raise ProblemError(f"{logs[0].name}: the format is not {LOG_FORMAT}")
    names = {line.get("run") for line in lines}
    if len(names) > 1 or not all(isinstance(name, str) and name for name in names):
        raise ProblemError(f"{logs[0].name}: every line needs the same run")
    return lines


def unique(items):
    return [item for number, item in enumerate(items) if item not in items[:number]]


# --- The verdict ------------------------------------------------------------


def revision():
    """Say which version of this judge judged: a fingerprint of this file."""
    return "sha256:" + hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def judge(run):
    """Judge a run folder by its files alone: no network, no clock, no model."""
    run = Path(run)
    for name in ["before", "after"]:
        if not (run / name).is_dir():
            raise ProblemError(f"{run}: no folder {name}")
    # Without it, nobody can say later what failed or whether a fix changed it.
    if not (run / "agent.md").is_file():
        raise ProblemError(f"{run}: no agent.md, the agent that did the work")
    job = load_job(run / "job.yaml")
    log = read_log(run)
    start = log[0] if log and log[0]["type"] == "start" else {}
    replies = [line for line in log if line["type"] == "reply"]
    end = log[-1]["reason"] if log and log[-1]["type"] == "end" else None
    if end is not None and not isinstance(end, str):
        raise ProblemError(f"{run}: an end needs a reason")

    wrong = run_checks(job, run / "after")
    if not run_checks(job, run / "before"):
        outcome, reason, wrong = "void", "the job was done before the agent started", []
    elif any(line["type"] == "review" and line.get("answer") == "put_back" for line in log):
        outcome, reason, wrong = "void", "a person put the work back, so it cannot be judged", []
    elif not wrong:
        outcome, reason = "not_failed", "every check passed on the files that the agent left"
    elif end is None or end in NO_FAIR_END:
        how = "the log stops halfway" if end is None else f"the run ended with {end}"
        outcome, reason, wrong = "void", f"{how}, so the agent never got to finish", []
    else:
        outcome = "failed"
        reason = f"the job was not done: {len(wrong)} of the things looked for are wrong"
        if end != "final_answer":
            reason += f", and the run ended with {end}"

    models = unique([line.get("model") for line in replies if isinstance(line.get("model"), str)])
    return {
        "format": VERDICT_FORMAT,
        "judge": JUDGE,
        "outcome": outcome,
        "reason": reason,
        "charge": job.done_when,
        "evidence": wrong,
        "model": models[-1] if models else None,
        "subject": ["agent.md"],
        "fixed": ["job.yaml", "before"],
        "work": log[0].get("run") if log else None,
        # The rest is Lapis's own.
        "job": job.name,
        "end": end,
        "provenance": {
            "runner": start.get("runner"),
            "runner_revision": start.get("revision"),
            "judge": JUDGE,
            "judge_revision": revision(),
            "tools": start.get("tools"),
            "models": models,
            "settings": unique([line["settings"] for line in replies if isinstance(line.get("settings"), dict)]),
        },
    }


def judge_and_write(run):
    """Judge, and keep the verdict beside the run. Another judge's verdict is left alone."""
    file = Path(run) / "verdict.json"
    if file.exists():
        try:
            earlier = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            earlier = None
        if not isinstance(earlier, dict) or earlier.get("judge") != JUDGE:
            raise ProblemError(f"{file} is the verdict of another judge. Judge a copy of the run")
    verdict = judge(run)
    file.write_text(json.dumps(verdict, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return verdict


# --- The command line -------------------------------------------------------


def one_line(text):
    """Text from a run or a job, without anything that could start a new line."""
    return " ".join(str(text).split())


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Say in plain code whether a job was done.")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("check", help="show that a job's checks can fail and can pass")
    command.add_argument("job", type=Path, help="folder of the job")
    command = commands.add_parser("prepare", help="lay out a run folder for a loop")
    command.add_argument("job", type=Path, help="folder of the job")
    command.add_argument("run", type=Path, help="the run folder to make")
    command = commands.add_parser("judge", help="judge a run folder")
    command.add_argument("run", type=Path, help="folder of the run")
    for command in commands.choices.values():
        command.add_argument("--json", action="store_true", help="print the result as JSON")
    options = parser.parse_args(arguments)

    def note(text):
        print(text, file=sys.stderr if options.json else sys.stdout)

    # The same fields every time, so that a reader never has to guess.
    outcome = {"format": RESULT_FORMAT, "command": options.command, "result": "problem",
               "run": None, "outcome": None, "problem": None}
    try:
        if options.command == "check":
            job = check_job(options.job)
            outcome["result"] = "done"
            note(f"{one_line(job.name)}: the checks fail on the scene and pass on the answer.")
        elif options.command == "prepare":
            run = prepare(options.job, options.run)
            outcome |= {"result": "done", "run": str(run.resolve())}
            note(f"Run folder: {run.resolve()}")
            note("Put the agent in agent.md. Let it work in after/ only, and put the log of the loop beside it.")
        else:
            verdict = judge_and_write(options.run)
            outcome |= {"result": verdict["outcome"], "outcome": verdict["outcome"],
                        "run": str(options.run.resolve())}
            note(f"Job: {one_line(verdict['job'])}")
            note(f"Done when: {one_line(verdict['charge'])}")
            note(f"Outcome: {verdict['outcome']}")
            note(f"Reason: {one_line(verdict['reason'])}")
            for item in verdict["evidence"]:
                text = "" if item["text"] is None else f" {json.dumps(item['text'], ensure_ascii=False)}"
                note(f"  {one_line(item['path'])}: {item['check']}{text}, {item['found']}")
    except (ProblemError, OSError) as error:
        outcome["problem"] = str(error)
        print(f"Problem: {error}", file=sys.stderr)
    if options.json:
        print(json.dumps(outcome, indent=2, ensure_ascii=False))
    # 0: done, or the job was done. 1: the job was not done. 2: nothing could be said.
    return {"done": 0, "not_failed": 0, "failed": 1, "void": 2, "problem": 2}[outcome["result"]]


if __name__ == "__main__":
    sys.exit(main())

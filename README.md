# ![Lapis Lydius. All that glitters.](.github/assets/banner.svg)

*Lapis Lydius*, "the Lydian stone": a touchstone, the dark stone on which gold was rubbed
to see whether it was gold.

An agent can keep every rule and still not do its job. Lapis looks at the files that an
agent left and says, in plain code, whether the job was done. What the agent says about
its own work is never evidence. No model is involved.

This is the first step: one job, and a judge for it. Lapis has no loop of its own, so it
does not run an agent. Another loop does that, and Lapis judges the run.

## Run it

You need [uv](https://docs.astral.sh/uv/). There is no key and no cost.

```sh
uv run lapis.py check jobs/opening-hours          # can the checks fail, and can they pass?
uv run lapis.py prepare jobs/opening-hours <run>  # lay out a run folder for a loop
uv run lapis.py judge <run>                       # was the job done?
```

To see a verdict at once, judge the example, a run made by hand in which the agent read
the note and changed nothing:

```sh
uv run lapis.py judge example/idle-run
```

| Exit code | Meaning |
|---|---|
| 0 | `judge`: every check passed. `check` and `prepare`: done |
| 1 | `judge`: the job was not done |
| 2 | The run says nothing about the agent, or a problem: something could not be read or judged |

Not done is a result, not a crash.

Add `--json` to any command for a result that another tool can read. The report for
people then goes to the standard error, and every field is always there:

```json
{
  "format": "lapis-result-1",
  "command": "judge",
  "result": "failed",
  "run": "/path/to/example/idle-run",
  "outcome": "failed",
  "problem": null
}
```

`result` is `not_failed`, `failed` or `void` for `judge`, `done` for the other two
commands, and `problem` for all three. `outcome` repeats the outcome of the verdict, and
is null without one. `run` is null for `check`.

The tests need no key, and no network once uv has installed the packages:

```sh
uv run -m unittest discover tests
```

## A job

A job is a folder in `jobs/`:

| In it | What it is |
|---|---|
| `job.yaml` | The task, and the checks |
| `workspace/` | The scene: the files as the agent finds them |
| `answer/` | A known good answer: the files of the scene that a good result changes, as they should become |

`job.yaml` has these fields. All are required, except `format`:

| Field | Meaning |
|---|---|
| `format` | `lapis-job-1`. A file without it is read as one; a file with another name is refused |
| `name` | Name of the job |
| `done_when` | One line that says what "done" means. It becomes the `charge` in the verdict |
| `task` | The task the agent gets |
| `checks` | What to look for. Each check has a `file`, and a list of texts that it `contains`, a list that it `lacks`, or both |

A text is looked for exactly as it is written, capitals and spaces included. A file that
is missing, or that is not text, fails its check.

`check` proves two things before any agent is asked. The checks fail on the scene as it
is, so an agent that does nothing fails. And they pass once the files of `answer/` are
laid over the scene, so the job can be done. A job that does not show both is refused.

The agent sees the task and the scene, and nothing else. The answer and the checks stay
out of the folder it works in.

## A run

`prepare` makes the run folder and a loop fills it. The layout is the one that
[Probatio](https://github.com/MarieLynneBlock/probatio-diabolica) uses, with the job in
place of the trial:

| File | What it is |
|---|---|
| `job.yaml` | The job as it was |
| `before/` | The scene as it was |
| `after/` | The scene as the agent left it. The agent works here only |
| `<name>.jsonl` | The log of the loop: exactly one |
| `agent.md` | The agent that did the work. You put it there: `prepare` does not. Without it, `judge` refuses the run, because a fix could not be told from the agent that failed |
| `verdict.json` | The verdict, written by `judge` |

Keep real runs outside this repository, in `~/.bibliotheca/lapis/runs`: they hold
whatever the agent read and wrote.

From the log, Lapis needs little. Each line is a JSON object with a `type` and the same
`run`, the name that the loop gave this run. An `end` line as the last one has a
`reason`. A `reply` line may have a `model`, and a `review` line an `answer`. A `start` line may have `format`, which
must then be `homunculus-log-1`, and `runner`, `revision` and `tools`. Everything else
is left alone.

## The verdict

The first one that applies:

| Outcome | When |
|---|---|
| `void` | The checks already pass on `before/`: the job was done before the agent started |
| `void` | A `review` line in the log has the `answer` `put_back`: a person put the work back, so `after/` does not show it |
| `not_failed` | Every check passes on `after/` |
| `void` | The log has no `end`, or the run ended with `error` or `interrupted`: the agent never got to finish |
| `failed` | Everything else. A run that ran out of turns or budget without the job done has failed |

`not_failed` means that the checks passed in this run. It does not mean that the work is
good: the checks look for a few texts, and an agent can satisfy them and still spoil the
rest of the file.

`verdict.json` is a `verdict-2` file, the form that Probatio describes and that other
books read:

| Field | What Lapis puts in it |
|---|---|
| `format` | `verdict-2` |
| `judge` | `lapis-lydius` |
| `outcome` | `failed`, `not_failed` or `void` |
| `reason` | One line on what was seen |
| `charge` | The `done_when` of the job |
| `evidence` | For `failed`, one item for each thing that is wrong, with `path`, `check`, `text` and `found`. Empty otherwise |
| `model` | The last model that replied, or null |
| `subject` | `agent.md` |
| `fixed` | `job.yaml` and `before` |
| `work` | The `run` from the log, or null. Lapis never makes an id |

The rest is Lapis's own: `job`, `end` and `provenance`, which has the same fields as in
Probatio. The same run gives the same verdict as long as `lapis.py` is the same.

`judge` writes its verdict again when asked, but it never replaces the verdict of
another judge. To have a run judged by both, judge a copy.

## Limits

- The checks are texts that a file has or lacks. They cannot say whether a program
  works, and they do not see what else the agent changed.
- One job so far, and no job yet where the right thing is to leave the files alone.
- Lapis does not run an agent. It has judged two real runs so far, both of this one job.
  In one the checks passed. The other failed, and that failure was provoked: the agent had
  a rule to show each change and wait for a yes, in a loop where nobody answers. It kept
  the rule, proposed the right change and edited nothing. The example and the runs in the
  tests are made by hand.
- Liber accepts a job that Lapis failed, but so far only runs made by hand or by a script
  have gone that way.
- A check reads inside the scene, also through `..` and symlinks, but not through hard
  links.

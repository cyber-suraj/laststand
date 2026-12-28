# laststand

Emergency token spender. You have a token or dollar budget that is about to
expire (use it or lose it) or about to run out (make every token count).
`laststand` works out the most valuable way to spend it and then spends it for
you, through headless `claude -p`, on your repo or on any job you describe.

Author: **d3vn0mi**

## What it does

1. **Scan (free).** Looks at the repo locally: file sizes, TODO/FIXME markers,
   source files with no test, git churn, README, CI, dependency manifests. No
   tokens are used. Inside git it asks git for the file list, so ignored files
   never become job targets.
2. **Build candidate jobs.** Write tests, resolve TODOs, bug hunt, simplify,
   README, CI, security audit, dependency audit, code review, architecture
   map, plus any free-form job you pass with `--task` / `--write-task`.
3. **Price each job.** Token estimate = session overhead + multiplier x size
   of the target. Value = base worth of the job kind x repo signal (churn,
   size, TODO count) x how well the kind matches your `--goal`. Each job gets
   one option per allowed model tier: a weaker model is cheaper in dollars but
   delivers less value on hard jobs.
4. **Optimize.** A multiple-choice 0/1 knapsack picks at most one model option
   per job so that total value is maximal and total cost fits the budget.
5. **Execute and re-plan.** Runs the best value-per-cost job first, reads the
   real spend from Claude's JSON result, updates the budget and the estimates,
   and solves the knapsack again for what is left. Stops at the budget, the
   deadline, or when nothing affordable remains. Only jobs listed in the plan
   you approved can run; in burn mode that includes a standby list for money
   left over when jobs cost less than planned.
6. **Learn.** Every real run is appended to `~/.laststand/history.jsonl`. Later
   plans correct the token estimate per job kind (one real job already
   corrects every kind) and use the real $/token per model instead of the
   built-in priors.

## Install

Python 3.11+, no dependencies. The `claude` CLI must be on `PATH` to run jobs
(planning works without it).

```bash
pip install -e .          # gives you the `laststand` command
# or just: python3 laststand.py ...
```

## Use

```bash
laststand scan .                                  # free: list every candidate job
laststand plan . -b 2M -g "ship v1: tests and bug fixes"
laststand run  . -b 2M -g "ship v1: tests and bug fixes" --deadline 45m
laststand run  . -b '$5' --mode conserve -g "security audit before release"
laststand run  . -b 300k -t "Research rate-limiting strategies for our API and recommend one"
```

| Flag | Meaning |
|------|---------|
| `-b, --budget` | `2M`, `500k` = tokens. `$5`, `5usd` = dollars. |
| `-g, --goal` | Free text. Jobs whose kind matches it are worth up to 3x more. |
| `--mode burn` | Default. Budget is expiring: use all of it (5% reserve), and widen the job pool until it can soak the budget up. |
| `--mode conserve` | Running low: 20% reserve, only the jobs and model tiers with above-median value per cost (plus every job you asked for explicitly), and no standby jobs. |
| `--models` | Allowed tiers, default `haiku,sonnet,opus`. |
| `-t, --task` | Extra read-only job; the answer is saved as a report. Repeatable. |
| `-w, --write-task` | Extra job that may edit the repo. Repeatable. |
| `--smart` | One cheap model call scores every job 0-100 against the goal and may propose extra jobs. Charged to the budget, capped at 3% of it (at least $0.05) and never more than a quarter of what is left. |
| `--deadline` | Stop starting jobs after this long (`45m`, `2h`). A job is not started if a typical job could not finish in the time left. |
| `--task-timeout` | Per-job wall clock limit, default `15m`. |
| `--executor mock` | Dry run of the whole loop with fake spend. Touches nothing. |
| `-y, --yes` | Do not ask before spending. |

Exit codes: `0` the run ended as planned and delivered something, `1` nothing was
delivered or an outage, a limit or a crash stopped it, `2` bad input, `130`
interrupted.

Token budgets count *billable* tokens: input + output + cache writes + 10% of
cache reads. With a token budget every model costs the same, so the best
allowed model always wins. With a dollar budget the optimizer trades model
quality against price per job.

### Isolated sessions

Every job is a fresh Claude Code session, and a session start is paid for each
time. laststand starts each one with `--restricted --strict-mcp-config` and only
the file tools the job needs: no plugins, hooks, skills or MCP servers, neither
yours nor the repository's. Measured on 2026-12-28 on a machine with many
plugins: a normal session start wrote 37.5k tokens to the prompt cache, an
isolated one 2.5k. It needs Claude Code 2.1.248 or later.

Isolated sessions do not load `CLAUDE.md`, so editing jobs are told to follow
the repository's `CLAUDE.md`, `AGENTS.md` or `CONTRIBUTING.md`, whichever it has.

## Safety

- Repo-editing jobs only run in a git repo with a clean working tree.
  Otherwise they are dropped, including editing jobs proposed by `--smart`,
  and only report jobs run.
- No job gets a shell. An editing job can read, search and edit files, nothing
  else, so it cannot run your tests either: review its commits before you merge.
- File tools are confined to the repository, and `.env*`, `*.pem` and `*.key`
  files are denied even there and left out of the diff a review job gets. The
  match is by name: a secret in `settings.py` is as readable as the rest of it. The repository's own hooks and MCP servers are
  never started.
- Jobs that `--smart` proposes are written by a model: their full prompt is shown
  in the plan before you approve it, and the model that writes them has no tools.
- All edits happen on a new branch `laststand/<timestamp>`, one commit per job
  containing everything that job touched. Your original branch (or detached
  commit) is checked out again at the end. Nothing is merged or pushed.
- A failed or timed-out job is never committed: its partial changes are parked
  in `git stash` (`laststand-parked-<job id>`), so nothing is lost and nothing
  leaks into the next job.
- Report jobs have no editing tools, and get their diff embedded in the prompt
  instead of running git. If a report job changes
  a file anyway, the change is parked in `git stash` and the job is failed.
- If a job switches branches, nothing it did is committed: its changes are
  parked and the job is failed. If your own branch moved during the run, the
  report says so and names the commit it was at.
- Commits skip your git hooks and commit signing: a hook could reject an unattended
  run, or be a file a job has just edited. Your hooks and CI run when you merge.
- If git refuses to commit, the job is failed, its changes are parked, and the
  remaining editing jobs are dropped.
- Ctrl-C, `kill`, a closed terminal or a crash: the running job is charged its
  estimate, its partial changes are parked in a named stash, your branch is
  restored and the report is still written.
- One run per repository at a time: a second one is refused.
- A directory that git ignores (a project inside a dotfiles repo, say) cannot
  be protected by a commit or stash, so it is treated like a non-git
  directory: report jobs only.
- Prompts are sent to `claude` on stdin, so job text can never be parsed as a
  CLI flag.
- An API outage, a usage limit or a rejected login stops the run at once. Nothing
  is booked for jobs that never ran, and the rest is listed as not done.
- Every job gets a hard `--max-budget-usd` cap of 4x its estimate, never more
  than what is left. A job whose spend cannot be measured (timeout, crash) is
  charged its full estimate.
- Outputs, the run log and the report live in `.laststand/`, which is added to
  `.git/info/exclude`.

- The plan and the prompt name who pays. With `ANTHROPIC_API_KEY` set, jobs bill that
  API account and an expiring plan stays untouched, so check that line.

Extra flags for the `claude` CLI can be passed through the
`LASTSTAND_CLAUDE_ARGS` environment variable.

## Tests

```bash
python3 -m pytest -q tests
```

## Limits of this MVP

- Jobs run one at a time, so a tight deadline limits how much can be spent.
  Parallel workers on separate git worktrees are the obvious next step.
- With a *token* budget the per-job cap is still a dollar cap, converted with
  the observed $/token rate. Until a model has one real run in the history,
  the first job on it can overshoot if the built-in rate is too high.
- A timed-out job's real spend is unknown, so the budget may be slightly off
  after one.
- Job values are heuristics. `--smart` improves goal fit; real outcome
  feedback (did the tests pass, was the commit kept) is not fed back yet.
- The model price table holds priors only (derived from the list prices of
  Haiku 5.5, Sonnet 5.6 and Opus 5.6 on 2026-12-27). They are replaced by
  observed rates after the first real run per model.
- Model tiers are the `claude --model` aliases `haiku`, `sonnet`, `opus`.
- An editing job can still create or change files that git ignores; those are
  outside what a commit or stash can protect.

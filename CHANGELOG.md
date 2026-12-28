# Changelog

All notable changes to laststand are recorded in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and laststand follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). It stays at 0.x until the job specification is
settled.

## [Unreleased]

### Added

- laststand follows a job while it runs. A token budget is now a real one: a job is stopped at its cap, and the
  budget can be passed by one response at most. It used to depend on a dollar cap at a guessed rate.
- The run stops when paid usage beyond your plan begins.
- A job that takes longer than a minute says how far it is, once a minute.

### Changed

- A token budget is measured in tokens of the strongest model you allow. A token of a cheaper model takes less
  from it, in proportion to its list price. Smaller models are now chosen where they give more for the budget.
  Before, every model's tokens counted the same, so Opus always won.

### Fixed

- A job that is stopped, by its cap, a timeout, the deadline or Ctrl-C, is booked with what it really used. It
  used to be booked with its estimate, however little or much it had spent.

## [0.1.1] - 2026-12-28

The first public release. laststand scans a repository, plans the most valuable jobs that a token or dollar
budget can buy, and runs them through Claude Code on a branch of their own.

```sh
pipx install git+https://github.com/d3vn0mi/laststand@v0.1.1
```

The [README](https://github.com/d3vn0mi/laststand#limits-today) lists the known limits, and the
[roadmap](https://github.com/d3vn0mi/laststand/blob/main/ROADMAP.md) what comes next. Changes since 0.1.0,
which was never published:

### Added

- The plan and the prompt say who pays: your Claude plan, an API account or a cloud account. An API key
  in the environment takes precedence over a plan, so the expiring plan would have stayed untouched.
- `laststand run` checks that Claude Code is recent enough and logged in before it asks to spend.
- Dollar figures are labelled as the estimates they are, and the terminal bell rings when a run ends.

### Changed

- Every job runs in an isolated session: no hooks, plugins, skills or MCP servers, neither yours nor the
  repository's, and file tools confined to the repository. A session start costs about 2.5k tokens
  instead of 37.5k. This needs Claude Code 2.1.248 or later.
- Editing jobs are told to follow the repository's `CLAUDE.md`, `AGENTS.md` or `CONTRIBUTING.md`.
- Token estimates start from measurements of isolated sessions.
- Only jobs listed in the plan you approve can run. In burn mode the plan adds a standby list, used when
  jobs cost less than planned.

### Fixed

- An API outage, a usage limit, a missing CLI or a rejected login stops the run at once, books no spend
  that did not happen, and says why. It used to fail every remaining job and charge each one's estimate.
- Closing the terminal or sending SIGTERM ends a run as cleanly as Ctrl-C: partial changes parked, branch
  restored, report written. The run record is also saved after every job.
- A second run in the same repository is refused instead of fighting over the checkout.
- `--mode conserve` is frugal again: it ran every job on the most expensive model.
- `laststand run` exits non-zero when nothing was delivered or the run was cut short.
- Commits no longer go through the repository's hooks or commit signing. One rejecting hook used to drop
  every editing job. Run your own checks before you merge the work branch.

- Runs on Windows: every file, pipe and prompt is UTF-8, and a console that cannot show a character prints
  `?` instead of crashing.

### Security

- A job could edit a tracked hook, such as one in `.husky/`, that laststand's own commit then executed.
  No git command laststand runs starts a hook any more.
- `.env*`, `*.pem` and `*.key` files never reach a model: jobs cannot read them, and they are left out of
  the diff a review job gets.
- Jobs that `--smart` proposes are shown with their full prompt before you approve them, and the model
  that writes them has no tools.
- `git` and `claude` are only started from absolute `PATH` entries, never from the current directory, which
  Windows searches first.
- Control characters in file names and in model output never reach a prompt or the terminal.

### Removed

- `--lean`. Every session is lean now.
- `--allow-bash`. No job gets a shell: an unattended agent with one can do anything your account can.
  Running a repository's own test command comes back in 0.2 as a verify step that laststand itself
  runs.
- `--unsafe-writes`. Editing jobs run only where git can undo them. Editing on top of uncommitted work
  comes back in 0.2 through one git worktree per job.

All three existed only in the unpublished 0.1.0, so they were removed without a deprecation period.

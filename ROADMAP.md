# Roadmap

What comes next, what waits, and what is not planned. Dates are not promised. An item is done when the
sentence after it is true.

## 0.2: a run you can walk away from

1. **Real token budgets.** Follow a job while it runs, and stop it at its cap, or when paid usage beyond the
   plan begins. Done when a token budget is never passed by more than one response, and a job that is stopped
   reports what it really spent.
2. **A worktree per job.** Your checkout is never touched, even with uncommitted changes. Done when your
   branch, index, stash and edits are the same before and after a run.
3. **Parallel jobs.** Up to four at a time, never two on the same file. Done when a deadline no longer
   leaves most of the budget unused.
4. **Only tested work lands.** laststand runs your test command after each editing job, and drops work
   that breaks it. At most 15 commits per run by default, because someone has to review them.
5. **Memory.** Jobs that were done, or wait for your review, are not bought again. Kinds of jobs whose work
   you keep count for more.
6. **Your own kinds of jobs.** A `laststand.toml` describes them: a prompt, and a command that lists the
   targets. The built-in jobs move into the same format, with presets and `only`, `skip` and `exclude`.
7. **A budget you can see.** `laststand` alone shows who pays, how much of the limit is used, when it
   resets, and the command to run. Burn mode names the limit it will use up.
8. **Output for everyone.** One full line per job, totals first, `--json`, and a command to run at the end.
9. **On PyPI**: `pipx install laststand`.

## Noted for later

- **`--allow-bash` and `--unsafe-writes`.** 0.1.0, which was never published, had both, and 0.1.1 dropped
  them without a deprecation period. Items 2 and 4 above cover what they were for: editing next to
  uncommitted work, and running the tests. If a real need remains after 0.2, for example a job that must
  run one specific command, it should come back as a list of allowed commands per kind of job, not as a
  switch that hands an unattended agent a shell.
- **Other agents.** One function starts Claude Code. An adapter for another command line agent can sit next
  to it, once someone needs it and can test it.
- **`laststand clean`**, for old branches, stashes and reports.

## Not planned

- **A Python plugin API.** A prompt and a command cover the same ground, and stay readable.
- **Merging, pushing or opening pull requests.** A person decides what lands.
- **Waiting for the next usage window.** That would spend what you have not lost.
- **Telemetry**, accounts, or a hosted service.
- **A dashboard.** The report is a Markdown file, and the run record is JSON.

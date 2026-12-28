# Roadmap

What comes next, what waits, and what is not planned. Dates are not promised. An item is done when the
sentence after it is true. What is done already is in the [changelog](CHANGELOG.md).

## 0.2: a run you can walk away from

1. **Only tested work lands, without being asked.** `--test` can do it already, if you name the command. laststand will
   find that by itself, and show it in the plan. At most 15 commits per run by default, because someone has to review
   them, and a last job that reviews them first.
2. **Memory.** Jobs that were done, or wait for your review, are not bought again. Kinds of jobs whose work
   you keep count for more.
3. **Your own kinds of jobs.** A `laststand.toml` describes them: a prompt, and a command that lists the
   targets. The built-in jobs move into the same format, with presets and `only`, `skip` and `exclude`.
4. **A budget you can see.** `laststand` alone shows who pays, how much of the limit is used, when it
   resets, and the command to run. Burn mode names the limit it will use up.
5. **Output for everyone.** One full line per job, totals first, `--json`, and a command to run at the end.

## Noted for later

- **`--allow-bash` and `--unsafe-writes`.** 0.1.0, which was never published, had both, and 0.1.1 dropped
  them without a deprecation period. They were for editing next to uncommitted work, which works since then,
  and for running the tests, which laststand itself does now. If a real need remains after 0.2, for example a job
  that must run one specific command, it should come back as a list of allowed commands per kind of job, not as a
  switch that hands an unattended agent a shell.
- **Other agents.** One function starts Claude Code. An adapter for another command line agent can sit next
  to it, once someone needs it and can test it.
- **`laststand clean`**, for old branches and reports.

## Not planned

- **A Python plugin API.** A prompt and a command cover the same ground, and stay readable.
- **Merging, pushing or opening pull requests.** A person decides what lands.
- **Waiting for the next usage window.** That would spend what you have not lost.
- **Telemetry**, accounts, or a hosted service.
- **A dashboard.** The report is a Markdown file, and the run record is JSON.

# Roadmap

What comes next, what waits, and what is not planned. Dates are not promised. An item is done when the
sentence after it is true. What is done already is in the [changelog](CHANGELOG.md).

## 0.2: a run you can walk away from

1. **Output for everyone.** One full line per job, totals first, `--json`, and a command to run at the end.

## Noted for later

- **`--allow-bash` and `--unsafe-writes`.** 0.1.0, which was never published, had both, and 0.1.1 dropped
  them without a deprecation period. They were for editing next to uncommitted work, which works since then,
  and for running the tests, which laststand itself does now. If a real need remains after 0.2, for example a job
  that must run one specific command, it should come back as a list of allowed commands per kind of job, not as a
  switch that hands an unattended agent a shell.
- **Other agents.** One function starts Claude Code. An adapter for another command line agent can sit next
  to it, once someone needs it and can test it.
- **A share of the limit as a budget**, such as `-b 20%`. Claude Code says how many percent are used, but not how
  many tokens one is. laststand would have to measure that during the run, and plan again each time.
- **`laststand clean`**, for old branches and reports.

## Not planned

- **A Python plugin API.** A prompt and a command cover the same ground, and stay readable.
- **Merging, pushing or opening pull requests.** A person decides what lands.
- **Waiting for the next usage window.** That would spend what you have not lost.
- **Telemetry**, accounts, or a hosted service.
- **A dashboard.** The report is a Markdown file, and the run record is JSON.

# Changelog

All notable changes to laststand are recorded in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and laststand follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). It stays at 0.x until the job specification is
settled.

## [Unreleased]

### Removed

- `--allow-bash`. No job gets a shell: an unattended agent with one can do anything your account can.
  Running a repository's own test command comes back in 0.2 as a verify step that laststand itself
  runs.
- `--unsafe-writes`. Editing jobs run only where git can undo them. Editing on top of uncommitted work
  comes back in 0.2 through one git worktree per job.

Both flags existed only in the unpublished 0.1.0, so they were removed without a deprecation period.

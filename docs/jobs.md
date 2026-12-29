# Your own kinds of jobs

The [kinds of jobs that are built in](how-it-works.md#jobs) suit most repositories. You know better what is worth doing
in yours. A few lines describe another kind:

```toml
[job.docstrings]
files = ["src/**/*.py"]
prompt = "Add the docstrings that are missing in `{path}`. Change nothing else."
write = true
```

They stand in one of the two [settings files](settings.md): in `~/.laststand/config.toml` for all repositories, or in
the `laststand.toml` of one. In the second case, everybody who runs laststand there
[has to agree first](settings.md#what-a-repository-can-only-ask-for).

`laststand scan` shows which jobs come of it, and spends nothing. From then on they are jobs like all others. The plan
weighs their worth against their price, `--only` and `--skip` know their name, your tests decide whether their work
lands, and what is done is [not offered again](how-it-works.md#done-before) before the line or the file changes. A
better prompt does not change that. To do all of them once more with it, run `--again --only docstrings`. Only a job for
the whole repository, without any of the keys below, is another one as soon as its prompt changes.

## What the jobs are about

One of these keys says for what there is a job:

| Key | One job for | In the prompt |
|---|---|---|
| `files = ["locale/*.po"]` | each file that matches. These are patterns [as in a `.gitignore`](settings.md#off-limits) | `{path}` |
| `items = ["the checkout", "the search"]` | each of these lines | `{1}` |
| `each = "git ls-files '*.sql'"` | each line that this command prints | `{1}` |

What is in the braces stands for the file or the line, and the prompt has to have it. Without any of these keys, there
is one job for the whole repository.

A line can have several parts, with a tab between them. Then `{1}` is the first one, `{2}` the second, and so on up to
`{9}`. Where a line has nothing for one of them and others do, it is left empty.

**Begin a line with the path of a file if there is one.** Then laststand knows how much there is to read, that the job
is not worth doing again before this file has changed, and which others can run at the same time. While a job edits that
names no file, no other job edits anything. A position after the path is fine, as many tools print it: `src/a.py:12:3`
or `src/a.ts(12,5)`.

Paths and patterns begin at the folder of the `laststand.toml`. In your own `config.toml`, they begin at the top of each
repository.

There is no job for a file that jobs should not or cannot change: one with changes that you have not committed, one that
is off limits, that may hold secrets, that is outside of the folder which you have named, or that is a link, empty or
bigger than 400 kB. If a line has named it, laststand says so.

## Commands

`each` is for all that a program can find: linters, type checkers, the history, an issue tracker.

```toml
[job.lint-fix]
each = "ruff check -q --output-format concise . | cut -d: -f1 | sort -u"
title = "Fix lint findings in {1}"
prompt = "Fix every ruff finding in `{1}`. Do not change behaviour."
write = true
```

laststand starts the command each time that it looks for jobs, so also for `scan` and `plan`, and says so. It uses `sh`,
or `cmd` on Windows. The command gets a clean copy of your last commit, with copies of the installed dependencies,
[as your tests do](how-it-works.md#tested), and starts in the folder where paths begin. It does not see what you have
not committed, and what it does to the files there is gone afterwards. But that copy shares the `.git` folder with your
checkout, as every worktree does: if a command sets an option, moves a tag or drops a stash, it does that to yours.

- **What it prints counts, not its exit code.** Many linters end with an error if they have found something. If it
  prints nothing, laststand shows the code and the last thing that it has said on standard error.
- **It has five minutes**, or less if `--task-timeout` says so. With `--deadline`, all commands together have until
  then. Up to 1,000 lines count, up to 1 MB, and up to 10,000 characters of each part of a line.
- **Programs come from your `PATH`.** One that belongs to the repository needs its place: `tools/list.sh`, or
  `tools\list.bat` on Windows. A Python script does not find the modules of the repository by itself either, not even
  those next to it. `PYTHONPATH=tools python tools/list.py` tells it where they are. If the project is installed with
  `pip install -e`, it finds those of your checkout, with all that you have not committed. `PYTHONPATH=.` in front leads
  it to the copy.
- **It gets no secrets.** Variables that look like some, such as `GITHUB_TOKEN`, are kept from it. A program that needs
  a login has to find it elsewhere, as `gh` does after `gh auth login`.
- **It does not run for jobs that you do not want.** `--only tests` and `--skip lint-fix` both see to that.

**It is not a sandbox.** The command runs with your rights, and many tools start code that they find in the repository.
ESLint, for example, runs its own configuration. If your `config.toml` has such a command, then even `laststand scan`
runs the code of each repository that you use it in. For one that you do not trust, add `--no-config`.

**What it prints becomes part of a prompt.** The title of an issue, for example, was written by somebody else, and may
try to talk the model into something. A job can do no more than [any other](../SECURITY.md#what-it-does-about-it): read
the repository and answer, and with `write = true` also change files. So leave out `write` where strangers have a say.
`--smart` shows the titles of all jobs to a model as well. As long as there are lines for jobs that only read, that
model cannot propose any that edit files.

## All keys

| Key | Takes | Unless you say otherwise |
|---|---|---|
| `prompt` | what to do, in as many lines as you like. laststand adds the rules that all jobs have to follow | needed |
| `title` | a line for the plan. It can have the same braces as the prompt | the name, and what the job is about |
| `write` | `true`: the job edits files. Otherwise it only reads, and its answer is a report | `false` |
| `files` | a list of patterns, see above | |
| `items` | a list of lines, see above | |
| `each` | a command, see above | |
| `value` | what such a job is worth. Those that are built in have 30 to 80 | `50` |
| `words` | a list of words. If a word of `--goal` begins with one of them, the job is worth twice as much, and with two of them three times | the words in its name |
| `most` | how many of them are offered at most | as many as of other kinds: 5, and more if that leaves money over. All of `items` |
| `min-lines` | files with fewer lines are left out | `0` |
| `difficulty` | how much worse a weaker model is at it: `0` for not at all, `2` for a lot | `1` |
| `tokens` | what a session takes in any case. The real costs correct this soon | `10_000` |
| `per-token` | what it takes for each token of the file | `4` if it edits files, else `1` |

A name has up to 31 small letters, digits and `-`. It also stands in the ids that `scan` prints, and in the names of
reports.

## Changing what is built in

A table with the name of a kind that is built in changes only the keys that it has:

```toml
[job.tests]
min-lines = 100  # shorter files need none
value = 90       # and nothing matters more
```

`write` stays as it is, and so does how these find their targets. For something else, give your own kind another name.
To be rid of one, use [`skip`](settings.md#which-jobs).

## Examples

Copy what you need from [examples](../examples) into one of the files:

| Example | What it does |
|---|---|
| [lint-fix](../examples/lint-fix.toml) | gives each file with findings of ruff to a job, together with what ruff has said |
| [type-errors](../examples/type-errors.toml) | fixes the errors of the TypeScript compiler one by one |
| [docstrings](../examples/docstrings.toml) | adds missing docstrings, file by file |
| [translations](../examples/translations.toml) | fills in what is missing in `.po` files |
| [bug-reports](../examples/bug-reports.toml) | looks for the cause of each open bug on GitHub, and writes a report |
| [first-steps](../examples/first-steps.toml) | writes a guide for new contributors |

Have you written one that others could use? Please [share it](../CONTRIBUTING.md#share-a-kind-of-job).

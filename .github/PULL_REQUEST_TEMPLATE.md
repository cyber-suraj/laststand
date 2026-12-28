<!--
Thank you for contributing. Please read CONTRIBUTING.md first.
A security problem goes to SECURITY.md, never to a pull request.
The title must be a Conventional Commit, such as "fix: ...": it becomes the squash commit.
-->

## What and why

<!-- What changes for a user, and why. Link the issue, for example "Closes #12". -->

## How it was tested

<!-- The test that failed before and passes now. If you ran real jobs, say what they cost. -->

## Checklist

- [ ] A test comes with the change, and it fails without the change
- [ ] `ruff check .` and `python -m pytest -n auto` pass
- [ ] No new runtime dependency
- [ ] README, docs and CHANGELOG say what the code now does
- [ ] No private code, paths or account details in the change

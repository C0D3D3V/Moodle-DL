# Decisions

Decisions that shape the code, newest first. Record a decision here when you choose between real
alternatives that a later contributor might otherwise revisit. One entry: the decision, the reason, and
what it rules out.

## 2026-10-16: Local branch per ticket, merged into main, no pushing

Agents start every ticket on a branch from `main`, commit green steps with the ticket id and merge the
branch into `main` with `--no-ff` when the ticket is done. Everything stays local; the maintainer pushes.
This keeps each ticket separable from the start, while only one agent runs. When several agents run in
parallel, the same branches can become pull requests without changing how agents work.

## 2026-10-16: Agent workflow adopted from the sibling projects

- **Local plan.** `plan/` (status, execution plan, one file per ticket) and `log/devlog.md` are
  maintainer local and gitignored. Public progress lives in `ROADMAP.md`, `docs/coverage.md`,
  `docs/gaps.md` and `docs/roadmap.md`. GitHub issues stay the place where users report; tickets
  reference them.
- **Documentation in the repository.** The wiki moved to `docs/user/` and `docs/moodle-api/`, so code
  and docs change in the same commit and agents find everything locally. The outdated development
  environment page was replaced by `docs/development.md`.
- **Tests against a fake Moodle site** (a real local HTTP server) instead of mocking `requests` and
  `aiohttp`: the same scenario drives the core, the CLI in a subprocess and the GUI.

## 2026-10-16: Read only towards Moodle

Moodle-DL never calls web service functions that write or log views. This rules out features such as
automatic self enrolment (#236) or marking downloaded activities as viewed, unless the maintainer
decides otherwise for a specific, opt in case.

## 2026-10-16: Tooling ratchet

Ruff rule families are switched on one at a time with their cleanup, never all at once, so the gate
stays green. `import-linter` enforces the layers. `scripts/check_style.py` enforces the writing style
of prose. A type checker follows once the core's public surface is typed.

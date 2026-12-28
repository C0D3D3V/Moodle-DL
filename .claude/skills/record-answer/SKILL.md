---
name: record-answer
description: Records a maintainer decision or the answer to an open question in Moodle-DL, everywhere it belongs and nowhere twice. Updates the ticket's Questions and Decision sections, removes the question from plan/STATUS.md, adapts the ticket's Direction and Acceptance, and describes a choice about behaviour in the document of its topic. Use it when the maintainer answers a question from "Open questions for the maintainer", says "we do it like this", "decided", "remember that", or rejects or approves a proposal.
argument-hint: <ticket or question, and the answer>
---

# Record a maintainer answer

Goal: after the run, the answer in `$ARGUMENTS` stands exactly once in the right place, every place that
depended on the open question follows it, and no stale version remains. If the input is unclear about
which question it answers or whether it is decided or only discussed, ask once. Do not guess.

Change only `plan/`, `log/` and docs. No commits on `main`; the user commits docs changes. Do not run
while `tools/agent_loop.py` or an orchestrator is active (they need a clean main checkout, and the
orchestrator is the only writer of STATUS.md).

## Step 1: Find every place

```sh
grep -rn "<key words of the question>" plan/ docs/ AGENTS.md CLAUDE.md ROADMAP.md
```

Usually: the ticket's "Questions for the maintainer", STATUS.md "Open questions for the maintainer", the
ticket's Direction and Acceptance, sometimes the document of the topic, `docs/decisions.md`, `docs/gaps.md`, `docs/roadmap.md`,
`plan/research/` and other tickets that depend on the same question. Read the hits in full, not only the
line.

## Step 2: Write

- **Ticket, "Questions for the maintainer":** mark the question answered: `- <question> **Answered
  <date>:** <answer in one or two sentences>`. Keep it there, so the next agent sees it was asked.
- **Ticket, Direction, Acceptance, Decision:** change them so the work follows the answer. Remove what the
  answer rules out.
- **plan/STATUS.md:** remove the question from "Open questions for the maintainer". If the answer
  unblocks a ticket, move it up in "Next tickets" or remove it from "Blockers".
- **Other tickets** that depended on the same answer: adapt them the same way.
- **The document of the topic** (docs/README.md), if the answer outlives the ticket: how it is now and why, in a few
  sentences, without history. `docs/user/` only if a user needs it.
- **docs/decisions.md:** the exception, only for a rejected way that somebody would otherwise build again or undo, in at
  most five sentences. The file goes away in the long run.
- **AGENTS.md:** only if the maintainer explicitly changes a rule. Then the user reviews the diff.
- **log/devlog.md:** one line: date, question, answer, files changed.

## Step 3: Check

- `grep` again: no place still calls the question open or contradicts the answer.
- `uv run python scripts/check_style.py` when docs outside `plan/` changed.

## Step 4: Report

One short list: the files changed and what changed in each, anything that now needs a ticket, and, if a
tracked file changed, that the main checkout is dirty until the user commits.

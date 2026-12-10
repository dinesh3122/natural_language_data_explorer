# Documentation guide

This repository contains the implementation for the HMDA natural-language data explorer. The documents in `docs/` are living project documents: they should describe the code that exists, the decisions that constrain it, and the work that remains.

## Repository boundaries

- All implementation, tests, documentation, evaluation artifacts, and other deliverables belong under `take_home/`.
- `QueryPilot-main/` is a read-only reference project. Do not edit, rename, delete, or reformat it.
- The supplied public 2024 LA/Santa Barbara county CSV, generated HMDA JSON
  dictionary, and committed column-embedding CSV are intentional tracked
  inputs. Do not commit the source dictionary PDF, generated local databases,
  API keys, credentials, or other secrets.
- Before making changes, inspect `git status` and preserve unrelated user work.

## The living documents

| Document | Purpose | Primary authority |
| --- | --- | --- |
| `docs/PROJECT_BRIEF.MD` | What the product is, who it serves, scope, requirements, and success criteria. | Assignment brief, approved scope, and dataset facts. |
| `docs/ARCHITECTURE.MD` | How the system is structured, how data flows, and where trust boundaries exist. | Current code, tests, schema manifest, and runtime configuration. |
| `docs/DECISIONS.MD` | Why consequential design choices were made and what tradeoffs they create. | Accepted decisions and dated repository evidence. |
| `docs/ROADMAP.MD` | Ordered work, dependencies, exit criteria, risks, and current status. | Current code status, tests, evaluation results, and remaining scope. |

The code and tests are authoritative for behavior. The schema manifest and HMDA data dictionary are authoritative for field meanings and published codes. Documentation must not claim that planned behavior is implemented.

## Status vocabulary

Use `Current` or `Implemented` only when code and tests support the claim. Use `Proposed` for intended work, `Blocked` when a concrete dependency prevents progress, `Validated` when repeatable tests or evaluation support the claim, and `Superseded` for decisions replaced by a later decision.

## When to edit each document

- Edit the project brief when users, scope, data coverage, requirements, non-goals, or success criteria change.
- Edit the architecture when a component, interface, data transformation, trust boundary, storage choice, model boundary, or runtime assumption changes.
- Add a decision record when a choice has meaningful alternatives or affects safety, reproducibility, cost, performance, or future migration. Do not silently rewrite history; supersede the old record.
- Edit the roadmap when a phase starts or finishes, priorities change, a risk is discovered, an exit criterion changes, or work becomes blocked.
- Update all affected documents together when one change crosses boundaries.
- After a release or meaningful milestone, review all four documents and make sure the current-state sections still match the repository.

## Documentation workflow

Before editing:

1. Read the relevant code, tests, schema manifest, and data notes.
2. Inspect `git status` and preserve unrelated changes.
3. Decide whether the change is current state, a proposed design, or a historical decision.

After editing:

1. Review the diff and check every factual claim against repository evidence.
2. Run the relevant tests or clearly record why they were unavailable.
3. Check that links, paths, commands, and status labels are accurate.
4. Confirm no raw data, secrets, generated databases, or unrelated files were added.
5. Update the README when a new runnable command, major component, evaluation result, demo, or limitation needs to be discoverable.

## Phase commit and push

At the end of every completed roadmap phase:

1. Update the roadmap, architecture, decisions, README, and other affected
   documentation to match the completed work.
2. Run the relevant tests and review `git diff`, `git status`, and ignored-file
   state.
3. Commit the complete, intended phase change to the repository.
4. Push the phase commit to the configured remote repository.

Do not include unapproved raw datasets, generated databases, credentials, or
secrets in a phase commit. The scoped public county CSV is approved above. If
a push is unavailable, report the reason and leave the local commit ready to
push; do not claim the phase is fully synchronized until the push succeeds.


# Hot memory (auto-loaded)

> The lean, always-loaded context index. Keep it short. Link deeper notes with [[slug]].
> Update this in the same change as the work it describes.

## Now
- Last captured session: 2026-12-31 (see `.harness/memory/episodic/2026-12-31.md`)
- Whole-app review finished 2026-12-31: `docs/plans/done/2026-12-31_IMPROVEMENT_full-review-ui-quality.md`,
  choices and open items in `.harness/archive/decisions/2026-12-31-full-review-scope.md`.
- Coverage is measured over the whole app, windows included. Real windows run in tests through `real_app`.

## Invariants to remember
- Default branch is protected: substantive work goes through a worktree + merge.
- Never `--no-verify`. Fix the gate, log the decision.
- Behavioral contract + agent state machine + stop triggers: `.harness/memory/rules.md` (tiers T0–T3).
  Invariant registry + blast-radius Protection Matrix: `.harness/INVARIANTS.md`. Re-read the T0/T1 tiers +
  state machine after compaction and at plan→execution transitions.

<!-- Contract-read canary (L4) — see the protocol in AGENTS.md. Do not remove. -->
<!--CANARY: COMPASS-->

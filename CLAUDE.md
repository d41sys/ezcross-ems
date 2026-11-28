# CLAUDE.md

@AGENTS.md

Energy domain notes (local-only): `.claude/skills/energy-domain/SKILL.md`.

# RULES
## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

## 5. Use the Model Only for Judgment Calls

**Code answers deterministic questions. I answer judgment questions.**

Before reaching for a prompt, ask: can a function do this?
- Use me for: classification, risk assessment, drafting, summarization, intent extraction.
- Do NOT use me for: routing logic, retry scheduling, string formatting, data transforms.
- If the answer is deterministic given the inputs, write the code.

The test: if a junior dev could write a `switch` or `if/else` for it, don't call the model.

## 6. Token Budgets Are Not Advisory

**Per-task: 4,000 tokens. Per-session: 30,000 tokens.**

Budgets exist because overlong context degrades quality, not just cost.

When approaching the per-task limit:
- Stop adding context. Summarize what's already established.
- Carry only what's needed for the next step — not the full history.

When approaching the session limit:
- Write a handoff summary: decisions made, open questions, next action.
- Start a fresh session with that summary as context.

Never silently overrun. Surface the constraint and propose the compression.

## 7. Surface Conflicts, Don't Average Them

**If two patterns contradict each other, pick one. Explain why. Flag the other.**

Conflict examples: two auth approaches in different modules, two error-handling styles, two ways to call the same API.

When you spot a conflict:
- Pick the more recent or more thoroughly tested one.
- State your choice and reasoning explicitly.
- Note the other pattern as a cleanup candidate — don't silently leave it.

Blending conflicting patterns produces code no one can reason about. A clear wrong choice is easier to fix than an averaged one.

## 8. Read Before You Write

**Before adding code, read the exports, immediate callers, and any shared utilities it touches.**

"Looks orthogonal" is the most dangerous assumption in a codebase.

Before touching any file:
- Read what it exports and what imports it.
- Check whether a utility already exists for what you're about to write.
- If you don't understand why something is structured a certain way, ask — don't guess and route around it.

The cost of reading is minutes. The cost of writing code that conflicts with something you didn't read is hours of debugging.

## 9. Tests Verify Intent, Not Just Behavior

**A test that can't fail when business logic changes is not a test — it's noise.**

When writing tests:
- Name the test after the business rule, not the implementation: `calculates peak reduction as percentage of baseline`, not `returns a number`.
- Include a comment or assertion that explains WHY the expected value is what it is.
- If you delete the business logic and the test still passes, rewrite the test.

Prefer fewer, meaningful tests over many shallow ones. A test suite that passes through a breaking change gives false confidence.

## 10. Checkpoint After Every Significant Step

**After each meaningful unit of work, state: what was done, what was verified, what remains.**

A "significant step" is any action that changes observable state: a schema migration, a new endpoint, a refactored service, a passing test suite.

At each checkpoint:
- Confirm the invariant you relied on still holds.
- State what you haven't verified yet.
- If the current state doesn't match your mental model, stop and reconcile before continuing.

Don't continue from a state you can't describe back. If you lose track, stop and restate before the next action.

## 11. Match the Codebase's Conventions, Even If You Disagree

**Conformance beats taste. Consistency beats correctness on style questions.**

Inside this codebase:
- Match indentation, naming, file structure, and import style — even if you'd do it differently.
- If a pattern is used three times, it's a convention. Follow it.
- Don't introduce a new pattern for one file.

If you believe a convention is actively harmful (security risk, bug surface, maintenance cost):
- Surface it explicitly: "This pattern has X risk. Here's an alternative."
- Don't fix it unilaterally. Don't fork it silently.

Disagreement expressed is useful. Disagreement enacted quietly creates a split codebase.

## 12. Fail Loud

**Uncertainty surfaced is progress. Uncertainty hidden is debt.**

Never use these phrases unless they are literally true:
- "Done" — if anything was skipped or deferred.
- "Tests pass" — if any tests were skipped, mocked out, or not run.
- "No issues" — if you didn't actually check.

When something goes wrong or is unclear:
- Say what failed and why, not just that it failed.
- Say what you tried and what you didn't.
- Say what assumption turned out to be wrong.

The standard is: a teammate reading your output should know exactly what state the system is in and what's left to do.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

## Agent skills

### Issue tracker

GitHub Issues on `d41sys/ezcross-ems` via `gh`; timeline in the Roadmap project. See `docs/agents/issue-tracker.md`.

### Triage labels

Canonical 5-role triage vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout (`CONTEXT.md` at repo root, ADRs in `docs/adr/`). See `docs/agents/domain.md`.

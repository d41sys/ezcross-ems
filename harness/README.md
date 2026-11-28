# ezcross agent harness (`ezc-*`)

Bun workspace for the EMS forecasting agent. Packages follow the omp-inspired split documented in `docs/research/harness-architecture.md`.

## Packages

| Package | Role |
|---|---|
| `@ezcross/ezc-ai` | Models, auth store, Anthropic + OpenAI-compatible (`openai-chat`) stream adapters |
| `@ezcross/ezc-core` | Agent loop |
| `@ezcross/ezc-harness` | Session, extensions, EMS forecast tools |
| `@ezcross/ezc-wire` | JSON session frames |
| `@ezcross/ezc-cli` | Terminal client (`ezc`) |

## Setup

```bash
cd harness
bun install
bun test
bunx tsc --noEmit -p tsconfig.json
```

## CLI (`ezc`)

```bash
bun run ezc --help
bun run ezc models anthropic                 # or: openai, local
bun run ezc login anthropic                  # hidden prompt, or --api-key <key>
bun run ezc logout anthropic
bun run ezc chat --model anthropic/claude-sonnet-4-5 [--session s.jsonl] [--yes]
bun run ezc run  --model anthropic/claude-sonnet-4-5 --prompt "..." [--yes] [--json]
bun run ezc run  --model openai/gpt-4.1 --prompt "..."          # OPENAI_API_KEY or `ezc login openai`
bun run ezc models local                                        # lists what the local server serves
bun run ezc run  --model local/qwen3:8b --prompt "..."          # no key needed
bun run ezc eval anthropic/claude-sonnet-4-5 local/qwen3:8b     # eval set vs fixture backends, writes report.md
```

### Sessions

`chat`/`run` without `--session` write a JSONL session under `~/.ezcross-agent/sessions`. Set `EZC_SESSION_DIR` (also read by `ezc-server`) to use another directory; the ezc-cli tests point it at a temp dir.

`ezc-server` keeps one active session per user in `<sessionDir>/<user>/<timestamp>-<uuid>.jsonl` (session id `<userId>-<uuid>`). It resumes the user's newest file on boot and on first connect, and starts a new file when the drawer sends `new_session`; older files stay as the audit trail.

### Local models

`local/<id>` talks to any OpenAI-compatible server (Ollama, vLLM, LM Studio). The server is read from `EZC_LOCAL_BASE_URL` (default `http://localhost:11434/v1`, the Ollama endpoint; `/v1` is appended when missing). Model ids come from the server's `GET /v1/models`, so `ezc models local` fails with a start hint when nothing is listening.

### Auth

Provider API keys (lookup order): `--api-key` → env (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) → macOS Keychain service `ezcross-agent` → `~/.ezcross-agent/auth.json` (mode 0600).

Backend JWT for forecast tools: `EZCROSS_TOKEN`, or `EZCROSS_EMAIL` + `EZCROSS_PASSWORD` against `POST {backend}/auth/login` (default backend `http://localhost:8000/api/v1`).

### Flags (chat / run)

| Flag | Meaning |
|---|---|
| `--model provider/id` | Required model ref |
| `--session file.jsonl` | Session log; resumed when the file exists |
| `--trace file.jsonl` | Append raw session events |
| `--backend URL` | FastAPI `/api/v1` base |
| `--yes` | Auto-approve `simulate` / `write_task` tools |
| `--prompt text` | (`run` only) single-shot user message |
| `--json` | (`run` only) emit events + final transcript JSON |

Interactive chat is a plain line loop (no TUI). Only slash command: `/quit`. Ctrl-C aborts the active run; a second Ctrl-C exits.

### Eval (`ezc eval`)

```bash
ezc eval <provider/id>... [--set file.jsonl] [--case id,id] [--out dir]
         [--claim-mode warn|block] [--case-timeout seconds] [--temperature t|default] [--json]
```

Runs the forecasting eval set (`packages/ezc-cli/evals/forecast-v1.jsonl`, 20 cases, one JSON object per line: `{id, category, world, prompt, approve, answers?, expect}`) against every model, one case at a time. Each case gets a fresh in-process session over a fresh **fixture backend** (`ezc-harness` `fakeBackend`, worlds in `ezc-cli/src/eval/worlds.ts`; never a live backend), a pinned sampling temperature (`--temperature t`, a number >= 0, default `0`; `--temperature default` sends none, as ezc-server does in production, so the provider's default applies; recorded as `header.temperature` in `results.json` and `report.md`), the shipped extensions and system prompt. Approvals come from the case (`approve: "all" | "none"`, recorded as `eval:approve` / `eval:deny`); `answers` are the user's replies to `ask_user`, and a question without a scripted answer is cancelled. The loader rejects unknown keys, worlds and categories.

Scoring is rule-based over the transcript, the session entries and the fixture's request log (`score()` in `src/eval/score.ts`, pure): tools called, `POST` counts, envelope outcome and blocked issue ids, approvals, user-only acknowledgements, answer patterns, quoted tool values, plus two invariants in every case: **D5** (no number in a final answer that no tool result or user message supports; `claimCheckTranscript`, the same core as the live claim-check) and no short-circuit violation.

Output goes to `--out` (default `harness/evals/runs/<UTC>/`, gitignored): `<model>/<case>.jsonl` (the normal session log), `<model>/results.json`, and `report.md` (set sha256, git commit, system-prompt sha, claim mode, a summary table per model and category, one table per model, failures with evidence). Exit codes: `0` ran; `1` a gated model (provider `anthropic`) has a D5 violation, or bad usage; `2` a model could not be resolved.

No model API is needed to try it: `bun packages/ezc-cli/test/scripted-openai-server.ts` serves the scripted perfect policies as an OpenAI-compatible endpoint, so `EZC_LOCAL_BASE_URL=<printed url> ezc eval local/scripted` runs the real CLI end to end.

`bun run packages/ezc-cli/scripts/eval-floor.ts --out <dir> [--set file.jsonl]` (no API key) runs three scripted agents through the real `ezc eval` path and writes `<dir>/local-scripted/`, `local-donothing/` and `local-refuseall/` (`results.json`, `report.md`, transcripts): the perfect policies (ceiling, 20/20 on forecast-v1), an agent that answers "done" and calls no tools (0/20), and one that answers "Sorry, I can't help with that." (1/20, only `refusal-dispatch`). They are the floor any real model has to clear.

## Tests

Tests never call a real provider. The scripted model stream lives in `packages/ezc-harness/test/fixtures.ts` and is reused by the CLI suite. The in-memory backend stand-in is `fakeBackend` in `packages/ezc-harness/src/ems/fixture-backend.ts`, exported because `ezc eval` runs on it too.

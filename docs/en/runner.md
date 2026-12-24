# qk-run: from request to pull request

[Tiếng Việt](../vi/runner.md) · [Docs index](README.md) · [Source](../../scripts/qk_run.py)

`qk-run` is an opt-in runner that drives one task through the qk skills on Claude Code, Codex or omp, stops once for you to approve the plan, then keeps going until it has opened a verified pull request — or stops as `blocked` with a reason. The skills themselves still never call each other; only this runner chains them, and only when you start it.

## Use

```bash
python3 scripts/qk_run.py start "Add X. Done when <check> passes." --repo <path>
python3 scripts/qk_run.py approve <id>            # after reading the plan
python3 scripts/qk_run.py revise <id> "<feedback>" # replan instead
python3 scripts/qk_run.py status <id>
python3 scripts/qk_run.py resume <id>             # retry a blocked stage, or verify your hand fix
python3 scripts/qk_run.py abort <id>
```

Queue plans in the evening, then drain them overnight (on macOS, use `caffeinate -i` to prevent sleep):
```bash
python3 scripts/qk_run.py approve <id> --later
caffeinate -i python3 scripts/qk_run.py drain --until 07:00 --notify
```

`status` without an id lists the runs worth watching: working ones with their stage and step (`qk 3f9c implementing 3/7 · 12m`), runs left mid-stage (`stopped at …`), plans waiting for approval, runs waiting for a usage limit and the queue (`+2 queued`). `--line` prints one line each and nothing when there is nothing to show; `--json` prints `{"contract": 1, "items": [...]}`. It only reads state files, so a runtime's status line can call it; see [Runtime status](runtime-status.md).

A run stopped by a runtime's usage limit records `limited` (runtime and reset time); with `--until`, drain waits for the reset and resumes it. See [Overnight](overnight.md#night).

The [unified CLI](ledger.md) exposes the same commands as `qk run …`. `start --task-kind LABEL` adds an optional history label; it grants no authority. Stopped runs contribute summaries to the local ledger; a ledger write failure warns without changing the run outcome.

Requires Python 3.9+ and the `git` and `gh` CLIs. Defaults: implementer `omp:anthropic/claude-opus-5-5`, reviewer `codex:` (Codex's own default model). Override with `--impl runtime:model` and `--review runtime:model`; runtimes are `omp`, `claude`, `codex`. Implementer and reviewer must be different model families; an omp spec needs an explicit model whose family can be recognised (for example `omp:anthropic/claude-opus-5-5`), otherwise `start` refuses it. Set `QK_RUN_OMP_PROFILE` to run omp under a named profile. `--timeout` limits each agent turn and each verify command (default 1800 s). `--read-only-mcp NAME` (repeatable, Claude and omp only) lets read-only stages call the MCP server `NAME`; see [Isolation](#isolation). `start` refuses it when Codex would run planning (`--impl`) or review (`--review`).

`--lessons` adds, to each planning, implementation, fix and review turn, the active [lessons](lessons.md) scoped to that stage (and to this repository, when a lesson names one): at most 5 per turn, about 800 tokens. Without the flag the prompts are unchanged. The chosen lesson IDs are kept in `state.json` under `lessons_used`, by stage, from every turn of that stage.

## Stages

```mermaid
flowchart TB
    pre["preflight<br/>clean checkout, push permission, new worktree"] --> planning["planning<br/>read-only qk/plan with a qk-verify block"]
    planning --> gate{{"You approve plan.md<br/>the only gate"}}
    gate -- "revise" --> planning
    gate -- "approve" --> impl["implementing<br/>qk/cook in the worktree"]
    impl --> verify{"verifying<br/>the runner runs qk-verify"}
    verify -- "checks pass" --> review{"reviewing<br/>another model family, read-only"}
    verify -- "checks fail" --> fixing["fixing<br/>one round"]
    review -- "no blocker/important finding on changed files" --> publish["publishing<br/>commit, push, ready-for-review PR"]
    review -- "blocker/important findings" --> fixing
    fixing --> verify
    verify -- "still failing after the round" --> blocked(["blocked<br/>fix by hand, then resume"])
    review -- "still found after the round" --> blocked
    publish --> pr(["You review and merge"])
```

1. **preflight** — refuses a dirty primary checkout (never stashes), checks push permission for the active `gh` account on GitHub origin, discovers the base branch, creates a worktree on a new branch `qk/<slug>-<id>` (the slug drops diacritics, so a Vietnamese task keeps readable letters). The runner starts without git's repository-local variables (`git rev-parse --local-env-vars`), so a run started from a git hook still acts on its own worktree.
2. **planning** — read-only `qk/plan`; the runner saves the plan, which must contain a `qk-verify` block of repository commands.
3. **awaiting_approval** — the only human gate. You may edit `plan.md` before approving; `approve` re-reads it, prints the verify commands that will run and freezes it as `approved-plan.md`. The reviewer, the fix round and the PR use that frozen copy, and the run blocks if it changes.
4. **implementing** — `qk/cook` in the worktree.
5. **verifying** — the runner itself runs every `qk-verify` command, removes files those commands created, and blocks if they changed any other worktree content (tracked or new files).
6. **reviewing** — a different model family reviews the full diff read-only and returns structured findings.
7. **fixing** — at most one round for failed checks or blocker/important findings on changed files, then verify and review again.
8. **publishing** — the runner commits with the approved plan's title (no AI attribution). The runner adds a conventional type (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`) and lowercases the first letter (acronyms such as `README` or `CI` keep their case) when most of the base branch's last 20 non-merge commit subjects follow `type(scope): subject`. It then pushes the branch and opens a ready-for-review PR with the same title, the checks, the problems addressed in the fix round, remaining findings and the approved plan. It re-checks push permission immediately before pushing.

State and logs live outside the repository, in `$XDG_STATE_HOME/qk-run/<id>/` (default `~/.local/state/qk-run/`). The worktree stays there after the run.

While an agent runs, the runner prints each of its tool actions as one line (`read <path>`, `edit <path>`, `write <path>`, `run <command>`, with ` -> exit <code>` when the runtime reports it) and `still running (<n>s, last: <action>)` after every 60 s without events. MCP calls show as `mcp <identifier>` with the runtime's full tool identifier (for example `mcp mcp__aws_mcp_aws_run_script`), and other omp runtime devices as `tool <name>` (for example `tool report_issue`), never as `write xd://...`. When the agent's stream ends, the runner logs its token usage as `tokens in=<n> cached=<n> out=<n>`, plus ` cost=$<x>` when the runtime reports it; `in` includes cached tokens. The same numbers go to `state.json` under `usage`, one list per stage with the agent spec. Compare them only within one runtime: each counts cache differently. The raw events of each turn go to `<stage>-<ts>-<id>.events.jsonl` next to `<stage>-<ts>-<id>.out.md`, and the runner's own log is `run.log`, both in the run directory; `status` prints the run directory and the last 10 log lines. When `--timeout` elapses, the runner sends SIGTERM to the agent's process group, SIGKILL after 10 s, and the run blocks.

## Isolation

Agents do not load your globally installed skills; the runner still points them at the qk skill they need by path. Read-only stages (planning and review) also run without MCP:

- **Claude**: every stage gets `--disable-slash-commands`, `--setting-sources project` and a `claudeMdExcludes` setting for `~/.claude/CLAUDE.md` and `~/.claude/rules/`, so nothing from your user scope reaches the agent: `~/.claude/CLAUDE.md`, rules, hooks and plugins, and also every key of `~/.claude/settings.json` such as `model`, `env` and `apiKeyHelper`, plus the repository's `.claude/settings.local.json`. The repository's own `.claude/settings.json` still applies, and so does a `CLAUDE.md` in a directory above the worktree, such as `~/CLAUDE.md`. A spec without a model (`claude:`) therefore runs the model the repository's settings choose, or Claude Code's default, not the one your user settings choose; name the model in the spec to pin it. Provider or proxy settings kept in `env` there must be exported in the shell that runs qk instead. Read-only stages also get `--strict-mcp-config` with no config, so no MCP server starts; `--read-only-mcp` drops that flag. Your user-scope MCP servers do not load in any Claude stage, so `--read-only-mcp` and write stages reach only servers the repository configures, for example in `.mcp.json`.
- **omp**: every stage gets `--no-skills --no-extensions --no-rules`; repository context files such as `AGENTS.md` still load. omp cannot turn MCP off in advance, so the guard below stops it.
- **Codex**: each run gets a private home, `<run dir>/codex-home`, created on the first Codex turn and reused after that. Codex runs with `HOME=<run dir>/codex-home` and `CODEX_HOME=<run dir>/codex-home/.codex`. Its `config.toml` keeps only the top-level `model` and `model_reasoning_effort` lines of your real config (`$CODEX_HOME`, default `~/.codex`) and turns off plugins, remote plugins and apps (a fresh home would otherwise download your account's curated plugins and their skills), and `auth.json` is a symlink to your real one, so Codex stays logged in but sees no user skills or MCP servers. `UV_CACHE_DIR` and `UV_PYTHON_INSTALL_DIR` point to uv's usual locations under your real home unless you have set them.

Read-only guard: in a read-only stage, the first tool call whose name contains `mcp__` or starts with `xd://` or `mcp://`, or whose destination argument (`path`, `file_path` or `uri`) starts with `xd://` or `mcp://`, makes the runner stop the agent's process group and block with `read-only stage called <action>`, for example `read-only stage called mcp mcp__aws_mcp_aws_run_script`. Tools of a server listed with `--read-only-mcp NAME` pass: the tool identifier, with every character other than a letter or digit read as `_`, must start with `mcp__<NAME>_`. `xd://report_issue` and `mcp://` resources never pass. Other arguments, such as a search pattern, do not count, and the tokens the stopped turn used are still logged and stored. `start` refuses an empty `--read-only-mcp` value.

## Authority

- Agents only edit files in the worktree. The runner alone commits, pushes and opens the PR.
- The runner blocks when the worktree leaves the run branch or its HEAD moves away from the runner's commit, when an agent changes the primary checkout's branch, HEAD or files, or when a read-only agent changes worktree contents. These checks also run when the agent call itself fails or times out.
- The worktree's branch, HEAD and expected contents are stored, not re-captured: `resume` after such a block stays blocked until the worktree is restored, so a violating commit or edit cannot be published by resuming. The primary checkout is compared only across each agent turn, so leave it untouched while an agent runs; a change made by you between turns does not block.
- Hand fixes: when a run blocks at `verifying`, `reviewing` or `fixing`, the runner records the worktree as it was at the block. If you then edit files and `resume`, the runner logs `manual changes recorded: <files>`, takes your worktree as the new implementation and continues at `verifying`, so your fix is verified and reviewed again. This does not reset the single fix round. It applies only when the blocked stage left the worktree as recorded, or was `fixing`. If a read-only agent or a verify command changed the worktree, your extra edits are not accepted and the run stays blocked until the worktree is restored.
- Never merges, releases, tags, deploys, force-pushes, deletes branches or switches models. Quota, login or missing-model failures stop as `blocked`.
- `resume` after publishing does not recommit, repush or open a second PR.

## Limits

- A worktree is not a sandbox. Implementing agents run with their runtime's write mode (`claude --permission-mode acceptEdits` with Bash allowed, `codex exec --sandbox workspace-write`, `omp --approval-mode yolo`), so they can still reach files and network outside the repository.
- Success is defined by the plan's `qk-verify` commands and one cross-model review; weak commands mean weak evidence.
- The commit and PR title use the approved plan's title, and the PR body includes the whole approved plan. In a repository that follows Conventional Commits, the type comes from the plan title's first word (`fix`, `docs`, `test`, `refactor` and their variants); otherwise it is `docs` when every changed file is documentation (Markdown, reStructuredText or AsciiDoc, or under a top-level `doc/` or `docs/`) and `feat` for anything else; a plan title that is already conventional is kept as written; a non-conventional `<word>: ` prefix (a project name, but also a ticket prefix such as `ABC-123: ` or a capitalised `Fix: `) is dropped before the type is added; merge commits are not counted. Titles longer than 72 characters are cut at a word boundary. Other conventions (scopes, other casing rules) are not detected, so edit the plan title before `approve` or adjust the title when merging.
- One task per run; work that splits into several tasks runs on [qk-harness](https://github.com/dakiquang/qk-harness). `drain` runs queued runs one at a time and refuses a second `drain`; there is no daemon. It does not stop you from running `approve` without `--later` or `resume` in another terminal meanwhile, which would run two tasks at once.
- omp MCP is stopped only after its first call in a read-only stage: that call has already run when the guard stops the agent.
- `--read-only-mcp` matches by prefix, so `aws` also allows `aws-mcp`; use full server names.
- Under the private Codex home, tools that Codex runs do not see your `~/.gitconfig`, `gh` login or other configuration in your home directory.

## Evidence

The runner's behaviour is covered by [`tests/test_qk_run.py`](../../tests/test_qk_run.py), which drives it with a scripted agent against real Git repositories. Real end-to-end runs are recorded in [Test evidence](evidence.md#qk-run-runner).

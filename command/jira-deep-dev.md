---
description: Deep JIRA implement
agent: build
subtask: true
---

<summary>
You MUST take a JIRA key or a local requirement and drive it to completion.
You SHOULD fetch ticket context (ticket + parent + linked issues) before coding.
You MUST validate with project checks/tests and avoid auto-committing.
</summary>

<user_guidelines>
$ARGUMENTS
</user_guidelines>

<context>

## Working directory signal
!`pwd`

## Repo signal (if git)
!`git rev-parse --show-toplevel 2>/dev/null || true`
!`git status --porcelain=v1 -b 2>/dev/null || true`

## Project shape (best-effort)
!`ls -la 2>/dev/null || true`
!`ls -la .opencode 2>/dev/null || true`

</context>

<objective>
You MUST implement the work item end-to-end, producing consistent dev docs and working code.
You MUST use the updated `jira` skill helper (Python) for all JIRA ticket fetching.
You MUST keep JIRA traversal bounded (visited set; default depth 4; stop when you have enough context).
You MUST NOT create a git commit automatically; if tests pass, you SHOULD propose a commit message.
</objective>

<workflow>

## 0) Resolve input

Interpret the user_guidelines as ONE input string.

- If it matches a JIRA key (e.g. `PROJ-123`): treat it as `{ID}`.
- Otherwise: treat it as a local requirement title.
  - Create `{ID}` = `LOCAL-YYYYMMDD-NNN`.
  - You MUST choose NNN by scanning `.opencode/dev_docs/` (if present) for the highest `LOCAL-YYYYMMDD-` prefix for today and incrementing; if `.opencode/dev_docs/` does not exist, use `001`.

## 1) Gather context (mandatory)

### 1.1 Preconditions
- Verify Python 3 is available.
- Verify Jira env vars exist:
  - `JIRA_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`
- If missing, stop and ask the user to configure them.

### 1.2 JIRA ticket context (if input is JIRA)
You MUST follow the updated `jira` skill guidance, using the Python helper:

- Fetch bounded context as a single JSON object:
  - `python3 ~/.config/opencode/skills/jira/scripts/jira_context.py --ticket {ID} --depth 4 --pretty`

Notes:
- The helper includes parent + linked issues + comments in one combined output.
- It will also detect Confluence links and (best-effort) call the Confluence skill helper to fetch page context.

You MUST extract:
- Title/summary, type, priority, status, assignee
- Description/background and acceptance criteria (or definition of done)

You MUST also extract (from the returned JSON):
- Parent chain and linked issues as needed
- Comments when they contain implementation decisions

### 1.3 Local requirement context (if input is local)
You MUST ask for missing acceptance criteria if the request is underspecified.

## 2) Create standardized dev docs (mandatory)

All documents MUST be created under:
- `.opencode/dev_docs/{ID}_{slug}/`

Slug rules:
- Lowercase
- Replace whitespace with `-`
- Remove special characters
- Max 5 words

You MUST create exactly four Markdown files:
- `requirements.md`
- `analysis.md`
- `solution-plan.md`
- `test-plan.md`

You MUST use the document templates and structure described in the `deep-jira-auto-implementation` skill.
You MUST ensure cross-links among the four documents.

## 3) Plan + implement (disciplined loop)

### 3.0 Git safety preflight (mandatory before any code changes)

If the working directory is a git repo:

0) Determine the default branch (do NOT hardcode `main`).
   - Prefer:
     - `git symbolic-ref --quiet --short refs/remotes/origin/HEAD | sed 's@^origin/@@'`
   - Fallback:
     - `git remote show origin | awk '/HEAD branch/ {print $NF}'`
   - If you cannot determine it, stop and ask the user.
   - Call it `{DEFAULT_BRANCH}`.

1) Ensure the repo is clean.
   - Run `git status --porcelain=v1 -b`.
   - If there are uncommitted changes or untracked files:
     - Ask the user to confirm whether to reset to the remote default branch.
     - If the user says **yes**:
       - `git fetch --prune`
       - `git checkout -B {DEFAULT_BRANCH} origin/{DEFAULT_BRANCH}`
       - `git reset --hard origin/{DEFAULT_BRANCH}`
       - `git clean -fd`
     - If the user says **no**: stop the entire process immediately.

2) Ensure `{DEFAULT_BRANCH}` is up to date.
   - `git fetch --prune`
   - `git checkout -B {DEFAULT_BRANCH} origin/{DEFAULT_BRANCH}`
   - `git reset --hard origin/{DEFAULT_BRANCH}`

3) Create and switch to a new development branch:
   - Name must be `anders/{ID}` (e.g. `anders/CC-11398`).
   - `git checkout -b anders/{ID}`

### 3.1 Repo discovery
Identify build/lint/test commands based on repo files (e.g., `package.json`, `pyproject.toml`, `go.mod`, `Cargo.toml`, `Makefile`, `justfile`).
If unclear, ask the user which command(s) constitute “tests”.

### 3.2 Implement MVP first
- Map acceptance criteria to concrete code changes.
- Keep changes minimal and aligned with existing patterns.
- Validate early and often (fast checks first, then full tests).

### 3.3 Validation
Before reporting “done”:
- Run the relevant checks/tests and ensure they pass.
- If there are pre-existing failures unrelated to your changes, call them out explicitly.

## 4) Completion

- Provide a short AC → change mapping.
- Provide a suggested commit message.
- Do NOT commit automatically.

### 4.1 Post implementation summary back to Jira (Jira tickets only)

If `{ID}` is a Jira key and validation succeeded:

1) Draft a “revised description / implementation summary” comment that includes:
   - What changed (high-level)
   - Any config/migration steps
   - How it was tested (exact commands)
   - Links to `.opencode/dev_docs/{ID}_{slug}/` docs
   - Any follow-ups / known limitations

2) Show the exact comment body to the user and ask for confirmation to post it.
   - If the user declines, do not post.

3) If the user approves, post the comment using the Jira skill helper:
   - `python3 ~/.config/opencode/skills/jira/scripts/jira_context.py comment --ticket {ID} --body-file /absolute/path/to/comment.txt`

</workflow>

---
name: jira
description: Fetch and summarize JIRA ticket context (ticket details, parent ticket, linked tickets, and comments) using the Jira REST API via a Python helper. Use this skill whenever you need to understand work scope, acceptance criteria, dependencies, blockers, or history from a JIRA issue.
license: Complete terms in LICENSE.txt
---

## When to use this skill
Use this skill whenever the user references:
- A JIRA issue key (e.g. `PROJ-123`)
- A “ticket”, “work item”, “story”, “bug”, “epic”, or “task” in JIRA
- Work planning that depends on acceptance criteria, scope, dependencies, or linked issues

## Hard requirements
- Use `scripts/jira_context.py` (Python) to fetch tickets.
- Read Jira credentials from env vars:
  - `JIRA_URL`
  - `JIRA_EMAIL`
  - `JIRA_API_TOKEN`
- Always fetch, in one combined JSON output:
  - Ticket details
  - Parent ticket (if present)
  - Linked tickets (issue links)
  - Comments
- Bound recursion with `--depth` (default: **4**); keep a `visited` set to avoid cycles.
- If the ticket includes a Confluence link, also fetch a brief Confluence page summary using the Confluence skill (if available).

## Preconditions / dependencies
Before fetching any tickets:

1. Ensure Python 3 is available.
2. Ensure the env vars are set:
   - `JIRA_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`

Suggested checks:
```bash
python3 --version
python3 -c 'import os; [print(k) for k in ("JIRA_URL","JIRA_EMAIL","JIRA_API_TOKEN") if os.getenv(k)]'
```

## Core commands (copy/paste)

### Fetch bounded ticket context as JSON
```bash
python3 scripts/jira_context.py --ticket TICKET-ID --depth 4
```

Optional flags:
```bash
python3 scripts/jira_context.py --ticket TICKET-ID --depth 2 --pretty
python3 scripts/jira_context.py --ticket TICKET-ID --no-confluence
```

### Post a comment to a ticket (write)
Guardrail: show the comment text first and ask the user before posting.

```bash
python3 scripts/jira_context.py comment --ticket TICKET-ID --body "<comment text>"
# or
python3 scripts/jira_context.py comment --ticket TICKET-ID --body-file /absolute/path/to/comment.txt
```

## Recommended workflow (repeatable)
When asked to “fetch ticket details” for `TICKET-ID`:

1. Run:
   ```bash
   python3 scripts/jira_context.py --ticket TICKET-ID --depth 4 --pretty
   ```
2. Use the returned object to understand:
   - The ticket itself (summary/type/status/description)
   - Parent chain (context)
   - Linked tickets (dependencies, blockers, duplicates)
   - Comments (implementation details, decisions)
   - Any Confluence RCA/design pages linked from the ticket

## Guardrails
- Don’t fetch an unbounded graph: keep a `visited` set and limit recursion depth.
- If you encounter permission errors, report which ticket failed and continue with the rest.
- If `acli` returns transient errors, retry the exact same command up to **2 times**.

## Helper script
- `scripts/jira_context.py` (prints a single JSON object)

Example:
```bash
python3 scripts/jira_context.py --ticket PROJ-123 --depth 4 --pretty
```

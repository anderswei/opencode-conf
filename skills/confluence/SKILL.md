---
name: confluence
description: Fetch and summarize Confluence page context (read by page id/url, or keyword search) using the Confluence REST API via a Python helper. Use this skill whenever you need to find/design/incident/RCA documentation in Confluence.
---

## When to use this skill
Use this skill whenever the user references:
- A Confluence page URL or page ID
- “Confluence”, “doc”, “RCA”, “runbook”, “design doc”, “postmortem”, “incident report”
- You need to search Confluence for a keyword to find relevant documentation

## Hard requirements
- Use `scripts/confluence_context.py` (Python).
- Read Confluence credentials from env vars:
  - `CONFLUENCE_USERNAME`
  - `CONFLUENCE_API_TOKEN`
  - Optional base URL env var: `CONFLUENCE_BASE_URL` (defaults to `https://tigertext.atlassian.net`)
- Support:
  - Reading a specific page by ID or URL
  - Searching by keyword (CQL search)
- Output must be a single JSON object.
- Do not print secrets.

## Core commands (copy/paste)

### Read a page
```bash
python3 scripts/confluence_context.py read --page 4395433985
python3 scripts/confluence_context.py read --page "https://tigertext.atlassian.net/wiki/spaces/ENG/pages/4395433985/..."
```

### Search
```bash
python3 scripts/confluence_context.py search --query "UMMS" --limit 5
python3 scripts/confluence_context.py search --query "TLS handshake" --space ENG --limit 5
```

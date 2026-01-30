#!/usr/bin/env python3

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from requests.auth import HTTPBasicAuth


DEFAULT_DEPTH = 4


@dataclass(frozen=True)
class JiraConfig:
    base_url: str
    email: str
    api_token: str


def _require_env(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(f"Missing required env var: {name}")
    return v


def load_jira_config() -> JiraConfig:
    base_url = _require_env("JIRA_URL").rstrip("/")
    email = _require_env("JIRA_EMAIL")
    api_token = _require_env("JIRA_API_TOKEN")
    return JiraConfig(base_url=base_url, email=email, api_token=api_token)


def requests_session(cfg: JiraConfig) -> requests.Session:
    s = requests.Session()
    s.auth = HTTPBasicAuth(cfg.email, cfg.api_token)
    s.headers.update(
        {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
    )
    return s


def _request_with_retries(
    s: requests.Session,
    method: str,
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout_s: int = 30,
    retries: int = 2,
) -> requests.Response:
    last_exc: Optional[BaseException] = None
    for attempt in range(retries + 1):
        try:
            resp = s.request(
                method,
                url,
                params=params,
                json=json_body,
                timeout=timeout_s,
            )
            # Retry on 429/5xx. 401/403/404 are real failures.
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
            return resp
        except requests.RequestException as e:
            last_exc = e
            if attempt >= retries:
                break
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"Request failed after retries: {method} {url}") from last_exc


def _jira_issue_url(cfg: JiraConfig, key: str) -> str:
    return f"{cfg.base_url}/rest/api/3/issue/{urllib.parse.quote(key)}"


def _jira_comments_url(cfg: JiraConfig, key: str) -> str:
    return f"{cfg.base_url}/rest/api/3/issue/{urllib.parse.quote(key)}/comment"


def post_comment(
    cfg: JiraConfig,
    s: requests.Session,
    key: str,
    *,
    body: str,
) -> Dict[str, Any]:
    url = _jira_comments_url(cfg, key)
    resp = _request_with_retries(s, "POST", url, json_body={"body": body})
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Jira comment post failed {key}: {resp.status_code} {resp.text}")
    return resp.json()


def fetch_issue(
    cfg: JiraConfig,
    s: requests.Session,
    key: str,
    *,
    fields: Optional[List[str]] = None,
) -> Dict[str, Any]:
    params: Dict[str, Any] = {}
    if fields:
        params["fields"] = ",".join(fields)
    resp = _request_with_retries(s, "GET", _jira_issue_url(cfg, key), params=params)
    if resp.status_code != 200:
        raise RuntimeError(f"Jira issue fetch failed {key}: {resp.status_code} {resp.text}")
    return resp.json()


def fetch_all_comments(
    cfg: JiraConfig,
    s: requests.Session,
    key: str,
    *,
    page_size: int = 100,
) -> List[Dict[str, Any]]:
    comments: List[Dict[str, Any]] = []
    start_at = 0
    while True:
        resp = _request_with_retries(
            s,
            "GET",
            _jira_comments_url(cfg, key),
            params={"startAt": start_at, "maxResults": page_size, "orderBy": "created"},
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Jira comment fetch failed {key}: {resp.status_code} {resp.text}")
        payload = resp.json()
        batch = payload.get("comments") or []
        comments.extend(batch)
        start_at = int(payload.get("startAt", 0)) + int(payload.get("maxResults", len(batch)))
        total = int(payload.get("total", len(comments)))
        if len(comments) >= total:
            break
    return comments


def _extract_parent_key(issue: Dict[str, Any]) -> Optional[str]:
    fields = issue.get("fields") or {}
    parent = fields.get("parent")
    if isinstance(parent, dict):
        key = parent.get("key")
        if isinstance(key, str) and key.strip():
            return key.strip()
    return None


def _extract_linked_keys(issue: Dict[str, Any]) -> List[str]:
    fields = issue.get("fields") or {}
    links = fields.get("issuelinks") or []
    keys: List[str] = []
    for link in links:
        if not isinstance(link, dict):
            continue
        inward = link.get("inwardIssue")
        outward = link.get("outwardIssue")
        for other in (inward, outward):
            if isinstance(other, dict):
                k = other.get("key")
                if isinstance(k, str) and k.strip():
                    keys.append(k.strip())
    # stable dedupe
    seen: Set[str] = set()
    out: List[str] = []
    for k in keys:
        if k in seen:
            continue
        seen.add(k)
        out.append(k)
    return out


def _to_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    # Jira description/comment bodies may be Atlassian Document Format (ADF) objects.
    return json.dumps(v, ensure_ascii=False)


# Only match Confluence URLs that include a stable numeric page id.
_CONFLUENCE_URL_RE = re.compile(r"https?://[^\s\]]+/wiki/(?:spaces/[^\s/]+/pages/\d+|pages/\d+|pages/viewpage\.action\?pageId=\d+)")


def extract_confluence_urls_from_issue(issue: Dict[str, Any], comments: List[Dict[str, Any]]) -> List[str]:
    texts: List[str] = []
    fields = issue.get("fields") or {}
    for k in ("summary", "description"):
        if k in fields:
            texts.append(_to_text(fields.get(k)))
    for c in comments:
        body = c.get("body")
        if body is not None:
            texts.append(_to_text(body))
    found: List[str] = []
    for t in texts:
        found.extend(_CONFLUENCE_URL_RE.findall(t))
    # stable dedupe
    seen: Set[str] = set()
    out: List[str] = []
    for u in found:
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
    return out


def _min_issue_view(issue: Dict[str, Any], comments: List[Dict[str, Any]]) -> Dict[str, Any]:
    fields = issue.get("fields") or {}
    return {
        "key": issue.get("key"),
        "self": issue.get("self"),
        "fields": {
            "summary": fields.get("summary"),
            "issuetype": (fields.get("issuetype") or {}).get("name") if isinstance(fields.get("issuetype"), dict) else None,
            "status": (fields.get("status") or {}).get("name") if isinstance(fields.get("status"), dict) else None,
            "priority": (fields.get("priority") or {}).get("name") if isinstance(fields.get("priority"), dict) else None,
            "assignee": (fields.get("assignee") or {}).get("displayName") if isinstance(fields.get("assignee"), dict) else None,
            "reporter": (fields.get("reporter") or {}).get("displayName") if isinstance(fields.get("reporter"), dict) else None,
            "parent": (fields.get("parent") or {}).get("key") if isinstance(fields.get("parent"), dict) else None,
            "issuelinks": [
                {
                    "type": ((l.get("type") or {}).get("name") if isinstance(l, dict) else None),
                    "inwardIssue": ((l.get("inwardIssue") or {}).get("key") if isinstance(l, dict) and isinstance(l.get("inwardIssue"), dict) else None),
                    "outwardIssue": ((l.get("outwardIssue") or {}).get("key") if isinstance(l, dict) and isinstance(l.get("outwardIssue"), dict) else None),
                }
                for l in (fields.get("issuelinks") or [])
                if isinstance(l, dict)
            ],
            "description": fields.get("description"),
        },
        "comments": [
            {
                "id": c.get("id"),
                "author": (c.get("author") or {}).get("displayName") if isinstance(c.get("author"), dict) else None,
                "created": c.get("created"),
                "updated": c.get("updated"),
                "body": c.get("body"),
            }
            for c in comments
            if isinstance(c, dict)
        ],
    }


def _run_confluence_skill(url_or_id: str, timeout_s: int = 45) -> Optional[Dict[str, Any]]:
    """Best-effort integration: call confluence skill helper if present."""
    script = os.path.expanduser("~/.config/opencode/skills/confluence/scripts/confluence_context.py")
    if not os.path.exists(script):
        return None
    try:
        proc = subprocess.run(
            [sys.executable, script, "read", "--page", url_or_id],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_s,
        )
    except Exception:
        return None

    if proc.returncode != 0:
        # don't propagate; keep Jira context available
        return {"error": "confluence_skill_failed", "stderr": proc.stderr[-2000:]}
    try:
        return json.loads(proc.stdout)
    except Exception:
        return {"error": "confluence_skill_invalid_json", "stdout": proc.stdout[:2000]}


def build_context(
    cfg: JiraConfig,
    s: requests.Session,
    root_key: str,
    *,
    depth: int,
    include_confluence: bool,
) -> Dict[str, Any]:
    fields = [
        "summary",
        "issuetype",
        "status",
        "priority",
        "assignee",
        "reporter",
        "parent",
        "issuelinks",
        "description",
    ]

    visited: Set[str] = set()
    graph: Dict[str, Dict[str, Any]] = {}
    errors: List[Dict[str, Any]] = []

    # queue items = (key, depth_remaining)
    queue: List[Tuple[str, int]] = [(root_key, depth)]

    while queue:
        key, remaining = queue.pop(0)
        if key in visited:
            continue
        visited.add(key)

        try:
            issue = fetch_issue(cfg, s, key, fields=fields)
            comments = fetch_all_comments(cfg, s, key)
        except Exception as e:
            errors.append({"key": key, "error": str(e)})
            continue

        parent_key = _extract_parent_key(issue)
        linked_keys = _extract_linked_keys(issue)

        confluence_urls: List[str] = []
        confluence_pages: List[Dict[str, Any]] = []
        if include_confluence:
            try:
                confluence_urls = extract_confluence_urls_from_issue(issue, comments)
                # limit to avoid huge payloads
                for u in confluence_urls[:5]:
                    page = _run_confluence_skill(u)
                    if page is not None:
                        confluence_pages.append(page)
            except Exception:
                pass

        graph[key] = {
            "issue": _min_issue_view(issue, comments),
            "parent": parent_key,
            "linked": linked_keys,
            "confluence_urls": confluence_urls,
            "confluence_pages": confluence_pages,
        }

        if remaining <= 0:
            continue
        if parent_key:
            queue.append((parent_key, remaining - 1))
        for lk in linked_keys:
            queue.append((lk, remaining - 1))

    return {
        "root": root_key,
        "depth": depth,
        "issues": graph,
        "errors": errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Jira helper (context fetch + optional comment posting)")
    sub = ap.add_subparsers(dest="cmd", required=False)

    ap_ctx = sub.add_parser("context", help="Fetch bounded Jira ticket context as JSON")
    ap_ctx.add_argument("--ticket", required=True, help="Jira issue key, e.g. CC-11398")
    ap_ctx.add_argument("--depth", type=int, default=DEFAULT_DEPTH, help=f"Recursion depth (default: {DEFAULT_DEPTH})")
    ap_ctx.add_argument("--pretty", action="store_true", help="Pretty-print JSON")
    ap_ctx.add_argument("--no-confluence", action="store_true", help="Disable Confluence link extraction/integration")

    ap_cmt = sub.add_parser("comment", help="Post a Jira comment (write)")
    ap_cmt.add_argument("--ticket", required=True, help="Jira issue key")
    ap_cmt.add_argument("--body", help="Comment body")
    ap_cmt.add_argument("--body-file", help="Read comment body from file")
    ap_cmt.add_argument("--pretty", action="store_true", help="Pretty-print JSON")

    # Back-compat: if called without subcommand, treat as "context" with old flags.
    if len(sys.argv) > 1 and sys.argv[1] not in ("context", "comment"):
        argv = ["context", *sys.argv[1:]]
    else:
        argv = sys.argv[1:]
    args = ap.parse_args(argv)

    try:
        cfg = load_jira_config()
    except Exception as e:
        print(str(e), file=sys.stderr)
        return 2

    s = requests_session(cfg)
    try:
        if args.cmd in (None, "context"):
            payload = build_context(
                cfg,
                s,
                args.ticket,
                depth=max(0, args.depth),
                include_confluence=not args.no_confluence,
            )
        else:
            if bool(args.body) == bool(args.body_file):
                raise RuntimeError("Exactly one of --body or --body-file is required")
            if args.body_file:
                with open(args.body_file, "r", encoding="utf-8") as f:
                    body = f.read()
            else:
                body = args.body
            payload = post_comment(cfg, s, args.ticket, body=body)
    except Exception as e:
        print(str(e), file=sys.stderr)
        return 1

    if args.pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

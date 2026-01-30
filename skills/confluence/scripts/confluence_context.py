#!/usr/bin/env python3

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests
from requests.auth import HTTPBasicAuth


DEFAULT_BASE_URL = "https://tigertext.atlassian.net"


@dataclass(frozen=True)
class ConfluenceConfig:
    base_url: str
    username: str
    api_token: str


def _require_env(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(f"Missing required env var: {name}")
    return v


def load_confluence_config() -> ConfluenceConfig:
    base_url = os.getenv("CONFLUENCE_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    username = _require_env("CONFLUENCE_USERNAME")
    api_token = _require_env("CONFLUENCE_API_TOKEN")
    return ConfluenceConfig(base_url=base_url, username=username, api_token=api_token)


def requests_session(cfg: ConfluenceConfig) -> requests.Session:
    s = requests.Session()
    s.auth = HTTPBasicAuth(cfg.username, cfg.api_token)
    s.headers.update({"Accept": "application/json"})
    return s


def _request_with_retries(
    s: requests.Session,
    method: str,
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    timeout_s: int = 30,
    retries: int = 2,
) -> requests.Response:
    last_exc: Optional[BaseException] = None
    for attempt in range(retries + 1):
        try:
            resp = s.request(method, url, params=params, timeout=timeout_s)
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


_PAGE_ID_RE = re.compile(r"/pages/(\d+)")
_PAGE_ID_QS_RE = re.compile(r"[?&]pageId=(\d+)")


def parse_page_id(page: str) -> str:
    page = page.strip()
    if page.isdigit():
        return page
    m = _PAGE_ID_QS_RE.search(page)
    if m:
        return m.group(1)
    m = _PAGE_ID_RE.search(page)
    if m:
        return m.group(1)
    # Confluence short links can be /x/<token>. We don't have a reliable offline
    # resolver without calling the network; allow passing full URL only.
    raise RuntimeError("Unable to parse Confluence page id from input")


def confluence_v1_content_url(cfg: ConfluenceConfig, content_id: str) -> str:
    return f"{cfg.base_url}/wiki/rest/api/content/{urllib.parse.quote(content_id)}"


def confluence_v1_search_url(cfg: ConfluenceConfig) -> str:
    return f"{cfg.base_url}/wiki/rest/api/content/search"


def read_page(cfg: ConfluenceConfig, s: requests.Session, page: str, *, include_body: bool = True) -> Dict[str, Any]:
    page_id = parse_page_id(page)
    expand = ["space", "version", "history"]
    if include_body:
        expand.append("body.storage")
    resp = _request_with_retries(
        s,
        "GET",
        confluence_v1_content_url(cfg, page_id),
        params={"expand": ",".join(expand)},
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Confluence page fetch failed {page_id}: {resp.status_code} {resp.text}")
    data = resp.json()
    # Best-effort canonical URL
    links = data.get("_links") or {}
    webui = links.get("webui")
    url = f"{cfg.base_url}/wiki{webui}" if isinstance(webui, str) else None

    out: Dict[str, Any] = {
        "id": data.get("id"),
        "type": data.get("type"),
        "title": data.get("title"),
        "space": (data.get("space") or {}).get("key") if isinstance(data.get("space"), dict) else None,
        "url": url,
        "version": (data.get("version") or {}).get("number") if isinstance(data.get("version"), dict) else None,
        "history": {
            "createdDate": ((data.get("history") or {}).get("createdDate"))
            if isinstance(data.get("history"), dict)
            else None,
            "createdBy": (((data.get("history") or {}).get("createdBy") or {}).get("displayName"))
            if isinstance(data.get("history"), dict)
            else None,
        },
    }
    if include_body:
        out["body"] = {
            "storage": (((data.get("body") or {}).get("storage") or {}).get("value"))
            if isinstance(data.get("body"), dict)
            else None
        }
    return out


def search_pages(
    cfg: ConfluenceConfig,
    s: requests.Session,
    query: str,
    *,
    space: Optional[str],
    limit: int,
) -> Dict[str, Any]:
    q = query.strip()
    q = q.replace('"', '\\"')
    # CQL exact phrase search on title/body.
    cql = f'(type=page) AND (title ~ "{q}" OR text ~ "{q}")'
    if space:
        cql = f'{cql} AND space="{space}"'
    resp = _request_with_retries(
        s,
        "GET",
        confluence_v1_search_url(cfg),
        params={"cql": cql, "limit": str(limit), "expand": "space,version"},
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Confluence search failed: {resp.status_code} {resp.text}")
    data = resp.json()
    results = data.get("results") or []
    out_results: List[Dict[str, Any]] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        rid = r.get("id")
        links = r.get("_links") or {}
        webui = links.get("webui")
        url = f"{cfg.base_url}/wiki{webui}" if isinstance(webui, str) else None
        out_results.append(
            {
                "id": rid,
                "title": r.get("title"),
                "space": (r.get("space") or {}).get("key") if isinstance(r.get("space"), dict) else None,
                "url": url,
                "version": (r.get("version") or {}).get("number") if isinstance(r.get("version"), dict) else None,
            }
        )
    return {"query": query, "space": space, "limit": limit, "results": out_results}


def main() -> int:
    ap = argparse.ArgumentParser(description="Confluence context helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ap_read = sub.add_parser("read", help="Read a Confluence page by ID or URL")
    ap_read.add_argument("--page", required=True, help="Page id (digits) or full Confluence URL")
    ap_read.add_argument("--no-body", action="store_true", help="Exclude body.storage from output")
    ap_read.add_argument("--pretty", action="store_true", help="Pretty-print JSON")

    ap_search = sub.add_parser("search", help="Search for pages by keyword")
    ap_search.add_argument("--query", required=True, help="Search term")
    ap_search.add_argument("--space", help="Optional space key")
    ap_search.add_argument("--limit", type=int, default=5, help="Max results (default: 5)")
    ap_search.add_argument("--pretty", action="store_true", help="Pretty-print JSON")

    args = ap.parse_args()

    try:
        cfg = load_confluence_config()
    except Exception as e:
        print(str(e), file=sys.stderr)
        return 2
    s = requests_session(cfg)

    try:
        if args.cmd == "read":
            payload = read_page(cfg, s, args.page, include_body=not args.no_body)
        else:
            payload = search_pages(cfg, s, args.query, space=args.space, limit=max(1, args.limit))
    except Exception as e:
        print(str(e), file=sys.stderr)
        return 1

    if getattr(args, "pretty", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

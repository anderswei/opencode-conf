#!/usr/bin/env bash
set -euo pipefail

# Fetch JIRA ticket context via `acli`:
# - ticket details
# - parent ticket (if any)
# - linked tickets (issueLinks)
# Supports bounded recursion to avoid exploding graphs.

TICKET_ID="${1:-}"
if [[ -z "$TICKET_ID" ]]; then
  echo "Usage: $0 TICKET-ID" >&2
  exit 2
fi

: "${MAX_DEPTH:=2}"     # how deep to traverse (ticket -> parent/links -> ...)
: "${MAX_LINKS:=25}"    # max linked tickets to traverse per ticket
: "${ACLIRETRIES:=2}"   # retry count after initial attempt (total attempts = 1 + ACLIRETRIES)
: "${ACLIBACKOFF:=1}"   # base seconds between retries (linear backoff)
: "${ACLITIMEOUT:=}"    # optional, e.g. "20s"; requires GNU coreutils `timeout`
: "${FULL_VIEW:=0}"     # set to 1 to also run `acli jira workitem view KEY` (extra call per ticket)

need_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Missing required command: $1" >&2
    exit 127
  fi
}

need_cmd acli
need_cmd jq

acli_retry() {
  # Runs acli command with retry-on-error.
  # NOTE: We keep this generic (not hardcoding `acli`) so callers can pass subcommands/args.
  local attempt=0
  while true; do
    if [[ -n "$ACLITIMEOUT" ]] && command -v timeout >/dev/null 2>&1; then
      if timeout "$ACLITIMEOUT" "$@"; then
        return 0
      fi
    else
      if "$@"; then
        return 0
      fi
    fi
    if (( attempt >= ACLIRETRIES )); then
      return 1
    fi
    attempt=$((attempt + 1))
    sleep "$((ACLIBACKOFF * attempt))"
  done
}

TMP_DIR=""
cleanup() {
  [[ -n "$TMP_DIR" ]] && rm -rf "$TMP_DIR"
}
trap cleanup EXIT
TMP_DIR="$(mktemp -d)"

json_path_for() {
  local key="$1"
  echo "$TMP_DIR/${key}.json"
}

fetch_ticket_json() {
  # Fetch JSON once per ticket and cache it on disk.
  local key="$1"
  local json_path
  json_path="$(json_path_for "$key")"

  if [[ -s "$json_path" ]]; then
    echo "$json_path"
    return 0
  fi

  if ! acli_retry acli jira workitem view "$key" --fields "*all,issueLinks" --json >"$json_path"; then
    rm -f "$json_path" || true
    return 1
  fi

  echo "$json_path"
}

print_ticket_summary_from_json() {
  local json_path="$1"
  jq -r '"Key: \(.key)",
         "Type: \(.fields.issuetype.name // "")",
         "Status: \(.fields.status.name // "")",
         "Priority: \(.fields.priority.name // "")",
         "Summary: \(.fields.summary // "")",
         "Assignee: \(.fields.assignee.displayName // "Unassigned")",
         "Reporter: \(.fields.reporter.displayName // "")"' "$json_path" 2>/dev/null || true
}

print_ticket_header() {
  local key="$1"
  echo
  echo "================================================================================"
  echo "TICKET: $key"
  echo "--------------------------------------------------------------------------------"
}

print_ticket_from_json() {
  local key="$1"
  local json_path="$2"
  print_ticket_header "$key"
  print_ticket_summary_from_json "$json_path"
}

print_ticket_fallback_full_view() {
  local key="$1"
  print_ticket_header "$key"
  echo "(JSON fetch failed; falling back to plain view)" >&2
  acli_retry acli jira workitem view "$key" || true
}

get_parent_key_from_json() {
  local json_path="$1"
  jq -r '.fields.parent.key // empty' "$json_path" | head -n 1
}

# Return linked keys (both inward and outward if present), one per line (from a ticket JSON).
# The user guidance only mentions inwardIssue; we include outwardIssue too to be safe.
get_linked_keys_from_json() {
  local json_path="$1"
  jq -r '.fields.issuelinks[]? | (.inwardIssue.key? // empty), (.outwardIssue.key? // empty)' "$json_path" \
    | sed '/^$/d' \
    | awk '!seen[$0]++' \
    | head -n "$MAX_LINKS"
}

# visited set implemented as a newline-delimited string.
VISITED=""
visited_has() {
  local key="$1"
  grep -qxF "$key" <<<"$VISITED" 2>/dev/null
}
visited_add() {
  local key="$1"
  VISITED="${VISITED}${VISITED:+$'\n'}${key}"
}

walk() {
  local key="$1"
  local depth="$2"

  local json_path=""
  local parent=""
  local linked=""

  if visited_has "$key"; then
    return 0
  fi
  visited_add "$key"

  # One attempt to fetch JSON for this ticket (with retries) to avoid multiple acli calls.
  if json_path="$(fetch_ticket_json "$key" 2>/dev/null)"; then
    print_ticket_from_json "$key" "$json_path"
  else
    # Different approach after retries: plain view (still uses acli).
    print_ticket_fallback_full_view "$key"
    return 0
  fi

  if [[ "$FULL_VIEW" == "1" ]]; then
    echo
    echo "--- FULL VIEW (extra acli call) ---"
    acli_retry acli jira workitem view "$key" || true
  fi

  if (( depth >= MAX_DEPTH )); then
    return 0
  fi

  parent="$(get_parent_key_from_json "$json_path" || true)"
  if [[ -n "$parent" ]]; then
    echo
    echo "PARENT of $key: $parent"
    walk "$parent" $((depth + 1))
  fi

  while IFS= read -r linked; do
    [[ -z "$linked" ]] && continue
    echo
    echo "LINKED to $key: $linked"
    walk "$linked" $((depth + 1))
  done < <(get_linked_keys_from_json "$json_path" || true)
}

walk "$TICKET_ID" 0

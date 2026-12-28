#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

state_dir="$HATCH_HOOK_STATE_DIR/primary"
mkdir -p "$state_dir"

# Lead watchdog v2 runs after Atom observation below. It uses explicit
# expectation/deadline state, two consecutive overdue confirmations, and
# deadline-scoped dedupe. No cron change and no extra GitHub request.
# Alert enforcement (Issue #259 A1-A5): the observation metadata is
# passed to watchdog check, which classifies stale/superseded
# observations before any alert, records pending_alerts and reports
# report_to_hao in its payload; rc=10 wakes Lead. checked_at is the
# moment the agent-status fetch actually completed (200 or 304
# revalidation), never the script-start time. seq is the observed
# agent-status seq; current_seq is independent of that parse: the
# persisted seq-max state from earlier polls, so a
# replayed/rolled-back Atom payload with
# seq < current_seq is stale_replay_rejected instead of
# self-certifying fresh. Missing-seq policy: when the title carries
# no parseable seq, only --checked-at-epoch is passed and the
# watchdog judges freshness by checked_at alone (fresh_no_seq) --
# a fresh alert is never suppressed indefinitely for lack of seq.
# watchdog.py and alert_enforcement.py are deployed/synced together
# (exact bytes) or the check fails closed.
backoff_file="$state_dir/backoff-until"
now="$(date +%s)"
if [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ] && [ -f "$backoff_file" ]; then
  backoff_until="$(cat "$backoff_file" 2>/dev/null || echo 0)"
  if [ "$now" -lt "$backoff_until" ]; then
    silent "backoff" "$(jq -cn --argjson backoff_until "$backoff_until" '{backoff_until:$backoff_until}')"
    exit 0
  fi
fi

parse_id() {
  grep -o '<id>[^<]*</id>' "$1" | sed -n '2p' | sed -e 's/<id>//' -e 's#</id>##'
}
parse_title() {
  tr '\n' ' ' < "$1" | grep -o '<title>[^<]*</title>' | sed -n '2p' | sed -e 's/<title>//' -e 's#</title>##' -e 's/^ *//' -e 's/ *$//'
}

# fetch_conditional <name> <url>
# Sets FETCH_CODE, FETCH_ID, FETCH_TITLE, FETCH_CHECKED_AT (epoch when
# the fetch completed; a 304 revalidates the cached parse at that
# moment). Uses stored ETag; 304 reuses cached parse.
fetch_conditional() {
  local name="$1" url="$2"
  local tmp headers etag_file id_file title_file etag code new_etag
  tmp="$(mktemp)"; headers="$(mktemp)"
  etag_file="$state_dir/$name.etag"; id_file="$state_dir/$name.id"; title_file="$state_dir/$name.title"
  etag=""; [ -f "$etag_file" ] && etag="$(cat "$etag_file")"
  if [ -n "$etag" ]; then
    code="$(curl --silent --show-error --max-time 10 -D "$headers" -o "$tmp" -w '%{http_code}' -H "If-None-Match: $etag" "$url" || echo 000)"
  else
    code="$(curl --silent --show-error --max-time 10 -D "$headers" -o "$tmp" -w '%{http_code}' "$url" || echo 000)"
  fi
  FETCH_CODE="$code"
  FETCH_CHECKED_AT="$(date +%s)"
  if [ "$code" = "304" ] && [ -f "$id_file" ] && [ -f "$title_file" ]; then
    FETCH_ID="$(cat "$id_file")"; FETCH_TITLE="$(cat "$title_file")"
    rm -f "$tmp" "$headers"; return 0
  fi
  if [ "$code" = "403" ] || [ "$code" = "429" ]; then
    if [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ]; then
      level_file="$state_dir/backoff-level"; level=0; [ -f "$level_file" ] && level="$(cat "$level_file" 2>/dev/null || echo 0)"
      case "$level" in ''|*[!0-9]*) level=0;; esac
      delay=300; i=0; while [ "$i" -lt "$level" ] && [ "$delay" -lt 1800 ]; do delay=$((delay * 2)); i=$((i + 1)); done; [ "$delay" -gt 1800 ] && delay=1800
      retry_after="$(awk -F': ' 'tolower($1)=="retry-after"{gsub(/\r/,"",$2);print $2}' "$headers" | tail -n 1)"
      case "$retry_after" in ''|*[!0-9]*) ;; *) [ "$retry_after" -gt "$delay" ] && delay="$retry_after";; esac
      printf '%s' "$((now + delay))" > "$backoff_file"; printf '%s' "$((level + 1))" > "$level_file"
    fi
    rm -f "$tmp" "$headers"; return 1
  fi
  if [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ]; then rm -f "$state_dir/backoff-level"; fi
  if [ "$code" != "200" ]; then rm -f "$tmp" "$headers"; return 1; fi
  FETCH_ID="$(parse_id "$tmp")"; FETCH_TITLE="$(parse_title "$tmp")"
  new_etag="$(awk -F': ' 'tolower($1)=="etag"{gsub(/\r/,"",$2);print $2}' "$headers" | tail -n 1)"
  if [ -n "$new_etag" ]; then printf '%s' "$new_etag" > "$etag_file"; fi
  printf '%s' "$FETCH_ID" > "$id_file"; printf '%s' "$FETCH_TITLE" > "$title_file"
  rm -f "$tmp" "$headers"; return 0
}

if ! fetch_conditional "status" "https://github.com/haohuynh463/elementals-fighting-prototype/commits/agent-status.atom"; then
  payload="$(jq -cn --arg code "$FETCH_CODE" '{source:"github_agent_status_atom",http_code:$code}')"
  log "fetch_failed" "$payload"; silent "fetch_failed" "$payload"; exit 0
fi
status_code="$FETCH_CODE"; status_id="$FETCH_ID"; status_title="$FETCH_TITLE"
status_checked_at="$FETCH_CHECKED_AT"
lead_signal="$(printf '%s' "$status_title" | tr ' ' '\n' | grep -E '^l=' | head -n 1 | cut -d= -f2- || true)"
status_seq="$(printf '%s' "$status_title" | tr ' ' '\n' | grep -E '^seq=' | head -n 1 | cut -d= -f2- || true)"
case "$status_seq" in ''|*[!0-9]*) status_seq="";; esac

if ! fetch_conditional "main" "https://github.com/haohuynh463/elementals-fighting-prototype/commits/main.atom"; then
  payload="$(jq -cn --arg code "$FETCH_CODE" '{source:"github_main_atom",http_code:$code}')"
  log "fetch_failed" "$payload"; silent "fetch_failed" "$payload"; exit 0
fi
main_code="$FETCH_CODE"; main_id="$FETCH_ID"; main_title="$FETCH_TITLE"

event_state=""
event_titles=""
event_codes=""
for role in gameplay presentation platform qa content; do
  if ! fetch_conditional "event-$role" "https://github.com/haohuynh463/elementals-fighting-prototype/commits/agent-events-$role.atom"; then
    payload="$(jq -cn --arg role "$role" --arg code "$FETCH_CODE" '{source:"github_worker_event_atom",role:$role,http_code:$code}')"
    log "fetch_failed" "$payload"; silent "fetch_failed" "$payload"; exit 0
  fi
  event_state="${event_state}${role}:${FETCH_ID};"
  event_titles="${event_titles}${role}=${FETCH_TITLE};"
  event_codes="${event_codes}${role}:${FETCH_CODE};"
done

if [ -z "$status_id" ] || [ -z "$lead_signal" ] || [ -z "$main_id" ]; then
  payload="$(jq -cn --arg status_id "$status_id" --arg status_title "$status_title" --arg main_id "$main_id" '{status_id:$status_id,status_title:$status_title,main_id:$main_id}')"
  log "parse_failed" "$payload"; silent "parse_failed" "$payload"; exit 0
fi

payload="$(jq -cn --arg status_id "$status_id" --arg status_title "$status_title" --arg lead_signal "$lead_signal" --arg main_id "$main_id" --arg main_title "$main_title" --arg status_code "$status_code" --arg main_code "$main_code" --arg event_titles "$event_titles" --arg event_codes "$event_codes" '{status_id:$status_id,status_title:$status_title,lead_signal:$lead_signal,main_id:$main_id,main_title:$main_title,status_http_code:$status_code,main_http_code:$main_code,event_titles:$event_titles,event_http_codes:$event_codes}')"
log "observed" "$payload"

# Lead automation reconcile (22/12/2026): STATUS #15 is the gate.
# fetch-status-reconcile fetches its body conditionally (ETag/304) and
# reconciles ONLY on a fresh body: fetch error (403/429/5xx/000) or a
# 200 with empty/invalid body skips reconcile and leaves cache+ETag
# untouched -- reconciling the stale cache deleted armed expectations
# (PR #153 QA FAIL). 304+cache reconciles the confirmed-fresh cache;
# 304 without cache skips. Fail-open either way: the watchdog check
# below still evaluates existing expectations. Env overrides exist for
# fixture tests; defaults are the deployed Lead paths/URL.
lead_automation_script="${LEAD_AUTOMATION_SCRIPT:-$HOME/workspace/goals/i-u-ph-i-i-game-elementals/hidden_files/lead-automation/lead_automation.py}"
status_issue_url="${STATUS_ISSUE_URL:-https://api.github.com/repos/haohuynh463/elementals-fighting-prototype/issues/15}"
status_body_file="$state_dir/status-body.txt"
status_etag_file="$state_dir/status-body.etag"
reconcile_payload='{"source":"lead_automation_reconcile","skipped":"not_run"}'
if [ -f "$lead_automation_script" ]; then
  if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
    reconcile_payload='{"source":"lead_automation_reconcile","skipped":"dry_run"}'
  else
    reconcile_payload="$(python3 "$lead_automation_script" fetch-status-reconcile --url "$status_issue_url" --cache-file "$status_body_file" --etag-file "$status_etag_file" 2>/dev/null || echo '{"source":"lead_automation_reconcile","skipped":"reconcile_failed"}')"
    if ! printf '%s' "$reconcile_payload" | jq -e 'type=="object"' >/dev/null 2>&1; then
      reconcile_payload='{"source":"lead_automation_reconcile","skipped":"reconcile_invalid_output"}'
    fi
  fi
fi
log "lead_automation_reconcile" "$reconcile_payload"

watchdog_script="${WATCHDOG_SCRIPT:-$HOME/workspace/goals/i-u-ph-i-i-game-elementals/hidden_files/lead-watchdog/watchdog.py}"
# Independent current_seq: persisted seq-max from earlier polls --
# never status_seq itself, or a superseded Atom payload would
# self-certify fresh. Same counter source (Atom title) as seq, so
# a legitimately advancing seq is never stale against itself.
seq_max_file="$state_dir/status.seq-max"
current_seq=""
[ -f "$seq_max_file" ] && current_seq="$(cat "$seq_max_file" 2>/dev/null || echo "")"
case "$current_seq" in ''|*[!0-9]*) current_seq="";; esac
watchdog_observation_args=(--checked-at-epoch "$status_checked_at")
if [ -n "$status_seq" ]; then
  # First-ever poll with no independent source yet: current_seq is
  # the observed seq (nothing to be superseded against); the
  # persisted seq-max below makes every later poll independent.
  [ -z "$current_seq" ] && current_seq="$status_seq"
  watchdog_observation_args+=(--seq "$status_seq" --current-seq "$current_seq")
  if [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ]; then
    new_seq_max="$current_seq"
    [ "$status_seq" -gt "$new_seq_max" ] && new_seq_max="$status_seq"
    printf '%s' "$new_seq_max" > "$seq_max_file"
  fi
fi
# Missing status_seq: pass checked_at only (fresh_no_seq policy);
# never pass a lone --seq/--current-seq pair half.
# Trace-ingest inbox #315 (Issue #315, event
# platform-watchdog-trace315-subcommands-20261228-1727): fetch the
# newest comments of the active coordination inbox (#315; legacy
# #259 only while an expectation still references it, so an old
# expectation never loses its traces and a locked inbox is not
# polled forever), convert them with the canonical watchdog
# comments-to-traces subcommand, and pass the traces file into the
# watchdog check BEFORE the alert/coordinator decision -- a
# CLAIM/HEARTBEAT/DONE already on #315 must not false-alert.
# Conditional GET (ETag/304 reuses the cached page), throttled to
# TRACE_FETCH_INTERVAL_S, 403/429/other errors keep the cache.
# Malformed comments fail closed in comments-to-traces: the
# previous traces file stays untouched. The hook only calls a
# subcommand the deployed watchdog actually lists in --help; an
# old watchdog without it is logged, never rc=2 invalid-choice.
traces_file="${TRACES_FILE:-$state_dir/traces.json}"
watchdog_expectations_file="${WATCHDOG_EXPECTATIONS:-$(dirname "$watchdog_script")/expectations.json}"
trace_ingest_payload='{"source":"trace_ingest","skipped":"not_run"}'
watchdog_help=""
[ -f "$watchdog_script" ] && watchdog_help="$(python3 "$watchdog_script" --help 2>/dev/null || true)"
if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
  trace_ingest_payload='{"source":"trace_ingest","skipped":"dry_run"}'
elif [ ! -f "$watchdog_script" ]; then
  trace_ingest_payload='{"source":"trace_ingest","skipped":"watchdog_missing"}'
elif ! printf '%s' "$watchdog_help" | grep -q 'comments-to-traces'; then
  trace_ingest_payload='{"source":"trace_ingest","skipped":"watchdog_subcommand_missing","subcommand":"comments-to-traces"}'
else
  inbox_issues="${INBOX_ISSUES:-315}"
  if [ -z "${INBOX_ISSUES:-}" ] && [ -f "$watchdog_expectations_file" ] \
      && grep -Eq '"issue"[[:space:]]*:[[:space:]]*259([^0-9]|$)' "$watchdog_expectations_file"; then
    inbox_issues="315 259"
  fi
  trace_fetch_interval="${TRACE_FETCH_INTERVAL_S:-55}"
  case "$trace_fetch_interval" in ''|*[!0-9]*) trace_fetch_interval=55;; esac
  trace_fetch_last_file="$state_dir/trace-fetch-last"
  trace_fetch_last=0
  [ -f "$trace_fetch_last_file" ] && trace_fetch_last="$(cat "$trace_fetch_last_file" 2>/dev/null || echo 0)"
  case "$trace_fetch_last" in ''|*[!0-9]*) trace_fetch_last=0;; esac
  if [ $((now - trace_fetch_last)) -lt "$trace_fetch_interval" ] && [ -f "$traces_file" ]; then
    trace_ingest_payload='{"source":"trace_ingest","skipped":"throttled"}'
  else
    printf '%s' "$now" > "$trace_fetch_last_file"
    comments_merged="$state_dir/inbox-comments.json"
    comments_tmp="$(mktemp)"; printf '[]' > "$comments_tmp"
    trace_fetch_codes=""
    for inbox_issue in $inbox_issues; do
      case "$inbox_issue" in ''|*[!0-9]*) continue;; esac
      cache_file="$state_dir/inbox-$inbox_issue-comments.json"
      etag_file="$state_dir/inbox-$inbox_issue.etag"
      headers_tmp="$(mktemp)"; body_tmp="$(mktemp)"
      etag=""; [ -f "$etag_file" ] && etag="$(cat "$etag_file" 2>/dev/null || true)"
      if [ -n "$etag" ]; then
        code="$(curl --silent --show-error --max-time 10 -D "$headers_tmp" -o "$body_tmp" -w '%{http_code}' -H "Accept: application/vnd.github+json" -H "If-None-Match: $etag" "https://api.github.com/repos/haohuynh463/elementals-fighting-prototype/issues/$inbox_issue/comments?per_page=100&sort=created&direction=desc" || echo 000)"
      else
        code="$(curl --silent --show-error --max-time 10 -D "$headers_tmp" -o "$body_tmp" -w '%{http_code}' -H "Accept: application/vnd.github+json" "https://api.github.com/repos/haohuynh463/elementals-fighting-prototype/issues/$inbox_issue/comments?per_page=100&sort=created&direction=desc" || echo 000)"
      fi
      trace_fetch_codes="${trace_fetch_codes}${inbox_issue}:${code};"
      if [ "$code" = "200" ] && jq -e 'type=="array"' "$body_tmp" >/dev/null 2>&1; then
        cp "$body_tmp" "$cache_file"
        new_etag="$(awk -F': ' 'tolower($1)=="etag"{gsub(/\r/,"",$2);print $2}' "$headers_tmp" | tail -n 1)"
        [ -n "$new_etag" ] && printf '%s' "$new_etag" > "$etag_file"
      fi
      # 304 reuses cache; 403/429/5xx/000/malformed keep cache too.
      if [ -f "$cache_file" ] && jq -e 'type=="array"' "$cache_file" >/dev/null 2>&1; then
        merged_tmp="$(mktemp)"
        jq -s 'add' "$comments_tmp" "$cache_file" > "$merged_tmp" && mv "$merged_tmp" "$comments_tmp"
      fi
      rm -f "$headers_tmp" "$body_tmp"
    done
    jq -c '{issue_comments: .}' "$comments_tmp" > "$comments_merged"
    rm -f "$comments_tmp"
    convert_payload="$(python3 "$watchdog_script" comments-to-traces --comments-file "$comments_merged" --out "$traces_file" 2>/dev/null)" || convert_rc=$?
    convert_rc="${convert_rc:-0}"
    if ! printf '%s' "$convert_payload" | jq -e 'type=="object"' >/dev/null 2>&1; then
      convert_payload='{"source":"lead_watchdog_comments_to_traces","ok":false,"error":"invalid_output"}'
      [ "$convert_rc" = "0" ] && convert_rc=2
    fi
    trace_ingest_payload="$(jq -cn --arg codes "$trace_fetch_codes" --argjson convert "$convert_payload" --argjson rc "$convert_rc" '{source:"trace_ingest",inbox_fetch_codes:$codes,convert:$convert,convert_rc:$rc}')"
    unset convert_rc
  fi
fi
log "trace_ingest" "$trace_ingest_payload"
watchdog_traces_args=()
[ -f "$traces_file" ] && watchdog_traces_args=(--traces-file "$traces_file")
watchdog_payload='{"source":"lead_watchdog_v2","alerts":[],"observations":[],"error":"watchdog_missing"}'
watchdog_rc=0
if [ -f "$watchdog_script" ]; then
  if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
    watchdog_payload="$(python3 "$watchdog_script" check --dry-run --bells "$event_state" "${watchdog_observation_args[@]}" "${watchdog_traces_args[@]}" 2>/dev/null)" || watchdog_rc=$?
  else
    watchdog_payload="$(python3 "$watchdog_script" check --bells "$event_state" "${watchdog_observation_args[@]}" "${watchdog_traces_args[@]}" 2>/dev/null)" || watchdog_rc=$?
  fi
  if ! printf '%s' "$watchdog_payload" | jq -e 'type=="object"' >/dev/null 2>&1; then
    # Fail closed (G2): invalid watchdog output never resets the
    # exit code to 0, or a corrupt-state/alert failure would be
    # swallowed silently instead of waking Lead below.
    watchdog_payload='{"source":"lead_watchdog_v2","alerts":[],"observations":[],"error":"watchdog_invalid_output"}'
    [ "$watchdog_rc" = "0" ] && watchdog_rc=2
  fi
else
  watchdog_rc=2
fi
# Prune/merge pending Hao alerts (Issue #315): fresh alerts from
# the check above merge into the pending queue deduplicated by
# alert_key; alerts whose event is DONE/terminal or superseded by
# a newer progress trace (ingested from #315 above) are pruned.
# Malformed pending/expectations/traces/fresh input fails closed
# in prune-pending (rc=2, pending file untouched) -- an actionable
# alert is never deleted by unreadable input. Only called when
# the deployed watchdog lists the subcommand; dry-run skips (writes).
pending_alerts_file="${PENDING_ALERTS_FILE:-$state_dir/pending-hao-alerts.json}"
prune_payload='{"source":"prune_pending","skipped":"not_run"}'
if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
  prune_payload='{"source":"prune_pending","skipped":"dry_run"}'
elif [ ! -f "$watchdog_script" ]; then
  prune_payload='{"source":"prune_pending","skipped":"watchdog_missing"}'
elif ! printf '%s' "$watchdog_help" | grep -q 'prune-pending'; then
  prune_payload='{"source":"prune_pending","skipped":"watchdog_subcommand_missing","subcommand":"prune-pending"}'
elif [ ! -f "$watchdog_expectations_file" ]; then
  prune_payload='{"source":"prune_pending","skipped":"expectations_missing"}'
else
  [ -f "$pending_alerts_file" ] || printf '[]' > "$pending_alerts_file"
  fresh_alerts_file="$state_dir/fresh-alerts.json"
  printf '%s' "$watchdog_payload" | jq -c '{alerts: (.alerts // [])}' > "$fresh_alerts_file" 2>/dev/null || printf '{"alerts":[]}' > "$fresh_alerts_file"
  prune_args=(prune-pending --pending "$pending_alerts_file" --expectations "$watchdog_expectations_file" --fresh-alerts-file "$fresh_alerts_file")
  [ -f "$traces_file" ] && prune_args+=(--traces-file "$traces_file")
  prune_rc=0
  prune_payload="$(python3 "$watchdog_script" "${prune_args[@]}" 2>/dev/null)" || prune_rc=$?
  if ! printf '%s' "$prune_payload" | jq -e 'type=="object"' >/dev/null 2>&1; then
    prune_payload='{"source":"lead_watchdog_prune_pending","ok":false,"error":"invalid_output"}'
    [ "$prune_rc" = "0" ] && prune_rc=2
  fi
  prune_payload="$(jq -cn --argjson prune "$prune_payload" --argjson rc "$prune_rc" '{source:"prune_pending",result:$prune,rc:$rc}')"
fi
log "prune_pending" "$prune_payload"

# Production wiring (Issue #259): run the takeover tick live next to
# the watchdog check. Events (records and/or issue_comments /
# pr_comments / sources_read) and the stale-hook snapshot are read
# from the state dir when present; the tick persists its own
# state/fence and emits ping/escalate/takeover actions. A stale or
# invalid snapshot blocks the tick zero-write (rc=2) and wakes Lead
# as an error below -- never a manufactured ping. Dry-run skips the
# tick because it writes state. Missing deployed script is reported
# in the payload, not silently treated as production-closed.
takeover_script="${WATCHDOG_TAKEOVER_SCRIPT:-$HOME/workspace/goals/i-u-ph-i-i-game-elementals/hidden_files/lead-watchdog/watchdog_takeover.py}"
takeover_state="${TAKEOVER_STATE:-$state_dir/watchdog-takeover-state.json}"
takeover_events_file="${TAKEOVER_EVENTS_FILE:-$state_dir/takeover-events.json}"
stale_snapshot_file="${STALE_HOOK_SNAPSHOT_FILE:-$state_dir/stale-hook-snapshot.json}"
takeover_payload='{"source":"watchdog_takeover","actions":[],"skipped":"not_run"}'
takeover_rc=0
if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
  takeover_payload='{"source":"watchdog_takeover","actions":[],"skipped":"dry_run"}'
elif [ -f "$takeover_script" ]; then
  takeover_args=(tick --state "$takeover_state" --now "$now")
  [ -f "$takeover_events_file" ] && takeover_args+=(--events "$takeover_events_file")
  [ -f "$stale_snapshot_file" ] && takeover_args+=(--stale-hook-snapshot "$stale_snapshot_file")
  takeover_payload="$(python3 "$takeover_script" "${takeover_args[@]}" 2>/dev/null)" || takeover_rc=$?
  if ! printf '%s' "$takeover_payload" | jq -e 'type=="object"' >/dev/null 2>&1; then
    takeover_payload='{"source":"watchdog_takeover","actions":[],"error":"takeover_invalid_output"}'
    [ "$takeover_rc" = "0" ] && takeover_rc=2
  fi
else
  takeover_payload='{"source":"watchdog_takeover","actions":[],"skipped":"takeover_missing"}'
fi
log "watchdog_takeover" "$takeover_payload"
payload="$(jq -cn --argjson observed "$payload" --argjson watchdog "$watchdog_payload" --argjson takeover "$takeover_payload" --argjson trace_ingest "$trace_ingest_payload" --argjson prune_pending "$prune_payload" '$observed + {watchdog:$watchdog, watchdog_takeover:$takeover, trace_ingest:$trace_ingest, prune_pending:$prune_pending}')"
log "watchdog_observed" "$watchdog_payload"

if [ "${HATCH_HOOK_DRY_RUN:-0}" = "1" ]; then
  silent "dry_run_ok" "$payload"; exit 0
fi
if [ "$watchdog_rc" = "10" ]; then
  wake "watchdog_silent" "$payload"; exit 0
fi
if [ "$watchdog_rc" != "0" ]; then
  wake "watchdog_error" "$payload"; exit 0
fi
# Wake on coordinator auto_ping/escalate_lead and takeover
# ping/escalate/takeover actions even when no alert fired, so the
# action is executed by Lead instead of sitting in the payload.
coordinator_action_count="$(printf '%s' "$watchdog_payload" | jq -r '(.coordinator_actions // []) | length' 2>/dev/null || echo 0)"
if [ "$coordinator_action_count" != "0" ]; then
  wake "watchdog_coordinator_action" "$payload"; exit 0
fi
takeover_action_count="$(printf '%s' "$takeover_payload" | jq -r '(.actions // []) | length' 2>/dev/null || echo 0)"
if [ "$takeover_action_count" != "0" ]; then
  wake "watchdog_takeover_action" "$payload"; exit 0
fi
if [ "$takeover_rc" != "0" ]; then
  wake "watchdog_takeover_error" "$payload"; exit 0
fi

state_file="$HOME/workspace/goals/i-u-ph-i-i-game-elementals/hidden_files/duplicate-hook-shared-state.txt"
mkdir -p "$(dirname "$state_file")"
exec 9>"$state_file.lock"; flock 9
current_state="${lead_signal}|${main_id}|${event_state}"
previous_state=""; [ -f "$state_file" ] && previous_state="$(cat "$state_file")"
printf '%s' "$current_state" > "$state_file"
if [ -z "$previous_state" ]; then silent "baseline_recorded" "$payload"; exit 0; fi
previous_lead="${previous_state%%|*}"; rest_state="${previous_state#*|}"; previous_main="${rest_state%%|*}"; previous_events="${rest_state#*|}"
if [ "$previous_events" = "$rest_state" ]; then silent "event_baseline_recorded" "$payload"; exit 0; fi
if [ "$previous_events" != "$event_state" ]; then wake "worker_event_changed" "$payload"; exit 0; fi
if [ "$previous_main" != "$main_id" ]; then wake "main_commit_changed" "$payload"; exit 0; fi
if [ "$previous_lead" != "$lead_signal" ] && [ "$lead_signal" != "0" ]; then wake "lead_signal_changed" "$payload"; exit 0; fi
silent "unchanged_or_idle" "$payload"

#!/usr/bin/env python3
"""Mock/dry-run tests for agent_bell.py. No GitHub writes (mock backend only)."""
import json, os, shutil, subprocess, sys, tempfile
from datetime import datetime, timedelta, timezone

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_bell.py")
results = []

def call(state, action, event, body, extra=()):
    bf = os.path.join(state, f"body-{action}-{event}.md")
    open(bf, "w").write(body)
    p = subprocess.run([sys.executable, HELPER, action, "--issue", "999",
                        "--event-id", event, "--body-file", bf,
                        "--state-dir", state, "--mock", "--wake-source", "test", *extra],
                       capture_output=True, text=True)
    try:
        return p.returncode, json.loads(p.stdout)
    except Exception:
        return p.returncode, {"raw": p.stdout, "stderr": p.stderr}

def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(f"{'PASS' if cond else 'FAIL'} {name} {detail}")

def mock_github(state):
    return json.load(open(os.path.join(state, "mock-github.json")))

def main():
    state = tempfile.mkdtemp(prefix="bell-test-")
    ev = "test-event-1"
    # done precheck blocks without claim evidence
    rc, out = call(state, "done", ev, f"[Dev-Platform] DONE event_id: {ev}")
    check("done-precheck-blocks-without-claim", rc == 3 and out["status"] == "blocked-precheck", f"rc={rc}")
    # claim + rerun idempotent
    rc, out = call(state, "claim", ev, f"[Dev-Platform] CLAIM event_id: {ev}")
    check("mock-claim", rc == 0 and out["status"] == "complete", f"comment={out.get('comment_id')} bell={out.get('bell_sha')}")
    rc2, out2 = call(state, "claim", ev, f"[Dev-Platform] CLAIM event_id: {ev}")
    g = mock_github(state)
    check("claim-rerun-idempotent", rc2 == 0 and out2["duplicate"] and len(g["comments"]) == 1
          and out2["comment_id"] == out["comment_id"], f"comments={len(g['comments'])}")
    # blocked / needs-help / pr mapping (mock)
    for action, marker, bell in [("blocked", "BLOCKED", "blocked"),
                                 ("needs-help", "NEEDS_HELP", "needs-help"),
                                 ("pr", "PR", "pr")]:
        e2 = f"test-{action}"
        rc, out = call(state, action, e2, f"[Dev-Platform] {marker} event_id: {e2}")
        g = mock_github(state)
        check(f"mock-{action}-bell-mapping",
              rc == 0 and out["bell_message_expected"] == f"agent-event platform {bell} issue-999"
              and f"event={bell}" in g["bell_text"], out.get("bell_message_expected", ""))
    # dry-run plan for blocked
    p = subprocess.run([sys.executable, HELPER, "blocked", "--issue", "999",
                        "--event-id", "dry-1", "--state-dir", state, "--dry-run"],
                       capture_output=True, text=True)
    out = json.loads(p.stdout)
    check("dry-run-blocked-plan", p.returncode == 0 and out["status"] == "dry-run"
          and any("blocked" in s for s in out["plan"]))
    # done after claim + rerun idempotent
    rc, out = call(state, "done", ev, f"[Dev-Platform] DONE event_id: {ev}")
    check("mock-done-after-claim", rc == 0 and out["status"] == "complete"
          and bool(out.get("bell_claim_sha")), f"bell_claim={out.get('bell_claim_sha')}")
    n = len(mock_github(state)["comments"])
    rc2, out2 = call(state, "done", ev, f"[Dev-Platform] DONE event_id: {ev}")
    check("done-rerun-idempotent", rc2 == 0 and out2["duplicate"]
          and len(mock_github(state)["comments"]) == n, f"comments={n}")
    # race: two processes, same action/event -> one comment, one bell
    state2 = tempfile.mkdtemp(prefix="bell-race-")
    evr = "race-event"
    bf = os.path.join(state2, "body.md"); open(bf, "w").write(f"[Dev-Platform] CLAIM event_id: {evr}")
    cmd = [sys.executable, HELPER, "claim", "--issue", "999", "--event-id", evr,
           "--body-file", bf, "--state-dir", state2, "--mock"]
    procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    outs = [json.loads(p.communicate()[0]) for p in procs]
    g = mock_github(state2)
    check("race-one-comment-one-bell", len(g["comments"]) == 1 and g["bell_calls"] == 1
          and outs[0]["comment_id"] == outs[1]["comment_id"]
          and sum(1 for o in outs if o["duplicate"]) == 1,
          f"comments={len(g['comments'])} bell_calls={g['bell_calls']}")
    # failure injection: bell fails once -> bell-pending, rerun repairs, no dup comment
    state3 = tempfile.mkdtemp(prefix="bell-fail-")
    evf = "fail-event"
    rc, out = call(state3, "claim", evf, f"[Dev-Platform] CLAIM event_id: {evf}",
                   extra=("--mock-fail-bell-once",))
    check("bell-failure-not-fake-success", rc == 4 and out["status"] == "bell-pending", f"rc={rc}")
    rc2, out2 = call(state3, "claim", evf, f"[Dev-Platform] CLAIM event_id: {evf}")
    g = mock_github(state3)
    check("bell-recovery-no-dup-comment", rc2 == 0 and out2["status"] == "complete"
          and len(g["comments"]) == 1 and out2["comment_id"] == out["comment_id"],
          f"comments={len(g['comments'])} bell={out2.get('bell_sha')}")
    # marker variant from a parallel run dedupes (Issue #75 regression)
    state4 = tempfile.mkdtemp(prefix="bell-variant-")
    evv = "variant-event"
    gpath = os.path.join(state4, "mock-github.json")
    json.dump({"comments": [{"id": 101, "issue": 999,
                             "body": f"[CLAIM] [Dev-Platform] nhận. event_id: {evv}",
                             "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "html_url": "u"}],
               "bell_text": "", "bell_sha": "mock0", "bell_message": "",
               "next_id": 9000000001, "bell_calls": 0}, open(gpath, "w"))
    rc, out = call(state4, "claim", evv, f"[Dev-Platform] CLAIM event_id: {evv}")
    check("marker-variant-dedupe", rc == 0 and out["duplicate"]
          and out["comment_id"] == 101
          and len(mock_github(state4)["comments"]) == 1,
          f"comment={out.get('comment_id')}")
    # claim after DONE is blocked, no comment/bell (Issue #75 regression)
    rc, out = call(state, "claim", ev, f"[Dev-Platform] CLAIM event_id: {ev}")
    check("claim-after-done-blocked", rc == 0 and out["status"] == "already-done",
          out.get("status", ""))

    # --- HP-1/HP-2 (Issue #141): bounded dedupe on a long thread ---
    # Seed >=500 old comments + a recent duplicate CLAIM; dedupe/verify
    # request counts must stay constant, independent of thread length.
    state5 = tempfile.mkdtemp(prefix="bell-long-")
    evl = "long-thread-event"
    now = datetime.now(timezone.utc)
    old = (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent = (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    comments = [{"id": 1000 + i, "issue": 999, "body": f"noise {i}",
                 "created_at": old, "html_url": "u"} for i in range(600)]
    comments.append({"id": 2001, "issue": 999,
                     "body": f"[Dev-Platform] CLAIM event_id: {evl}",
                     "created_at": recent, "html_url": "u"})
    json.dump({"comments": comments, "bell_text": "", "bell_sha": "mock0",
               "bell_message": "", "next_id": 9000000001, "bell_calls": 0},
              open(os.path.join(state5, "mock-github.json"), "w"))
    rc, out = call(state5, "claim", evl, f"[Dev-Platform] CLAIM event_id: {evl}")
    ph = out.get("phases", {})
    check("long-thread-601-dedupe-bounded",
          rc == 0 and out["duplicate"] and out["comment_id"] == 2001
          and len(mock_github(state5)["comments"]) == 601
          and ph.get("dedupe", {}).get("requests", 99) <= 2
          and ph.get("verify", {}).get("requests") == 1
          and out.get("total_requests", 99) <= 8,
          f"dedupe={ph.get('dedupe')} verify={ph.get('verify')} total={out.get('total_requests')}")
    # Negative: duplicate older than the window, but recorded in local
    # state -> still blocked, no new comment (state-first compensation).
    state6 = tempfile.mkdtemp(prefix="bell-old-dup-")
    evo = "old-duplicate-event"
    json.dump({"comments": [{"id": 3001, "issue": 999,
                             "body": f"[Dev-Platform] CLAIM event_id: {evo}",
                             "created_at": old, "html_url": "u"}],
               "bell_text": "", "bell_sha": "mock0", "bell_message": "",
               "next_id": 9000000001, "bell_calls": 0},
              open(os.path.join(state6, "mock-github.json"), "w"))
    json.dump({"records": {f"{evo}:claim": {"comment_id": 3001,
               "comment_time": old, "comment_url": "u", "status": "complete",
               "bell_sha": "mock0001"}}},
              open(os.path.join(state6, "state.json"), "w"))
    rc, out = call(state6, "claim", evo, f"[Dev-Platform] CLAIM event_id: {evo}")
    check("old-duplicate-blocked-by-state",
          rc == 0 and out["comment_id"] == 3001
          and out.get("comment_source") == "state"
          and len(mock_github(state6)["comments"]) == 1,
          f"source={out.get('comment_source')}")
    # Negative: truncation/API error during dedupe -> fail closed, no post.
    state7 = tempfile.mkdtemp(prefix="bell-trunc-")
    evt = "truncated-event"
    rc, out = call(state7, "claim", evt, f"[Dev-Platform] CLAIM event_id: {evt}",
                   extra=("--mock-fail-dedupe-truncated",))
    check("dedupe-truncation-fail-closed",
          rc == 2 and out.get("status") == "error"
          and len(mock_github(state7)["comments"]) == 0,
          f"rc={rc} comments={len(mock_github(state7)['comments'])}")
    # Negative: window larger than the page cap -> fail closed, no post.
    state8 = tempfile.mkdtemp(prefix="bell-cap-")
    evc = "cap-event"
    comments = [{"id": 4000 + i, "issue": 999, "body": f"noise {i}",
                 "created_at": recent, "html_url": "u"} for i in range(50)]
    json.dump({"comments": comments, "bell_text": "", "bell_sha": "mock0",
               "bell_message": "", "next_id": 9000000001, "bell_calls": 0},
              open(os.path.join(state8, "mock-github.json"), "w"))
    rc, out = call(state8, "claim", evc, f"[Dev-Platform] CLAIM event_id: {evc}",
                   extra=("--dedupe-per-page", "5", "--dedupe-max-pages", "2"))
    check("dedupe-cap-fail-closed",
          rc == 2 and out.get("status") == "error"
          and len(mock_github(state8)["comments"]) == 50,
          f"rc={rc} comments={len(mock_github(state8)['comments'])}")
    for d in (state5, state6, state7, state8):
        shutil.rmtree(d, ignore_errors=True)
    for d in (state, state2, state3, state4):
        shutil.rmtree(d, ignore_errors=True)
    failed = [r for r in results if not r[1]]
    print(f"TOTAL {len(results) - len(failed)}/{len(results)} PASS")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())

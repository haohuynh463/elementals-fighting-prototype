#!/usr/bin/env python3
"""Mock/dry-run tests for agent_bell.py. No GitHub writes (mock backend only)."""
# v1.4.3/v1.4.4: structured-marker-only dedupe + tilde-fence
# fault-injection (Issue #141). v1.5.0: atomic claim-gate concurrent
# wake fault-injection (Issue #315 hook+cron duplicate CLAIM/PR).
import json, os, shutil, subprocess, sys, tempfile

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_bell.py")
results = []

CLAIM_FIELDS = ("\ntarget_files: [tools/agent_bell/agent_bell.py]"
                "\nttl_deadline: 2027-01-15T18:00:00+07:00"
                "\ncurrent_step: testing"
                "\nnext_checkpoint_at: 2027-01-15T16:00:00+07:00")
DONE_FIELDS = ("\nduplicate_attempts: 0\nduplicate_sources: []"
               "\ncard_count_routine: 0"
               "\nacceptance_map: {\"cg\": \"test\"}"
               "\noverhead: {\"latency_ms\": 1, \"requests\": 0,"
               " \"token_proxy\": 0}\nnext_step: QA verdict")

def valid_body(action, body):
    if action == "claim" and "target_files:" not in body:
        return body + CLAIM_FIELDS
    if action == "done" and "duplicate_attempts:" not in body:
        return body + DONE_FIELDS
    if action in ("blocked", "needs-help") and "blocker:" not in body:
        return body + "\nblocker: test\nnext_step: Lead decision"
    return body

def call(state, action, event, body, extra=()):
    bf = os.path.join(state, f"body-{action}-{event}.md")
    open(bf, "w").write(valid_body(action, body))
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
    bf = os.path.join(state2, "body.md"); open(bf, "w").write(valid_body("claim", f"[Dev-Platform] CLAIM event_id: {evr}"))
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
                             "created_at": "t", "html_url": "u"}],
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

    # HP-1/HP-2 (Issue #141): 600-comment thread, dedupe/verify requests
    # stay constant (tail window), phases recorded.
    state5 = tempfile.mkdtemp(prefix="bell-long-")
    evl = "long-thread-event"
    comments = [{"id": 1000 + i, "issue": 999, "body": f"filler {i}",
                 "created_at": "t", "html_url": "u"} for i in range(600)]
    json.dump({"comments": comments, "bell_text": "", "bell_sha": "mock0",
               "bell_message": "", "next_id": 9000000001, "bell_calls": 0},
              open(os.path.join(state5, "mock-github.json"), "w"))
    rc, out = call(state5, "claim", evl, f"[Dev-Platform] CLAIM event_id: {evl}")
    ph = out.get("phases", {})
    check("long-thread-600-claim-bounded-requests",
          rc == 0 and out["status"] == "complete"
          and ph.get("dedupe", {}).get("requests", 99) <= 8
          and ph.get("verify_comment", {}).get("requests") == 1,
          f"phases={ph}")
    rc2, out2 = call(state5, "claim", evl, f"[Dev-Platform] CLAIM event_id: {evl}")
    check("long-thread-rerun-idempotent",
          rc2 == 0 and out2["duplicate"]
          and len(mock_github(state5)["comments"]) == 601,
          f"comments={len(mock_github(state5)['comments'])}")
    # HP-2 negative: duplicate CLAIM far outside tail window, no local
    # state, bell already at claim milestone -> fail closed, no post.
    state6 = tempfile.mkdtemp(prefix="bell-old-")
    evo = "old-duplicate-event"
    comments = [{"id": 2000, "issue": 999,
                 "body": f"[Dev-Platform] CLAIM event_id: {evo}",
                 "created_at": "t", "html_url": "u"}] + [
        {"id": 2001 + i, "issue": 999, "body": f"filler {i}",
         "created_at": "t", "html_url": "u"} for i in range(600)]
    json.dump({"comments": comments,
               "bell_text": f"role=platform\nevent=claim\nissue=999\nevent_id={evo}\nat=t\n",
               "bell_sha": "mock9", "bell_message": "agent-event platform claim issue-999",
               "next_id": 9000000001, "bell_calls": 1},
              open(os.path.join(state6, "mock-github.json"), "w"))
    rc, out = call(state6, "claim", evo, f"[Dev-Platform] CLAIM event_id: {evo}")
    check("old-duplicate-outside-window-fail-closed",
          rc == 5 and out["status"] == "blocked-outside-window"
          and len(mock_github(state6)["comments"]) == 601,
          f"rc={rc} status={out.get('status')}")
    # HP-2 negative: claim after DONE outside window caught by bell.
    state7 = tempfile.mkdtemp(prefix="bell-done-")
    evd = "done-outside-window"
    json.dump({"comments": comments,
               "bell_text": f"role=platform\nevent=done\nissue=999\nevent_id={evd}\nat=t\n",
               "bell_sha": "mock9", "bell_message": "agent-event platform done issue-999",
               "next_id": 9000000001, "bell_calls": 1},
              open(os.path.join(state7, "mock-github.json"), "w"))
    rc, out = call(state7, "claim", evd, f"[Dev-Platform] CLAIM event_id: {evd}")
    check("claim-after-done-bell-outside-window",
          rc == 0 and out["status"] == "already-done"
          and len(mock_github(state7)["comments"]) == 601,
          f"rc={rc} status={out.get('status')}")
    # RP-1/RP-5 (Issue #141 v1.2.0): --role for platform + qa + gameplay
    # in one shared mock GitHub: own marker, bell branch, state file.
    state8 = tempfile.mkdtemp(prefix="bell-roles-")
    for role, sig in [("platform", "Dev-Platform"), ("qa", "QA"),
                      ("gameplay", "Dev-Gameplay"),
                      ("presentation", "Dev-Presentation"),
                      ("content", "Character/Content")]:
        evr2 = f"role-{role}-event"
        rc, out = call(state8, "claim", evr2, f"[{sig}] CLAIM event_id: {evr2}",
                       extra=("--role", role))
        rc2, out2 = call(state8, "done", evr2, f"[{sig}] DONE event_id: {evr2}",
                         extra=("--role", role))
        g = mock_github(state8)
        bell = g["bells"][f"agent-events-{role}"]
        state_file = "state.json" if role == "platform" else f"state-{role}.json"
        check(f"role-{role}-claim-done-marker-bell-state",
              rc == 0 and rc2 == 0 and out["role"] == role
              and out["bell_branch"] == f"agent-events-{role}"
              and out2["bell_message_expected"] == f"agent-event {role} done issue-999"
              and f"role={role}" in bell["text"] and "event=done" in bell["text"]
              and os.path.exists(os.path.join(state8, state_file)),
              f"bell={bell['message']}")
    g = mock_github(state8)
    check("role-bells-isolated",
          set(g["bells"]) == {"agent-events-platform", "agent-events-qa",
                              "agent-events-gameplay",
                              "agent-events-presentation",
                              "agent-events-content"}
          and len(g["comments"]) == 10, f"bells={sorted(g['bells'])}")
    # RP-3 negative: unknown role posts/rings nothing.
    n = len(mock_github(state8)["comments"])
    rc, out = call(state8, "claim", "role-bad", "[QA] CLAIM event_id: role-bad",
                   extra=("--role", "bogus"))
    check("role-unknown-fail-closed", rc == 2
          and len(mock_github(state8)["comments"]) == n, f"rc={rc}")
    # RP-3 negative: marker/role mismatch posts/rings nothing.
    rc, out = call(state8, "claim", "role-mismatch",
                   "[Dev-Platform] CLAIM event_id: role-mismatch",
                   extra=("--role", "qa"))
    check("role-marker-mismatch-fail-closed", rc == 2
          and len(mock_github(state8)["comments"]) == n, f"rc={rc}")
    # RP-3 negative: state record of another role blocks before post.
    json.dump({"records": {"role-state-mismatch:claim":
                           {"role": "platform", "status": "complete",
                            "comment_id": 1, "bell_sha": "x"}}},
              open(os.path.join(state8, "state-qa.json"), "w"))
    rc, out = call(state8, "claim", "role-state-mismatch",
                   "[QA] CLAIM event_id: role-state-mismatch",
                   extra=("--role", "qa"))
    check("role-state-mismatch-fail-closed", rc == 2
          and len(mock_github(state8)["comments"]) == n, f"rc={rc}")
    # RP-3 negative: bell EVENT of another role for same event_id blocks.
    state9 = tempfile.mkdtemp(prefix="bell-role-bell-")
    evb = "role-bell-mismatch"
    json.dump({"comments": [], "bell_text": "", "bell_sha": "mock0",
               "bell_message": "", "next_id": 9000000001, "bell_calls": 0,
               "bells": {"agent-events-qa": {
                   "text": f"role=platform\nevent=claim\nissue=999\nevent_id={evb}\nat=t\n",
                   "sha": "mock9", "message": "agent-event platform claim issue-999",
                   "calls": 1}}},
              open(os.path.join(state9, "mock-github.json"), "w"))
    rc, out = call(state9, "claim", evb, f"[QA] CLAIM event_id: {evb}",
                   extra=("--role", "qa"))
    check("role-bell-mismatch-fail-closed", rc == 2
          and len(mock_github(state9)["comments"]) == 0, f"rc={rc}")
    # M1/M2 (Issue #141 v1.2.1): canonical [Character/Content]; legacy
    # [Dev-Content] body rejected fail-closed, legacy comment dedupes.
    n = len(mock_github(state8)["comments"])
    rc, out = call(state8, "claim", "content-legacy-body",
                   "[Dev-Content] CLAIM event_id: content-legacy-body",
                   extra=("--role", "content"))
    check("content-legacy-marker-body-fail-closed", rc == 2
          and len(mock_github(state8)["comments"]) == n, f"rc={rc}")
    state10 = tempfile.mkdtemp(prefix="bell-content-legacy-")
    evc = "content-legacy-comment"
    json.dump({"comments": [{"id": 4242, "issue": 999,
                             "body": f"[Dev-Content] CLAIM event_id: {evc}",
                             "created_at": "t", "html_url": "u"}],
               "bell_text": "", "bell_sha": "mock0", "bell_message": "",
               "next_id": 9000000001, "bell_calls": 0, "bells": {}},
              open(os.path.join(state10, "mock-github.json"), "w"))
    rc, out = call(state10, "claim", evc,
                   f"[Character/Content] CLAIM event_id: {evc}",
                   extra=("--role", "content"))
    check("content-legacy-comment-dedupe-no-dup-post",
          rc == 0 and out["duplicate"] and out["comment_id"] == 4242
          and len(mock_github(state10)["comments"]) == 1,
          f"comment={out.get('comment_id')}")
    # FI-1..FI-3 (Issue #141): ping_decision fault injection, pure logic.
    import importlib.util
    spec = importlib.util.spec_from_file_location("agent_bell", HELPER)
    ab = importlib.util.module_from_spec(spec); spec.loader.exec_module(ab)
    exp = {"event_id": "ev-1", "work_key": "wk-1", "state": "assigned",
           "pings": [{"kind": "ack-overdue", "deadline": "10:35"}]}
    cases = [
        ("fi-duplicate-assign-same-work-key", exp,
         {"event_id": "ev-2", "work_key": "wk-1", "kind": "assign",
          "deadline": "10:35", "source": "assign"}, "duplicate"),
        ("fi-duplicate-ping-event-kind-deadline", exp,
         {"event_id": "ev-1", "work_key": "wk-1", "kind": "ack-overdue",
          "deadline": "10:35", "source": "ping"}, "duplicate"),
        ("fi-first-ping-sends", exp,
         {"event_id": "ev-1", "work_key": "wk-1", "kind": "ack-overdue",
          "deadline": "11:35", "source": "ping"}, "send"),
        ("fi-ping-after-claim-no-rearm", {**exp, "state": "claimed"},
         {"event_id": "ev-1", "work_key": "wk-1", "kind": "ack-overdue",
          "deadline": "11:35", "source": "ping"}, "already-acked"),
        ("fi-amendment-after-done-no-rearm", {**exp, "state": "done"},
         {"event_id": "ev-1", "work_key": "wk-1", "kind": "amendment",
          "deadline": "11:35", "source": "amendment"}, "already-done"),
        ("fi-stale-status-keeps-expectation", exp,
         {"event_id": "ev-1", "work_key": "wk-1", "kind": "status",
          "deadline": "09:00", "source": "stale-status"}, "stale-ignored"),
        ("fi-stale-status-creates-nothing", None,
         {"event_id": "ev-9", "work_key": "wk-9", "kind": "status",
          "deadline": "09:00", "source": "stale-status"}, "stale-ignored"),
    ]
    for name, e, ping, want in cases:
        got, _reason = ab.ping_decision(e, ping)
        check(name, got == want, f"got={got} want={want}")

    # v1.3.0 (Issue #141): persistent ping expectations (Lead ASSIGN
    # 7977890698 acceptance matrix). Fault injection on ExpectationStore.
    import tempfile as _tf
    edir = _tf.mkdtemp(prefix="expectations-")
    store = ab.ExpectationStore(edir)
    assign = {"event_id": "ev-p1", "work_key": "wk-p1", "kind": "assign",
              "deadline": "11:30", "source": "assign"}
    d1, _r, e1 = store.record_signal(assign)
    check("persist-first-assign-sends", d1 == "send"
          and e1["state"] == "assigned" and len(e1["pings"]) == 1,
          f"decision={d1}")
    # Two parallel Lead runs: same assign again -> exactly one effective.
    d2, _r, e2 = ab.ExpectationStore(edir).record_signal(dict(assign))
    check("persist-duplicate-assign-one-effective", d2 == "duplicate"
          and len(e2["pings"]) == 1, f"decision={d2}")
    # Concurrent record_signal from threads: flock -> one send total.
    import threading as _th
    results_conc = []
    def _race():
        results_conc.append(ab.ExpectationStore(edir).record_signal(
            {"event_id": "ev-p2", "work_key": "wk-p2", "kind": "assign",
             "deadline": "11:30", "source": "assign"})[0])
    threads = [_th.Thread(target=_race) for _ in range(8)]
    [t.start() for t in threads]; [t.join() for t in threads]
    check("persist-parallel-lead-one-send",
          results_conc.count("send") == 1
          and results_conc.count("duplicate") == 7,
          f"results={sorted(results_conc)}")
    # Stale STATUS never creates an expectation.
    d3, _r, e3 = store.record_signal(
        {"event_id": "ev-p9", "work_key": "wk-p9", "kind": "status",
         "deadline": "09:00", "source": "stale-status"})
    check("persist-stale-status-creates-nothing", d3 == "stale-ignored"
          and e3 is None and store.get("wk-p9") is None, f"decision={d3}")
    # Stale STATUS never deletes/re-arms an existing expectation.
    d4, _r, e4 = store.record_signal(
        {"event_id": "ev-p1", "work_key": "wk-p1", "kind": "status",
         "deadline": "09:00", "source": "stale-status"})
    check("persist-stale-status-keeps-expectation", d4 == "stale-ignored"
          and e4["state"] == "assigned" and len(e4["pings"]) == 1,
          f"decision={d4}")
    # First ack-overdue ping sends; replay after restart dedupes.
    ping = {"event_id": "ev-p1", "work_key": "wk-p1",
            "kind": "ack-overdue", "deadline": "10:35", "source": "ping"}
    d5, _r, _e = store.record_signal(ping)
    d6, _r, e6 = ab.ExpectationStore(edir).record_signal(dict(ping))
    check("persist-restart-replay-idempotent", d5 == "send"
          and d6 == "duplicate" and len(e6["pings"]) == 2,
          f"d5={d5} d6={d6} pings={len(e6['pings'])}")
    # Amendment/ping after CLAIM and after DONE never re-arms ACK.
    store.record_state("wk-p1", "claimed")
    d7, _r, e7 = store.record_signal(
        {"event_id": "ev-p1", "work_key": "wk-p1", "kind": "amendment",
         "deadline": "12:30", "source": "amendment"})
    store.record_state("wk-p1", "done")
    d8, _r, e8 = store.record_signal(
        {"event_id": "ev-p1", "work_key": "wk-p1", "kind": "amendment",
         "deadline": "13:30", "source": "amendment"})
    check("persist-amendment-after-claim-done-no-rearm",
          d7 == "already-acked" and d8 == "already-done"
          and len(e8["pings"]) == 2, f"d7={d7} d8={d8}")
    def _raises(fn):
        try:
            fn(); return False
        except ab.HelperError:
            return True
    # QA FAIL PR #168: mismatched event_id/work_key pair fail-closed.
    # Same event_id, different work_key (state assigned): raise, file
    # unchanged, no expectation created for the new work_key, ping not
    # appended to the old expectation.
    before_mismatch = open(store.path).read()
    check("persist-mismatched-event-workkey-same-event-diff-work",
          _raises(lambda: store.record_signal(
              {"event_id": "ev-p2", "work_key": "wk-other",
               "kind": "assign", "deadline": "11:35", "source": "assign"}))
          and open(store.path).read() == before_mismatch
          and store.get("wk-other") is None
          and len(store.get("wk-p2")["pings"]) == 1)
    # Same work_key, different event_id while still assigned: raise.
    check("persist-mismatched-event-workkey-same-work-diff-event",
          _raises(lambda: store.record_signal(
              {"event_id": "ev-other", "work_key": "wk-p2",
               "kind": "assign", "deadline": "11:35", "source": "assign"}))
          and open(store.path).read() == before_mismatch
          and store.get("wk-p2")["event_id"] == "ev-p2")
    # Lead freeze: same work_key, new event_id after DONE stays
    # already-done (no write, no re-arm; expiry deferred post-pilot).
    d9, _r, e9 = store.record_signal(
        {"event_id": "ev-new", "work_key": "wk-p1", "kind": "assign",
         "deadline": "14:30", "source": "assign"})
    check("persist-mismatched-event-workkey-after-done-already-done",
          d9 == "already-done" and e9["state"] == "done"
          and open(store.path).read() == before_mismatch,
          f"decision={d9}")
    # Transition guard: done is terminal, no re-arm to assigned/claimed.
    check("persist-record-state-done-terminal-no-rearm",
          _raises(lambda: store.record_state("wk-p1", "assigned"))
          and _raises(lambda: store.record_state("wk-p1", "claimed"))
          and open(store.path).read() == before_mismatch
          and store.get("wk-p1")["state"] == "done")
    # Transition guard: claimed -> assigned (re-arm) raises; same-state
    # replay stays idempotent.
    store.record_state("wk-p2", "claimed")
    before_guard = open(store.path).read()
    check("persist-record-state-backward-to-assigned-raises",
          _raises(lambda: store.record_state("wk-p2", "assigned"))
          and open(store.path).read() == before_guard
          and store.record_state("wk-p2", "claimed")["state"] == "claimed")
    # State enum + source enum validate fail-closed, file untouched.
    before = open(store.path).read()
    check("persist-invalid-state-fail-closed",
          _raises(lambda: store.record_state("wk-p1", "working"))
          and open(store.path).read() == before)
    check("persist-invalid-source-fail-closed",
          _raises(lambda: store.record_signal(
              {"event_id": "ev-x", "work_key": "wk-x", "kind": "k",
               "deadline": "11:30", "source": "webhook"}))
          and open(store.path).read() == before)
    check("persist-missing-field-fail-closed",
          _raises(lambda: store.record_signal(
              {"event_id": "ev-x", "kind": "k", "deadline": "11:30",
               "source": "ping"}))
          and open(store.path).read() == before)
    # Corrupt stored state enum -> fail-closed, no overwrite.
    data = json.load(open(store.path))
    data["expectations"]["wk-p1"]["state"] = "bogus"
    json.dump(data, open(store.path, "w"))
    corrupt = open(store.path).read()
    check("persist-corrupt-stored-state-fail-closed",
          _raises(lambda: store.record_signal(dict(ping)))
          and open(store.path).read() == corrupt)
    shutil.rmtree(edir, ignore_errors=True)
    # v1.3.1 (Issue #141): claim dedupe recognizes every claim-family
    # trace for the same event_id, including the short ACK+CLAIM form
    # (replay of comment 8006792522 -> no duplicate canonical CLAIM).
    def seeded_state(seed_body, seed_id=8006792522):
        d = tempfile.mkdtemp(prefix="bell-ackclaim-")
        json.dump({"comments": [{"id": seed_id, "issue": 999,
                                 "body": seed_body,
                                 "created_at": "t", "html_url": "u"}],
                   "bell_text": "", "bell_sha": "mock0", "bell_message": "",
                   "next_id": 9000000001, "bell_calls": 0, "bells": {}},
                  open(os.path.join(d, "mock-github.json"), "w"))
        return d
    ev_ack = "platform-helper-dedupe-ackclaim-test"
    # Replay: short ACK + CLAIM already exists -> duplicate, no new post.
    d = seeded_state(f"[Dev-Platform] ACK + CLAIM helper dedupe #141 — "
                     f"event_id {ev_ack}, wake 03:12:19+07 seq602.")
    rc, out = call(d, "claim", ev_ack, f"[Dev-Platform] CLAIM event_id: {ev_ack}")
    check("ackclaim-short-trace-dedupe-replay-8006792522",
          rc == 0 and out["duplicate"] and out["comment_id"] == 8006792522
          and len(mock_github(d)["comments"]) == 1,
          f"comment={out.get('comment_id')} comments={len(mock_github(d)['comments'])}")
    shutil.rmtree(d, ignore_errors=True)
    # Canonical CLAIM already exists -> duplicate, no new post.
    d = seeded_state(f"[Dev-Platform] CLAIM event_id: {ev_ack}", seed_id=111)
    rc, out = call(d, "claim", ev_ack, f"[Dev-Platform] CLAIM event_id: {ev_ack}")
    check("ackclaim-canonical-claim-dedupe",
          rc == 0 and out["duplicate"] and out["comment_id"] == 111
          and len(mock_github(d)["comments"]) == 1,
          f"comment={out.get('comment_id')}")
    shutil.rmtree(d, ignore_errors=True)
    # DONE already exists -> already-done, no claim post/bell.
    d = seeded_state(f"[Dev-Platform] DONE event_id: {ev_ack}", seed_id=112)
    rc, out = call(d, "claim", ev_ack, f"[Dev-Platform] CLAIM event_id: {ev_ack}")
    check("ackclaim-done-trace-blocks-claim",
          rc == 0 and out["status"] == "already-done"
          and len(mock_github(d)["comments"]) == 1
          and mock_github(d)["bell_calls"] == 0,
          f"status={out.get('status')}")
    shutil.rmtree(d, ignore_errors=True)
    # BLOCKED already exists -> already-blocked, no claim post/bell.
    d = seeded_state(f"[Dev-Platform] BLOCKED event_id: {ev_ack}", seed_id=113)
    rc, out = call(d, "claim", ev_ack, f"[Dev-Platform] CLAIM event_id: {ev_ack}")
    check("ackclaim-blocked-trace-blocks-claim",
          rc == 0 and out["status"] == "already-blocked"
          and len(mock_github(d)["comments"]) == 1
          and mock_github(d)["bell_calls"] == 0,
          f"status={out.get('status')}")
    shutil.rmtree(d, ignore_errors=True)
    # Different event_id trace does not block this event's CLAIM.
    d = seeded_state("[Dev-Platform] ACK + CLAIM event_id: other-event",
                     seed_id=114)
    rc, out = call(d, "claim", ev_ack, f"[Dev-Platform] CLAIM event_id: {ev_ack}")
    check("ackclaim-different-event-does-not-block",
          rc == 0 and out["status"] == "complete" and not out["duplicate"]
          and len(mock_github(d)["comments"]) == 2,
          f"status={out.get('status')} comments={len(mock_github(d)['comments'])}")
    shutil.rmtree(d, ignore_errors=True)
    # Lead comment mentioning CLAIM + event_id is not a worker trace.
    d = seeded_state(f"[Lead] PING: Dev-Platform CLAIM ngay event "
                     f"`{ev_ack}`; chưa có ACK/CLAIM.", seed_id=115)
    rc, out = call(d, "claim", ev_ack, f"[Dev-Platform] CLAIM event_id: {ev_ack}")
    check("ackclaim-lead-mention-not-worker-trace",
          rc == 0 and out["status"] == "complete" and not out["duplicate"]
          and len(mock_github(d)["comments"]) == 2,
          f"status={out.get('status')} comments={len(mock_github(d)['comments'])}")
    # wake_source: helper appends explicit wake_source to a CLAIM body
    # that lacks one (call() passes --wake-source test).
    posted = mock_github(d)["comments"][-1]["body"]
    check("ackclaim-wake-source-appended-explicit",
          "wake_source: test" in posted, posted.replace("\n", " | ")[:120])
    shutil.rmtree(d, ignore_errors=True)
    # wake_source defaults to unknown when the caller passes none.
    d = tempfile.mkdtemp(prefix="bell-wake-unknown-")
    bf = os.path.join(d, "body.md")
    open(bf, "w").write(valid_body("claim", f"[Dev-Platform] CLAIM event_id: {ev_ack}"))
    p = subprocess.run([sys.executable, HELPER, "claim", "--issue", "999",
                        "--event-id", ev_ack, "--body-file", bf,
                        "--state-dir", d, "--mock"],
                       capture_output=True, text=True)
    out = json.loads(p.stdout)
    posted = mock_github(d)["comments"][-1]["body"]
    check("ackclaim-wake-source-default-unknown",
          p.returncode == 0 and out["wake_source"] == "unknown"
          and "wake_source: unknown" in posted,
          f"wake_source={out.get('wake_source')}")
    shutil.rmtree(d, ignore_errors=True)

    # v1.4.3 (Issue #141): structured-marker-only dedupe. A DONE for
    # another event that merely mentions this event_id (next_step,
    # quote, fence, free text) must not false-block this CLAIM,
    # while a true structured CLAIM/DONE for this event still does.
    ev_false = "platform-false-done-dedupe-test"
    false_seeds = [
        ("false-done-next-step-mention-not-dedupe",
         "[Dev-Platform] DONE — Issue #141\nevent_id: sync-other-event\n"
         f"next_step: claim {ev_false} next"),
        ("false-done-quoted-mention-not-dedupe",
         "[Dev-Platform] DONE — Issue #141\nevent_id: sync-other-event\n"
         f"> event_id: {ev_false}\n```\nevent_id: {ev_false}\n```"),
        ("false-done-tilde-fence-mention-not-dedupe",
         "[Dev-Platform] DONE — Issue #141\nevent_id: sync-other-event\n"
         f"~~~\nevent_id: {ev_false}\n~~~"),
        ("false-done-free-text-mention-not-dedupe",
         "[Dev-Platform] DONE — Issue #141\n"
         f"next_step: lam {ev_false} tiep"),
        ("false-done-suffix-neighbour-not-dedupe",
         f"[Dev-Platform] DONE event_id: {ev_false}-extra"),
        ("false-done-prefix-neighbour-not-dedupe",
         f"[Dev-Platform] DONE event_id: pre-{ev_false}"),
        ("false-done-wrong-role-not-dedupe",
         f"[QA] DONE — Issue #141\nevent_id: {ev_false}"),
        ("false-done-quoted-in-heartbeat-not-dedupe",
         f"[Dev-Platform] HEARTBEAT — Issue #141\nevent_id: {ev_false}\n"
         f"> [Dev-Platform] DONE event_id: {ev_false}"),
    ]
    for idx, (name, seed) in enumerate(false_seeds):
        d = seeded_state(seed, seed_id=200 + idx)
        rc, out = call(d, "claim", ev_false,
                       f"[Dev-Platform] CLAIM event_id: {ev_false}")
        check(name, rc == 0 and out["status"] == "complete"
              and not out["duplicate"]
              and len(mock_github(d)["comments"]) == 2,
              f"status={out.get('status')} comments={len(mock_github(d)['comments'])}")
        shutil.rmtree(d, ignore_errors=True)
    # True DONE with structured event_id field line still blocks.
    d = seeded_state("[Dev-Platform] DONE — Issue #141\n"
                     f"event_id: {ev_false}\nnext_step: QA verdict",
                     seed_id=210)
    rc, out = call(d, "claim", ev_false,
                   f"[Dev-Platform] CLAIM event_id: {ev_false}")
    check("true-done-structured-field-blocks-claim",
          rc == 0 and out["status"] == "already-done"
          and len(mock_github(d)["comments"]) == 1
          and mock_github(d)["bell_calls"] == 0,
          f"status={out.get('status')}")
    shutil.rmtree(d, ignore_errors=True)
    # True CLAIM with structured event_id field line still dedupes.
    d = seeded_state("[Dev-Platform] CLAIM — Issue #141\n"
                     f"event_id: {ev_false}", seed_id=211)
    rc, out = call(d, "claim", ev_false,
                   f"[Dev-Platform] CLAIM event_id: {ev_false}")
    check("true-claim-structured-field-dedupe",
          rc == 0 and out["duplicate"] and out["comment_id"] == 211
          and len(mock_github(d)["comments"]) == 1,
          f"comment={out.get('comment_id')}")
    shutil.rmtree(d, ignore_errors=True)

    # ---- CG-1/CG-2 (v1.4.0): structured schema + continuation gate ----
    def raw(state, action, event, extra=(), body=None):
        args = [sys.executable, HELPER, action, "--issue", "999",
                "--event-id", event, "--state-dir", state, "--mock",
                *extra]
        if body is not None:
            bf = os.path.join(state, f"raw-{action}-{event}.md")
            open(bf, "w").write(body)
            args += ["--body-file", bf]
        p = subprocess.run(args, capture_output=True, text=True)
        try:
            return p.returncode, json.loads(p.stdout)
        except Exception:
            return p.returncode, {"raw": p.stdout, "stderr": p.stderr}

    cg = tempfile.mkdtemp(prefix="bell-cg-")
    evcg = "cg-event"
    # One-line CLAIM/HEARTBEAT/DONE are refused, nothing posted.
    for action, marker in (("claim", "CLAIM"), ("heartbeat", "HEARTBEAT"),
                           ("done", "DONE")):
        rc, out = raw(cg, action, evcg,
                      body=f"[Dev-Platform] {marker} event_id: {evcg}")
        check(f"cg1-one-line-{action}-rejected",
              rc == 2 and "schema rejected" in out.get("error", ""),
              f"rc={rc} err={out.get('error', '')[:80]}")
    check("cg1-rejected-posts-nothing",
          not os.path.exists(os.path.join(cg, "mock-github.json"))
          or len(mock_github(cg)["comments"]) == 0)
    # Structured CLAIM missing a field is refused.
    rc, out = raw(cg, "claim", evcg, extra=("--fields-json", json.dumps(
        {"target_files": ["a.py"], "ttl_deadline": "2027-01-15T18:00:00+07:00",
         "current_step": "code"})))
    check("cg1-structured-claim-missing-field-rejected",
          rc == 2 and "missing_field:next_checkpoint_at"
          in out.get("error", ""), out.get("error", "")[:100])
    # Late pickup without full LATE_PICKUP_REPORT is refused.
    rc, out = raw(cg, "claim", evcg, extra=("--fields-json", json.dumps(
        {"target_files": ["a.py"],
         "ttl_deadline": "2027-01-15T18:00:00+07:00",
         "current_step": "code",
         "next_checkpoint_at": "2027-01-15T16:00:00+07:00",
         "pickup_seconds": 334})))
    check("cg1-late-pickup-report-required",
          rc == 2 and "missing_field:late_pickup_report"
          in out.get("error", ""), out.get("error", "")[:100])
    # Structured CLAIM renders a full body and rings the claim bell.
    claim_fields = {"target_files": ["tools/agent_bell/agent_bell.py"],
                    "ttl_deadline": "2027-01-15T18:00:00+07:00",
                    "current_step": "code CG-1",
                    "next_checkpoint_at": "2027-01-15T16:00:00+07:00",
                    "pickup_seconds": 334,
                    "late_pickup_report": {
                        "pickup_seconds": 334, "wake_source": "cron",
                        "evidence": "assign/claim ids", "impact": "late",
                        "tried": "ack only",
                        "proposed_solution": "schema gate",
                        "decision_needed_from_Lead": "none"}}
    rc, out = raw(cg, "claim", evcg,
                  extra=("--fields-json", json.dumps(claim_fields),
                         "--wake-source", "cron"))
    posted = mock_github(cg)["comments"][-1]["body"]
    check("cg1-structured-claim-renders-fields",
          rc == 0 and out["status"] == "complete"
          and "target_files: [tools/agent_bell/agent_bell.py]" in posted
          and "LATE_PICKUP_REPORT:" in posted
          and "event=claim" in mock_github(cg)["bell_text"],
          f"rc={rc}")
    # CG-2: ending right after CLAIM is an incident, not clean.
    rc, out = raw(cg, "continuation-check", evcg)
    check("cg2-claim-only-end-is-incident",
          rc == 6 and out["continuation"] == "claim-only-silence"
          and out["ping_required"], f"rc={rc} {out.get('continuation')}")
    # Heartbeat missing evidence is refused; valid heartbeat posts a
    # comment only and does not overwrite the claim bell.
    hb_fields = {"progress": "code written",
                 "target_files": ["tools/agent_bell/agent_bell.py"],
                 "current_step": "tests", "evidence": "mock run",
                 "next_step": "PR",
                 "next_checkpoint_at": "2027-01-15T16:30:00+07:00",
                 "blocker": "none"}
    bad_hb = {k: v for k, v in hb_fields.items() if k != "evidence"}
    rc, out = raw(cg, "heartbeat", evcg,
                  extra=("--fields-json", json.dumps(bad_hb)))
    check("cg1-heartbeat-missing-evidence-rejected",
          rc == 2 and "missing_field:evidence" in out.get("error", ""),
          out.get("error", "")[:100])
    bell_before = mock_github(cg)["bell_text"]
    rc, out = raw(cg, "heartbeat", evcg,
                  extra=("--fields-json", json.dumps(hb_fields)))
    check("cg1-structured-heartbeat-comment-only",
          rc == 0 and out["status"] == "complete"
          and out["bell_source"] == "not-rung-heartbeat"
          and mock_github(cg)["bell_text"] == bell_before
          and "progress_fingerprint:" in
          mock_github(cg)["comments"][-1]["body"], f"rc={rc}")
    # Unchanged progress heartbeat is refused (no lease extension).
    rc, out = raw(cg, "heartbeat", evcg,
                  extra=("--fields-json", json.dumps(hb_fields)))
    check("cg1-heartbeat-unchanged-progress-rejected",
          rc == 2 and "progress unchanged" in out.get("error", ""),
          out.get("error", "")[:100])
    # Changed progress heartbeat is accepted.
    rc, out = raw(cg, "heartbeat", evcg, extra=("--fields-json",
                  json.dumps({**hb_fields, "progress": "tests pass"})))
    check("cg1-heartbeat-changed-progress-accepted",
          rc == 0 and out["status"] == "complete", f"rc={rc}")
    # CG-2: progress recorded -> end-of-run gate is clean.
    rc, out = raw(cg, "continuation-check", evcg)
    check("cg2-progress-recorded-clean",
          rc == 0 and out["continuation"] == "progress-recorded",
          f"rc={rc} {out.get('continuation')}")
    # Structured DONE requires measured overhead + acceptance map.
    done_fields = {"duplicate_attempts": 0, "duplicate_sources": [],
                   "card_count_routine": 0,
                   "acceptance_map": {"CG-1": "tests", "CG-2": "tests"},
                   "overhead": {"latency_ms": 1.5, "requests": 0,
                                "token_proxy": 120},
                   "next_step": "QA verdict"}
    bad_done = {**done_fields,
                "overhead": {"latency_ms": None, "requests": 0,
                             "token_proxy": 0}}
    rc, out = raw(cg, "done", evcg,
                  extra=("--fields-json", json.dumps(bad_done)))
    check("cg1-done-unmeasured-overhead-rejected",
          rc == 2 and "overhead_unmeasured:latency_ms"
          in out.get("error", ""), out.get("error", "")[:100])
    rc, out = raw(cg, "done", evcg,
                  extra=("--fields-json", json.dumps(done_fields)))
    check("cg1-structured-done-renders-fields",
          rc == 0 and out["status"] == "complete"
          and "acceptance_map:" in mock_github(cg)["comments"][-1]["body"]
          and "event=done" in mock_github(cg)["bell_text"], f"rc={rc}")
    rc, out = raw(cg, "continuation-check", evcg)
    check("cg2-done-closes-gate",
          rc == 0 and out["closed_by"] == "done", f"rc={rc}")
    # Heartbeat after DONE is refused.
    rc, out = raw(cg, "heartbeat", evcg, extra=("--fields-json",
                  json.dumps({**hb_fields, "progress": "more"})))
    check("cg1-heartbeat-after-done-rejected",
          rc == 2 and "after DONE" in out.get("error", ""),
          out.get("error", "")[:100])
    # BLOCKED schema (ported from duplicate PR #184): missing
    # blocker/next_step refused, structured fields accepted.
    rc, out = raw(cg, "blocked", "cg-blocked",
                  body="[Dev-Platform] BLOCKED event_id: cg-blocked")
    check("cg1-blocked-missing-fields-rejected",
          rc == 2 and "missing_field:blocker" in out.get("error", ""),
          out.get("error", "")[:100])
    rc, out = raw(cg, "blocked", "cg-blocked", extra=("--fields-json",
                  json.dumps({"blocker": "ci red",
                              "next_step": "Lead decision"})))
    check("cg1-structured-blocked-accepted",
          rc == 0 and out["status"] == "complete"
          and "blocker: ci red" in mock_github(cg)["comments"][-1]["body"],
          f"rc={rc}")
    # QA FAIL PR #185 71188e0: whitespace-only/malformed structured
    # fields must be rejected, not treated as present.
    rc, out = raw(cg, "heartbeat", "cg-ws", extra=("--fields-json",
        json.dumps({"progress": " ", "target_files": ["a.py"],
                    "current_step": " ", "evidence": " ",
                    "next_step": " ", "next_checkpoint_at": " ",
                    "blocker": " "})))
    check("cg1-whitespace-heartbeat-rejected",
          rc == 2 and "missing_field:progress" in out.get("error", "")
          and "missing_field:blocker" in out.get("error", ""),
          out.get("error", "")[:120])
    rc, out = raw(cg, "claim", "cg-ws", extra=("--fields-json",
        json.dumps({"target_files": ["a.py"],
                    "ttl_deadline": "not-a-time",
                    "current_step": "   ",
                    "next_checkpoint_at": "garbage"})))
    check("cg1-malformed-claim-times-rejected",
          rc == 2 and "malformed_field:ttl_deadline" in out.get("error", "")
          and "malformed_field:next_checkpoint_at" in out.get("error", "")
          and "missing_field:current_step" in out.get("error", ""),
          out.get("error", "")[:120])
    # v1.4.2 heartbeat-bypass enforcement: past/wrong times refused
    # before posting (stale checkpoint, checkpoint after TTL).
    rc, out = raw(cg, "heartbeat", "cg-stale", extra=("--fields-json",
        json.dumps({**hb_fields,
                    "next_checkpoint_at": "2020-01-01T00:00:00+07:00"})))
    check("cg1-stale-checkpoint-heartbeat-rejected",
          rc == 2 and "stale_field:next_checkpoint_at"
          in out.get("error", ""), out.get("error", "")[:120])
    rc, out = raw(cg, "claim", "cg-stale", extra=("--fields-json",
        json.dumps({"target_files": ["a.py"],
                    "ttl_deadline": "2027-01-15T16:00:00+07:00",
                    "current_step": "code",
                    "next_checkpoint_at": "2027-01-15T18:00:00+07:00"})))
    check("cg1-checkpoint-after-ttl-claim-rejected",
          rc == 2 and "next_checkpoint_at_after_ttl_deadline"
          in out.get("error", ""), out.get("error", "")[:120])
    for action in ("blocked", "needs-help"):
        rc, out = raw(cg, action, f"cg-ws-{action}",
                      extra=("--fields-json", json.dumps(
                          {"blocker": " ", "next_step": " "})))
        check(f"cg1-whitespace-{action}-rejected",
              rc == 2 and "missing_field:blocker" in out.get("error", ""),
              out.get("error", "")[:100])
    rc, out = raw(cg, "done", "cg-ws", extra=("--fields-json",
        json.dumps({**done_fields,
                    "overhead": "latency_ms: unknown requests: ? "
                                "token_proxy: ?",
                    "acceptance_map": "x"})))
    check("cg1-done-unmeasured-overhead-string-rejected",
          rc == 2 and "overhead_unmeasured:latency_ms"
          in out.get("error", "")
          and "malformed_field:acceptance_map" in out.get("error", ""),
          out.get("error", "")[:120])
    rc, out = raw(cg, "done", "cg-ws", extra=("--fields-json",
        json.dumps({**done_fields, "acceptance_map": {"CG-1": " "}})))
    check("cg1-done-whitespace-acceptance-value-rejected",
          rc == 2 and ("malformed_field:acceptance_map"
                       in out.get("error", "")
                       or "missing_field:acceptance_map"
                       in out.get("error", "")),
          out.get("error", "")[:100])
    # Body-line form of a valid DONE (JSON overhead/acceptance_map)
    # still validates: measured numbers, non-empty mapping.
    rc, out = raw(cg, "done", "cg-body-done",
                  extra=("--allow-bootstrap",), body=(
        "[Dev-Platform] DONE event_id: cg-body-done\n"
        "duplicate_attempts: 0\nduplicate_sources: []\n"
        "card_count_routine: 0\n"
        'acceptance_map: {"CG-1": "tests"}\n'
        'overhead: {"latency_ms": 1.5, "requests": 0, '
        '"token_proxy": 12}\nnext_step: QA verdict'))
    check("cg1-body-line-done-measured-accepted",
          rc == 0 and out["status"] == "complete", f"rc={rc} {out}")
    shutil.rmtree(cg, ignore_errors=True)


    # RP-2: default role stays platform (legacy state.json, checked above
    # via role-platform + all pre-v1.2.0 tests without --role).
    for d in (state, state2, state3, state4, state5, state6, state7,
              state8, state9, state10):
        shutil.rmtree(d, ignore_errors=True)

    # Issue #259 A/B/C fault-injection (pure functions, zero network/write)
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("agent_bell_mod", HELPER)
    _ab = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_ab)
    check("flex role signature/bell", _ab.ROLES.get("flex") == "Flex")
    _lw = _ab.lightweight_ack_claim("ev-flex-1", "flex", 1, "2027-01-15T18:00:00+07:00", assign=["a.py"])
    check("lightweight flex claim derived assign", _lw["target_files"] == ["a.py"] and _lw["bell_branch"] == "agent-events-flex" and _lw["segments"]["ack"] == "unknown")
    _ro = _ab.lightweight_ack_claim("ev-ro", "platform", 1, "ttl")
    check("empty target read-only marker not reject", _ro["read_only"] is True and _ro["target_files"] == [])
    check("pr files derivation fallback", _ab.derive_target_files(pr_files=["b.py"])["source"] == "pr_files")
    for _name, _fn in [
        ("wrong type target fail-closed", lambda: _ab.derive_target_files(assign="a.py")),
        ("duplicate ack fail-closed", lambda: _ab.lightweight_ack_claim("ev-flex-1", "flex", 1, "ttl", existing_event_ids=["ev-flex-1"])),
        ("stale fence fail-closed", lambda: _ab.lightweight_ack_claim("ev2", "flex", 0, "ttl")),
        ("wrong role fail-closed", lambda: _ab.lightweight_ack_claim("ev3", "nope", 1, "ttl")),
        ("malformed segment fail-closed", lambda: _ab.validate_segment_timestamps({"ack": "not-a-time"})),
    ]:
        try:
            _fn(); check(_name, False)
        except _ab.HelperError:
            check(_name, True)
    check("route composio allow", _ab.route_decision("composio_helper")["decision"] == "allow")
    check("route exact atom allow", _ab.route_decision("sentinel_atom", _ab._ATOM_BASE + "agent-status.atom")["decision"] == "allow")
    for _route, _url in [("browser", "https://github.com/x"), ("web", None), ("native_github_connector", None),
                         ("curl", None), ("sentinel_atom", _ab._ATOM_BASE + "agent-status.atom?x=1"),
                         ("sentinel_atom", "https://api.github.com/repos/x"), ("composio_helper", "https://evil.example/mcp")]:
        _d = _ab.route_decision(_route, _url)
        check(f"route deny {_route} {_url}", _d["decision"] == "deny" and _d["writes"] == 0 and _d["network"] == 0)
    _card = _ab.card_incident_trace("flex", "ev-flex-1", "browser", "userConfirmationRequired")
    check("card incident stop/no-retry/dedupe", _card["action"] == "stop_no_retry_other_route" and _card["report_to_hao"] is True and _card["canonical"] is False)

    # v1.5.0 claim-gate fault-injection (Issue #315): hook+cron wake
    # concurrently for one event -> exactly one winner CLAIM/PR owner.
    import time as _time
    def gate_cli(state, event, role="flex", extra=()):
        p = subprocess.run([sys.executable, HELPER, "claim-gate",
                            "--role", role, "--event-id", event,
                            "--state-dir", state, *extra],
                           capture_output=True, text=True)
        try:
            return p.returncode, json.loads(p.stdout)
        except Exception:
            return p.returncode, {"raw": p.stdout, "stderr": p.stderr}
    # FI-G1: 8 concurrent claim processes, same role+event, mock:
    # one comment, one bell, one winner, seven duplicate, same id.
    gs = tempfile.mkdtemp(prefix="bell-gate-race-")
    gev = "gate-race-event"
    bf = os.path.join(gs, "body.md")
    open(bf, "w").write(valid_body(
        "claim", f"[Flex] CLAIM event_id: {gev}"))
    cmd = [sys.executable, HELPER, "claim", "--role", "flex",
           "--issue", "999", "--event-id", gev, "--body-file", bf,
           "--state-dir", gs, "--mock", "--wake-source", "test"]
    procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
             for _ in range(8)]
    outs = [json.loads(p.communicate()[0]) for p in procs]
    g = mock_github(gs)
    check("gate-concurrent-claim-one-winner",
          len(g["comments"]) == 1
          and g["bells"]["agent-events-flex"]["calls"] == 1
          and sum(1 for o in outs if not o["duplicate"]) == 1
          and sum(1 for o in outs if o["duplicate"]) == 7
          and len({o["comment_id"] for o in outs}) == 1,
          f"comments={len(g['comments'])} "
          f"bell={g['bells']['agent-events-flex']['calls']} "
          f"statuses={[o['status'] for o in outs]}")
    # FI-G2: 8 concurrent claim-gate acquires: one winner rc0 with
    # token, seven duplicate rc7, no token leaked to losers.
    gs2 = tempfile.mkdtemp(prefix="bell-gate-cli-")
    cmd = [sys.executable, HELPER, "claim-gate", "--role", "flex",
           "--event-id", "gate-cli-event", "--state-dir", gs2]
    procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
             for _ in range(8)]
    gout = []
    for p in procs:
        txt = p.communicate()[0]
        gout.append((p.returncode, json.loads(txt)))
    check("gate-concurrent-acquire-one-winner",
          sum(1 for rc, o in gout if rc == 0
              and o["status"] == "winner"
              and o.get("claim_gate_token")) == 1
          and sum(1 for rc, o in gout if rc == 7
                  and o["duplicate"]
                  and not o.get("claim_gate_token")) == 7,
          f"rcs={[rc for rc, _o in gout]}")
    # FI-G3: fresh gate held by another wake blocks CLAIM post
    # (duplicate-claim-gate, zero comments); token adoption lets the
    # winner CLAIM; a tokenless retry after complete stays duplicate.
    gs3 = tempfile.mkdtemp(prefix="bell-gate-token-")
    gev3 = "gate-token-event"
    rc, gout3 = gate_cli(gs3, gev3)
    check("gate-acquire-winner-token", rc == 0
          and gout3["status"] == "winner"
          and bool(gout3.get("claim_gate_token")), f"rc={rc}")
    rc, out = call(gs3, "claim", gev3, f"[Flex] CLAIM event_id: {gev3}",
                   extra=("--role", "flex",
                          "--claim-gate-wait-seconds", "0"))
    check("gate-held-blocks-claim-no-post",
          rc == 0 and out["status"] == "duplicate-claim-gate"
          and out["duplicate"]
          and not os.path.exists(os.path.join(gs3, "mock-github.json")),
          f"rc={rc} status={out.get('status')}")
    rc, out = call(gs3, "claim", gev3, f"[Flex] CLAIM event_id: {gev3}",
                   extra=("--role", "flex", "--claim-gate-token",
                          gout3["claim_gate_token"]))
    check("gate-token-adoption-claims",
          rc == 0 and out["status"] == "complete"
          and out["claim_gate"]["adopted"]
          and len(mock_github(gs3)["comments"]) == 1, f"rc={rc}")
    rc, out = call(gs3, "claim", gev3, f"[Flex] CLAIM event_id: {gev3}",
                   extra=("--role", "flex",
                          "--claim-gate-wait-seconds", "0"))
    check("gate-complete-rerun-duplicate",
          rc == 0 and out["duplicate"]
          and len(mock_github(gs3)["comments"]) == 1, f"rc={rc}")
    # FI-G4: different event_id / different role do not block.
    rc1, _o1 = gate_cli(gs3, "gate-other-event")
    rc2, _o2 = gate_cli(gs3, gev3, role="qa")
    check("gate-different-event-role-not-blocked",
          rc1 == 0 and rc2 == 0, f"rc1={rc1} rc2={rc2}")
    # FI-G5: stale gate (dead owner pid, old timestamp) is reclaimed;
    # fresh dead-owner gate is NOT stolen (owner may be working).
    gs5 = tempfile.mkdtemp(prefix="bell-gate-stale-")
    gev5 = "gate-stale-event"
    gpath = _ab.claim_gate_path(gs5, "flex", gev5)
    os.makedirs(os.path.dirname(gpath), exist_ok=True)
    old = _time.time() - 100000
    json.dump({"role": "flex", "event_id": gev5, "token": "old",
               "status": "acquired", "pid": 99999999,
               "host": _ab.socket.gethostname(),
               "created_epoch": old, "updated_epoch": old},
              open(gpath, "w"))
    rc, out = gate_cli(gs5, gev5)
    check("gate-stale-dead-owner-reclaimed",
          rc == 0 and out["status"] == "winner" and out["reclaimed"],
          f"rc={rc} {out}")
    gev5b = "gate-fresh-event"
    gpath = _ab.claim_gate_path(gs5, "flex", gev5b)
    now = _time.time()
    json.dump({"role": "flex", "event_id": gev5b, "token": "fresh",
               "status": "acquired", "pid": 99999999,
               "host": _ab.socket.gethostname(),
               "created_epoch": now, "updated_epoch": now},
              open(gpath, "w"))
    rc, out = gate_cli(gs5, gev5b)
    check("gate-fresh-not-stolen", rc == 7 and out["duplicate"],
          f"rc={rc}")
    # FI-G6: malformed gate fails closed while fresh, reclaimed stale.
    gev6 = "gate-malformed-event"
    gpath = _ab.claim_gate_path(gs5, "flex", gev6)
    open(gpath, "w").write("{not json")
    rc, out = gate_cli(gs5, gev6)
    check("gate-malformed-fresh-fail-closed",
          rc == 7 and out["duplicate"], f"rc={rc}")
    os.utime(gpath, (old, old))
    rc, out = gate_cli(gs5, gev6)
    check("gate-malformed-stale-reclaimed",
          rc == 0 and out["status"] == "winner" and out["reclaimed"],
          f"rc={rc}")
    # FI-G7 (QA FAIL PR #326 8145497933): gate JSON parses but a
    # field is corrupt -> malformed: fresh duplicate fail-closed,
    # never crash, never steal/reclaim early (dead pid, fresh file).
    def corrupt_gate(event, **over):
        rec = {"role": "flex", "event_id": event, "token": "corrupt",
               "status": "in-progress", "pid": 99999999,
               "host": _ab.socket.gethostname(),
               "created_epoch": _time.time(),
               "updated_epoch": _time.time()}
        rec.update(over)
        path = _ab.claim_gate_path(gs5, "flex", event)
        json.dump(rec, open(path, "w"))
        return path
    for name, over in [
            ("updated-epoch-str", {"updated_epoch": "x"}),
            ("created-epoch-str", {"created_epoch": "x"}),
            ("epoch-nan", {"created_epoch": float("nan"),
                           "updated_epoch": float("nan")}),
            ("epoch-bool", {"created_epoch": True,
                            "updated_epoch": True}),
            ("epoch-inf", {"updated_epoch": float("inf")}),
            ("status-list", {"status": []}),
            ("status-unknown", {"status": "bogus"}),
            ("token-list", {"token": []}),
            ("pid-str", {"pid": "x"}),
            ("pid-bool", {"pid": True}),
            ("host-list", {"host": []}),
            ("role-mismatch", {"role": "qa"}),
            ("event-mismatch", {"event_id": "other-event"}),
            ("comment-id-str", {"status": "comment-posted",
                                "comment_id": "x"})]:
        gev7 = f"gate-corrupt-{name}"
        corrupt_gate(gev7, **over)
        rc, out = gate_cli(gs5, gev7)
        check(f"gate-corrupt-{name}-fresh-fail-closed",
              rc == 7 and out.get("duplicate")
              and not out.get("claim_gate_token"),
              f"rc={rc} out={out}")
    # Corrupt record stale by mtime reclaims like malformed JSON.
    gev7b = "gate-corrupt-stale-event"
    gpath = corrupt_gate(gev7b, updated_epoch="x")
    os.utime(gpath, (old, old))
    rc, out = gate_cli(gs5, gev7b)
    check("gate-corrupt-stale-reclaimed",
          rc == 0 and out["status"] == "winner" and out["reclaimed"],
          f"rc={rc}")
    for d in (gs, gs2, gs3, gs5):
        shutil.rmtree(d, ignore_errors=True)

    failed = [r for r in results if not r[1]]
    print(f"TOTAL {len(results) - len(failed)}/{len(results)} PASS")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())

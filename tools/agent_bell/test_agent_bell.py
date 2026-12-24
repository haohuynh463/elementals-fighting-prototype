#!/usr/bin/env python3
"""Mock/dry-run tests for agent_bell.py. No GitHub writes (mock backend only)."""
import json, os, shutil, subprocess, sys, tempfile

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_bell.py")
results = []

SCHEMA_FIELDS = {
    "claim": "\n- target_files: [tools/agent_bell/agent_bell.py]"
             "\n- ttl_deadline: 2026-12-24T13:55:00+07:00"
             "\n- current_step: implement"
             "\n- next_checkpoint_at: 2026-12-24T12:30:00+07:00",
    "heartbeat": "\n- progress: tests running"
                 "\n- target_files: [tools/agent_bell/agent_bell.py]"
                 "\n- current_step: implement"
                 "\n- next_step: open PR"
                 "\n- next_checkpoint_at: 2026-12-24T12:30:00+07:00"
                 "\n- blocker: none",
    "done": "\n- duplicate_attempts: 0\n- evidence: mock test",
    "blocked": "\n- blocker: mock blocker\n- next_step: wait Lead",
    "needs-help": "\n- blocker: mock blocker\n- next_step: wait Lead",
    "pr": "",
}


def call(state, action, event, body, extra=(), raw=False):
    if not raw:
        # CG-1: canonical bodies carry the structured schema fields.
        body = body + SCHEMA_FIELDS.get(action, "")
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
    bf = os.path.join(state2, "body.md"); open(bf, "w").write(f"[Dev-Platform] CLAIM event_id: {evr}" + SCHEMA_FIELDS["claim"])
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
    open(bf, "w").write(f"[Dev-Platform] CLAIM event_id: {ev_ack}" + SCHEMA_FIELDS["claim"])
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

    # CG-1 schema enforcement (v1.4.0): one-line CLAIM/HEARTBEAT/DONE
    # refused before post/bell; structured generation; heartbeat
    # unchanged-progress refusal; end-of-run gate mirror.
    d = tempfile.mkdtemp(prefix="bell-cg1-")
    ev_cg1 = "cg1-event"
    rc, out = call(d, "claim", ev_cg1,
                   f"[Dev-Platform] CLAIM event_id: {ev_cg1}", raw=True)
    check("cg1-one-line-claim-refused",
          rc == 2 and "target_files" in out.get("error", ""),
          f"rc={rc} err={out.get('error', '')[:80]}")
    rc, out = call(d, "heartbeat", ev_cg1,
                   f"[Dev-Platform] HEARTBEAT event_id: {ev_cg1}",
                   raw=True)
    check("cg1-one-line-heartbeat-refused",
          rc == 2 and "progress" in out.get("error", ""), f"rc={rc}")
    rc, out = call(d, "done", ev_cg1,
                   f"[Dev-Platform] DONE event_id: {ev_cg1}", raw=True)
    check("cg1-one-line-done-refused",
          rc == 2 and "duplicate_attempts" in out.get("error", ""),
          f"rc={rc}")
    check("cg1-refusals-posted-nothing",
          not os.path.exists(os.path.join(d, "mock-github.json"))
          or not mock_github(d)["comments"])
    # Structured generation via --fields-json.
    fields = json.dumps({
        "target_files": ["tools/agent_bell/agent_bell.py"],
        "ttl_deadline": "2026-12-24T13:55:00+07:00",
        "current_step": "implement CG-1",
        "next_checkpoint_at": "2026-12-24T12:30:00+07:00"})
    rc, out = call(d, "claim", ev_cg1, "", extra=("--fields-json", fields),
                   raw=True)
    check("cg1-structured-claim-generated",
          rc == 0 and out["status"] == "complete"
          and out.get("schema_valid") is True, f"rc={rc}")
    posted = mock_github(d)["comments"][-1]["body"]
    check("cg1-generated-body-has-fields",
          "- target_files: [tools/agent_bell/agent_bell.py]" in posted
          and "- ttl_deadline:" in posted)
    rc, out = call(d, "claim", "cg1-bad-fields", "",
                   extra=("--fields-json", '{"target_files": []}'),
                   raw=True)
    check("cg1-structured-missing-fields-refused", rc == 2, f"rc={rc}")
    # Heartbeat: valid posts comment-only (no bell), unchanged refused,
    # changed progress posts again.
    hb_fields = json.dumps({
        "progress": "validator coded", "current_step": "run tests",
        "target_files": ["tools/agent_bell/agent_bell.py"],
        "next_step": "open PR",
        "next_checkpoint_at": "2026-12-24T12:30:00+07:00",
        "blocker": "none"})
    bell_before = mock_github(d).get("bell", {})
    rc, out = call(d, "heartbeat", ev_cg1, "",
                   extra=("--fields-json", hb_fields), raw=True)
    check("cg1-heartbeat-posts-no-bell",
          rc == 0 and out["status"] == "complete"
          and out.get("bell_source") == "none-heartbeat"
          and mock_github(d).get("bell", {}) == bell_before,
          f"rc={rc}")
    rc, out = call(d, "heartbeat", ev_cg1, "",
                   extra=("--fields-json", hb_fields), raw=True)
    check("cg1-heartbeat-unchanged-progress-refused",
          rc == 2 and "unchanged" in out.get("error", ""), f"rc={rc}")
    hb2 = json.dumps({**json.loads(hb_fields),
                      "progress": "tests pass, opening PR"})
    rc, out = call(d, "heartbeat", ev_cg1, "",
                   extra=("--fields-json", hb2), raw=True)
    check("cg1-heartbeat-changed-progress-posts",
          rc == 0 and out["status"] == "complete", f"rc={rc}")
    shutil.rmtree(d, ignore_errors=True)

    # RP-2: default role stays platform (legacy state.json, checked above
    # via role-platform + all pre-v1.2.0 tests without --role).
    for d in (state, state2, state3, state4, state5, state6, state7,
              state8, state9, state10):
        shutil.rmtree(d, ignore_errors=True)
    failed = [r for r in results if not r[1]]
    print(f"TOTAL {len(results) - len(failed)}/{len(results)} PASS")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())

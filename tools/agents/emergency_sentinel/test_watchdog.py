#!/usr/bin/env python3
"""Fault-injection mock tests for watchdog.py. No network, no live sentinel."""
import json, os, signal, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
WD = os.path.join(HERE, "watchdog.py")
FAKE = '''
import json, os, sys, time
mode = os.environ.get("FAKE_MODE", "alive")
state_dir = sys.argv[sys.argv.index("--state-dir") + 1]
if mode == "corrupt":
    open(os.path.join(state_dir, "sentinel-presentation.error.json"), "w").write(
        json.dumps({"result": "invalid_state", "error_kind": "invalid_state"}))
    print(json.dumps({"result": "error_budget", "error_kind": "invalid_state"}))
    sys.exit(5)
if mode in ("event", "event_then_network"):
    counter = os.path.join(state_dir, "event-count.txt")
    n = int(open(counter).read()) if os.path.exists(counter) else 0
    open(counter, "w").write(str(n + 1))
    if n == 0:
        # real sentinel advances baseline before event exit
        json.dump({"baseline": "presentation|222",
                   "status_title": "agent-status s42 g=222"},
                  open(os.path.join(
                      state_dir, "sentinel-presentation.json"), "w"))
        print(json.dumps({"result": "event", "key": "presentation|222",
                          "detail": {"seq": 42, "token": "222"}}))
        sys.exit(0)
    if mode == "event_then_network":
        print(json.dumps({"result": "error_budget", "errors": 8}))
        sys.exit(5)
    time.sleep(30)
if mode == "network":
    print(json.dumps({"result": "error_budget", "errors": 8}))
    sys.exit(5)
if mode == "timeout_once":
    counter = os.path.join(state_dir, "timeout-count.txt")
    n = int(open(counter).read()) if os.path.exists(counter) else 0
    open(counter, "w").write(str(n + 1))
    if n == 0:
        time.sleep(1.2)
        print(json.dumps({"result": "no_event_timeout"})); sys.exit(3)
    time.sleep(30)
if mode in ("kill3_then_event", "kill_always", "kill1_then_event"):
    counter = os.path.join(state_dir, "kill-count.txt")
    n = int(open(counter).read()) if os.path.exists(counter) else 0
    open(counter, "w").write(str(n + 1))
    if mode == "kill_always" or n < (1 if mode == "kill1_then_event" else 3):
        time.sleep(0.22)  # >=3 heartbeat cycles at heartbeat-s 0.05
        os.kill(os.getpid(), 9)
    ecounter = os.path.join(state_dir, "kill-event-count.txt")
    en = int(open(ecounter).read()) if os.path.exists(ecounter) else 0
    open(ecounter, "w").write(str(en + 1))
    if en:
        time.sleep(30)
    print(json.dumps({"result": "event", "key": "presentation|333",
                      "detail": {"seq": 43, "token": "333"}}))
    sys.exit(0)
if mode == "token":
    # wake when token file differs from handled baseline in state
    handled = json.load(open(os.path.join(state_dir, "sentinel-presentation.json")))["baseline"]
    t0 = time.time()
    while time.time() - t0 < 5:
        tok = open(os.path.join(state_dir, "token.txt")).read().strip()
        if tok and f"presentation|{tok}" != handled:
            json.dump({"baseline": f"presentation|{tok}"},
                      open(os.path.join(
                          state_dir, "sentinel-presentation.json"), "w"))
            print(json.dumps({"result": "event", "key": f"presentation|{tok}",
                              "pickup_s": round(time.time() - t0, 3)}))
            sys.exit(0)
        time.sleep(0.02)
    print(json.dumps({"result": "no_event_timeout"})); sys.exit(3)
time.sleep(30)
'''

results = []
def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS" if ok else "FAIL"), name, detail)

def run_wd(mode, state, fake, env=None, extra=None):
    e = dict(os.environ, **(env or {}))
    cmd = [sys.executable, WD, mode, "--state-dir", state, "--sentinel", fake,
           "--heartbeat-s", "0.05", "--backoff-s", "0.05"] + (extra or [])
    return subprocess.run(cmd, capture_output=True, text=True, env=e, timeout=30)

with tempfile.TemporaryDirectory() as td:
    fake = os.path.join(td, "fake_sentinel.py"); open(fake, "w").write(FAKE)

    # 1 watchdog while alive: fresh heartbeat -> no restart
    st = os.path.join(td, "s1"); os.makedirs(st)
    json.dump({"supervisor_pid": os.getpid(), "child_pid": os.getpid(),
               "heartbeat_epoch": time.time()}, open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    r = run_wd("check", st, fake)
    check("watchdog-when-alive no restart", r.returncode == 0 and '"alive"' in r.stdout
          and not os.path.exists(os.path.join(st, "restart.jsonl")), r.stdout.strip())

    # 2 kill: stale heartbeat + dead pid -> restart once, restart.jsonl trace
    st = os.path.join(td, "s2"); os.makedirs(st)
    json.dump({"supervisor_pid": 999999, "child_pid": 999998,
               "heartbeat_epoch": time.time() - 200},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    r = run_wd("check", st, fake, env={"FAKE_MODE": "alive"})
    log = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    new_pid = log[-1]["new_pid"]
    check("kill/stale -> restart once + trace exit10", r.returncode == 10 and log[-1]["old_pid"] == 999999
          and new_pid and log[-1]["reason"] == "heartbeat_stale_or_dead", r.stdout.strip())
    time.sleep(0.3)
    hb = json.load(open(os.path.join(st, "heartbeat-presentation.json")))
    check("heartbeat written by new supervisor", hb["supervisor_pid"] == new_pid
          and time.time() - hb["heartbeat_epoch"] < 5, str(hb.get("child_pid")))
    # duplicate watchdog lock while supervisor alive
    r2 = run_wd("supervise", st, fake)
    check("duplicate supervise exit4 (lock)", r2.returncode == 4, r2.stdout.strip())
    os.killpg(os.getpgid(new_pid), signal.SIGKILL)

    # 3 dead again within 5 min -> BLOCKED_SYSTEM, no second restart
    time.sleep(0.2)
    hb["heartbeat_epoch"] = time.time() - 200
    json.dump(hb, open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    before = len(open(os.path.join(st, "restart.jsonl")).readlines())
    r = run_wd("check", st, fake)
    after = len(open(os.path.join(st, "restart.jsonl")).readlines())
    check("dead-again <5min -> BLOCKED, no restart", r.returncode == 5 and after == before
          and os.path.exists(os.path.join(st, "BLOCKED_SYSTEM-presentation.json")), r.stdout.strip())

    # 4 corrupt state exit5 -> no restart, BLOCKED with trace
    st = os.path.join(td, "s4"); os.makedirs(st)
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "corrupt"})
    blocked = json.load(open(os.path.join(st, "BLOCKED_SYSTEM-presentation.json")))
    check("corrupt exit5 -> BLOCKED, no restart", r.returncode == 5
          and blocked["reason"] == "corrupt_state_exit5"
          and not os.path.exists(os.path.join(st, "restart.jsonl")), r.stdout.strip())
    # corrupt preflight on check
    open(os.path.join(st, "sentinel-presentation.json"), "w").write("{broken")
    r = run_wd("check", st, fake)
    check("corrupt state check -> pending BLOCKED (exit5), no restart",
          r.returncode == 5 and '"BLOCKED_SYSTEM"' in r.stdout, r.stdout.strip())

    # 5 network error_budget -> backoff trace + 1 restart, then BLOCKED
    st = os.path.join(td, "s5"); os.makedirs(st)
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "network"})
    log = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    actions = [x["action"] for x in log]
    check("network -> backoff+1 restart then BLOCKED", r.returncode == 5
          and actions == ["error_budget", "restart", "error_budget"], str(actions))

    # 6 restart while token pending: handled token suppressed, new token wakes
    st = os.path.join(td, "s6"); os.makedirs(st)
    json.dump({"baseline": "presentation|111"}, open(os.path.join(st, "sentinel-presentation.json"), "w"))
    open(os.path.join(st, "token.txt"), "w").write("111")
    p = subprocess.Popen([sys.executable, WD, "supervise", "--state-dir", st,
                          "--sentinel", fake, "--heartbeat-s", "0.05"],
                         stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, FAKE_MODE="token"))
    time.sleep(0.4)
    alive_no_wake = p.poll() is None  # handled token pending: no duplicate wake
    t0 = time.time(); open(os.path.join(st, "token.txt"), "w").write("222")
    out, _ = p.communicate(timeout=10); pickup = time.time() - t0
    payload = json.loads(out)
    check("restart token-pending: duplicate=0 missed=0 pickup fast",
          alive_no_wake and payload["key"] == "presentation|222" and pickup < 1.0
          and payload.get("restarted") is True and payload.get("new_pid"),
          f"pickup={pickup:.3f}s")
    try: os.killpg(os.getpgid(payload["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 7 event file: emit -> hook check wake exit10 w/ event_id -> ack -> alive
    st = os.path.join(td, "s7"); os.makedirs(st)
    json.dump({"supervisor_pid": os.getpid(), "child_pid": os.getpid(),
               "heartbeat_epoch": time.time()}, open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    r = run_wd("emit", st, fake, extra=["--kind", "event", "--payload-json", '{"key":"presentation|999"}'])
    eid = json.loads(r.stdout)["event_id"]
    r = run_wd("check", st, fake)
    wake = json.loads(r.stdout)
    check("hook check wakes with event_id (exit10)", r.returncode == 10
          and wake["event_id"] == eid and wake["unacked_wake"] == 1, r.stdout.strip())
    r = run_wd("events", st, fake)
    check("events lists unacked", json.loads(r.stdout)["count"] == 1)
    run_wd("ack", st, fake, extra=["--event-id", eid])
    r = run_wd("check", st, fake)
    check("after ack check alive exit0 (0-token healthy path)",
          r.returncode == 0 and '"alive"' in r.stdout, r.stdout.strip())
    # consume: prints + acks all
    run_wd("emit", st, fake, extra=["--kind", "timeout"])
    run_wd("emit", st, fake, extra=["--kind", "restart"])
    r = run_wd("consume", st, fake)
    consumed = json.loads(r.stdout)
    r2 = run_wd("events", st, fake)
    check("consume acks all, queue empty", consumed["count"] == 2
          and json.loads(r2.stdout)["count"] == 0)

    # 8 rotation: tiny max-bytes, unacked survive in rotated files
    st = os.path.join(td, "s8"); os.makedirs(st)
    ids = []
    for i in range(6):
        r = run_wd("emit", st, fake, extra=["--kind", "event",
                   "--payload-json", json.dumps({"i": i, "pad": "x" * 120}),
                   "--event-max-bytes", "200", "--event-keep", "3"])
        ids.append(json.loads(r.stdout)["event_id"])
    rotated = [f for f in os.listdir(st) if f.rsplit(".",1)[-1].isdigit()]
    r = run_wd("events", st, fake)
    pending_ids = [e["event_id"] for e in json.loads(r.stdout)["events"]]
    check("rotation keeps files bounded, newest unacked readable",
          len(rotated) <= 3 and ids[-1] in pending_ids and len(pending_ids) >= 2,
          f"rotated={sorted(rotated)} pending={len(pending_ids)}")

    # 9 concurrent append: 8 procs x 25 emits, no torn lines, unique ids
    st = os.path.join(td, "s9"); os.makedirs(st)
    procs = []
    for w in range(8):
        code = ("import subprocess,sys;"
                "[subprocess.run([sys.executable,sys.argv[1],'emit','--state-dir',sys.argv[2],"
                "'--kind','event','--payload-json','{\"w\":%d}'],capture_output=True) "
                "for _ in range(25)]" % w)
        procs.append(subprocess.Popen([sys.executable, "-c", code, WD, st]))
    [pr.wait(timeout=60) for pr in procs]
    lines = open(os.path.join(st, "events-presentation.jsonl")).read().splitlines()
    parsed = [json.loads(l) for l in lines]  # raises if torn
    check("concurrent append 200 lines intact unique ids",
          len(parsed) == 200 and len({e["event_id"] for e in parsed}) == 200,
          f"lines={len(lines)}")

    # 10 concurrent check idempotent: stale hb, 4 parallel checks, 1 restart
    st = os.path.join(td, "s10"); os.makedirs(st)
    json.dump({"supervisor_pid": 999999, "child_pid": 999998,
               "heartbeat_epoch": time.time() - 200},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    procs = [subprocess.Popen([sys.executable, WD, "check", "--state-dir", st,
             "--sentinel", fake, "--heartbeat-s", "0.05"],
             stdout=subprocess.PIPE, text=True,
             env=dict(os.environ, FAKE_MODE="alive")) for _ in range(4)]
    outs = [pr.communicate(timeout=30)[0] for pr in procs]
    restarts = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))
                if json.loads(l)["action"] == "restart"]
    check("concurrent check idempotent: exactly 1 restart",
          len(restarts) == 1, f"outs={[o.strip()[:60] for o in outs]}")
    try: os.killpg(os.getpgid(restarts[0]["new_pid"]), signal.SIGKILL)
    except Exception: pass


    # 11 liveness wiring: event exit -> acked record, chain valid
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "ledger", os.path.join(HERE, "..", "sentinel_liveness", "ledger.py"))
    ledger = _ilu.module_from_spec(_spec); _spec.loader.exec_module(ledger)
    def ledger_records(st):
        return ledger.read_ledger(os.path.join(st, "liveness",
                                               "presentation.jsonl"))
    st = os.path.join(td, "s11"); os.makedirs(st)
    json.dump({"baseline": "presentation|111",
               "status_title": "agent-status s40 g=111"},
              open(os.path.join(st, "sentinel-presentation.json"), "w"))
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "event"},
               extra=["--ledger-heartbeat-s", "0.1"])
    out11 = json.loads(r.stdout); time.sleep(0.6)
    recs = ledger_records(st)
    check("ledger started+exited(event)+restarted (restart-on-event)",
          r.returncode == 0 and out11.get("restarted") is True
          and [x["event_type"] for x in recs][:3] ==
          ["started", "exited", "restarted"]
          and recs[1]["event_key"] == "presentation:222"
          and recs[1]["event_seq"] == 42
          and recs[0]["baseline_token"] == "111"
          and recs[0]["baseline_seq"] == 40, str([x["event_type"] for x in recs]))
    eid = out11["event_id"]
    r = run_wd("ack", st, fake, extra=["--event-id", eid])
    recs = ledger_records(st)
    check("ack appends acked record, chain valid, supervisor alive",
          r.returncode == 0
          and any(x["event_type"] == "acked" for x in recs)
          and ledger.validate_chain(recs)["state"] == "active",
          str([x["event_type"] for x in recs]))
    try: os.killpg(os.getpgid(out11["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 12 heartbeat records + assess live; kill -> reconcile + restarted
    st = os.path.join(td, "s12"); os.makedirs(st)
    json.dump({"baseline": "presentation|0",
               "status_title": "agent-status s7 g=0"},
              open(os.path.join(st, "sentinel-presentation.json"), "w"))
    p = subprocess.Popen([sys.executable, WD, "supervise", "--state-dir", st,
                          "--sentinel", fake, "--heartbeat-s", "0.05",
                          "--ledger-heartbeat-s", "0.1"],
                         stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, FAKE_MODE="alive"),
                         start_new_session=True)
    time.sleep(0.6)
    recs = ledger_records(st)
    decision = ledger.assess_liveness(
        os.path.join(st, "liveness", "presentation.jsonl"),
        ledger.format_timestamp(__import__("datetime").datetime.now(
            __import__("datetime").timezone.utc)))
    check("ledger heartbeat<=30s + assess live",
          recs[0]["event_type"] == "started"
          and any(x["event_type"] == "heartbeat" for x in recs)
          and decision["live"] is True, str(decision.get("reason")))
    os.killpg(os.getpgid(p.pid), signal.SIGKILL); p.wait(timeout=10)
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "event"})
    recs = ledger_records(st)
    kinds = [x["event_type"] for x in recs]
    restarted = [x for x in recs if x["event_type"] == "restarted"]
    out12 = json.loads(r.stdout); time.sleep(0.6)
    recs = ledger_records(st); kinds = [x["event_type"] for x in recs]
    check("kill supervisor+child -> exited(killed)+restarted gap/backoff",
          r.returncode == 0 and "exited" in kinds and restarted
          and restarted[0]["gap_seconds"] >= restarted[0]["backoff_seconds"] >= 5
          and kinds.count("restarted") >= 2, str(kinds))
    try: os.killpg(os.getpgid(out12["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 13 corrupt ledger -> BLOCKED zero-write, no spawn, file untouched
    st = os.path.join(td, "s13"); os.makedirs(os.path.join(st, "liveness"))
    lpath = os.path.join(st, "liveness", "presentation.jsonl")
    open(lpath, "wb").write(b"{corrupt\n")
    before = open(lpath, "rb").read()
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "event"})
    check("corrupt ledger supervise BLOCKED zero-write",
          r.returncode == 5 and "ledger_corrupt" in r.stdout
          and open(lpath, "rb").read() == before, r.stdout.strip())
    # shadow check: assess log-only, alive path unchanged
    run_wd("consume", st, fake)  # ack blocked wake (no ledger record)
    json.dump({"supervisor_pid": os.getpid(), "child_pid": os.getpid(),
               "heartbeat_epoch": time.time()},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    r = run_wd("check", st, fake)
    out = json.loads(r.stdout)
    check("shadow check assess log-only (alive exit0, reason reported)",
          r.returncode == 0 and out["liveness"]["reason"] == "ledger_corrupt",
          r.stdout.strip()[:160])
    # enforce check: corrupt -> BLOCKED wake, no restart; repeated checks
    # while unacked dedupe to the same event_id (no append/wake duplicate);
    # after ack the same reason escalates again with a new event_id.
    def blocked_events(state, reason):
        path = os.path.join(state, "events-presentation.jsonl")
        if not os.path.exists(path):
            return []
        return [json.loads(l) for l in open(path) if l.strip()
                and json.loads(l).get("kind") == "blocked"
                and (json.loads(l).get("payload") or {}).get("reason") == reason]
    r = run_wd("check", st, fake, extra=["--ledger-mode", "enforce"])
    first_id = json.loads(r.stdout)["event_id"]
    check("enforce check corrupt -> BLOCKED exit5",
          r.returncode == 5 and "liveness_ledger_corrupt" in r.stdout
          and not os.path.exists(os.path.join(st, "restart.jsonl")),
          r.stdout.strip()[:160])
    ids = [first_id]
    for _ in range(2):
        r = run_wd("check", st, fake, extra=["--ledger-mode", "enforce"])
        ids.append(json.loads(r.stdout)["event_id"])
        assert r.returncode == 5
    check("enforce corrupt check x3 dedupe same event_id, one append",
          len(set(ids)) == 1
          and len(blocked_events(st, "liveness_ledger_corrupt")) == 1,
          str(ids))
    r = run_wd("ack", st, fake, extra=["--event-id", first_id])
    r = run_wd("check", st, fake, extra=["--ledger-mode", "enforce"])
    check("enforce corrupt ack -> re-check escalates new event_id",
          r.returncode == 5 and json.loads(r.stdout)["event_id"] != first_id
          and len(blocked_events(st, "liveness_ledger_corrupt")) == 2,
          r.stdout.strip()[:160])
    # second enforce reason (clock_skew) dedupes the same way
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz2
    st = os.path.join(td, "s13b"); os.makedirs(os.path.join(st, "liveness"))
    json.dump({"supervisor_pid": os.getpid(), "child_pid": os.getpid(),
               "heartbeat_epoch": time.time()},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    future = (_dt.now(_tz2(_td(hours=7))) + _td(seconds=3600)).isoformat(
        timespec="seconds")
    ledger.append_record(
        os.path.join(st, "liveness", "presentation.jsonl"),
        {"schema_version": 1, "event_type": "started", "role": "presentation",
         "supervisor_pid": 4100001, "supervisor_identity": "boot:111",
         "child_pid": 4100002, "child_identity": "boot:222",
         "started_at": future, "baseline_token": "9", "baseline_seq": 9,
         "poll_seconds": 20, "max_runtime_seconds": 900})
    ids = []
    for _ in range(2):
        r = run_wd("check", st, fake, extra=["--ledger-mode", "enforce"])
        ids.append(json.loads(r.stdout)["event_id"])
        assert r.returncode == 5 and "liveness_clock_skew" in r.stdout, r.stdout
    check("enforce clock_skew check x2 dedupe same event_id, one append",
          len(set(ids)) == 1
          and len(blocked_events(st, "liveness_clock_skew")) == 1,
          str(ids))

    # 14 duplicate supervisor on shared ledger (different state dirs)
    st = os.path.join(td, "s14"); os.makedirs(st)
    st2 = os.path.join(td, "s14b"); os.makedirs(st2)
    shared = os.path.join(td, "shared-ledger.jsonl")
    p = subprocess.Popen([sys.executable, WD, "supervise", "--state-dir", st,
                          "--sentinel", fake, "--heartbeat-s", "0.05",
                          "--ledger-path", shared],
                         stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, FAKE_MODE="alive"),
                         start_new_session=True)
    time.sleep(0.5)
    r = run_wd("supervise", st2, fake, env={"FAKE_MODE": "event"},
               extra=["--ledger-path", shared])
    check("duplicate supervisor shared ledger -> BLOCKED, one writer",
          r.returncode == 5 and "ledger_duplicate_supervisor" in r.stdout,
          r.stdout.strip()[:160])
    os.killpg(os.getpgid(p.pid), signal.SIGKILL); p.wait(timeout=10)

    # 15 enforce restart_pending silent (bounded) + stale enforce restart
    from datetime import datetime, timedelta, timezone as _tz
    VN = _tz(timedelta(hours=7))
    def ts(dt): return dt.astimezone(VN).isoformat(timespec="seconds")
    now = datetime.now(VN)
    st = os.path.join(td, "s15"); os.makedirs(os.path.join(st, "liveness"))
    lpath = os.path.join(st, "liveness", "presentation.jsonl")
    base = {"schema_version": 1, "role": "presentation",
            "supervisor_pid": 4100001, "supervisor_identity": "boot:111",
            "child_pid": 4100002, "child_identity": "boot:222"}
    ledger.append_record(lpath, dict(
        base, event_type="started", started_at=ts(now - timedelta(seconds=60)),
        baseline_token="0", baseline_seq=1, poll_seconds=20,
        max_runtime_seconds=900))
    ledger.append_record(lpath, dict(
        base, event_type="exited", started_at=ts(now - timedelta(seconds=60)),
        exit_at=ts(now - timedelta(seconds=5)), exit_code=0,
        exit_reason="event", event_key="presentation:9", event_seq=9))
    r = run_wd("check", st, fake, extra=["--ledger-mode", "enforce"])
    check("enforce restart_pending silent exit0",
          r.returncode == 0 and "restart_pending" in r.stdout,
          r.stdout.strip()[:160])
    # stale active run (dead identity, heartbeat 200s old) -> restart path
    st = os.path.join(td, "s16"); os.makedirs(os.path.join(st, "liveness"))
    lpath = os.path.join(st, "liveness", "presentation.jsonl")
    ledger.append_record(lpath, dict(
        base, event_type="started",
        started_at=ts(now - timedelta(seconds=300)),
        baseline_token="0", baseline_seq=1, poll_seconds=20,
        max_runtime_seconds=900))
    ledger.append_record(lpath, dict(
        base, event_type="heartbeat",
        heartbeat_at=ts(now - timedelta(seconds=200)), seq=3))
    json.dump({"supervisor_pid": 4100001, "child_pid": 4100002,
               "heartbeat_epoch": time.time() - 200},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    r = run_wd("check", st, fake, env={"FAKE_MODE": "alive"},
               extra=["--ledger-mode", "enforce"])
    out = json.loads(r.stdout)
    check("enforce stale/dead -> restarted exit10 with assess reason",
          r.returncode == 10 and out["result"] == "restarted"
          and out["liveness"]["reason"] in
          ("heartbeat_stale", "supervisor_dead", "child_dead"),
          r.stdout.strip()[:200])
    time.sleep(0.5)
    recs = ledger.read_ledger(lpath)
    check("stale restart reconciles chain (exited killed + restarted)",
          [x["event_type"] for x in recs][-2:] == ["exited", "restarted"]
          and recs[-1]["gap_seconds"] >= 190,
          str([x["event_type"] for x in recs]))
    try: os.killpg(os.getpgid(out["new_pid"]), signal.SIGKILL)
    except Exception: pass


    # 17 timeout exit3 autorestart without AI wake: fresh supervise,
    # no wake event appended, ledger exited(timeout)->restarted chain
    st = os.path.join(td, "s17"); os.makedirs(st)
    json.dump({"baseline": "presentation|0",
               "status_title": "agent-status s7 g=0"},
              open(os.path.join(st, "sentinel-presentation.json"), "w"))
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "timeout_once"},
               extra=["--poll-seconds", "1", "--max-runtime-seconds", "2",
                      "--ledger-heartbeat-s", "0.1"])
    out = json.loads(r.stdout)
    time.sleep(0.8)
    recs = ledger_records(st)
    kinds = [x["event_type"] for x in recs]
    wake = run_wd("events", st, fake)
    check("timeout exit3 autorestart no wake event, chain restarted",
          r.returncode == 0 and out["result"] == "autorestarted_timeout"
          and out["new_pid"] and json.loads(wake.stdout)["count"] == 0
          and "restarted" in kinds
          and [x["exit_reason"] for x in recs
               if x["event_type"] == "exited"] == ["timeout"]
          and [x["backoff_seconds"] for x in recs
               if x["event_type"] == "restarted"] == [0],
          f"{r.stdout.strip()[:160]} kinds={kinds}")
    try: os.killpg(os.getpgid(out["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 18 stale heartbeat + lock held (supervise in backoff) -> BLOCKED
    # escalate exit5, never transient 4 silent on stale >90s
    st = os.path.join(td, "s18"); os.makedirs(st)
    json.dump({"supervisor_pid": 999999, "child_pid": 999998,
               "heartbeat_epoch": time.time() - 200},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl,sys,time; f=open(sys.argv[1],'a+');"
         "fcntl.flock(f,fcntl.LOCK_EX); time.sleep(30)",
         os.path.join(st, "watchdog-presentation.lock")])
    time.sleep(0.5)
    r = run_wd("check", st, fake, extra=["--ledger-mode", "enforce"])
    check("stale+lock-held -> BLOCKED escalate exit5 (not silent 4)",
          r.returncode == 5 and "heartbeat_stale_lock_held" in r.stdout,
          r.stdout.strip()[:200])
    holder.kill(); holder.wait(timeout=10)

    # 19 autostart after boot: stale/dead + pre-boot restart trace with
    # a reused live PID must not block (dead-again/in-flight are from
    # the old VM generation); success exit0, no AI wake event.
    st = os.path.join(td, "s19"); os.makedirs(st)
    json.dump({"supervisor_pid": 999999, "child_pid": 999998,
               "heartbeat_epoch": time.time() - 600},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    with open(os.path.join(st, "restart.jsonl"), "w") as f:
        f.write(json.dumps({"at": "2026-12-28T09:00:00+07:00",
                            "action": "restart", "role": "presentation",
                            "new_pid": os.getpid(), "epoch": 1}) + "\n")
    r = run_wd("autostart", st, fake, env={"FAKE_MODE": "alive"})
    out = json.loads(r.stdout)
    time.sleep(0.5)
    log = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    wake = run_wd("events", st, fake)
    check("autostart after boot ignores pre-boot trace, exit0 no wake",
          r.returncode == 0 and out["result"] == "autostarted"
          and log[-1]["reason"] == "autostart_after_boot"
          and log[-1]["autostart"] is True
          and [e for e in json.loads(wake.stdout)["events"]
               if e.get("wake")] == [],
          r.stdout.strip()[:200])
    # 20 duplicate autostart while alive: idempotent, no second restart
    r2 = run_wd("autostart", st, fake, env={"FAKE_MODE": "alive"})
    log2 = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    check("duplicate autostart idempotent (duplicate=0)",
          r2.returncode == 0 and len(log2) == len(log),
          r2.stdout.strip()[:160])
    try: os.killpg(os.getpgid(out["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 21 autostart with pending wake event + dead supervisor: restart
    # happens and the event stays unacked for hook/model (missed=0).
    st = os.path.join(td, "s21"); os.makedirs(st)
    run_wd("emit", st, fake, extra=["--kind", "event",
                                    "--payload-json", '{"key": "x"}'])
    json.dump({"supervisor_pid": 999999, "child_pid": 999998,
               "heartbeat_epoch": time.time() - 600},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    r = run_wd("autostart", st, fake, env={"FAKE_MODE": "alive"})
    out = json.loads(r.stdout)
    wake = run_wd("events", st, fake)
    check("autostart restarts, pending event unacked (missed=0)",
          r.returncode == 0 and out["result"] == "autostarted"
          and len([e for e in json.loads(wake.stdout)["events"]
                   if e.get("wake")]) == 1,
          r.stdout.strip()[:200])
    try: os.killpg(os.getpgid(out["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 22 boot_epoch parser fail-closed on malformed /proc/stat text
    import importlib.util
    spec = importlib.util.spec_from_file_location("wd_mod", WD)
    wd_mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(wd_mod)
    check("boot_epoch parser",
          wd_mod._boot_epoch_from_stat("cpu 1 2\nbtime 1798420000\n")
          == 1798420000
          and wd_mod._boot_epoch_from_stat("btime nope\n") is None
          and wd_mod._boot_epoch_from_stat("") is None)

    # 23 killed child fault-injection (Issue #315 cycle 4): child
    # SIGKILLs itself after >=3 heartbeat cycles, 3 times; supervise
    # restarts it each time (no external check), then event surfaces.
    # Ledger off isolates watchdog backoff from ledger required_backoff.
    st = os.path.join(td, "s23"); os.makedirs(st)
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "kill3_then_event"},
               extra=["--ledger-mode", "off",
                      "--kill-backoff-base-s", "0.05",
                      "--kill-backoff-cap-s", "0.2"])
    log = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    kills = [x for x in log if x.get("reason") == "child_killed"
             and x["action"] == "restart"]
    check("killed child x3 -> supervise restarts, event surfaces",
          r.returncode == 0 and len(kills) == 3
          and all(x["exit_code"] == -9 and x["gap_seconds"] >= x["backoff_s"]
                  and x["new_pid"] for x in kills)
          and [x["backoff_s"] for x in kills] == [0.05, 0.1, 0.2]
          and not os.path.exists(
              os.path.join(st, "BLOCKED_SYSTEM-presentation.json")),
          f"rc={r.returncode} kills={len(kills)} out={r.stdout.strip()[:120]}")
    try: os.killpg(os.getpgid(json.loads(r.stdout)["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 24 crash loop: child always SIGKILLs itself -> 4 restarts, 5th
    # killed exit in window fails closed BLOCKED exit5, no 6th spawn.
    st = os.path.join(td, "s24"); os.makedirs(st)
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "kill_always"},
               extra=["--ledger-mode", "off",
                      "--kill-backoff-base-s", "0.01",
                      "--kill-backoff-cap-s", "0.02"])
    log = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    kills = [x for x in log if x.get("reason") == "child_killed"
             and x["action"] == "restart"]
    check("crash loop >=5 killed/600s -> BLOCKED exit5 fail-closed",
          r.returncode == 5 and len(kills) == 4
          and "crash_loop_child_killed" in r.stdout
          and os.path.exists(
              os.path.join(st, "BLOCKED_SYSTEM-presentation.json")),
          f"rc={r.returncode} restarts={len(kills)} out={r.stdout.strip()[:160]}")

    # 25 ledger-on killed child (QA FAIL PR #332 fix): ledger
    # required_backoff must share the watchdog hard cap60 ladder, and
    # a real ledger-on kill restart records gap/backoff within it.
    # restart_count=1 -> required 5s, so this waits ~5s, not 60s;
    # the cap itself is asserted on the ladder (no 80/160/300).
    check("ledger backoff ladder hard cap60 == watchdog cap",
          [ledger.required_backoff_seconds("killed", n)
           for n in (1, 2, 3, 4, 5, 6, 99)] == [5, 10, 20, 40, 60, 60, 60]
          and ledger.BACKOFF_CAP_SECONDS == 60
          and wd_mod.KILL_BACKOFF_CAP_S == ledger.BACKOFF_CAP_SECONDS)
    st = os.path.join(td, "s25"); os.makedirs(st)
    json.dump({"baseline": "presentation|0",
               "status_title": "agent-status s7 g=0"},
              open(os.path.join(st, "sentinel-presentation.json"), "w"))
    r = run_wd("supervise", st, fake,
               env={"FAKE_MODE": "kill1_then_event"},
               extra=["--ledger-heartbeat-s", "0.1",
                      "--kill-backoff-base-s", "0.05",
                      "--kill-backoff-cap-s", "0.2"])
    recs = ledger_records(st)
    restarted = [x for x in recs if x["event_type"] == "restarted"]
    log = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    kills = [x for x in log if x.get("reason") == "child_killed"
             and x["action"] == "restart"]
    check("ledger-on killed child -> restarted gap/backoff cap60",
          r.returncode == 0 and len(kills) == 1 and len(restarted) >= 1
          and restarted[0]["backoff_seconds"] == 5
          and 5 <= restarted[0]["gap_seconds"] <= 60,
          f"rc={r.returncode} restarted={restarted} out={r.stdout.strip()[:120]}")
    try: os.killpg(os.getpgid(json.loads(r.stdout)["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 26 FI Case1: event exit right after restart -> supervisor rearms
    # itself, exactly one wake event, heartbeat advances, no ack needed
    st = os.path.join(td, "s26"); os.makedirs(st)
    json.dump({"baseline": "presentation|111",
               "status_title": "agent-status s40 g=111"},
              open(os.path.join(st, "sentinel-presentation.json"), "w"))
    t0 = time.time()
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "event"},
               extra=["--ledger-mode", "off"])
    out = json.loads(r.stdout); time.sleep(0.6)
    hb1 = json.load(open(os.path.join(st, "heartbeat-presentation.json")))
    time.sleep(0.3)
    hb2 = json.load(open(os.path.join(st, "heartbeat-presentation.json")))
    wake = [e for e in json.loads(run_wd("events", st, fake).stdout)["events"]
            if e.get("wake")]
    log = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    check("FI1 event-exit rearm <=60s, 1 wake, heartbeat advance, no ack",
          r.returncode == 0 and out.get("restarted") is True
          and time.time() - t0 <= 60 and len(wake) == 1
          and hb2["heartbeat_epoch"] > hb1["heartbeat_epoch"]
          and hb2["supervisor_pid"] == out["new_pid"]
          and log[-1]["reason"] == "event_restart"
          and log[-1]["exit_reason"] == "event"
          and not os.path.exists(
              os.path.join(st, "BLOCKED_SYSTEM-presentation.json")),
          r.stdout.strip()[:200])
    try: os.killpg(os.getpgid(out["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 27 FI Case2/3b: dead supervisor + unacked event + recent restart
    # trace that followed an event exit -> check restarts FIRST (not
    # wake-only, not dead_again BLOCKED), same event_id, then ack+alive
    st = os.path.join(td, "s27"); os.makedirs(st)
    r = run_wd("emit", st, fake, extra=["--kind", "event",
               "--payload-json", '{"key":"presentation|222"}'])
    eid = json.loads(r.stdout)["event_id"]
    json.dump({"supervisor_pid": 999999, "child_pid": 999998,
               "heartbeat_epoch": time.time() - 200},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    with open(os.path.join(st, "restart.jsonl"), "w") as f:
        f.write(json.dumps({"action": "restart", "reason": "event_restart",
                            "exit_reason": "event", "new_pid": 999997,
                            "epoch": time.time() - 80}) + "\n")
    r = run_wd("check", st, fake, env={"FAKE_MODE": "alive"})
    out = json.loads(r.stdout); time.sleep(0.5)
    hb = json.load(open(os.path.join(st, "heartbeat-presentation.json")))
    check("FI2/3 unacked+dead -> restart first, same event_id, no BLOCKED",
          r.returncode == 10 and out["result"] == "restarted"
          and out["event_id"] == eid and out["new_pid"]
          and hb["supervisor_pid"] == out["new_pid"]
          and not os.path.exists(
              os.path.join(st, "BLOCKED_SYSTEM-presentation.json")),
          r.stdout.strip()[:200])
    run_wd("ack", st, fake, extra=["--event-id", eid])
    # heartbeat file may lag a cycle; refresh age only, pid is real
    hb["heartbeat_epoch"] = time.time()
    json.dump(hb, open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    r = run_wd("check", st, fake)
    check("FI2 ack after rearm -> alive exit0",
          r.returncode == 0 and '"alive"' in r.stdout, r.stdout.strip()[:160])
    try: os.killpg(os.getpgid(out["new_pid"]), signal.SIGKILL)
    except Exception: pass

    # 28 FI Case3/5 guard exclusion (pure): event/boot exempt, crash not
    now = time.time(); boot = wd_mod.boot_epoch() or int(now - 3600)
    check("FI3/5 dead_again exclusion event+boot, crash still applies",
          wd_mod.dead_again_applies(
              {"reason": "event_restart", "exit_reason": "event",
               "epoch": now - 80}, now, 300, boot=boot) is False
          and wd_mod.dead_again_applies(
              {"reason": "heartbeat_stale_or_dead", "epoch": now - 80},
              now, 300, boot=boot, prior_exit_reason="event") is False
          and wd_mod.dead_again_applies(
              {"reason": "heartbeat_stale_or_dead", "epoch": boot - 10},
              now, 300, boot=boot) is False
          and wd_mod.dead_again_applies(
              {"reason": "heartbeat_stale_or_dead",
               "exit_reason": "killed", "epoch": now - 80},
              now, 300, boot=boot) is True
          and wd_mod.dead_again_applies(
              {"reason": "network_error_budget", "exit_reason": "error",
               "epoch": now - 80}, now, 300, boot=boot) is True)

    # 29 FI Case4: event exit does not reset crash budget; same-key
    # event replay loop fails closed with no spawn
    st = os.path.join(td, "s29"); os.makedirs(st)
    r = run_wd("supervise", st, fake,
               env={"FAKE_MODE": "event_then_network"},
               extra=["--ledger-mode", "off"])
    # event restart is detached: poll for the crash-loop BLOCKED
    blocked_path = os.path.join(st, "BLOCKED_SYSTEM-presentation.json")
    for _ in range(100):
        if os.path.exists(blocked_path):
            break
        time.sleep(0.1)
    log = [json.loads(l) for l in open(os.path.join(st, "restart.jsonl"))]
    blocked = json.load(open(blocked_path)) if os.path.exists(
        blocked_path) else {}
    check("FI4 event then crash loop -> BLOCKED, bounded spawns",
          r.returncode == 0 and json.loads(r.stdout).get("restarted")
          and blocked.get("reason") == "dead_again_within_budget"
          and [x.get("reason") for x in log] ==
          ["event_restart", None, "network_error_budget", None],
          f"rc={r.returncode} blocked={blocked.get('reason')} "
          f"log={[x.get('reason') for x in log]}")
    st = os.path.join(td, "s29b"); os.makedirs(st)
    with open(os.path.join(st, "restart.jsonl"), "w") as f:
        for i in range(3):
            f.write(json.dumps(
                {"action": "restart", "reason": "event_restart",
                 "exit_reason": "event", "key": "presentation|222",
                 "new_pid": 999990 + i, "epoch": time.time() - 10}) + "\n")
    r = run_wd("supervise", st, fake, env={"FAKE_MODE": "event"},
               extra=["--ledger-mode", "off"])
    check("FI4 same-key event replay x3 -> BLOCKED no spawn",
          r.returncode == 5 and "event_replay_loop" in r.stdout
          and len(open(os.path.join(st, "restart.jsonl")).readlines()) == 3,
          r.stdout.strip()[:200])

    # 30 FI Case5: boot-epoch change, old guard trace + old unacked
    # event -> restart, same event_id dedupe, baseline not replayed
    st = os.path.join(td, "s30"); os.makedirs(st)
    json.dump({"baseline": "presentation|222"},
              open(os.path.join(st, "sentinel-presentation.json"), "w"))
    open(os.path.join(st, "token.txt"), "w").write("222")
    r = run_wd("emit", st, fake, extra=["--kind", "event",
               "--payload-json", '{"key":"presentation|222"}'])
    eid = json.loads(r.stdout)["event_id"]
    evpath = os.path.join(st, "events-presentation.jsonl")
    evs = [json.loads(l) for l in open(evpath)]
    evs[0]["epoch"] = (wd_mod.boot_epoch() or int(time.time())) - 100
    open(evpath, "w").write("\n".join(json.dumps(e) for e in evs) + "\n")
    json.dump({"supervisor_pid": 999999, "child_pid": 999998,
               "heartbeat_epoch": time.time() - 600},
              open(os.path.join(st, "heartbeat-presentation.json"), "w"))
    with open(os.path.join(st, "restart.jsonl"), "w") as f:
        f.write(json.dumps(
            {"action": "restart", "reason": "heartbeat_stale_or_dead",
             "exit_reason": "killed", "new_pid": 999997,
             "epoch": (wd_mod.boot_epoch() or int(time.time())) - 50}) + "\n")
    r = run_wd("check", st, fake, env={"FAKE_MODE": "token"})
    out = json.loads(r.stdout); time.sleep(0.6)
    wake = [e for e in json.loads(run_wd("events", st, fake).stdout)["events"]
            if e.get("wake")]
    check("FI5 boot change restart, old event dedupe, no token replay",
          r.returncode == 10 and out["result"] == "restarted"
          and out["event_id"] == eid and len(wake) == 1
          and wake[0]["event_id"] == eid,
          r.stdout.strip()[:200])
    try: os.killpg(os.getpgid(out["new_pid"]), signal.SIGKILL)
    except Exception: pass


print(f"\n{sum(results)}/{len(results)} PASS")
sys.exit(0 if all(results) else 1)

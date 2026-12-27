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
if mode == "network":
    print(json.dumps({"result": "error_budget", "errors": 8}))
    sys.exit(5)
if mode == "token":
    # wake when token file differs from handled baseline in state
    handled = json.load(open(os.path.join(state_dir, "sentinel-presentation.json")))["baseline"]
    t0 = time.time()
    while time.time() - t0 < 5:
        tok = open(os.path.join(state_dir, "token.txt")).read().strip()
        if tok and f"presentation|{tok}" != handled:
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
          alive_no_wake and payload["key"] == "presentation|222" and pickup < 1.0,
          f"pickup={pickup:.3f}s")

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


print(f"\n{sum(results)}/{len(results)} PASS")
sys.exit(0 if all(results) else 1)

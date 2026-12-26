#!/usr/bin/env python3
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sentinel

def atom(title, head="h1"):
    return f"<feed><id>feed</id><title>feed</title><entry><id>{head}</id><title>{title}</title></entry></feed>"

def fake_seq(titles):
    it = iter(titles)
    def fetch(url, etag):
        try:
            return 200, atom(next(it)), '"e"'
        except StopIteration:
            return 304, "", etag
    return fetch

fails = []
def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        fails.append(name)

# parse
seq, tok = sentinel.parse_status_title("agent-status s1317 l=259 g=242 p=0 t=259 q=255 c=244")
check("parse seq/tokens", seq == 1317 and tok["q"] == "255" and tok["g"] == "242")

with tempfile.TemporaryDirectory() as d:
    # baseline then own-token change -> event; other-token change ignored first
    titles = ["agent-status s1 l=0 g=10 p=0 t=0 q=0 c=0",
              "agent-status s2 l=0 g=0 p=99 t=0 q=0 c=0",
              "agent-status s3 l=0 g=11 p=0 t=0 q=0 c=0"]
    code, out = sentinel.run("gameplay", d, poll_s=0, max_runtime_s=60,
                             fetcher=fake_seq(titles), sleep=lambda s: None)
    check("event only on own nonzero token", code == 0 and out["key"] == "gameplay|11" and out["polls"] == 3)
    # replay same key after restart: baseline persisted, no duplicate event
    code, out = sentinel.run("gameplay", d, poll_s=0, max_runtime_s=0,
                             fetcher=fake_seq([titles[-1]]), sleep=lambda s: None)
    check("no duplicate replay", code == 3 and out["result"] == "no_event_timeout")
    # duplicate sentinel lock
    import fcntl
    lf = open(os.path.join(d, "sentinel-qa.lock"), "a+")
    fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    code, out = sentinel.run("qa", d, poll_s=0, max_runtime_s=0,
                             fetcher=fake_seq([]), sleep=lambda s: None)
    check("duplicate sentinel refused", code == 4)
    lf.close()
    # error budget fail-closed
    def boom(url, etag):
        raise OSError("net down")
    code, out = sentinel.run("content", d, poll_s=0, max_runtime_s=60,
                             fetcher=boom, sleep=lambda s: None)
    check("error budget exit 5", code == 5 and out["errors"] == 8)

with tempfile.TemporaryDirectory() as d:
    def q(tok, seq=1):
        return f"agent-status s{seq} l=0 g=0 p=0 t=0 q={tok} c=0"
    # F1: token re-issued after zero wakes again (259 -> 0 -> 259)
    code, out = sentinel.run("qa", d, poll_s=0, max_runtime_s=60,
                             fetcher=fake_seq([q(0, 1), q(259, 2)]),
                             sleep=lambda s: None)
    check("token event first issue", code == 0 and out["key"] == "qa|259")
    code, out = sentinel.run("qa", d, poll_s=0, max_runtime_s=0,
                             fetcher=fake_seq([q(0, 3)]), sleep=lambda s: None)
    check("token zero is not an event", code == 3)
    code, out = sentinel.run("qa", d, poll_s=0, max_runtime_s=60,
                             fetcher=fake_seq([q(259, 4)]), sleep=lambda s: None)
    check("token reuse after zero wakes", code == 0 and out["key"] == "qa|259")
    # replay same token with no intermediate zero/other: no duplicate
    code, out = sentinel.run("qa", d, poll_s=0, max_runtime_s=0,
                             fetcher=fake_seq([q(259, 5)]), sleep=lambda s: None)
    check("replay same token no duplicate", code == 3)
    # F1: token re-issued after another token wakes again (259 -> 255 -> 259)
    code, out = sentinel.run("qa", d, poll_s=0, max_runtime_s=60,
                             fetcher=fake_seq([q(255, 6)]), sleep=lambda s: None)
    check("other token event", code == 0 and out["key"] == "qa|255")
    code, out = sentinel.run("qa", d, poll_s=0, max_runtime_s=60,
                             fetcher=fake_seq([q(259, 7)]), sleep=lambda s: None)
    check("token reuse after other wakes", code == 0 and out["key"] == "qa|259")

with tempfile.TemporaryDirectory() as d:
    # F2: wrong-type state fails closed (exit 5), no spin, no fake event
    for name, bad in [
            ("seen str", {"seen": "qa|259", "etags": {}, "baseline": None}),
            ("etags list", {"seen": [], "etags": [], "baseline": None}),
            ("baseline int", {"seen": [], "etags": {}, "baseline": 259}),
            ("heads str", {"seen": [], "etags": {}, "baseline": None,
                           "heads": "x"})]:
        with open(os.path.join(d, "sentinel-qa.json"), "w") as f:
            json.dump(bad, f)
        code, out = sentinel.run(
            "qa", d, poll_s=0, max_runtime_s=60,
            fetcher=fake_seq(["agent-status s1 l=0 g=0 p=0 t=0 q=259 c=0"]),
            sleep=lambda s: None)
        check(f"wrong-type state exit 5: {name}",
              code == 5 and out["result"] == "error_budget"
              and out["polls"] == 0)
    # F2: failure after a successful snapshot still counts to error budget
    real_save = sentinel.State.save
    def bad_save(self):
        raise OSError("disk full")
    sentinel.State.save = bad_save
    try:
        code, out = sentinel.run(
            "platform", d, poll_s=0, max_runtime_s=60,
            fetcher=fake_seq(["agent-status s1 l=0 g=0 p=0 t=0 q=0 c=0"] * 20),
            sleep=lambda s: None)
    finally:
        sentinel.State.save = real_save
    check("post-snapshot error budget exit 5",
          code == 5 and out["errors"] == 8 and out["polls"] == 8)


# --- Anti-flap fault injection (Issue #259) ---
# Mock feed, rearm after every exit like the real supervisor loop.
class _Clock:
    def __init__(self):
        self.t = 0.0
        self.wall = 1_700_000_000.0
    def mono(self):
        return self.t
    def sleep(self, s):
        self.t += s
        self.wall += s
    def wall_fn(self):
        return self.wall

def _title(seq, p):
    return f"agent-status s{seq} g=0 p={p} t=0 q=0 c=0 l=0"

def _drive(titles, d, clock, max_rearms=8, runtime=200):
    feed = fake_seq(list(titles) + [titles[-1]] * 50)
    wakes = []
    for _ in range(max_rearms):
        code, out = sentinel.run("presentation", d, poll_s=20,
                                 max_runtime_s=runtime, fetcher=feed,
                                 sleep=clock.sleep, clock=clock.mono,
                                 wall=clock.wall_fn)
        wakes.append((code, out.get("key")))
        if code == 3:
            break
    return wakes

def _events(wakes):
    return [k for code, k in wakes if code == 0]

# Observed flap s1637 X -> s1635 0 (replay) -> s1637 X -> s1638 Y:
# duplicate_wake=0, missed_event=0.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(1633, 0), _title(1637, 27537), _title(1635, 0),
                _title(1637, 27537), _title(1637, 27537),
                _title(1638, 27538), _title(1638, 27538)], d, c)
    check("flap replay duplicate=0 missed=0",
          _events(w) == ["presentation|27537", "presentation|27538"])
    st = json.load(open(os.path.join(d, "sentinel-presentation.json")))
    check("flap suppressed_stale counted",
          st["metrics"].get("suppressed_stale", 0) >= 1)

# A-B-A advancing seq is a re-assign (token identity includes seq): wakes.
# A-B-A replaying the emit seq is suppressed.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111), _title(12, 222),
                _title(13, 111), _title(14, 333)], d, c)
    check("aba advancing seq reassign wakes",
          _events(w) == ["presentation|111", "presentation|222",
                         "presentation|111", "presentation|333"])
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111), _title(12, 222),
                _title(11, 111), _title(13, 333)], d, c)
    check("aba replay seq suppressed new wakes",
          _events(w) == ["presentation|111", "presentation|222",
                         "presentation|333"])

# Equal seq, different token must wake the new event.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111), _title(11, 222),
                _title(11, 222)], d, c)
    check("equal seq different token wakes",
          _events(w) == ["presentation|111", "presentation|222"])

# Legitimate seq reset: new token persisting at regressed seq wakes and
# re-bases max_seq; a one-poll regressed blip does not.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(1643, 0), _title(1644, 27544), _title(10, 777),
                _title(10, 777), _title(11, 888), _title(11, 888)], d, c)
    check("seq reset new token wakes not blocked forever",
          _events(w) == ["presentation|27544", "presentation|777",
                         "presentation|888"])
    st = json.load(open(os.path.join(d, "sentinel-presentation.json")))
    check("seq reset counted", st["metrics"].get("seq_resets", 0) == 1)
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(1643, 0), _title(1644, 27544), _title(10, 777),
                _title(1645, 27544), _title(1646, 27545)], d, c)
    check("one-poll regressed blip no wake",
          _events(w) == ["presentation|27544", "presentation|27545"])

# Token reuse inside 600s with advancing seq wakes (no blind suppress);
# explicit rearm marker forces wake even at replay seq.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111), _title(12, 0),
                _title(13, 111)], d, c)
    check("token reuse within 600s advancing seq wakes",
          _events(w) == ["presentation|111", "presentation|111"])
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111), _title(12, 222)], d, c,
               max_rearms=2)
    with open(os.path.join(d, "sentinel-presentation.rearm"), "w") as f:
        f.write("presentation|111")
    w += _drive([_title(11, 111), _title(11, 111)], d, c)
    check("explicit rearm marker wakes replay seq",
          _events(w) == ["presentation|111", "presentation|222",
                         "presentation|111"])

# Restart: persisted state suppresses flap replay, new token still wakes.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w1 = _drive([_title(1633, 0), _title(1637, 27537)], d, c, max_rearms=1)
    w2 = _drive([_title(1635, 0), _title(1637, 27537),
                 _title(1638, 27538)], d, c)
    check("restart state persists flap suppressed",
          _events(w1) == ["presentation|27537"]
          and _events(w2) == ["presentation|27538"])

# State loss: pre-existing token becomes baseline (documented), next new
# token wakes; hook/STATUS rescue covers the waiting token.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(1637, 27537), _title(1638, 27538)], d, c)
    check("state loss baseline then new wakes",
          _events(w) == ["presentation|27538"])

# Corrupt state: exit 5 fail-closed, trace file written, no fake event,
# repeated rearm keeps surfacing exit 5 (supervisor must BLOCK, not loop).
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    with open(os.path.join(d, "sentinel-presentation.json"), "w") as f:
        f.write('{"seen": "bad"}')
    codes = []
    for _ in range(2):
        code, out = sentinel.run("presentation", d, poll_s=20,
                                 max_runtime_s=200,
                                 fetcher=fake_seq([_title(1, 999)]),
                                 sleep=c.sleep, clock=c.mono,
                                 wall=c.wall_fn)
        codes.append(code)
    trace = json.load(open(os.path.join(
        d, "sentinel-presentation.error.json")))
    check("corrupt state exit5 trace no fake event",
          codes == [5, 5] and trace["result"] == "invalid_state"
          and "do not restart-loop" in trace["action"])

# Sentinel death (network down): exit 5 after error budget; independent
# hook-style snapshot rescues by seeing the token.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    def _boom(url, etag):
        raise OSError("mock network down")
    code, out = sentinel.run("presentation", d, poll_s=20,
                             max_runtime_s=100000, fetcher=_boom,
                             sleep=c.sleep, clock=c.mono, wall=c.wall_fn)
    st = sentinel.State(os.path.join(d, "hook-state.json"))
    key, _detail = sentinel.snapshot(
        "presentation", st, fake_seq([_title(1637, 27537)]))
    check("sentinel death exit5 hook rescue",
          code == 5 and out["errors"] == 8 and key == "presentation|27537")

# Timeout restart is silent (exit 3, no event) and rearm then wakes on
# the next new token; pickup latency: event on first poll seeing token.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    code, out = sentinel.run("presentation", d, poll_s=20, max_runtime_s=40,
                             fetcher=fake_seq([_title(10, 0)] * 10),
                             sleep=c.sleep, clock=c.mono, wall=c.wall_fn)
    w = _drive([_title(11, 999)], d, c, max_rearms=1)
    check("timeout exit3 silent rearm wakes new token",
          code == 3 and _events(w) == ["presentation|999"])

# Clock skew backwards must not extend lead suppress window.
with tempfile.TemporaryDirectory() as d:
    st = sentinel.State(os.path.join(d, "sentinel-lead.json"))
    st.data["recent_events"] = {"lead|x": {"at": 2000.0, "seq": None}}
    check("clock skew backwards wakes not suppress",
          sentinel._is_replay(st, "lead|x", None, lambda: 1000.0) is False
          and sentinel._is_replay(st, "lead|x", None, lambda: 2100.0) is True)


# QA FAIL 8101796975 regressions:
# (1) pending_reset needs two truly consecutive polls: interleaving stale
# recent poll breaks it, so 777 stale -> 111 stale -> 777 stale no wake.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(1642, 0), _title(1643, 111), _title(1644, 27544),
                _title(10, 777), _title(9, 111), _title(10, 777),
                _title(1645, 27545)], d, c)
    check("pending reset interleaving stale no wake",
          _events(w) == ["presentation|111", "presentation|27544",
                         "presentation|27545"])

# (2) Empty/missing token title is no event, baseline/seen untouched.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    missing = "agent-status s12 g=0 t=0 q=0 c=0 l=0"
    w = _drive([_title(10, 0), _title(11, 111), missing,
                _title(13, 111), _title(14, 222)], d, c)
    st = json.load(open(os.path.join(d, "sentinel-presentation.json")))
    check("empty token no wake baseline kept",
          _events(w) == ["presentation|111", "presentation|222"]
          and st["baseline"] == "presentation|222")

# (3) Rearm marker consumed on a non-replay wake; later replay of the
# same key must not force a second wake.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111), _title(12, 222)], d, c,
               max_rearms=2)
    with open(os.path.join(d, "sentinel-presentation.rearm"), "w") as f:
        f.write("presentation|111")
    w += _drive([_title(13, 111), _title(14, 222), _title(13, 111),
                 _title(15, 333)], d, c)
    check("rearm consumed on non-replay wake no second force",
          _events(w) == ["presentation|111", "presentation|222",
                         "presentation|111", "presentation|222",
                         "presentation|333"]
          and not os.path.exists(
              os.path.join(d, "sentinel-presentation.rearm")))

# (4) Corrupt-state validation: bad metrics/pending/max_seq/recent seq
# fail closed exit 5 with invalid_state trace, never error-budget spin.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    for name, bad in [
            ("metrics str", {"metrics": {"suppressed_stale": "x"}}),
            ("pending count bool",
             {"pending_reset": {"key": "presentation|7", "seq": 1,
                                "count": True}}),
            ("pending count negative",
             {"pending_reset": {"key": "presentation|7", "seq": 1,
                                "count": -1}}),
            ("max_seq negative", {"max_seq": -1}),
            ("recent seq negative",
             {"recent_events": {"presentation|7": {"at": 1.0,
                                                   "seq": -1}}})]:
        with open(os.path.join(d, "sentinel-presentation.json"), "w") as f:
            json.dump(bad, f)
        code, out = sentinel.run(
            "presentation", d, poll_s=20, max_runtime_s=200,
            fetcher=fake_seq([_title(1, 999)]),
            sleep=c.sleep, clock=c.mono, wall=c.wall_fn)
        trace = json.load(open(os.path.join(
            d, "sentinel-presentation.error.json")))
        check(f"corrupt validation exit5 trace: {name}",
              code == 5 and out.get("error_kind") == "invalid_state"
              and trace["result"] == "invalid_state")

print("ANTI-FLAP FAILURES", fails)
sys.exit(1 if fails else 0)

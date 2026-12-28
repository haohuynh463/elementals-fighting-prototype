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

# QA FAIL 8102208986 regression + contract table (8 cases):
# 1 missing token: no wake, marker kept. 2 empty token (p=): same.
# 3 rearm at baseline, real sighting: wake once. 4 rearm consume:
# marker gone after wake, replay no second force (also case (3) above).
# 5 token reuse advancing seq: wake. 6 equal-seq other token: wake.
# 7 seq reset two polls: wake. 8 corrupt state: exit 5 + trace.
# Cases 5-8 are covered by the named checks above; 1-4 pinned here.
for _name, _bad in [
        ("missing token rearm baseline no wake marker kept",
         "agent-status s12 g=0 t=0 q=0 c=0 l=0"),
        ("empty token rearm baseline no wake marker kept",
         "agent-status s12 g=0 p= t=0 q=0 c=0 l=0")]:
    with tempfile.TemporaryDirectory() as d:
        c = _Clock()
        w = _drive([_title(10, 0), _title(11, 111)], d, c, max_rearms=1)
        with open(os.path.join(d, "sentinel-presentation.rearm"), "w") as f:
            f.write("presentation|111")
        w_bad = _drive([_bad], d, c)
        marker_kept = os.path.exists(
            os.path.join(d, "sentinel-presentation.rearm"))
        w_real = _drive([_title(13, 111)], d, c)
        check(_name,
              _events(w) == ["presentation|111"]
              and _events(w_bad) == [] and marker_kept
              and _events(w_real) == ["presentation|111"]
              and not os.path.exists(
                  os.path.join(d, "sentinel-presentation.rearm")))

# Rearm at baseline with a real sighting wakes exactly once; the next
# identical sighting is a plain baseline poll (no second wake).
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111)], d, c, max_rearms=1)
    with open(os.path.join(d, "sentinel-presentation.rearm"), "w") as f:
        f.write("presentation|111")
    w += _drive([_title(12, 111), _title(13, 111)], d, c)
    check("rearm baseline real sighting wakes once",
          _events(w) == ["presentation|111", "presentation|111"])


# Missing/empty token must not advance max_seq: it carries no token
# information, so a later valid token at a lower seq (Atom flap/replay
# ordering) is not stale and must wake on first sighting, without
# needing the two-poll seq-reset path (seq_resets stays 0). A valid
# token at an advancing seq after a missing title also wakes. Replay
# of an already-emitted token after a missing title stays suppressed.
for _name, _bad in [
        ("missing token high seq then valid lower seq wakes",
         "agent-status s20 g=0 t=0 q=0 c=0 l=0"),
        ("empty token high seq then valid lower seq wakes",
         "agent-status s20 g=0 p= t=0 q=0 c=0 l=0")]:
    with tempfile.TemporaryDirectory() as d:
        c = _Clock()
        w = _drive([_title(10, 0), _bad, _title(15, 111)], d, c)
        st = json.load(open(os.path.join(d, "sentinel-presentation.json")))
        check(_name,
              _events(w) == ["presentation|111"]
              and st["metrics"].get("seq_resets", 0) == 0
              and st.get("max_seq") == 15)
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0),
                "agent-status s12 g=0 t=0 q=0 c=0 l=0",
                _title(13, 111)], d, c)
    check("valid advancing seq after missing token wakes",
          _events(w) == ["presentation|111"])
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111), _title(12, 222),
                "agent-status s20 g=0 t=0 q=0 c=0 l=0",
                _title(11, 111), _title(13, 333)], d, c)
    check("missing token then emitted replay still suppressed",
          _events(w) == ["presentation|111", "presentation|222",
                         "presentation|333"])


# --- Token-history anti-flap (Issue #259, 2026-12-28) ---
# Root cause measured live: emitted-token history was pruned after
# 600s and seen was pruned on every transition, so a flap replay of
# an older token (seq regressed) looked never-emitted and the
# two-poll seq-reset guard re-woke it. History now persists 3600s /
# 64 entries across restart and transitions.

# A -> B after >600s -> A replaying its emit seq (regressed): no wake,
# counted suppressed_replay, no false seq reset. Each _drive is a
# fresh process reading persisted state (restart mid-flap included).
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111)], d, c, max_rearms=1)
    c.wall += 700
    w += _drive([_title(12, 222)], d, c, max_rearms=1)
    c.wall += 700
    w += _drive([_title(11, 111), _title(11, 111), _title(13, 333)], d, c)
    st = json.load(open(os.path.join(d, "sentinel-presentation.json")))
    check("aba after 600s seq regress no wake suppressed_replay",
          _events(w) == ["presentation|111", "presentation|222",
                         "presentation|333"]
          and st["metrics"].get("suppressed_replay", 0) >= 1
          and st["metrics"].get("seq_resets", 0) == 0)

# Observed p=27741 pattern: 27740 emitted, 27741 emitted 12 min
# later, Atom flaps back to 27740 at regressed seq, then 27741 at
# advancing seq. Neither flap sighting wakes; next new token does.
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(2029, 0), _title(2030, 27740)], d, c, max_rearms=1)
    c.wall += 720
    w += _drive([_title(2034, 27741)], d, c, max_rearms=1)
    w += _drive([_title(2030, 27740), _title(2030, 27740),
                 _title(2035, 27741), _title(2036, 27742)], d, c)
    st = json.load(open(os.path.join(d, "sentinel-presentation.json")))
    check("p27741 flap pattern duplicate=0 missed=0",
          _events(w) == ["presentation|27740", "presentation|27741",
                         "presentation|27742"]
          and st["metrics"].get("suppressed_replay", 0) >= 1
          and st["metrics"].get("seq_resets", 0) == 0)

# Genuine re-issue after >600s with advancing seq still wakes
# (identity is token+emit seq, history never blocks a re-assign).
with tempfile.TemporaryDirectory() as d:
    c = _Clock()
    w = _drive([_title(10, 0), _title(11, 111)], d, c, max_rearms=1)
    c.wall += 700
    w += _drive([_title(12, 222)], d, c, max_rearms=1)
    c.wall += 700
    w += _drive([_title(13, 111)], d, c, max_rearms=1)
    check("reissue advancing seq after 600s wakes",
          _events(w) == ["presentation|111", "presentation|222",
                         "presentation|111"])

# History bounds: age prune at HISTORY_S, count cap HISTORY_MAX
# newest kept, future entries (clock skew) retained.
with tempfile.TemporaryDirectory() as d:
    st = sentinel.State(os.path.join(d, "sentinel-presentation.json"))
    st.data["recent_events"] = {
        f"presentation|{i}": {"at": 10000.0 + i, "seq": i}
        for i in range(100)}
    st.data["recent_events"]["presentation|old"] = {
        "at": 10000.0 - sentinel.HISTORY_S - 1, "seq": 1}
    st.data["recent_events"]["presentation|future"] = {
        "at": 99999.0, "seq": 2}
    hist = sentinel._prune_history(st, lambda: 10099.0)
    check("history age+count bounded future kept",
          len(hist) == sentinel.HISTORY_MAX
          and "presentation|old" not in hist
          and "presentation|future" in hist
          and "presentation|99" in hist
          and "presentation|0" not in hist)

# Lead (no seq) suppression follows the history window, not 600s.
with tempfile.TemporaryDirectory() as d:
    st = sentinel.State(os.path.join(d, "sentinel-lead.json"))
    st.data["recent_events"] = {"lead|x": {"at": 2000.0, "seq": None}}
    check("lead replay suppressed at 1800s not after history",
          sentinel._is_replay(st, "lead|x", None, lambda: 3800.0) is True
          and sentinel._is_replay(
              st, "lead|x", None,
              lambda: 2000.0 + sentinel.HISTORY_S + 1) is False)

# Flex token f + exact Atom allowlist (Issue #259 B/C fault-injection)
seq, tok = sentinel.parse_status_title("agent-status s9 f=77 c=55 t=0")
check("flex token f parsed, content c unchanged", tok.get("f") == "77" and tok.get("c") == "55")
check("flex role token/hook", sentinel.ROLE_TOKEN["flex"] == "f" and sentinel.HOOK_NAME["flex"] == "elementals-flex-signal")
check("exact atom allow", sentinel.is_allowed_atom_url("flex", sentinel.BASE + "/agent-status.atom"))
check("atom query deny", not sentinel.is_allowed_atom_url("flex", sentinel.BASE + "/agent-status.atom?x=1"))
check("atom userinfo deny", not sentinel.is_allowed_atom_url("flex", "https://u@github.com/haohuynh463/elementals-fighting-prototype/commits/agent-status.atom"))
check("atom other role bell deny for flex", not sentinel.is_allowed_atom_url("flex", sentinel.BASE + "/agent-events-content.atom"))


# --- Self-supervision fault injection (Issue #315 kill-9/restart gap) ---
import signal, time as _time
def _child_cmd(d, body):
    script = os.path.join(d, "fake_child.py")
    with open(script, "w") as f:
        f.write(body)
    return [sys.executable, script]

# kill -9 child -> bounded restart, measured gap, then event surfaces once
with tempfile.TemporaryDirectory() as d:
    counter = os.path.join(d, "count")
    cmd = _child_cmd(d, f"""
import json, os, signal
n = int(open({counter!r}).read()) if os.path.exists({counter!r}) else 0
open({counter!r}, "w").write(str(n + 1))
if n == 0:
    os.kill(os.getpid(), signal.SIGKILL)
print(json.dumps({{"result": "event", "key": "flex|1"}}))
""")
    t0 = _time.time()
    code, out = sentinel.supervise_self(
        "flex", d, child_cmd=cmd, backoff_base_s=0.05, heartbeat_s=0.01)
    elapsed = _time.time() - t0
    trace = [json.loads(x) for x in open(
        sentinel.supervisor_paths(d, "flex")["trace"])]
    restarted = [t for t in trace if t["action"] == "restarted"]
    check("kill9 child restarted bounded gap event once",
          code == 0 and out["key"] == "flex|1"
          and out["restart_count"] == 1 and elapsed < 5
          and len(restarted) == 1
          and restarted[0]["gap_seconds"] is not None
          and restarted[0]["gap_seconds"] < 2
          and any(t["action"] == "exited" and t["exit_code"] == -9
                  for t in trace))
    hb = sentinel.assess_supervisor_heartbeat(d, "flex")
    check("supervisor heartbeat live after restart",
          hb["state"] == "live" and hb["restart_count"] == 1)

# crash loop: repeated kill -9 -> fail closed exit 5 + BLOCKED trace, no loop
with tempfile.TemporaryDirectory() as d:
    cmd = _child_cmd(d, "import os, signal; os.kill(os.getpid(), signal.SIGKILL)\n")
    code, out = sentinel.supervise_self(
        "flex", d, child_cmd=cmd, backoff_base_s=0.01,
        crash_loop_max=3, heartbeat_s=0.01)
    err = json.load(open(sentinel.supervisor_paths(d, "flex")["error"]))
    check("crash loop fail closed blocked trace",
          code == 5 and out["reason"] == "crash_loop"
          and err["result"] == "BLOCKED_SYSTEM"
          and err["abnormal_exits"] == 3)

# duplicate supervisor refused, no spawn
with tempfile.TemporaryDirectory() as d:
    import fcntl as _fcntl
    lf = open(sentinel.supervisor_paths(d, "flex")["lock"], "a+")
    _fcntl.flock(lf, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
    marker = os.path.join(d, "spawned")
    cmd = _child_cmd(d, f"open({marker!r}, 'w').write('x')\n")
    code, out = sentinel.supervise_self("flex", d, child_cmd=cmd)
    check("duplicate supervisor refused no spawn",
          code == 4 and out["result"] == "duplicate_supervisor"
          and not os.path.exists(marker))
    lf.close()

# stale / missing / corrupt supervisor heartbeat assess
with tempfile.TemporaryDirectory() as d:
    check("heartbeat missing explicit",
          sentinel.assess_supervisor_heartbeat(d, "flex")["state"] == "missing")
    path = sentinel.supervisor_paths(d, "flex")["heartbeat"]
    with open(path, "w") as f:
        json.dump({"supervisor_pid": 1, "child_pid": 2,
                   "heartbeat_epoch": 1000.0, "restart_count": 7}, f)
    stale = sentinel.assess_supervisor_heartbeat(d, "flex", now=1000.0 + 720)
    check("heartbeat stale 720s explicit not healthy",
          stale["state"] == "stale" and stale["heartbeat_age_s"] == 720.0)
    with open(path, "w") as f:
        f.write("not json")
    check("heartbeat corrupt explicit",
          sentinel.assess_supervisor_heartbeat(d, "flex")["state"] == "corrupt")

# rc3 clean timeout restarts 0-backoff; invalid_state rc5 never restarts
with tempfile.TemporaryDirectory() as d:
    counter = os.path.join(d, "count")
    cmd = _child_cmd(d, f"""
import json, os
n = int(open({counter!r}).read()) if os.path.exists({counter!r}) else 0
open({counter!r}, "w").write(str(n + 1))
if n == 0:
    print(json.dumps({{"result": "no_event_timeout"}})); raise SystemExit(3)
print(json.dumps({{"result": "event", "key": "flex|2"}}))
""")
    code, out = sentinel.supervise_self(
        "flex", d, child_cmd=cmd, backoff_base_s=30, heartbeat_s=0.01)
    check("rc3 timeout autorestart no backoff",
          code == 0 and out["restart_count"] == 1)
with tempfile.TemporaryDirectory() as d:
    counter = os.path.join(d, "count")
    cmd = _child_cmd(d, f"""
import json, os
n = int(open({counter!r}).read()) if os.path.exists({counter!r}) else 0
open({counter!r}, "w").write(str(n + 1))
print(json.dumps({{"result": "error_budget", "error_kind": "invalid_state"}}))
raise SystemExit(5)
""")
    code, out = sentinel.supervise_self(
        "flex", d, child_cmd=cmd, backoff_base_s=0.01, heartbeat_s=0.01)
    check("invalid_state blocked no restart",
          code == 5 and out["reason"] == "invalid_state"
          and open(counter).read() == "1")


print("ANTI-FLAP FAILURES", fails)
sys.exit(1 if fails else 0)

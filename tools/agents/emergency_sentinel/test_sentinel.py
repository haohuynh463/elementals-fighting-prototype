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

print("FAILURES", fails)
sys.exit(1 if fails else 0)

#!/usr/bin/env python3
import os, sys, tempfile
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

print("FAILURES", fails)
sys.exit(1 if fails else 0)

#!/usr/bin/env python3
"""Emergency sentinel: block in a plain program, wake the model only on event.

One long agent turn runs this via exec. Polling costs 0 model tokens: stdout
stays empty until exit, and exit prints exactly one small JSON line.
Worker roles watch their own token in the agent-status Atom title
(l/g/p/t/q/c); lead watches every agent-events-<role> Atom head.
Exit codes: 0 event, 3 max-runtime no event, 4 duplicate sentinel, 5 errors.
"""
import argparse, fcntl, hashlib, json, os, re, sys, time
import urllib.error, urllib.request
from datetime import datetime, timezone, timedelta

VN = timezone(timedelta(hours=7))
BASE = "https://github.com/haohuynh463/elementals-fighting-prototype/commits"
ROLE_TOKEN = {"lead": "l", "gameplay": "g", "presentation": "p",
              "platform": "t", "qa": "q", "content": "c"}
WORKERS = ["gameplay", "presentation", "platform", "qa", "content"]

def now_iso():
    return datetime.now(VN).isoformat(timespec="seconds")

def parse_status_title(title):
    seq = re.search(r"\bs(\d+)\b", title or "")
    tokens = dict(re.findall(r"\b([lgptqc])=([^\s]+)", title or ""))
    return (int(seq.group(1)) if seq else None), tokens

def atom_head(body):
    ids = re.findall(r"<id>([^<]+)</id>", body or "")
    titles = re.findall(r"<title>([^<]*)</title>", body or "")
    return (ids[1] if len(ids) > 1 else ""), (titles[1].strip() if len(titles) > 1 else "")

class InvalidState(ValueError):
    pass

def _validate_state(data):
    """Fail closed on wrong-type persisted state instead of busy-spinning."""
    if not isinstance(data, dict):
        raise InvalidState("state is not an object")
    seen = data.get("seen", [])
    if not isinstance(seen, list) or not all(isinstance(k, str) for k in seen):
        raise InvalidState("seen must be list[str]")
    etags = data.get("etags", {})
    if not isinstance(etags, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in etags.items()):
        raise InvalidState("etags must be dict[str, str]")
    baseline = data.get("baseline")
    if baseline is not None and not isinstance(baseline, str):
        raise InvalidState("baseline must be str or null")
    if not isinstance(data.get("metrics", {}), dict):
        raise InvalidState("metrics must be an object")
    heads = data.get("heads", {})
    if not isinstance(heads, dict) or not all(
            isinstance(k, str) and isinstance(v, list) and len(v) == 2
            and all(isinstance(x, str) for x in v)
            for k, v in heads.items()):
        raise InvalidState("heads must be dict[str, [str, str]]")
    if not isinstance(data.get("status_title", ""), str):
        raise InvalidState("status_title must be str")

class State:
    def __init__(self, path):
        self.path = path
        self.data = {"seen": [], "etags": {}, "baseline": None, "metrics": {}}
        if os.path.exists(path):
            with open(path) as f:
                loaded = json.load(f)
            _validate_state(loaded)
            self.data.update(loaded)
    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.data, f)
        os.replace(tmp, self.path)
    def seen(self, key):
        return key in self.data["seen"]
    def mark(self, key):
        self.data["seen"] = (self.data["seen"] + [key])[-200:]
    def prune_role(self, role, keep=None):
        # A token leaving its value ends that generation: drop the role's
        # seen entries so a later re-issue of the same token wakes again.
        prefix = role + "|"
        self.data["seen"] = [k for k in self.data["seen"]
                             if not k.startswith(prefix) or k == keep]

def fetch(url, etag):
    req = urllib.request.Request(url, headers={
        "User-Agent": "elementals-emergency-sentinel/1.0",
        **({"If-None-Match": etag} if etag else {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace"), r.headers.get("ETag")
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, "", etag
        raise

def snapshot(role, state, fetcher=fetch):
    """Return (relevant_key, detail) or (None, detail) for current heads."""
    if role == "lead":
        parts, detail = [], {}
        for w in WORKERS:
            url = f"{BASE}/agent-events-{w}.atom"
            code, body, etag = fetcher(url, state.data["etags"].get(url))
            if etag:
                state.data["etags"][url] = etag
            if code == 200:
                head, title = atom_head(body)
                state.data.setdefault("heads", {})[w] = [head, title]
            head, title = state.data.get("heads", {}).get(w, ["", ""])
            parts.append(f"{w}:{head}")
            detail[w] = title
        return "lead|" + "|".join(parts), detail
    url = f"{BASE}/agent-status.atom"
    code, body, etag = fetcher(url, state.data["etags"].get(url))
    if etag:
        state.data["etags"][url] = etag
    if code == 200:
        _, title = atom_head(body)
        state.data["status_title"] = title
    title = state.data.get("status_title", "")
    seq, tokens = parse_status_title(title)
    token = tokens.get(ROLE_TOKEN[role], "")
    return f"{role}|{token}", {"seq": seq, "token": token, "title": title}

def run(role, state_dir, poll_s=20, max_runtime_s=1500, fetcher=fetch,
        sleep=time.sleep, clock=time.monotonic):
    os.makedirs(state_dir, exist_ok=True)
    lock_f = open(os.path.join(state_dir, f"sentinel-{role}.lock"), "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 4, {"result": "duplicate_sentinel", "role": role, "at": now_iso()}
    try:
        state = State(os.path.join(state_dir, f"sentinel-{role}.json"))
    except Exception as e:  # wrong-type/corrupt state: fail closed, no spin
        return 5, {"result": "error_budget", "role": role, "errors": 8,
                   "error": f"invalid state: {e!r}"[:200], "polls": 0,
                   "at": now_iso()}
    started, polls, errors, backoff = clock(), 0, 0, poll_s
    baseline = state.data.get("baseline")
    while True:
        try:
            key, detail = snapshot(role, state, fetcher)
            polls += 1
            if baseline is None:
                baseline = key
                state.data["baseline"] = key
                state.mark(key)
                state.save()
            elif key != baseline and key.rsplit("|", 1)[-1] == "0":
                # Token left its value (zeroed); not our event, and the
                # seen entry goes too so a re-issued token wakes again.
                state.prune_role(role)
                baseline = key
                state.data["baseline"] = key
                state.save()
            elif key != baseline:
                # Transition to a different value is a new generation,
                # even if this token was seen before an intermediate
                # zero/other value (or in a legacy state file). Replay
                # suppression is key == baseline, handled below.
                state.prune_role(role)
                state.mark(key)
                state.data["baseline"] = key
                state.data["metrics"] = {"polls": polls, "last_event_at": now_iso()}
                state.save()
                return 0, {"result": "event", "role": role, "key": key,
                           "detail": detail, "polls": polls,
                           "waited_s": round(clock() - started, 1), "at": now_iso()}
            else:
                state.save()
            # Only a fully processed poll resets the error budget; a
            # failure after snapshot must keep counting toward exit 5.
            errors = 0
            backoff = poll_s
        except Exception as e:  # network/429: backoff, never spin, never fake event
            errors += 1
            if errors >= 8:
                return 5, {"result": "error_budget", "role": role, "errors": errors,
                           "error": repr(e)[:200], "polls": polls, "at": now_iso()}
            sleep(min(backoff, 300))
            backoff = min(backoff * 2, 300)
            continue
        if clock() - started >= max_runtime_s:
            return 3, {"result": "no_event_timeout", "role": role, "polls": polls,
                       "waited_s": round(clock() - started, 1), "at": now_iso()}
        sleep(poll_s)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True, choices=sorted(ROLE_TOKEN))
    ap.add_argument("--state-dir", default=os.path.join(
        os.path.expanduser("~"), ".elementals-sentinel"))
    ap.add_argument("--poll-seconds", type=int, default=20)
    ap.add_argument("--max-runtime-seconds", type=int, default=1500)
    a = ap.parse_args()
    if not (15 <= a.poll_seconds <= 30):
        ap.error("--poll-seconds must be 15..30")
    code, payload = run(a.role, a.state_dir, a.poll_seconds, a.max_runtime_seconds)
    print(json.dumps(payload, ensure_ascii=False))
    return code

if __name__ == "__main__":
    sys.exit(main())

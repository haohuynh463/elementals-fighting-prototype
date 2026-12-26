#!/usr/bin/env python3
"""Adapter payload-path lifecycle/trace gate (Issue #141 A5). Fail-closed."""
from __future__ import annotations
import re
ROLES={"lead","gameplay","presentation","content","qa","platform"}
KINDS={"claim","heartbeat","done","verdict"}
HEAD_RE=re.compile(r"^[0-9a-f]{40}$")
class Gate:
    def __init__(self): self.seen=set(); self.completed=set()
    def process(self,p:dict)->dict:
        e=[]
        for f in ("event_id","role","kind","comment_id","timestamp"):
            if not p.get(f): e.append(f"missing_{f}")
        if p.get("role") not in ROLES: e.append("role_invalid")
        if p.get("kind") not in KINDS: e.append("kind_invalid")
        if p.get("head") and not HEAD_RE.match(str(p["head"])): e.append("head_invalid")
        if p.get("kind") in ("claim","heartbeat","done"):
            if not p.get("target_files"): e.append("target_files_missing")
            if not p.get("ttl_deadline"): e.append("ttl_deadline_missing")
            if not str(p.get("progress","")).strip() or len(str(p.get("progress","")).split())<3: e.append("progress_empty")
        if p.get("kind")=="done":
            for f in ("acceptance_map","duplicate_attempts","card_count_routine"):
                if p.get(f) is None: e.append(f"done_missing_{f}")
        if p.get("kind")=="verdict" and p.get("exact_head")!=p.get("head"): e.append("verdict_exact_head_mismatch")
        key=(p.get("event_id"),p.get("comment_id"),p.get("head"),p.get("kind"))
        if key in self.seen: e.append("duplicate_existing")
        trace={"role":p.get("role"),"event_id":p.get("event_id"),"head":p.get("head"),"comment_id":p.get("comment_id"),"timestamp":p.get("timestamp"),"segment":p.get("kind"),"gate":"reject" if e else "pass","errors":e}
        if e: return {"ok":False,"errors":e,"trace":trace,"renew":False,"complete":False}
        self.seen.add(key)
        complete=p["kind"] in ("done","verdict") and p["event_id"] not in self.completed
        if complete: self.completed.add(p["event_id"])
        return {"ok":True,"errors":[],"trace":trace,"renew":p["kind"] in ("claim","heartbeat"),"complete":complete}

"""Heartbeat bypass enforcement gate (Issue #141). Pure, fail-closed."""
def validate_heartbeat(h, event_id, role, bell_shas):
    if not isinstance(h,dict): return {"valid":False,"reason":"not_dict","reset":False}
    if h.get("event_id")!=event_id: return {"valid":False,"reason":"wrong_event","reset":False}
    if h.get("role")!=role: return {"valid":False,"reason":"wrong_role","reset":False}
    p=h.get("progress")
    if not isinstance(p,str) or len(p.split())<3: return {"valid":False,"reason":"empty_progress","reset":False}
    if not h.get("bell_sha") or h["bell_sha"] not in (bell_shas or set()):
        return {"valid":False,"reason":"no_bell","reset":False,"ping_within_s":120}
    if h.get("replay"): return {"valid":False,"reason":"replay","reset":False}
    return {"valid":True,"reason":"ok","reset":True}

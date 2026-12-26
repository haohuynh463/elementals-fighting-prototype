"""Heartbeat bypass enforcement gate (Issue #141). Pure, fail-closed."""
ROLES={"lead","gameplay","presentation","platform","qa","content"}
def validate_heartbeat(h, event_id, role, bell_shas, seen_fingerprints=None, now=None):
    def bad(reason): return {"valid":False,"reason":reason,"reset":False,"ping_within_s":120}
    if not isinstance(h,dict): return bad("not_dict")
    if not isinstance(event_id,str) or not event_id.strip(): return bad("invalid_event")
    if not isinstance(role,str) or role not in ROLES: return bad("invalid_role")
    if h.get("event_id")!=event_id or not isinstance(h.get("event_id"),str): return bad("wrong_event")
    if h.get("role")!=role or not isinstance(h.get("role"),str): return bad("wrong_role")
    p=h.get("progress")
    if not isinstance(p,str) or len(p.split())<3 or len(set(p.split()))<2: return bad("empty_progress")
    bell=h.get("bell_sha")
    if not isinstance(bell,str) or not bell.strip(): return bad("no_bell")
    if isinstance(bell_shas,(str,bytes)) or not isinstance(bell_shas,(set,list,tuple)): return bad("invalid_bell_set")
    if any(not isinstance(x,str) or not x.strip() for x in bell_shas): return bad("invalid_bell_set")
    if bell not in set(bell_shas): return bad("no_bell")
    ts=h.get("timestamp"); ttl=h.get("ttl_deadline")
    if now is not None:
        if isinstance(ts,bool) or not isinstance(ts,(int,float)) or ts>now or now-ts>300: return bad("expired_heartbeat")
    fp=(event_id,role,p,bell)
    if seen_fingerprints is not None and fp in seen_fingerprints: return bad("replay")
    if h.get("replay"): return bad("replay")
    return {"valid":True,"reason":"ok","reset":True,"fingerprint":fp}

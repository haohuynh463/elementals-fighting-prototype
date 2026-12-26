"""Alert enforcement production gate. Pure fail-closed."""
def decide_alert(now, deadline, last_trace, checked_at, seq, current_seq, event_id, seen=None):
    seen=seen or set()
    if checked_at is not None and now-checked_at>180: return {"alert":False,"reason":"stale"}
    if seq is not None and current_seq is not None and seq<current_seq: return {"alert":False,"reason":"superseded"}
    if last_trace and last_trace>=deadline: return {"alert":False,"reason":"trace"}
    if now<deadline: return {"alert":False,"reason":"not_due"}
    key=(event_id,deadline)
    if key in seen: return {"alert":False,"reason":"duplicate"}
    return {"alert":True,"report_to_hao":True,"escalate_every_s":900,"key":key}

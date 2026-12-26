"""Alert enforcement gate v2 fence ack."""
import math
def _num(x): return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)
def decide_alert(now,deadline,last_trace,checked_at,seq,current_seq,event_id,seen=None,generation=2,current_generation=2):
    if not all(_num(v) for v in [now,deadline,last_trace]): return {"alert":False,"reason":"invalid"}
    if not isinstance(event_id,str) or not event_id or any(ord(c)<32 for c in event_id): return {"alert":False,"reason":"invalid"}
    try: event_id.encode('utf-8')
    except: return {"alert":False,"reason":"invalid"}
    if generation!=current_generation: return {"alert":False,"reason":"stale_replay"}
    if checked_at is None or not _num(checked_at) or now-checked_at>180 or checked_at>now+60: return {"alert":False,"reason":"stale"}
    if seq is None or current_seq is None or seq<current_seq: return {"alert":False,"reason":"superseded"}
    if last_trace and last_trace>=deadline-300: return {"alert":False,"reason":"trace"}
    if now<deadline: return {"alert":False,"reason":"not_due"}
    seen=seen if seen is not None else set(); key=(event_id,deadline,generation)
    # escalate every 900
    bucket=int((now-deadline)//900); k=key+(bucket,)
    if k in seen: return {"alert":False,"reason":"duplicate","ack_rearmed":True}
    seen.add(k); return {"alert":True,"report_to_hao":True,"escalate_every_s":900,"ack_rearmed":bucket>0,"key":k}

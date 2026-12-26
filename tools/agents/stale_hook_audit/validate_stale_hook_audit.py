#!/usr/bin/env python3
import argparse,json,re,sys
from datetime import datetime
SHA=re.compile(r"[0-9a-f]{40}\Z")
def classify(payload):
    errors=[]
    if not isinstance(payload,dict): return {"classification":"invalid","errors":["not_object"],"writes":0}
    if set(payload)!={"hook","observed","thresholds"}: errors.append("keys")
    h,o,t=payload.get("hook"),payload.get("observed"),payload.get("thresholds")
    if not all(isinstance(x,dict) for x in (h,o,t)): return {"classification":"invalid","errors":["type"],"writes":0}
    def ts(v):
        if not isinstance(v,str): raise ValueError
        d=datetime.fromisoformat(v)
        if d.tzinfo is None: raise ValueError
        return d.timestamp()
    try:
        polled=ts(h.get("polled_at")); checked=ts(o.get("checked_at"))
        wd=ts(h["watchdog_checked_at"]) if h.get("watchdog_checked_at") else polled
    except Exception: return {"classification":"invalid","errors":["timestamp"],"writes":0}
    for v in (h.get("status_seq"),o.get("status_seq"),o.get("open_prs"),t.get("max_payload_age_s"),t.get("max_seq_lag")):
        if isinstance(v,bool) or not isinstance(v,int) or v<0: errors.append("int")
    for v in (h.get("main_sha"),o.get("main_sha")):
        if not isinstance(v,str) or not SHA.fullmatch(v): errors.append("sha")
    if not isinstance(h.get("reason"),str) or not h["reason"].strip(): errors.append("reason")
    if errors: return {"classification":"invalid","errors":sorted(set(errors)),"writes":0}
    stale=[]
    if checked-polled>t["max_payload_age_s"] or checked-wd>t["max_payload_age_s"]: stale.append("payload_age")
    if polled>checked or wd>checked: stale.append("future_timestamp")
    lag=o["status_seq"]-h["status_seq"]
    if lag>t["max_seq_lag"]: stale.append("seq_lag")
    if lag<0: stale.append("seq_future")
    if h["main_sha"]!=o["main_sha"] and lag!=0: stale.append("main_mismatch")
    if h["main_sha"]!=o["main_sha"] and lag==0: stale.append("inconsistent_main")
    return {"classification":"stale" if stale else "fresh","errors":stale,"writes":0}
def main():
    p=argparse.ArgumentParser(); p.add_argument("--input",required=True); a=p.parse_args()
    try:
        text=open(a.input).read()
        if text.count("[")+text.count("{")>200: raise ValueError("deep")
        payload=json.loads(text,parse_constant=lambda x:(_ for _ in ()).throw(ValueError(x)))
    except Exception as e:
        print(json.dumps({"classification":"invalid","errors":[type(e).__name__],"writes":0})); return 2
    r=classify(payload); print(json.dumps(r)); return 0 if r["classification"]=="fresh" else 2
if __name__=="__main__": sys.exit(main())

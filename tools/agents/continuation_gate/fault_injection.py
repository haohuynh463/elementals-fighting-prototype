"""Continuation/stale fault-injection harness (Issue #141). Local only."""
import math
class Sim:
    def __init__(self):
        self.pings=0; self.fence=1; self.winner=None; self.side_effects=0
        self.last_progress=0; self.last_ping_at=None; self.lease_deadline=900; self.escalated=False; self.done_flag=False; self.last_now=None
    def tick(self,now,progress=False):
        if isinstance(now,bool) or not isinstance(now,(int,float)) or math.isnan(now) or math.isinf(now) or now<0:
            return "invalid"
        if self.done_flag or self.winner: return "fenced"
        if self.last_now is not None and now<self.last_now: return "invalid"
        self.last_now=now
        if progress is True:
            self.last_progress=now; self.pings=0; self.last_ping_at=None
            self.lease_deadline=now+900; return "healthy"
        stale=now-self.last_progress
        if stale<=300: return "healthy"
        if self.last_ping_at is not None and now-self.last_ping_at<300:
            return f"ping{self.pings}" if self.pings else "healthy"
        if self.pings<2:
            self.pings+=1; self.last_ping_at=now; return f"ping{self.pings}"
        self.escalated=True; return "escalate"
    def takeover(self,run,now=None):
        if not isinstance(run,str) or not run.strip(): return False
        if now is None or isinstance(now,bool) or not isinstance(now,(int,float)) or not math.isfinite(now): return False
        if not self.escalated or self.done_flag: return False
        if now<self.lease_deadline: return False
        if self.winner: return False
        self.winner=run; self.fence+=1; self.side_effects+=1; return True
    def heartbeat(self,fields):
        if not isinstance(fields,dict): return False
        p=fields.get("progress")
        return isinstance(p,str) and len(p.split())>=3 and len(set(p.split()))>=2
    def done(self,fields):
        if not isinstance(fields,dict) or not fields: return False
        if not isinstance(fields.get("acceptance_map"),dict) or not fields["acceptance_map"]: return False
        if self.done_flag or self.winner: return False
        if any(not isinstance(k,str) or not k.strip() or not isinstance(v,str) or not v.strip() for k,v in fields["acceptance_map"].items()): return False
        for k in ("duplicate_attempts","card_count_routine"):
            v=fields.get(k)
            if isinstance(v,bool) or not isinstance(v,int) or v<0: return False
        self.done_flag=True; return True

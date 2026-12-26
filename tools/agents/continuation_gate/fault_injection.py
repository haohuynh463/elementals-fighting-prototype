"""Continuation/stale fault-injection harness (Issue #141 A6). Local only."""
class Sim:
    def __init__(self): self.pings=0; self.fence=1; self.winner=None; self.side_effects=0; self.last_progress=0
    def tick(self,now,progress=False):
        if progress: self.last_progress=now; return "healthy"
        stale=now-self.last_progress
        if stale<=300: return "healthy"
        if self.pings<2: self.pings+=1; return f"ping{self.pings}"
        return "escalate"
    def takeover(self,run):
        if self.winner: return False
        self.winner=run; self.fence+=1; self.side_effects+=1; return True
    def heartbeat(self,fields): return bool(fields.get("progress")) and len(fields["progress"].split())>=3
    def done(self,fields): return all(fields.get(k) is not None for k in ("acceptance_map","duplicate_attempts","card_count_routine"))

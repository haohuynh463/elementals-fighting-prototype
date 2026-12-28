"""Continuation/stale fault-injection harness (Issue #141). Local only.

Preflight (emergency 2026-12-26): every public entry point is fail-closed
on wrong-type, bool-as-number, NaN/Inf, huge-int, lone-surrogate, control
characters, unknown fields, deep nesting and path alias/traversal in
target_files. Malformed input returns the invalid/False result; it never
raises and never false-passes.
"""
import math
import unicodedata

_MAX_NOW = 10 ** 15
_MAX_COUNT = 10 ** 6
_MAX_STR = 10000
_HEARTBEAT_FIELDS = {
    "progress", "target_files", "current_step", "evidence",
    "next_step", "next_checkpoint_at", "blocker",
}
_DONE_FIELDS = {"acceptance_map", "duplicate_attempts", "card_count_routine"}


def _clean_str(value, max_len=_MAX_STR):
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        return False
    for ch in value:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF:  # lone surrogate
            return False
        if code < 0x20 and ch not in "\n\t":  # C0 control character
            return False
        if 0x7F <= code <= 0x9F:  # DEL + C1 control characters
            return False
    return True


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, int) and abs(value) > _MAX_NOW:  # huge-int, no float()
        return False
    return math.isfinite(value) and 0 <= value <= _MAX_NOW


def _clean_path(value):
    if not _clean_str(value, 1000):
        return False
    # Paths get no whitespace/control exemption (unlike free-text fields):
    # newline/tab, other Unicode whitespace, C0/C1/DEL and format controls
    # (category Cf, e.g. zero-width/bidi marks) are all invalid in a path.
    if any(ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf")
           for ch in value):
        return False
    # Absolute/alias forms: POSIX root, backslash/UNC, drive-letter
    # (C:/, C:\\, drive-relative C:foo), NTFS ADS / URI scheme colon,
    # home/env aliases and percent-encoded separators/traversal.
    if value.startswith(("/", "\\", "~", "$")) or "\\" in value:
        return False
    if ":" in value or "//" in value:
        return False
    lowered = value.lower()
    if any(token in lowered for token in ("%2e", "%2f", "%5c")):
        return False
    parts = value.split("/")
    return all(part not in ("", ".", "..") for part in parts)


class Sim:
    def __init__(self):
        self.pings=0; self.fence=1; self.winner=None; self.side_effects=0
        self.last_progress=0; self.last_ping_at=None; self.lease_deadline=900; self.escalated=False; self.done_flag=False; self.last_now=None
    def tick(self,now,progress=False):
        if not _finite_number(now) or not isinstance(progress,bool):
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
        if not _clean_str(run,200) or any(ch.isspace() for ch in run): return False
        if not _finite_number(now): return False
        if not self.escalated or self.done_flag: return False
        if now<self.lease_deadline: return False
        if self.winner: return False
        self.winner=run; self.fence+=1; self.side_effects+=1; return True
    def heartbeat(self,fields):
        if not isinstance(fields,dict) or not fields: return False
        if not set(fields) <= _HEARTBEAT_FIELDS: return False  # unknown-field
        for key,value in fields.items():
            if key=="target_files":
                if not isinstance(value,list) or not value or len(value)>100: return False
                if any(not _clean_path(item) for item in value): return False
            elif not _clean_str(value):  # wrong-type/nested/surrogate/control
                return False
        p=fields.get("progress")
        return isinstance(p,str) and len(p.split())>=3 and len(set(p.split()))>=2
    def done(self,fields):
        if not isinstance(fields,dict) or not fields: return False
        if not set(fields) <= _DONE_FIELDS: return False  # unknown-field
        amap=fields.get("acceptance_map")
        if not isinstance(amap,dict) or not amap or len(amap)>100: return False
        if self.done_flag or self.winner: return False
        if any(not _clean_str(k,200) or not _clean_str(v) for k,v in amap.items()): return False
        for k in ("duplicate_attempts","card_count_routine"):
            v=fields.get(k)
            if isinstance(v,bool) or not isinstance(v,int) or v<0 or v>_MAX_COUNT: return False
        self.done_flag=True; return True

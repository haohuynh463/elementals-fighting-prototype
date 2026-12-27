#!/usr/bin/env python3
"""Canonical manifest + bootstrap sync for deployed tools (Issue #141 A4).
Exact-bytes from a local canonical checkout (git clone/pull on main),
verify sha256 before/after, fail-closed, dry-run writes=0."""
from __future__ import annotations
import argparse, hashlib, json, math, os, re, shutil, sys, tempfile
from pathlib import Path
ROLES={"lead","gameplay","presentation","content","qa","platform"}
SHA_RE=re.compile(r"^[0-9a-f]{64}$")
MAIN_SHA_RE=re.compile(r"^[0-9a-f]{40}$")
TOP_FIELDS={"version","main_sha","entries","not_covered"}
ENTRY_FIELDS={"name","version","sha256","source","deployed_target","roles"}
def _clean(v):
    return isinstance(v,str) and bool(v) and all(ord(c)>=0x20 and ord(c)!=0x7f and not 0xd800<=ord(c)<=0xdfff for c in v)
def _preflight(v,depth=0):
    if depth>10: return False
    if isinstance(v,dict): return all(_clean(k) and _preflight(x,depth+1) for k,x in v.items())
    if isinstance(v,(list,tuple)): return all(_preflight(x,depth+1) for x in v)
    if isinstance(v,str): return _clean(v) or v==""
    if isinstance(v,bool) or v is None: return True
    if isinstance(v,int): return abs(v)<=2**63-1
    if isinstance(v,float): return math.isfinite(v)
    return False
def _bad_path(v):
    return (not _clean(v) or "\\" in v or v.startswith(("/","~")) or re.match(r"^[A-Za-z]:",v)
            or any(part in ("",".","..") for part in v.split("/")))
def sha(b:bytes)->str: return hashlib.sha256(b).hexdigest()
def validate_manifest(m:dict, canonical_root:Path|None=None)->list[str]:
    e=[]
    if not _preflight(m): e.append("preflight_invalid")
    if isinstance(m,dict) and set(m)-TOP_FIELDS: e.append("unknown_field")
    if not isinstance(m,dict) or not _clean(m.get("version")): e.append("manifest_version_missing")
    if isinstance(m,dict) and "main_sha" in m and not (isinstance(m["main_sha"],str) and MAIN_SHA_RE.match(m["main_sha"])): e.append("main_sha_invalid")
    if isinstance(m,dict) and "not_covered" in m:
        nc=m["not_covered"]
        if not isinstance(nc,list): e.append("not_covered_invalid")
        else:
            for j,item in enumerate(nc):
                if not isinstance(item,dict) or set(item)-{"name","owner","blocked_by"} or not all(_clean(item.get(f)) for f in ("name","owner","blocked_by")):
                    e.append(f"not_covered{j}:invalid")
    entries=m.get("entries") if isinstance(m,dict) else None
    if not isinstance(entries,list) or not entries: return e+["entries_empty"]
    seen=set(); names=set()
    for i,en in enumerate(entries):
        if not isinstance(en,dict): e.append(f"entry{i}:not_dict"); continue
        if set(en)-ENTRY_FIELDS: e.append(f"entry{i}:unknown_field")
        for f in ("name","version","sha256","source","deployed_target"):
            if not _clean(en.get(f)): e.append(f"entry{i}:invalid_{f}")
        if not isinstance(en.get("roles"),list) or any(not isinstance(r,str) for r in en.get("roles") or []): e.append(f"entry{i}:invalid_roles")
        if isinstance(en.get("name"),str) and en.get("name") in names: e.append(f"entry{i}:duplicate_name")
        if isinstance(en.get("name"),str): names.add(en.get("name"))
        for f in ("source","deployed_target"):
            if _bad_path(en.get(f)): e.append(f"entry{i}:{f}_escape")
        for f in ("name","version","sha256","source","deployed_target","roles"):
            if not en.get(f): e.append(f"entry{i}:missing_{f}")
        if en.get("sha256") and not SHA_RE.match(str(en["sha256"])): e.append(f"entry{i}:sha256_invalid")
        raw_roles=en.get("roles") if isinstance(en.get("roles"),list) else []
        roles=[r for r in raw_roles if isinstance(r,str)]
        if len(roles)!=len(set(roles)): e.append(f"entry{i}:duplicate_role")
        if not set(roles)<=ROLES: e.append(f"entry{i}:role_invalid")
        for r in roles:
            k=(r,en.get("deployed_target") if isinstance(en.get("deployed_target"),str) else "")
            if k in seen: e.append(f"entry{i}:duplicate_target_role")
            seen.add(k)
        if canonical_root and _clean(en.get("source")) and not _bad_path(en["source"]) and not (canonical_root/en["source"]).is_file():
            e.append(f"entry{i}:source_missing_on_main")
    return e
def sync(manifest:dict, canonical_root:Path, deployed_root:Path, role:str, dry_run:bool=False)->dict:
    if role not in ROLES: return {"ok":False,"errors":["role_invalid"],"writes":0,"entries":[]}
    errors=validate_manifest(manifest,canonical_root)
    if errors: return {"ok":False,"errors":errors,"writes":0,"entries":[]}
    report=[]; writes=0
    # preflight all entries before any write
    for en in manifest["entries"]:
        if role not in en["roles"]: continue
        src=(canonical_root/en["source"]).resolve(); dst=(deployed_root/en["deployed_target"]).resolve()
        if canonical_root.resolve() not in src.parents and src!=canonical_root.resolve(): errors.append(f"{en['name']}:source_escape")
        if deployed_root.resolve() not in dst.parents and dst!=deployed_root.resolve(): errors.append(f"{en['name']}:target_escape")
        if not src.is_file(): errors.append(f"{en['name']}:canonical_missing")
        elif sha(src.read_bytes())!=en["sha256"]: errors.append(f"{en['name']}:manifest_checksum_stale")
    targets=[en["deployed_target"] for en in manifest["entries"] if role in en["roles"]]
    for a in targets:
        for b in targets:
            if a!=b and b.startswith(a+"/"): errors.append("ancestor_conflict")
        dst=deployed_root/a
        if dst.exists() and not dst.is_file(): errors.append("destination_not_file")
        for parent in dst.parents:
            if parent==deployed_root.parent: break
            if parent.exists() and not parent.is_dir(): errors.append("ancestor_not_directory")
    if errors: return {"ok":False,"errors":sorted(set(errors)),"writes":0,"entries":[]}
    # stage all, then commit with rollback: no partial writes
    plan=[]
    for en in manifest["entries"]:
        if role not in en["roles"]:
            report.append({"name":en["name"],"status":"not_applicable"}); continue
        src=canonical_root/en["source"]; dst=deployed_root/en["deployed_target"]
        data=src.read_bytes()
        if dst.exists() and not dst.is_file():
            errors.append(f"{en['name']}:destination_not_file"); continue
        if dst.is_file() and sha(dst.read_bytes())==en["sha256"]:
            report.append({"name":en["name"],"status":"match"}); continue
        status="drift" if dst.is_file() else "missing"
        if dry_run:
            report.append({"name":en["name"],"status":status}); errors.append(f"{en['name']}:{status}"); continue
        plan.append((en,dst,data))
    if errors: return {"ok":False,"errors":errors,"writes":0,"entries":report}
    staged=[]
    try:
        for en,dst,data in plan:
            dst.parent.mkdir(parents=True,exist_ok=True)
            fd,tmp=tempfile.mkstemp(dir=dst.parent); os.write(fd,data); os.close(fd)
            if sha(Path(tmp).read_bytes())!=en["sha256"]: raise IOError("checksum_staged")
            staged.append((en,dst,tmp,dst.read_bytes() if dst.is_file() else None))
        for en,dst,tmp,_ in staged:
            os.replace(tmp,dst); writes+=1
            if sha(dst.read_bytes())!=en["sha256"]: raise IOError("checksum_after_replace")
            report.append({"name":en["name"],"status":"synced"})
    except Exception as ex:
        for en,dst,tmp,old in staged:
            if os.path.exists(tmp): os.unlink(tmp)
            if old is None:
                if dst.is_file(): dst.unlink()
            else: dst.write_bytes(old)
        return {"ok":False,"errors":[f"write_failed_rolled_back:{ex}"],"writes":0,"entries":report}
    return {"ok":not errors,"errors":errors,"writes":writes,"entries":report}
def _strict_loads(raw:bytes):
    text=raw.decode("utf-8","strict")
    def pairs(items):
        out={}
        for k,v in items:
            if k in out: raise ValueError("duplicate_key")
            out[k]=v
        return out
    def bad_const(x): raise ValueError("non_finite")
    def bounded_int(x):
        if len(x.lstrip("-"))>19: raise ValueError("huge_int")
        return int(x)
    return json.loads(text,object_pairs_hook=pairs,parse_constant=bad_const,parse_int=bounded_int)
def main(argv=None)->int:
    p=argparse.ArgumentParser(); p.add_argument("--manifest",required=True); p.add_argument("--canonical-root",required=True)
    p.add_argument("--deployed-root",required=True); p.add_argument("--role",required=True); p.add_argument("--dry-run",action="store_true")
    a=p.parse_args(argv)
    try:
        if not all(_clean(x) for x in (a.manifest,a.canonical_root,a.deployed_root,a.role)): raise ValueError("arg_preflight")
        m=_strict_loads(Path(a.manifest).read_bytes())
        if not _preflight(m): raise ValueError("preflight_invalid")
    except Exception as ex:
        print(json.dumps({"ok":False,"errors":[f"input_invalid:{type(ex).__name__}"],"writes":0,"entries":[]},ensure_ascii=True,separators=(",",":")))
        return 2
    errors=validate_manifest(m,Path(a.canonical_root))
    if errors:
        print(json.dumps({"ok":False,"errors":errors,"writes":0,"entries":[]},ensure_ascii=True,separators=(",",":")))
        return 2
    try:
        r=sync(m,Path(a.canonical_root),Path(a.deployed_root),a.role,a.dry_run)
    except Exception as ex:
        print(json.dumps({"ok":False,"errors":[f"sync_invalid:{type(ex).__name__}"],"writes":0,"entries":[]},ensure_ascii=True,separators=(",",":")))
        return 2
    print(json.dumps(r,indent=1,ensure_ascii=True)); return 0 if r["ok"] else 1
if __name__=="__main__": raise SystemExit(main())

#!/usr/bin/env python3
"""Canonical manifest + bootstrap sync for deployed tools (Issue #141 A4).
Exact-bytes from a local canonical checkout (git clone/pull on main),
verify sha256 before/after, fail-closed, dry-run writes=0."""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, sys, tempfile
from pathlib import Path
ROLES={"lead","gameplay","presentation","content","qa","platform"}
SHA_RE=re.compile(r"^[0-9a-f]{64}$")
def sha(b:bytes)->str: return hashlib.sha256(b).hexdigest()
def validate_manifest(m:dict, canonical_root:Path|None=None)->list[str]:
    e=[]
    if not isinstance(m,dict) or not m.get("version"): e.append("manifest_version_missing")
    entries=m.get("entries") if isinstance(m,dict) else None
    if not isinstance(entries,list) or not entries: return e+["entries_empty"]
    seen=set(); names=set()
    for i,en in enumerate(entries):
        if not isinstance(en,dict): e.append(f"entry{i}:not_dict"); continue
        for f in ("name","version","sha256","source","deployed_target"):
            if not isinstance(en.get(f),str) or not en.get(f): e.append(f"entry{i}:invalid_{f}")
        if not isinstance(en.get("roles"),list) or any(not isinstance(r,str) for r in en.get("roles") or []): e.append(f"entry{i}:invalid_roles")
        if isinstance(en.get("name"),str) and en.get("name") in names: e.append(f"entry{i}:duplicate_name")
        if isinstance(en.get("name"),str): names.add(en.get("name"))
        for f in ("source","deployed_target"):
            v=str(en.get(f,""))
            if v.startswith("/") or ".." in Path(v).parts: e.append(f"entry{i}:{f}_escape")
        for f in ("name","version","sha256","source","deployed_target","roles"):
            if not en.get(f): e.append(f"entry{i}:missing_{f}")
        if en.get("sha256") and not SHA_RE.match(str(en["sha256"])): e.append(f"entry{i}:sha256_invalid")
        roles=en.get("roles") if isinstance(en.get("roles"),list) else []
        if not set(roles)<=ROLES: e.append(f"entry{i}:role_invalid")
        for r in roles:
            k=(r,en.get("deployed_target") if isinstance(en.get("deployed_target"),str) else "")
            if k in seen: e.append(f"entry{i}:duplicate_target_role")
            seen.add(k)
        if canonical_root and en.get("source") and not (canonical_root/en["source"]).is_file():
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
def main(argv=None)->int:
    p=argparse.ArgumentParser(); p.add_argument("--manifest",required=True); p.add_argument("--canonical-root",required=True)
    p.add_argument("--deployed-root",required=True); p.add_argument("--role",required=True); p.add_argument("--dry-run",action="store_true")
    a=p.parse_args(argv)
    m=json.loads(Path(a.manifest).read_text())
    r=sync(m,Path(a.canonical_root),Path(a.deployed_root),a.role,a.dry_run)
    print(json.dumps(r,indent=1)); return 0 if r["ok"] else 1
if __name__=="__main__": raise SystemExit(main())

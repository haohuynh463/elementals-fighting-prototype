import hashlib,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); import bootstrap_sync as bs
def make(tmp):
    c=Path(tmp)/"canon"; d=Path(tmp)/"deployed"; (c/"tools").mkdir(parents=True,exist_ok=True); d.mkdir(exist_ok=True)
    (c/"tools/x.py").write_bytes(b"hello\n")
    m={"version":"1","entries":[{"name":"x","version":"1","sha256":hashlib.sha256(b"hello\n").hexdigest(),"source":"tools/x.py","deployed_target":"x.py","roles":["platform","lead"]}]}
    return c,d,m
class T(unittest.TestCase):
    def test_sync_idempotent_dryrun(self):
        with tempfile.TemporaryDirectory() as t:
            c,d,m=make(t); r=bs.sync(m,c,d,"platform",dry_run=True); self.assertEqual(r["writes"],0); self.assertFalse((d/"x.py").exists())
            r=bs.sync(m,c,d,"platform"); self.assertTrue(r["ok"]); self.assertEqual((d/"x.py").read_bytes(),b"hello\n")
            r=bs.sync(m,c,d,"platform"); self.assertEqual(r["writes"],0); self.assertEqual(r["entries"][0]["status"],"match")
    def test_drift_one_byte_resync(self):
        with tempfile.TemporaryDirectory() as t:
            c,d,m=make(t); (d/"x.py").write_bytes(b"hellp\n"); r=bs.sync(m,c,d,"platform",dry_run=True); self.assertEqual(r["entries"][0]["status"],"drift")
    def test_fail_closed(self):
        with tempfile.TemporaryDirectory() as t:
            c,d,m=make(t); m["entries"][0]["sha256"]="0"*64; self.assertFalse(bs.sync(m,c,d,"platform")["ok"])
            c,d,m=make(t); self.assertFalse(bs.sync(m,c,d,"bogus")["ok"])
            c,d,m=make(t); del m["entries"][0]["roles"]; self.assertTrue(bs.validate_manifest(m,c))
            c,d,m=make(t); m["entries"].append(dict(m["entries"][0])); self.assertTrue(any("duplicate" in e for e in bs.validate_manifest(m,c)))
            c,d,m=make(t); (c/"tools/x.py").unlink(); self.assertFalse(bs.sync(m,c,d,"platform")["ok"])
    def test_escape_and_preflight_zero_write(self):
        with tempfile.TemporaryDirectory() as t:
            c,d,m=make(t); m["entries"][0]["deployed_target"]="../escape.py"
            r=bs.sync(m,c,d,"platform"); self.assertFalse(r["ok"]); self.assertEqual(r["writes"],0)
            c,d,m=make(t); m["entries"].append({"name":"y","version":"1","sha256":"0"*64,"source":"tools/x.py","deployed_target":"y.py","roles":["platform"]})
            r=bs.sync(m,c,d,"platform"); self.assertFalse(r["ok"]); self.assertEqual(r["writes"],0); self.assertFalse((d/"x.py").exists())
            c,d,m=make(t); m["entries"].append("bad"); self.assertTrue(bs.validate_manifest(m,c))
    def test_destination_dir_zero_write(self):
        with tempfile.TemporaryDirectory() as t:
            c,d,m=make(t); (d/"x.py").mkdir()
            r=bs.sync(m,c,d,"platform"); self.assertFalse(r["ok"]); self.assertEqual(r["writes"],0)
if __name__=="__main__": unittest.main()
class Preflight(unittest.TestCase):
    def test_common_preflight_zero_write(self):
        import copy
        with tempfile.TemporaryDirectory() as t:
            c,d,m=make(t)
            bads=[]
            x=copy.deepcopy(m); x["extra"]=1; bads.append(x)
            x=copy.deepcopy(m); x["entries"][0]["extra"]=1; bads.append(x)
            x=copy.deepcopy(m); x["entries"][0]["name"]="\ud800"; bads.append(x)
            x=copy.deepcopy(m); x["entries"][0]["source"]="tools/\x01x.py"; bads.append(x)
            x=copy.deepcopy(m); x["entries"][0]["source"]="./tools/x.py"; bads.append(x)
            x=copy.deepcopy(m); x["entries"][0]["deployed_target"]="./x.py"; bads.append(x)
            x=copy.deepcopy(m); x["version"]=10**400; bads.append(x)
            x=copy.deepcopy(m); x["version"]=float("nan"); bads.append(x)
            deep=1
            for _ in range(15): deep=[deep]
            x=copy.deepcopy(m); x["not_covered"]=deep; bads.append(x)
            for bad in bads:
                r=bs.sync(bad,c,d,"platform"); self.assertFalse(r["ok"],bad); self.assertEqual(r["writes"],0)
            self.assertFalse((d/"x.py").exists())
    def test_roles_unhashable_and_not_covered_schema_fail_closed(self):
        import copy,io,contextlib
        with tempfile.TemporaryDirectory() as t:
            c,d,m=make(t)
            for roles in ([["qa"]],[{"r":"qa"}],[None],[123],[True],["platform",["qa"]],["platform","platform"],"platform"):
                x=copy.deepcopy(m); x["entries"][0]["roles"]=roles
                errs=bs.validate_manifest(x,c); self.assertTrue(errs,roles)
                r=bs.sync(x,c,d,"platform"); self.assertFalse(r["ok"],roles); self.assertEqual(r["writes"],0)
            for nc in ([123],[{"name":"z"}],[{"name":"z","owner":"Dev-Platform"}],
                       [{"name":"z","owner":"Dev-Platform","blocked_by":"x","extra":1}],
                       [{"name":["z"],"owner":"Dev-Platform","blocked_by":"x"}]):
                x=copy.deepcopy(m); x["not_covered"]=nc
                self.assertTrue(bs.validate_manifest(x,c),nc)
                r=bs.sync(x,c,d,"platform"); self.assertFalse(r["ok"],nc); self.assertEqual(r["writes"],0)
            x=copy.deepcopy(m); x["not_covered"]=[{"name":"z","owner":"Dev-Platform","blocked_by":"wiring"}]
            self.assertEqual(bs.validate_manifest(x,c),[])
            x=copy.deepcopy(m); x["entries"][0]["source"]=["tools/x.py"]
            self.assertTrue(bs.validate_manifest(x,c))
            self.assertFalse((d/"x.py").exists())
            # CLI: invalid roles -> JSON fail-closed exit 2, no traceback, writes=0
            x=copy.deepcopy(m); x["entries"][0]["roles"]=[["qa"]]
            mp=Path(t)/"bad.json"; mp.write_text(json.dumps(x))
            buf=io.StringIO()
            with contextlib.redirect_stdout(buf):
                code=bs.main(["--manifest",str(mp),"--canonical-root",str(c),"--deployed-root",str(d),"--role","platform"])
            self.assertEqual(code,2); out=json.loads(buf.getvalue())
            self.assertFalse(out["ok"]); self.assertEqual(out["writes"],0)
            self.assertFalse((d/"x.py").exists())
    def test_cli_strict_json_exit2(self):
        with tempfile.TemporaryDirectory() as t:
            c,d,m=make(t); mp=Path(t)/"m.json"
            for raw in (b'{"version":"1","version":"2","entries":[]}',
                        b'{"version":NaN,"entries":[]}',
                        b'{"version":100000000000000000000,"entries":[]}',
                        b'{"version":"\\ud800","entries":[]}',
                        b'['*30+b']'*30, b'\xff\xfe'):
                mp.write_bytes(raw)
                self.assertEqual(bs.main(["--manifest",str(mp),"--canonical-root",str(c),"--deployed-root",str(d),"--role","platform"]),2,raw)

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

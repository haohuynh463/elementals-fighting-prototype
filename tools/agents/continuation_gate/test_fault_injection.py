import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); from fault_injection import Sim
class T(unittest.TestCase):
    def test_stale_ping_fence(self):
        s=Sim(); self.assertEqual(s.tick(301),"ping1"); self.assertEqual(s.tick(602),"ping2"); self.assertEqual(s.tick(903),"escalate")
        self.assertTrue(s.takeover("a")); self.assertFalse(s.takeover("b")); self.assertEqual(s.side_effects,1)
    def test_empty_no_renew(self):
        s=Sim(); self.assertFalse(s.heartbeat({"progress":""})); self.assertFalse(s.done({}))
    def test_healthy_no_ping(self):
        s=Sim(); self.assertEqual(s.tick(200,progress=True),"healthy"); self.assertEqual(s.pings,0)
if __name__=="__main__": unittest.main()

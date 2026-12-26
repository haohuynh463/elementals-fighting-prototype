import sys,unittest,math
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); from fault_injection import Sim
class T(unittest.TestCase):
    def test_stale_ping_fence(self):
        s=Sim(); self.assertEqual(s.tick(301),"ping1"); self.assertEqual(s.tick(301),"ping1")
        self.assertEqual(s.tick(602),"ping2"); self.assertEqual(s.tick(903),"escalate")
        self.assertTrue(s.takeover("a",now=1000)); self.assertFalse(s.takeover("b",now=1000)); self.assertEqual(s.side_effects,1)
    def test_progress_resets(self):
        s=Sim(); s.tick(301); self.assertEqual(s.tick(400,progress=True),"healthy"); self.assertEqual(s.pings,0)
    def test_early_and_none_takeover(self):
        s=Sim(); self.assertFalse(s.takeover("a",now=100)); self.assertFalse(s.takeover(None,now=1000))
    def test_malformed(self):
        s=Sim(); self.assertFalse(s.heartbeat(None)); self.assertFalse(s.heartbeat({"progress":"x x x"}))
        self.assertFalse(s.done({})); self.assertFalse(s.done({"acceptance_map":{"A":"x"},"duplicate_attempts":True,"card_count_routine":0}))
        self.assertFalse(s.done({"acceptance_map":{"A":"x"},"duplicate_attempts":-1,"card_count_routine":"0"}))
        self.assertEqual(s.tick(math.nan),"invalid"); self.assertEqual(s.tick(True),"invalid")
    def test_healthy_no_ping(self):
        s=Sim(); self.assertEqual(s.tick(200,progress=True),"healthy"); self.assertEqual(s.pings,0)
if __name__=="__main__": unittest.main()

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
    def test_preflight_huge_int_no_raise(self):
        self.assertEqual(Sim().tick(10**400),"invalid")
        s=Sim(); s.escalated=True
        self.assertFalse(s.takeover("a",now=10**400))
        self.assertFalse(Sim().done({"acceptance_map":{"A":"x"},"duplicate_attempts":10**400,"card_count_routine":0}))
    def test_preflight_wrong_type(self):
        self.assertEqual(Sim().tick(10,progress="yes"),"invalid")
        self.assertEqual(Sim().tick(10,progress=1),"invalid")
        self.assertFalse(Sim().heartbeat({"progress":123}))
        self.assertFalse(Sim().heartbeat({"progress":"alpha beta gamma","evidence":{"a":{"b":1}}}))
    def test_preflight_surrogate_control_unknown(self):
        self.assertFalse(Sim().heartbeat({"progress":"alpha beta \ud800gamma"}))
        self.assertFalse(Sim().heartbeat({"progress":"alpha beta\x00 gamma"}))
        self.assertFalse(Sim().heartbeat({"progress":"alpha beta gamma","evil":1}))
        self.assertFalse(Sim().done({"acceptance_map":{"A":"x\ud800"},"duplicate_attempts":0,"card_count_routine":0}))
        self.assertFalse(Sim().done({"acceptance_map":{"A":"x"},"duplicate_attempts":0,"card_count_routine":0,"evil":1}))
        s=Sim(); s.escalated=True
        self.assertFalse(s.takeover("\ud800x",now=1000)); self.assertFalse(s.takeover("a\x00b",now=1000))
    def test_preflight_path_and_valid(self):
        self.assertFalse(Sim().heartbeat({"progress":"alpha beta gamma","target_files":["../etc/passwd"]}))
        self.assertFalse(Sim().heartbeat({"progress":"alpha beta gamma","target_files":["/abs/path.py"]}))
        self.assertTrue(Sim().heartbeat({"progress":"alpha beta gamma","target_files":["tools/x.py"],"blocker":"none"}))
        self.assertTrue(Sim().done({"acceptance_map":{"A":"x"},"duplicate_attempts":0,"card_count_routine":0}))
    def test_preflight_drive_letter_alias(self):
        for path in ("C:/etc/passwd","c:/etc/passwd","C:foo.py","D:/x.py",
                     "tools/x.py:stream","file:///etc/passwd","~/x.py",
                     "$HOME/x.py","%2e%2e/x.py","tools/%2fetc/passwd"):
            self.assertFalse(Sim().heartbeat({"progress":"alpha beta gamma","target_files":[path]}),path)
    def test_preflight_path_whitespace_control(self):
        for path in ("tools/x.py\n../y","tools/x\t.py","tools/x y.py",
                     "tools/x\r.py","tools/x\x0b.py","tools/x\x85.py",
                     "tools/x\u00a0.py","tools/x\u200b.py"):
            self.assertFalse(Sim().heartbeat({"progress":"alpha beta gamma","target_files":[path]}),repr(path))
    def test_preflight_c1_control_and_valid_boundary(self):
        for code in (0x80,0x85,0x9f):
            self.assertFalse(Sim().heartbeat({"progress":"alpha beta"+chr(code)+" gamma"}),hex(code))
        self.assertFalse(Sim().done({"acceptance_map":{"A":"x\x85"},"duplicate_attempts":0,"card_count_routine":0}))
        # Valid boundaries stay valid: newline/tab in free text, plain repo path.
        self.assertTrue(Sim().heartbeat({"progress":"alpha beta\ngamma\tdelta","target_files":["tools/agents/x-1_y.py"],"blocker":"none"}))
if __name__=="__main__": unittest.main()

import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); from adapter_payload_path import Gate
def base(**kw):
    p={"event_id":"e1","role":"platform","kind":"claim","comment_id":1,"timestamp":"2026-12-26T08:00:00+07:00","head":"a"*40,"target_files":["x"],"ttl_deadline":"2026-12-26T15:30:00+07:00","progress":"real progress here"}
    p.update(kw); return p
class T(unittest.TestCase):
    def test_valid_and_duplicate(self):
        g=Gate(); self.assertTrue(g.process(base())["renew"]); self.assertFalse(g.process(base())["ok"])
    def test_fail_closed(self):
        g=Gate(); self.assertFalse(g.process(base(progress=""))["ok"])
        self.assertFalse(g.process(base(kind="done"))["ok"])
        self.assertFalse(g.process(base(kind="verdict",exact_head="b"*40))["ok"])
        self.assertFalse(g.process(base(role="bogus"))["ok"])
    def test_done_complete_once(self):
        g=Gate(); p=base(kind="done",acceptance_map={},duplicate_attempts=0,card_count_routine=0)
        self.assertTrue(g.process(p)["complete"])
if __name__=="__main__": unittest.main()

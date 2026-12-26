import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); from validate_stale_hook_audit import classify
def base():
 return {"hook":{"polled_at":"2026-12-26T13:24:00+07:00","status_seq":1268,"main_sha":"a"*40,"reason":"watchdog"},
 "observed":{"checked_at":"2026-12-26T13:24:00+07:00","status_seq":1268,"main_sha":"a"*40,"open_prs":1},
 "thresholds":{"max_payload_age_s":600,"max_seq_lag":10}}
class T(unittest.TestCase):
 def test_fresh_stale(self):
  self.assertEqual(classify(base())["classification"],"fresh")
  p=base(); p["hook"].update(polled_at="2026-12-26T07:03:00+07:00",status_seq=1128,main_sha="b"*40)
  self.assertEqual(classify(p)["classification"],"stale")
  p=base(); p["hook"]["main_sha"]="b"*40; self.assertEqual(classify(p)["classification"],"stale")
  p=base(); p["hook"]["status_seq"]=True; self.assertEqual(classify(p)["classification"],"invalid")
if __name__=="__main__": unittest.main()

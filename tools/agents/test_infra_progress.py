import copy, unittest
from datetime import datetime, timezone
import infra_progress as ip
W=ip.VERSION_WEIGHT_FINGERPRINTS['v1']
def fixture():
 items=[{"id":k,"group":"g","description":"d","weight":v,"owner":"o","status":"pass" if k=="INFRA-01" else "fail","gate":"g","evidence":["e"],"blocked_by":[],"review_at":"2026-12-27"} for k,v in W.items()]
 return {"checklist_version":"v1","verified_at":"2026-12-26T07:00:00+07:00","main_sha":"a"*40,"formula":"f","denominator_rule":"d","pass_rule":"p","status":"draft","official_percent":None,"qa_verdict":None,"computed":ip.compute(items),"items":items}
NOW=datetime(2026,12,26,1,0,tzinfo=timezone.utc)
class T(unittest.TestCase):
 def v(self,d,**kw): return ip.validate(d,now=NOW,**kw)
 def test_valid_draft(self): self.assertEqual(self.v(fixture(),expected_main_sha="a"*40),[])
 def test_draft_official(self):
  d=fixture(); d["official_percent"]=8.0; self.assertIn("draft_official_percent_not_null",self.v(d))
 def test_stale_main(self): self.assertTrue(any(e.startswith("main_sha_stale") for e in self.v(fixture(),expected_main_sha="b"*40)))
 def test_stale_verified(self):
  d=fixture(); d["verified_at"]="2026-12-24T07:00:00+07:00"; self.assertIn("verified_at_stale",self.v(d))
 def test_numerator(self):
  d=fixture(); d["computed"]["numerator_weight"]=14; self.assertIn("numerator_mismatch",self.v(d))
 def test_denominator(self):
  d=fixture(); d["computed"]["denominator_weight"]=99; self.assertIn("denominator_mismatch",self.v(d))
 def test_missing_status(self):
  d=fixture(); del d["status"]; self.assertIn("missing_top_level:status",self.v(d))
 def test_replay_14100_draft_official(self):
  d=fixture(); d["computed"].update(numerator_weight=14,percent=14.0); d["official_percent"]=14.0
  errs=self.v(d,expected_main_sha="c"*40)
  self.assertIn("draft_official_percent_not_null",errs); self.assertTrue(any(e.startswith("main_sha_stale") for e in errs))
if __name__=="__main__": unittest.main()

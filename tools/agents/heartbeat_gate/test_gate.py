import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); from gate import validate_heartbeat
class T(unittest.TestCase):
    def test_cases(self):
        bells={"abc"}; good={"event_id":"e","role":"platform","progress":"a b c","bell_sha":"abc","timestamp":1000}
        self.assertTrue(validate_heartbeat(good,"e","platform",bells,now=1100)["valid"])
        for h,ev,ro,bs in [({},"e","platform",bells),(good,None,"platform",bells),(good,"e",None,bells),
            ({**good,"bell_sha":["abc"]},"e","platform",bells),({**good,"bell_sha":True},"e","platform",{1}),
            (good,"e","platform",123),(good,"e","platform","abc"),({**good,"event_id":1},True,"platform",bells)]:
            r=validate_heartbeat(h,ev,ro,bs,now=1100); self.assertFalse(r["valid"]); self.assertEqual(r["ping_within_s"],120)
        self.assertFalse(validate_heartbeat(good,"e","platform",bells,now=2000)["valid"])
        fp=validate_heartbeat(good,"e","platform",bells,now=1100)["fingerprint"]
        self.assertFalse(validate_heartbeat(good,"e","platform",bells,seen_fingerprints={fp},now=1100)["valid"])
if __name__=="__main__": unittest.main()

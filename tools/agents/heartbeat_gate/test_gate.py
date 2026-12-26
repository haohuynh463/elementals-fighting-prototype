import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); from gate import validate_heartbeat
class T(unittest.TestCase):
    def test_cases(self):
        bells={"abc"}
        self.assertTrue(validate_heartbeat({"event_id":"e","role":"platform","progress":"a b c","bell_sha":"abc"},"e","platform",bells)["valid"])
        for h in [{},{"event_id":"x","role":"platform","progress":"a b c","bell_sha":"abc"},
                  {"event_id":"e","role":"qa","progress":"a b c","bell_sha":"abc"},
                  {"event_id":"e","role":"platform","progress":"","bell_sha":"abc"},
                  {"event_id":"e","role":"platform","progress":"a b c"},
                  {"event_id":"e","role":"platform","progress":"a b c","bell_sha":"abc","replay":True}]:
            r=validate_heartbeat(h,"e","platform",bells); self.assertFalse(r["valid"]); self.assertFalse(r["reset"])
if __name__=="__main__": unittest.main()

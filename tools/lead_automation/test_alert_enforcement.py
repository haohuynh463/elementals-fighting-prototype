import sys,unittest,math
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); from alert_enforcement import decide_alert
class T(unittest.TestCase):
 def test(self):
  s=set(); self.assertTrue(decide_alert(1000,900,0,1000,5,5,"e",s)["alert"]); self.assertFalse(decide_alert(1000,900,0,1000,5,5,"e",s)["alert"]); self.assertTrue(decide_alert(1900,900,0,1900,5,5,"e",s)["alert"])
  self.assertFalse(decide_alert(math.nan,900,0,1000,5,5,"e")["alert"])
  self.assertFalse(decide_alert(1000,900,850,1000,5,5,"e")["alert"])
  self.assertFalse(decide_alert(1000,900,0,1000,5,5,"e",generation=1)["alert"])
if __name__=="__main__": unittest.main()

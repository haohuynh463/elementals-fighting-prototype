import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); from alert_enforcement import decide_alert
class T(unittest.TestCase):
 def test(self):
  self.assertTrue(decide_alert(1000,900,0,1000,5,5,"e")["alert"])
  self.assertFalse(decide_alert(1000,900,0,700,5,5,"e")["alert"])
  self.assertFalse(decide_alert(1000,900,950,1000,5,5,"e")["alert"])
if __name__=="__main__": unittest.main()

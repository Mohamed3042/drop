import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import make_shortcut as m


class Shortcut(unittest.TestCase):
    def test_link_reaches_the_command_only_as_base64(self):
        actions = m.workflow()["WFWorkflowActions"]
        encode, run = actions[1]["WFWorkflowActionParameters"], actions[-1]["WFWorkflowActionParameters"]
        value = run["command"]["Value"]
        (place, part), = value["attachmentsByRange"].items()
        self.assertEqual(part["OutputUUID"], encode["UUID"])
        at = int(place[1:].split(",")[0])
        self.assertEqual(value["string"][at], m.MARK)
        self.assertTrue(value["string"][:at].endswith("drop.py b64:"))
        self.assertNotIn("-o drop.py", value["string"])  # a cut-off fetch must not replace the good copy


if __name__ == "__main__":
    unittest.main()

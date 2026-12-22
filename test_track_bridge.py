"""cubase_track_bridge.js, run in Node with a stand-in for Cubase's API, against monitor.py's parser."""
import ast
import json
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).parent
STAND_IN = """
const sent=[], names=[], page={mHostAccess:{mTrackSelection:{mMixerChannel:{}}}};
const unit={detectPortPair(){return unit},expectInputNameEquals(n){names.push(n);return unit},expectOutputNameEquals(n){names.push(n);return unit}};
const driver={mPorts:{makeMidiInput:()=>({}),makeMidiOutput:()=>({sendMidi:(d,b)=>sent.push(b)})},
  makeDetectionUnit:()=>unit,mSurface:{makeKnob:()=>({})},mMapping:{makePage:()=>page}};
new Function('require',require('fs').readFileSync(process.argv[1],'utf8'))(()=>({makeDeviceDriver:()=>driver}));
for(const n of JSON.parse(process.argv[2]))page.mHostAccess.mTrackSelection.mMixerChannel.mOnTitleChange({}, {}, n);
console.log(JSON.stringify({sent,names}));
"""


def parser():
    """parse_track_name without importing monitor.py (which starts the whole app's imports)."""
    tree = ast.parse((HERE / "monitor.py").read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "parse_track_name")
    ns = {}
    exec(compile(ast.Module([fn], []), "monitor.py", "exec"), ns)
    return ns["parse_track_name"]


class TrackBridgeTests(unittest.TestCase):
    @unittest.skipIf(shutil.which("node") is None, "needs node")
    def test_names_arrive_whole(self):
        names = ["Propheeet Pad Mid 2", "Cello 1 (D)", "Хор 100%", "Señor – Gtr", "a" * 120]
        r = subprocess.run(["node", "-e", STAND_IN, str(HERE / "cubase_track_bridge.js"),
                            json.dumps(names + [""])], capture_output=True, text=True, check=True)
        out = json.loads(r.stdout)
        self.assertEqual(out["names"], ["IAC Driver DS Bridge"] * 2)
        self.assertTrue(all(b < 128 for m in out["sent"] for b in m[1:-1]))
        self.assertEqual([parser()(m) for m in out["sent"]], names)   # the empty one isn't sent

    def test_other_messages_are_ignored(self):
        p = parser()
        self.assertIsNone(p([0x90, 60, 100]))
        self.assertIsNone(p([0xF0, 0x7D, *b"cubase@selectedTrack|Pad", 0xF7]))
        self.assertIsNone(p([0xF0, 0x7D, *b"track:", 0xF7]))


if __name__ == "__main__":
    unittest.main()

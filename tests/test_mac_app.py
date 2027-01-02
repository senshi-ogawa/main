import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kabutrainer import mac_app


@unittest.skipIf(sys.platform == "win32", "Mac と同じ bash の台本は Windows では動かさない")
class MacAppTest(unittest.TestCase):
    def test_bundle_is_built_and_rebuilt_only_when_changed(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / "Applications" / "株取引練習アプリ.app"
            root = Path(d) / "フォルダ 名前"
            self.assertTrue(mac_app.ensure(root, "/usr/bin/python3", Path(d) / "launch.log", app))
            info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
            self.assertEqual(info["CFBundleExecutable"], "launch")
            self.assertTrue(info["LSUIElement"])
            launch = app / "Contents" / "MacOS" / "launch"
            self.assertTrue(launch.stat().st_mode & 0o111)
            self.assertTrue((app / "Contents" / "Resources" / "AppIcon.icns").stat().st_size > 1000)
            self.assertEqual(subprocess.run(["bash", "-n", str(launch)]).returncode, 0)
            self.assertIn("'" + str(root) + "'", launch.read_text())
            self.assertFalse(mac_app.ensure(root, "/usr/bin/python3", Path(d) / "launch.log", app))

    def test_missing_folder_shows_message_and_fails(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / "a.app"
            mac_app.ensure(Path(d) / "nothing", "python3", Path(d) / "launch.log", app)
            r = subprocess.run([str(app / "Contents" / "MacOS" / "launch")], capture_output=True)
            self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()

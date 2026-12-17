import subprocess
import sys
import unittest


class PrivatePublisherImportIsolationTests(unittest.TestCase):
    def test_publisher_import_does_not_require_ytmusicapi(self):
        script = """
import builtins

original_import = builtins.__import__

def reject_ytmusic_import(name, *args, **kwargs):
    if name == "youtube_music_search" or name.startswith("ytmusicapi"):
        raise AssertionError("El publicador privado no debe cargar dependencias YTM")
    return original_import(name, *args, **kwargs)

builtins.__import__ = reject_ytmusic_import
import scripts.publish_private_replacement_tests
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=f"El import aislado falló:\n{result.stdout}\n{result.stderr}",
        )


if __name__ == "__main__":
    unittest.main()

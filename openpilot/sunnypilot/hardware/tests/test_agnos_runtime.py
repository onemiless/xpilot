"""Failures: dual modem owners, offline service, wrong board GPIO, unnecessary resets and implicit downgrade."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]


class TestRuntime(unittest.TestCase):
  def test_launch_compatibility(self):
    with tempfile.TemporaryDirectory() as tmp:
      model = Path(tmp) / "model"
      for board, profile, supported in (("tici", "standard", "20.8"), ("tici", "c3xl", ""), ("tizi", "standard", ""), ("mici", "standard", "")):
        model.write_bytes(f"comma {board}\0".encode())
        env = {**os.environ, "SUNNYPILOT_HARDWARE_MODEL_FILE": model.as_posix(), "SUNNYPILOT_HARDWARE_PROFILE": profile,
               "AGNOS_C3_RUNTIME": "stale"}
        result = subprocess.check_output(["bash", "-c", 'source launch_env.sh; echo "$AGNOS_VERSION/$AGNOS_C3_RUNTIME"'], cwd=ROOT, env=env, text=True)
        self.assertEqual(result.strip(), f"19.9/{supported}")

  def test_launcher_keeps_installed_os(self):
    source = (ROOT / "launch_chffrplus.sh").read_text()
    init = source[source.index("function agnos_init"):source.index("function launch")]
    for version, count in (("19.9", 0), ("20.8", 1)):
      # All external commands are intercepted. A wrong OTA branch would hang or try to run a nonexistent updater.
      script = init + """
sudo() { echo "$*"; }
rm() { :; }
DIR=/nonexistent
AGNOS_VERSION=19.9
AGNOS_C3_RUNTIME=20.8
agnos_init "$1"
"""
      calls = subprocess.check_output(["bash", "-c", script, "test", version], text=True, timeout=4, stderr=subprocess.DEVNULL)
      self.assertEqual(calls.count("agnos_runtime.py"), count)

  def test_modem(self):
    from openpilot.sunnypilot.hardware.agnos_runtime import system_owns_modem
    with patch("subprocess.check_output") as show:
      for unit, state, expected in (("enabled", "failed", True), ("enabled-runtime", "inactive", True), ("disabled", "active", True),
                                    ("static", "activating", True), ("disabled", "inactive", False), ("", "inactive", False)):
        show.return_value = f"UnitFileState={unit}\nActiveState={state}\n"
        self.assertEqual(system_owns_modem(), expected)
      show.side_effect = subprocess.TimeoutExpired("systemctl", 1)
      with patch("pathlib.Path.is_symlink", return_value=False):
        self.assertFalse(system_owns_modem())
      with patch("pathlib.Path.is_symlink", return_value=True):
        self.assertTrue(system_owns_modem())

  def test_gpio_gate(self):
    from openpilot.sunnypilot.hardware.agnos_runtime import needs_c3_gpio
    for model, profile, version, expected in (("tici", "standard", "19.9", False), ("tici", "standard", "20.8", True),
                                              ("tici", "standard", "20.0", True), ("tici", "standard", "20.foo", False),
                                              ("tici", "c3xl", "20.8", False), ("mici", "standard", "20.8", False),
                                              ("tizi", "standard", "20.8", False), ("tici", "", "20.8", False)):
      self.assertEqual(needs_c3_gpio(f"comma {model}", profile, version), expected)

  def test_gpio_init(self):
    from openpilot.sunnypilot.hardware.agnos_runtime import init_c3_gpio
    with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run") as run, patch("os.chown", create=True), patch("os.chmod"):
      root = Path(tmp)
      for pin in (30, 32, 33, 1264):
        gpio = root / f"gpio{pin}"
        gpio.mkdir()
        for name in ("direction", "value", "edge", "active_low"):
          (gpio / name).write_text("1")
      direction = root / "gpio30/direction"
      run.return_value.returncode = 1
      init_c3_gpio(root, 42)
      self.assertEqual(direction.read_text(), "high")
      self.assertIn("start", run.call_args.args[0])
      direction.write_text("out")
      run.reset_mock()
      run.return_value.returncode = 0
      init_c3_gpio(root, 42)
      self.assertEqual(direction.read_text(), "out")
      self.assertEqual(run.call_count, 1)
      self.assertFalse((root / "export").exists())

  def test_export_missing_pin(self):
    from openpilot.sunnypilot.hardware.agnos_runtime import init_c3_gpio
    with tempfile.TemporaryDirectory() as tmp, patch("time.sleep"), patch("os.chown", create=True), patch("os.chmod"), patch("subprocess.run") as run:
      root = Path(tmp)
      with self.assertRaisesRegex(TimeoutError, "GPIO 30"):
        init_c3_gpio(root, 42)
      self.assertEqual((root / "export").read_text(), "30")
      run.assert_not_called()

"""Runtime compatibility only. Never select or write an AGNOS image here."""
import errno
import os
from pathlib import Path
import re
import subprocess
import time


def system_owns_modem() -> bool:
  # Probe once at manager startup. An enabled unit can restart even if it is currently down.
  try:
    output = subprocess.check_output(["systemctl", "show", "modem.service", "-p", "UnitFileState", "-p", "ActiveState"],
                                     text=True, timeout=1, stderr=subprocess.DEVNULL)
  except (OSError, subprocess.SubprocessError):
    return any(Path(root, "multi-user.target.wants/modem.service").is_symlink() for root in ("/etc/systemd/system", "/run/systemd/system"))
  states = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
  return states.get("UnitFileState") in ("enabled", "enabled-runtime") or states.get("ActiveState") in ("active", "activating", "reloading", "deactivating")


def needs_c3_gpio(model: str, profile: str, version: str) -> bool:
  return (model == "comma tici" and profile == "standard" and re.fullmatch(r"[0-9]+\.[0-9]+", version) is not None
          and int(version.split(".", 1)[0]) >= 20)


def init_c3_gpio(root: Path, gid: int) -> None:
  for pin in (30, 32, 33, 1264):
    gpio = root / f"gpio{pin}"
    if not gpio.is_dir():
      try:
        (root / "export").write_text(str(pin))
      except OSError as e:
        if e.errno != errno.EBUSY:
          raise
    for _ in range(30):
      if (gpio / "direction").exists():
        break
      time.sleep(0.05)
    else:
      raise TimeoutError(f"GPIO {pin} did not appear after export")
    for name in ("direction", "value", "active_low", "edge"):
      os.chown(gpio / name, -1, gid)
      os.chmod(gpio / name, 0o660)

  power = root / "gpio30"
  if (power / "direction").read_text().strip() != "out" or (power / "value").read_text().strip() != "1":
    (power / "direction").write_text("high")
  if (power / "value").read_text().strip() != "1":
    raise RuntimeError("C3 GPIO 30 did not go high")

  service = "power_drop_monitor.service"
  if subprocess.run(["systemctl", "is-active", "--quiet", service], timeout=2).returncode:
    subprocess.run(["systemctl", "reset-failed", service], timeout=2, check=False)
    subprocess.run(["systemctl", "start", service], check=True, timeout=10)


if __name__ == "__main__":
  import grp

  # Recheck physical identity under sudo, independent of launch environment overrides.
  model = Path("/sys/firmware/devicetree/base/model").read_bytes().rstrip(b"\0\r\n").decode("ascii")
  profile = Path("/data/hardware_profile")
  if profile.is_file() and needs_c3_gpio(model, profile.read_text().strip(), Path("/VERSION").read_text().strip()):
    init_c3_gpio(Path("/sys/class/gpio"), grp.getgrnam("gpio").gr_gid)

"""Quiet desktop launcher that preserves startup diagnostics for Maanav AI."""
import os
import runpy
import sys
import traceback
from datetime import datetime
from pathlib import Path


PROJECT = Path(__file__).resolve().parent
APP = PROJECT / "app.py"
LOG = PROJECT / "logs" / "maanav-startup.log"


def _open_log():
    LOG.parent.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > 2_000_000:
        previous = LOG.with_suffix(".log.1")
        previous.unlink(missing_ok=True)
        LOG.replace(previous)
    return LOG.open("a", encoding="utf-8", buffering=1)


def main():
    os.chdir(PROJECT)
    sys.path.insert(0, str(PROJECT))
    sys.argv = [str(APP), *sys.argv[1:]]
    try:
        log = _open_log()
    except OSError:
        # Keep a diagnostic trail even if the installation folder is read-only.
        fallback = Path(os.environ.get("TEMP", ".")) / "maanav-startup.log"
        log = fallback.open("a", encoding="utf-8", buffering=1)
    with log:
        log.write(f"\n--- Maanav launch {datetime.now().astimezone().isoformat()} ---\n")
        sys.stdout = log
        sys.stderr = log
        try:
            runpy.run_path(str(APP), run_name="__main__")
        except SystemExit:
            raise
        except BaseException:
            traceback.print_exc()
            raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Launch paper (default) IFVG engines for NIFTY and BANKNIFTY."""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENGINE = os.path.join(ROOT, "ml", "dragon", "dragon_ifvg_strategy.py")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BANKNIFTY,NIFTY")
    p.add_argument("--live", action="store_true", help="Request live orders (still gated)")
    p.add_argument("--poll-only", action="store_true")
    args = p.parse_args()

    if args.live:
        if os.getenv("I_UNDERSTAND_LIVE_TRADING", "").strip() != "1":
            print(
                "Refusing live mode. Paper is default.\n"
                "Set I_UNDERSTAND_LIVE_TRADING=1 only after paper results are acceptable.",
                file=sys.stderr,
            )
            return 2

    procs = []

    def _stop(_sig=None, _frm=None):
        for pr in procs:
            if pr.poll() is None:
                pr.send_signal(signal.SIGTERM)
        for pr in procs:
            try:
                pr.wait(timeout=8)
            except subprocess.TimeoutExpired:
                pr.kill()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    for sym in [s.strip().upper() for s in args.symbols.split(",") if s.strip()]:
        cmd = [sys.executable, ENGINE, "--symbol", sym]
        if args.live:
            cmd.append("--live")
        else:
            cmd.append("--paper")
        if args.poll_only:
            cmd.append("--poll-only")
        print("spawn", " ".join(cmd), flush=True)
        procs.append(subprocess.Popen(cmd, cwd=ROOT))

    rc = 0
    try:
        while True:
            alive = False
            for pr in procs:
                code = pr.poll()
                if code is None:
                    alive = True
                elif code != 0:
                    rc = code
            if not alive:
                break
            time.sleep(2)
    except KeyboardInterrupt:
        _stop()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

"""Nightly runner for overnight (economy) marking.

  python nightly_batch.py run       # submit queued jobs, then wait and collect (used by GitHub Actions)
  python nightly_batch.py submit    # only submit
  python nightly_batch.py collect   # only collect finished batches (safe to run any time)
"""
import sys

from dotenv import load_dotenv

load_dotenv()

import overnight  # noqa: E402

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "submit":
        print(f"submitted {overnight.submit_queued()} job(s)")
    elif cmd == "collect":
        print(f"{overnight.collect_submitted()} job(s) still running")
    else:
        left = overnight.run_nightly()
        print(f"done; {left} job(s) still running (the morning collect will pick them up)")

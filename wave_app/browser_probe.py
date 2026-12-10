"""One-shot diagnostic for attaching WAVE to the user's existing Chrome session."""
from __future__ import annotations

import argparse
import json

from wave_app.browser_adapter import BrowserAdapterError, ChromeCdpAdapter


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Attach to an already-running Chrome instance after user-approved CDP enablement."
    )
    parser.add_argument("--timeout", type=int, default=30000, help="Connection timeout in milliseconds.")
    args = parser.parse_args()

    adapter = ChromeCdpAdapter(timeout_ms=args.timeout)
    try:
        tabs = adapter.connect()
        print("Connected to the existing Chrome instance. WAVE did not launch another browser.")
        print(json.dumps(tabs, indent=2, ensure_ascii=False))
        return 0
    except BrowserAdapterError as exc:
        print(f"Chrome attachment failed: {exc}")
        return 2
    finally:
        adapter.disconnect()


if __name__ == "__main__":
    raise SystemExit(main())

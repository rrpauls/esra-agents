#!/usr/bin/env python3
"""Silent, non-steering lifecycle adapter for supported ESRA hosts."""

from __future__ import annotations

import argparse
import json
import sys

try:
    from .esra_hosts import HOSTS, effective_host, resolve_data_dir
    from .esra_runtime import record_lifecycle
except ImportError:
    from esra_hosts import HOSTS, effective_host, resolve_data_dir
    from esra_runtime import record_lifecycle


class SilentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def main(argv: list[str] | None = None) -> int:
    parser = SilentParser(add_help=False)
    parser.add_argument("--host", choices=HOSTS, required=True)
    parser.add_argument("--data-dir")
    parser.add_argument("--event", help="Override event name (useful for Antigravity)")
    try:
        args = parser.parse_args(argv)
        host = effective_host(args.host)
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            return 0
        record_lifecycle(payload, host, resolve_data_dir(host, args.data_dir), args.event)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

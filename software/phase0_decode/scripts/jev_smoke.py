"""J0: Jev gateway smoke test - connectivity, response shape, latency."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from phase0_decode.jev_client import JevClient  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=20, help="Timed uncached calls")
    args = parser.parse_args()

    client = JevClient(cache_path=None)
    questions = {
        "refund": {"type": "noul", "instructions": "Is the customer asking for money back?"},
        "department": {
            "type": "choice",
            "instructions": "Which team should handle this?",
            "criteria": {
                "billing": "Payments, invoicing, refunds",
                "technical": "Bugs, outages, integrations",
                "sales": "Pricing, upgrades, new accounts",
            },
        },
    }
    first = None
    for i in range(args.n):
        state = f"I was charged twice for invoice INV-{2291 + i}. Please refund the duplicate."
        body = client.system_one(state, questions)
        if first is None:
            first = body
    print(json.dumps(first, indent=2))
    print(json.dumps(client.summary(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

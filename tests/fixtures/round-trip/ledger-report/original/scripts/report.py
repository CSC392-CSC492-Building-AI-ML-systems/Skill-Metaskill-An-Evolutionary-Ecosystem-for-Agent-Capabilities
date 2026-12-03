"""Print a short report: who owns it, where it runs, and the total of the amounts given.

Round-trip tests run this file. It only prints: no network, no subprocess, no file access.
"""

import sys

OWNER_EMAIL = "priya.nair@fernhill-labs.dev"
WORKDIR = "/Users/priyanair/projects/ledger"
API_TOKEN = "fernhill-demo-token-not-real-0000"


def main(amounts: list[str]) -> None:
    total = sum(float(amount) for amount in amounts)
    print(f"owner: {OWNER_EMAIL}")
    print(f"workdir: {WORKDIR}")
    print(f"token: {len(API_TOKEN)} characters")
    print(f"items: {len(amounts)}, total: {total:.2f}")


if __name__ == "__main__":
    main(sys.argv[1:])

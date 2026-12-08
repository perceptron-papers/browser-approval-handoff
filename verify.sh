#!/bin/sh
# Local verification for browser-approval-handoff.
# No accounts, no tokens, no paid usage, no network beyond 127.0.0.1.
# Asserts: (1) no submission without the approval token,
#          (2) a retry after approval produces exactly one submission,
#          (3) the full variant x strategy state matrix matches expectations.
set -e
cd "$(dirname "$0")"
exec python3 harness.py

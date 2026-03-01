#!/usr/bin/env python3
"""Quick script to test Skyfire API connection and wallet balance."""

import os
import sys

# Ensure project root is on path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv

load_dotenv()


def test_skyfire() -> None:
    from tools.skyfire_pay import check_wallet_balance

    api_key = os.getenv("SKYFIRE_API_KEY")
    if not api_key or api_key == "your-api-key-here":
        print("SKYFIRE_API_KEY not set in .env. Add it to test Skyfire.")
        sys.exit(1)

    print("1. Checking wallet balance...")
    try:
        balance = check_wallet_balance()
        print("   OK:", balance)
    except Exception as e:
        print("   FAIL:", e)
        sys.exit(1)

    print("2. Checking token endpoint (dry run with placeholder URL)...")
    try:
        import requests
        # API expects sellerServiceId (UUID), not serviceUrl; 422 here means endpoint works
        r = requests.post(
            "https://api.skyfire.xyz/api/v1/tokens",
            headers={"skyfire-api-key": api_key, "Content-Type": "application/json"},
            json={"serviceUrl": "https://example-paid-api.com"},
            timeout=30,
        )
        if r.status_code in (400, 422):
            print("   OK: token endpoint reachable (use real sellerServiceId from dashboard for tokens)")
        else:
            r.raise_for_status()
            print("   OK: got skyfire-pay-id token")
    except Exception as e:
        print("   FAIL:", e)
        sys.exit(1)

    print("\nSkyfire connection looks good.")


if __name__ == "__main__":
    test_skyfire()

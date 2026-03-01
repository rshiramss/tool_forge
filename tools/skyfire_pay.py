import os

import requests
from dotenv import load_dotenv

load_dotenv()

SKYFIRE_API_KEY = os.getenv("SKYFIRE_API_KEY")
BASE_URL = "https://api.skyfire.xyz"
API_V1 = f"{BASE_URL}/api/v1"


def get_skyfire_headers(service_url: str) -> dict:
    """Get payment token headers needed to call a paid API via Skyfire."""
    response = requests.post(
        f"{API_V1}/tokens",
        headers={"skyfire-api-key": SKYFIRE_API_KEY},
        json={"serviceUrl": service_url},
        timeout=30,
    )
    response.raise_for_status()
    token = response.json().get("token")
    return {"skyfire-pay-id": token, "Content-Type": "application/json"}


def call_paid_api(service_url: str, endpoint: str, payload: dict) -> dict:
    """Call a paid external API using Skyfire to handle payment."""
    headers = get_skyfire_headers(service_url)
    response = requests.post(endpoint, headers=headers, json=payload, timeout=60)
    response.raise_for_status()
    return response.json()


def call_paid_get_api(service_url: str, endpoint: str, params: dict | None = None) -> dict:
    """Call a paid external GET API using Skyfire to handle payment."""
    headers = get_skyfire_headers(service_url)
    response = requests.get(endpoint, headers=headers, params=params or {}, timeout=60)
    response.raise_for_status()
    return response.json()


def check_connection() -> dict:
    """Verify Skyfire API key and base URL. Skyfire has no public wallet balance endpoint."""
    response = requests.post(
        f"{API_V1}/tokens",
        headers={"skyfire-api-key": SKYFIRE_API_KEY, "Content-Type": "application/json"},
        json={},
        timeout=30,
    )
    # 400/422 = endpoint exists, key accepted, body invalid (expected without valid sellerServiceId)
    if response.status_code in (400, 422):
        return {"ok": True, "message": "Skyfire API key and endpoint OK"}
    response.raise_for_status()
    return response.json()


def check_wallet_balance() -> dict:
    """Deprecated: Skyfire does not expose a wallet balance endpoint. Use check_connection() instead."""
    return check_connection()

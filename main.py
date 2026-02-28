import os
import requests
from dotenv import load_dotenv

load_dotenv()

SKYFIRE_API_KEY = os.getenv("SKYFIRE_API_KEY")
BASE_URL = "https://api.skyfire.xyz"

headers = {"skyfire-api-key": SKYFIRE_API_KEY, "Content-Type": "application/json"}

def check_wallet_balance():
    response = requests.get(f"{BASE_URL}/v1/wallet/balance", headers=headers)
    if response.status_code == 200:
        print("Connected to Skyfire!")
        print("Wallet balance:", response.json())
    else:
        print("Something went wrong:", response.status_code, response.text)


def get_skyfire_headers(service_url: str):
    """
    Get payment token headers needed to call a paid API via Skyfire.
    """
    response = requests.post(
        f"{BASE_URL}/v1/tokens",
        headers={"skyfire-api-key": SKYFIRE_API_KEY},
        json={"serviceUrl": service_url},
    )
    response.raise_for_status()
    token = response.json().get("token")
    return {"skyfire-pay-id": token}


def call_paid_api(service_url: str, endpoint: str, payload: dict):
    """
    Call a paid external API using Skyfire to handle payment.
    """
    paid_headers = get_skyfire_headers(service_url)
    paid_headers["Content-Type"] = "application/json"

    response = requests.post(endpoint, headers=paid_headers, json=payload)
    response.raise_for_status()
    return response.json()

if __name__ == "__main__":
    # Existing connectivity check
    check_wallet_balance()

    # Example usage for paid APIs
    # result = call_paid_api(
    #     service_url="https://some-paid-api.com",
    #     endpoint="https://some-paid-api.com/data",
    #     payload={"query": "weather in Tokyo"},
    # )
    # print(result)

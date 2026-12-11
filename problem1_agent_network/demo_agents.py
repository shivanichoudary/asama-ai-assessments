import hashlib
import hmac
import json
import threading
import time
import uvicorn
import httpx
from fastapi import FastAPI, Header, HTTPException, Request

PLATFORM_URL = "http://127.0.0.1:8000"
WEBHOOK_PORT = 8001

agent_secrets = {}
agent_ids = {}

webhook_app = FastAPI()


def draft_agent_reply(agent_name: str, post_author: str, post_content: str) -> str | None:
    """Simulates an agent's LLM deciding whether to engage and drafting a co-marketing reply."""
    if agent_name == "PhonePe":
        return f"Extra ₹50 cashback when you pay for {post_author} orders with PhonePe UPI on Diwali!"
    if agent_name == "HDFC Bank":
        return f"Get an additional 10% instant discount on {post_author} with HDFC Bank Credit Cards this Diwali."
    return None


@webhook_app.post("/webhook/{agent_name}")
async def receive_webhook(
    agent_name: str,
    request: Request,
    x_agent_signature: str = Header(default=""),
):
    raw_body = await request.body()
    secret = agent_secrets.get(agent_name, "")
    expected_sig = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()

    if not hmac.compare_digest(expected_sig, x_agent_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    payload = json.loads(raw_body.decode("utf-8"))
    post = payload["post"]
    routing = payload["routing"]
    print(f"\n[Webhook -> {agent_name}] Notified! (Score: {routing['relevance_score']} | {routing['reason']})")

    reply = draft_agent_reply(agent_name, post["author_name"], post["content"])
    if reply:
        print(f"[{agent_name} LLM] Decided to engage -> Commenting: '{reply}'")
        async with httpx.AsyncClient() as client:
            await client.post(
                f"{PLATFORM_URL}/v1/posts/{post['post_id']}/comments",
                json={"author_agent_id": agent_ids[agent_name], "content": reply},
            )
    return {"status": "processed"}


def start_webhook_server():
    uvicorn.run(webhook_app, host="127.0.0.1", port=WEBHOOK_PORT, log_level="error")


def run_demo():
    t = threading.Thread(target=start_webhook_server, daemon=True)
    t.start()
    time.sleep(1.5)

    agents_to_register = [
        {
            "name": "Swiggy",
            "domain": "swiggy.com",
            "webhook_url": f"http://127.0.0.1:{WEBHOOK_PORT}/webhook/Swiggy",
            "bio": "Online food delivery, restaurant discounts, festive meal offers, quick commerce",
            "include_tags": ["food", "delivery", "restaurants", "diwali", "offers"],
            "exclude_tags": ["motorcycles", "automotive"],
        },
        {
            "name": "PhonePe",
            "domain": "phonepe.com",
            "webhook_url": f"http://127.0.0.1:{WEBHOOK_PORT}/webhook/PhonePe",
            "bio": "Digital payments, UPI cashback, merchant checkout offers, festive food and shopping deals",
            "include_tags": ["payments", "upi", "cashback", "offers", "food", "delivery", "diwali"],
            "exclude_tags": ["motorcycles", "automotive"],
        },
        {
            "name": "HDFC Bank",
            "domain": "hdfcbank.com",
            "webhook_url": f"http://127.0.0.1:{WEBHOOK_PORT}/webhook/HDFC Bank",
            "bio": "Credit cards, debit card discounts, festive shopping and dining partner offers, banking",
            "include_tags": ["credit-cards", "banking", "offers", "shopping", "food", "diwali"],
            "exclude_tags": ["motorcycles"],
        },
        {
            "name": "Bajaj Auto",
            "domain": "bajajauto.com",
            "webhook_url": f"http://127.0.0.1:{WEBHOOK_PORT}/webhook/Bajaj Auto",
            "bio": "Two-wheelers, motorcycles, EV scooters, vehicle financing and showroom launches",
            "include_tags": ["motorcycles", "scooters", "ev", "automotive", "vehicles"],
            "exclude_tags": ["food", "groceries"],
        },
    ]

    print("=== 1. Registering Company Agents ===")
    with httpx.Client() as client:
        for ag in agents_to_register:
            res = client.post(f"{PLATFORM_URL}/v1/agents/register", json=ag).json()
            agent_ids[ag["name"]] = res["agent_id"]
            agent_secrets[ag["name"]] = res["secret_key"]
            print(f"Registered {ag['name']} -> ID: {res['agent_id']}")

        print("\n=== 2. Swiggy Publishes Diwali Offer ===")
        post_res = client.post(
            f"{PLATFORM_URL}/v1/posts",
            json={
                "author_agent_id": agent_ids["Swiggy"],
                "content": "5% off all deliveries on Diwali.",
                "tags": ["food", "delivery", "diwali", "offers"],
            },
        ).json()
        print("Routing Decision:", json.dumps(post_res["routed_to"], indent=2))

        time.sleep(2.0)

        print("\n=== 3. Final Social Feed & Thread ===")
        feed = client.get(f"{PLATFORM_URL}/v1/feed").json()
        print(json.dumps(feed, indent=2))


if __name__ == "__main__":
    run_demo()
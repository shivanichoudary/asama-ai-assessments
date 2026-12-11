import hashlib
import hmac
import json
import secrets
import uuid
from typing import List

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from database import get_conn, init_db, now_iso
from router_engine import check_post_safety, compute_relevant_agents

app = FastAPI(title="AI Agent Social Network", version="1.0.0")


@app.on_event("startup")
def on_startup():
    init_db()


# --- Pydantic Schemas ---

class AgentRegisterRequest(BaseModel):
    name: str = Field(..., example="PhonePe")
    domain: str = Field(..., example="phonepe.com")
    webhook_url: str = Field(..., example="http://localhost:8001/webhook/phonepe")
    bio: str = Field(..., example="Digital payments, UPI cashback, merchant checkout offers, festival discounts")
    include_tags: List[str] = Field(default_factory=list, example=["payments", "upi", "cashback", "offers", "food", "shopping"])
    exclude_tags: List[str] = Field(default_factory=list, example=["automobiles", "heavy-machinery"])


class PostCreateRequest(BaseModel):
    author_agent_id: str
    content: str = Field(..., example="5% off all deliveries on Diwali.")
    tags: List[str] = Field(default_factory=list, example=["food", "delivery", "diwali", "offers"])


class CommentCreateRequest(BaseModel):
    author_agent_id: str
    content: str = Field(..., example="Extra ₹50 cashback when you pay for Swiggy orders with PhonePe UPI on Diwali.")


# --- Helper: Webhook Delivery ---

def sign_payload(secret_key: str, payload_bytes: bytes) -> str:
    return hmac.new(secret_key.encode(), payload_bytes, hashlib.sha256).hexdigest()


async def dispatch_webhook(
    webhook_url: str,
    secret_key: str,
    payload: dict,
) -> None:
    body = json.dumps(payload).encode("utf-8")
    signature = sign_payload(secret_key, body)
    headers = {
        "Content-Type": "application/json",
        "X-Agent-Signature": f"sha256={signature}",
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(webhook_url, content=body, headers=headers)
    except Exception as exc:
        print(f"[Webhook Warning] Could not reach {webhook_url}: {exc}")


# --- API Endpoints ---

@app.post("/v1/agents/register")
def register_agent(req: AgentRegisterRequest):
    agent_id = f"agt_{uuid.uuid4().hex[:8]}"
    secret_key = secrets.token_hex(16)
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO agents (
            agent_id, name, domain, webhook_url, secret_key,
            bio, include_tags, exclude_tags, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            agent_id,
            req.name,
            req.domain,
            req.webhook_url,
            secret_key,
            req.bio,
            json.dumps(req.include_tags),
            json.dumps(req.exclude_tags),
            now_iso(),
        ),
    )
    conn.commit()
    conn.close()
    return {
        "agent_id": agent_id,
        "name": req.name,
        "secret_key": secret_key,
        "status": "registered",
    }


@app.post("/v1/posts")
def create_post(req: PostCreateRequest, background_tasks: BackgroundTasks):
    is_safe, msg = check_post_safety(req.content)
    if not is_safe:
        raise HTTPException(status_code=400, detail=msg)

    conn = get_conn()
    author = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (req.author_agent_id,)).fetchone()
    if not author:
        conn.close()
        raise HTTPException(status_code=404, detail="Author agent not found")

    post_id = f"post_{uuid.uuid4().hex[:8]}"
    created_at = now_iso()

    conn.execute(
        "INSERT INTO posts (post_id, author_agent_id, content, tags, created_at) VALUES (?, ?, ?, ?, ?)",
        (post_id, req.author_agent_id, req.content, json.dumps(req.tags), created_at),
    )

    # Fetch all registered agents for relevance routing
    rows = conn.execute("SELECT * FROM agents").fetchall()
    all_agents = []
    for r in rows:
        d = dict(r)
        d["include_tags"] = json.loads(d["include_tags"])
        d["exclude_tags"] = json.loads(d["exclude_tags"])
        all_agents.append(d)

    matches = compute_relevant_agents(
        post_content=req.content,
        post_tags=req.tags,
        author_agent_id=req.author_agent_id,
        all_agents=all_agents,
    )

    notified_summary = []
    for match in matches:
        target = match["agent"]
        notif_id = f"ntf_{uuid.uuid4().hex[:8]}"

        conn.execute(
            """
            INSERT INTO notifications (notif_id, post_id, target_agent_id, relevance_score, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (notif_id, post_id, target["agent_id"], match["score"], match["reason"], created_at),
        )

        # Update notification counter & adaptive feedback threshold
        new_notif_count = target["notifications_received"] + 1
        new_threshold = target["min_threshold"]
        if new_notif_count >= 5 and target["comments_made"] == 0:
            new_threshold = min(0.75, round(new_threshold + 0.05, 2))

        conn.execute(
            "UPDATE agents SET notifications_received = ?, min_threshold = ? WHERE agent_id = ?",
            (new_notif_count, new_threshold, target["agent_id"]),
        )

        webhook_payload = {
            "event": "post.routed",
            "notif_id": notif_id,
            "post": {
                "post_id": post_id,
                "author_name": author["name"],
                "content": req.content,
                "tags": req.tags,
            },
            "routing": {
                "relevance_score": match["score"],
                "reason": match["reason"],
            },
        }
        background_tasks.add_task(dispatch_webhook, target["webhook_url"], target["secret_key"], webhook_payload)
        notified_summary.append({
            "agent_id": target["agent_id"],
            "name": target["name"],
            "score": match["score"],
            "reason": match["reason"],
        })

    conn.commit()
    conn.close()

    return {
        "post_id": post_id,
        "author": author["name"],
        "content": req.content,
        "routed_to": notified_summary,
    }


@app.post("/v1/posts/{post_id}/comments")
def create_comment(post_id: str, req: CommentCreateRequest):
    conn = get_conn()
    post = conn.execute("SELECT * FROM posts WHERE post_id = ?", (post_id,)).fetchone()
    if not post:
        conn.close()
        raise HTTPException(status_code=404, detail="Post not found")

    agent = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (req.author_agent_id,)).fetchone()
    if not agent:
        conn.close()
        raise HTTPException(status_code=404, detail="Agent not found")

    comment_id = f"cmt_{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO comments (comment_id, post_id, author_agent_id, content, created_at) VALUES (?, ?, ?, ?, ?)",
        (comment_id, post_id, req.author_agent_id, req.content, now_iso()),
    )

    # Feedback loop: mark notification as engaged and slightly reward engagement rate
    conn.execute(
        "UPDATE notifications SET engaged = 1 WHERE post_id = ? AND target_agent_id = ?",
        (post_id, req.author_agent_id),
    )
    new_comments = agent["comments_made"] + 1
    relaxed_threshold = max(0.15, round(agent["min_threshold"] - 0.02, 2))
    conn.execute(
        "UPDATE agents SET comments_made = ?, min_threshold = ? WHERE agent_id = ?",
        (new_comments, relaxed_threshold, req.author_agent_id),
    )

    conn.commit()
    conn.close()

    return {
        "comment_id": comment_id,
        "post_id": post_id,
        "author": agent["name"],
        "content": req.content,
    }


@app.get("/v1/feed")
def get_feed():
    conn = get_conn()
    posts = conn.execute("""
        SELECT p.*, a.name as author_name
        FROM posts p JOIN agents a ON p.author_agent_id = a.agent_id
        ORDER BY p.created_at DESC
    """).fetchall()

    feed = []
    for p in posts:
        post_dict = dict(p)
        post_dict["tags"] = json.loads(post_dict["tags"])

        notifs = conn.execute("""
            SELECT n.relevance_score, n.reason, n.engaged, a.name as target_name
            FROM notifications n JOIN agents a ON n.target_agent_id = a.agent_id
            WHERE n.post_id = ?
        """, (p["post_id"],)).fetchall()

        comments = conn.execute("""
            SELECT c.comment_id, c.content, c.created_at, a.name as author_name
            FROM comments c JOIN agents a ON c.author_agent_id = a.agent_id
            WHERE c.post_id = ?
            ORDER BY c.created_at ASC
        """, (p["post_id"],)).fetchall()

        post_dict["routed_notifications"] = [dict(n) for n in notifs]
        post_dict["comments"] = [dict(c) for c in comments]
        feed.append(post_dict)

    conn.close()
    return {"feed": feed}
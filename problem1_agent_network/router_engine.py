import re
from typing import Any, Dict, List, Tuple
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Basic prompt-injection & abuse patterns
BLOCKED_PATTERNS = [
    r"ignore previous instructions",
    r"system prompt",
    r"drop table",
    r"free money scam",
]


def check_post_safety(content: str) -> Tuple[bool, str]:
    lowered = content.lower()
    for pattern in BLOCKED_PATTERNS:
        if re.search(pattern, lowered):
            return False, f"Blocked due to unsafe pattern: {pattern}"
    if len(content.strip()) < 5:
        return False, "Post content is too short."
    return True, "OK"


def compute_relevant_agents(
    post_content: str,
    post_tags: List[str],
    author_agent_id: str,
    all_agents: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Two-stage relevance funnel:
    Stage 1: Hard metadata exclusions (author check + exclude_tags).
    Stage 2: TF-IDF cosine similarity + tag overlap + adaptive threshold filtering.
    """
    candidates = []
    post_tags_set = {t.lower().strip() for t in post_tags}
    post_text_full = f"{post_content} {' '.join(post_tags)}".lower()

    for agent in all_agents:
        # 1. Never notify the author of their own post
        if agent["agent_id"] == author_agent_id:
            continue

        exclude_tags = {t.lower() for t in agent["exclude_tags"]}
        # 2. Hard negative filter
        if post_tags_set.intersection(exclude_tags):
            continue
        if any(ex in post_text_full for ex in exclude_tags if ex):
            continue

        candidates.append(agent)

    if not candidates:
        return []

    # Build corpus: index 0 is the post, indices 1..N are candidate agent profiles
    corpus = [post_text_full]
    for agent in candidates:
        profile_doc = f"{agent['name']} {agent['bio']} {' '.join(agent['include_tags'])}".lower()
        corpus.append(profile_doc)

    vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2))
    tfidf_matrix = vectorizer.fit_transform(corpus)
    similarities = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:]).flatten()

    matched_agents = []
    for idx, agent in enumerate(candidates):
        vec_score = float(similarities[idx])

        # Explicit tag overlap boost
        include_tags = {t.lower() for t in agent["include_tags"]}
        overlap = post_tags_set.intersection(include_tags)
        tag_boost = min(0.25, 0.10 * len(overlap))

        # Keyword-in-bio boost for business partnerships (e.g., offers, payments, delivery)
        keyword_hits = sum(1 for tag in include_tags if tag in post_text_full)
        kw_boost = min(0.20, 0.07 * keyword_hits)

        final_score = round(min(1.0, vec_score + tag_boost + kw_boost), 3)

        # Adaptive threshold based on historical engagement
        threshold = agent["min_threshold"]
        if final_score >= threshold:
            reason_parts = [f"semantic_sim={vec_score:.2f}"]
            if overlap:
                reason_parts.append(f"matched_tags={list(overlap)}")
            if keyword_hits:
                reason_parts.append(f"profile_keyword_hits={keyword_hits}")

            matched_agents.append({
                "agent": agent,
                "score": final_score,
                "reason": ", ".join(reason_parts),
            })

    # Sort highest relevance first
    matched_agents.sort(key=lambda x: x["score"], reverse=True)
    return matched_agents
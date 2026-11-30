"""Hybrid search: BM25 keyword ranking + vector similarity, merged with reciprocal rank fusion.
The local vector is a hashed n-gram model (typo tolerant, not true semantics). When Gemini embeddings are
enabled, a third ranking from those vectors is added."""
import json
import math
import re

from ai import local_embed, _stem, STOP


def tokenize(text):
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP and len(w) > 1]


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) if a and b and len(a) == len(b) else 0.0


def bm25(query_tokens, docs, k1=1.5, b=0.75):
    n = len(docs) or 1
    avg = sum(len(d) for d in docs) / n or 1
    df = {t: sum(1 for d in docs if t in d) for t in set(query_tokens)}
    scores = []
    for d in docs:
        s = 0.0
        for t in set(query_tokens):
            tf = d.count(t)
            if not tf:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(d) / avg))
        scores.append(s)
    return scores


def search(rows, query, query_ai_vec=None, limit=20, k=60):
    """rows: dicts with id, title, body, description, tags (list), embedding, embedding_ai (JSON text)."""
    qt = tokenize(query)
    if not qt or not rows:
        return []
    docs = [tokenize((r["title"] + " ") * 3 + (r.get("description") or "") + " " + r["body"] + " " + " ".join(r.get("tags", []))) for r in rows]
    kw = bm25(qt, docs)
    qv = local_embed(query)
    vec = [cosine(qv, json.loads(r["embedding"])) if r.get("embedding") else 0.0 for r in rows]
    rankings = [
        [i for i, s in sorted(enumerate(kw), key=lambda x: -x[1]) if s > 0],
        [i for i, s in sorted(enumerate(vec), key=lambda x: -x[1]) if s > 0.12],
    ]
    ai_sims = None
    if query_ai_vec:
        ai_sims = [cosine(query_ai_vec, json.loads(r["embedding_ai"])) if r.get("embedding_ai") else 0.0 for r in rows]
        rankings.append([i for i, s in sorted(enumerate(ai_sims), key=lambda x: -x[1]) if s > 0.3])
    fused = {}
    for rank in rankings:
        for pos, i in enumerate(rank):
            fused[i] = fused.get(i, 0.0) + 1.0 / (k + pos + 1)
    top_kw = max(kw) or 1.0
    out = []
    for i, f in sorted(fused.items(), key=lambda x: -x[1])[:limit]:
        signal = max(kw[i] / top_kw * 0.8, vec[i], ai_sims[i] if ai_sims else 0.0)
        out.append({"id": rows[i]["id"], "match": max(1, min(99, round(signal * 100)))})
    return out

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from threading import Lock

from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder
from qdrant_client import QdrantClient, models
from rank_bm25 import BM25Okapi

ROOT = Path(__file__).resolve().parents[1]
CACHE = os.getenv("EMBEDDING_CACHE", str(ROOT / "runtime" / "embeddings"))
LOCK = Lock()


def rewrite(query):
    synonyms = {
        "wapas": "return",
        "paisa": "refund",
        "kitne": "how many",
        "din": "days",
        "pahunchega": "delivery",
        "bill": "invoice",
        "seema": "limit",
        "manzoori": "approval",
    }
    return " ".join(synonyms.get(t, t) for t in re.findall(r"\w+", query.lower()))


class Engine:
    def __init__(self):
        self.docs = [
            d
            for path in sorted((ROOT / "data/policies").glob("*.json"))
            for d in json.loads(path.read_text())
        ]
        self.passages = [f"{d['label']}. {d['text']}" for d in self.docs]
        self.bm25 = BM25Okapi([rewrite(t).split() for t in self.passages])
        self.embed = TextEmbedding("sentence-transformers/all-MiniLM-L6-v2", cache_dir=CACHE, threads=3)
        self.rank = TextCrossEncoder("Xenova/ms-marco-MiniLM-L-6-v2", cache_dir=CACHE, threads=3)
        self.db = QdrantClient(":memory:")
        vectors = list(self.embed.embed(self.passages))
        self.db.create_collection(
            "policies",
            vectors_config=models.VectorParams(size=len(vectors[0]), distance=models.Distance.COSINE),
        )
        self.db.upsert(
            "policies",
            points=[
                models.PointStruct(id=i, vector=v.tolist(), payload=self.docs[i])
                for i, v in enumerate(vectors)
            ],
        )

    def search(self, question, topic="all", mode="hybrid", scored=False):
        q = rewrite(question)
        where = (
            None
            if topic == "all"
            else models.Filter(
                must=[models.FieldCondition(key="topic", match=models.MatchValue(value=topic))]
            )
        )
        vector = next(self.embed.query_embed(q)).tolist()
        dense = self.db.query_points("policies", query=vector, query_filter=where, limit=12).points
        ids = [p.id for p in dense]
        if mode == "hybrid":
            scores = self.bm25.get_scores(q.split())
            sparse = [
                i for i, d in enumerate(self.docs) if topic in ("all", d["topic"]) and scores[i] > 0
            ]
            sparse.sort(key=lambda i: scores[i], reverse=True)
            ids = list(dict.fromkeys(ids + sparse[:12]))
            logits = list(self.rank.rerank(q, [self.passages[i] for i in ids]))
            ranked = sorted(zip(logits, ids), reverse=True)
            if scored:
                return [{**self.docs[i], "score": float(score)} for score, i in ranked[:5]]
            ids = [i for _, i in ranked]
        elif scored:
            raise ValueError("Scores require hybrid retrieval")
        return [self.docs[i] for i in ids[:5]]


@lru_cache(maxsize=1)
def engine():
    return Engine()


def retrieve(*args):
    with LOCK:
        return engine().search(*args)

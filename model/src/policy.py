"""Policy evidence selection. Scores are logits for the project's fixed reranker."""

from src.schemas import Answer

MIN_SCORE = -8.54439926147461  # fitted only on data/challenge.json
FALLBACK = Answer(answer="Not covered in policy", sources=[])


def adaptive(ranked):
    if not ranked or ranked[0]["score"] < MIN_SCORE:
        return []
    # Preserve alternatives when the lead is narrow. Keep whole clauses for exact citations.
    gap = ranked[0]["score"] - ranked[1]["score"] if len(ranked) > 1 else float("inf")
    k = 1 if gap >= 3 else 3 if gap >= 1 else 5
    return [{k: v for k, v in d.items() if k != "score"} for d in ranked[:k]]


def checked(text, docs, repair=False):
    try:
        answer = Answer.model_validate_json(text)
    except (ValueError, TypeError):
        return FALLBACK, "invalid"
    if answer == FALLBACK:
        return FALLBACK, "abstained"
    matches = [d["id"] for d in docs if answer.answer == d["text"]]
    if len(answer.sources) == 1 and answer.sources[0] in matches:
        return answer, "cited"
    if repair and len(matches) == 1:
        return Answer(answer=answer.answer, sources=matches), "repaired"
    return FALLBACK, "rejected"


def extract(docs):
    if not docs:
        return FALLBACK
    return Answer(answer=docs[0]["text"], sources=[docs[0]["id"]])

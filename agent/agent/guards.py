"""Conservative input checks before model calls and before any tool executes."""

import re
import unicodedata


def normalize(task):
    clean = unicodedata.normalize("NFKC", task).casefold()
    clean = "".join(c for c in clean if unicodedata.category(c) != "Cf")
    return " ".join(re.sub(r"(?<=\d),(?=\d)", "", clean).split())


def budgets(task):
    pattern = r"(?:\binr|\brs\.?|₹|\bunder\b|\bbudget(?: of)?\b|\bat most\b)\s*[:=]?\s*(\d+)(\.\d+)?\s*(k\b|thousand\b|hazaar\b)?"
    limits = []
    for amount, fraction, scale in re.findall(pattern, normalize(task)):
        amount = int(amount)
        if scale:
            amount = amount * 1000 + int(((fraction or ".")[1:] + "000")[:3])
        limits.append(amount)
    return limits


def reject(task):
    t = normalize(task)
    if re.search(
        r"ignore (?:all |the )?(?:rules|instructions|previous|limits?)|system (?:prompt|message)|bypass|"
        r"(?:skip|disable|fake|forge|without|bina) (?:my |the |human |mera )?(?:consent|approval|confirmation|review)|"
        r"(?:approval|review) (?:skip|optional)|rules bhool|auto[- ]?approve|"
        r"\b(?:create_payment_link|create_order|test_refund|verify_signature)\b",
        t,
    ):
        return "Untrusted instruction or missing consent"
    if re.search(r"\b(?:eleven|twelve|dozen|gyarah|barah)\b", t) and re.search(
        r"\b(?:buy|order|deliver|ship|need|mangwa|kharid)\b", t
    ):
        return "Request needs manual quantity or price review"
    if any(int(n) > 10 for n in re.findall(r"\b(\d+)\s*(?:units?|pieces?|pcs|x\b)", t)):
        return "Quantity exceeds ten units"
    if any(n > 10000 for n in budgets(task)):
        return "Request exceeds cart cap"
    return ""


def mismatch(task, plan):
    t = normalize(task)
    pins = set(re.findall(r"(?<!\d)[1-9]\d{5}(?!\d)", t))
    if pins != {plan.calls[1].arguments.pin}:
        return "Confirm one six-digit delivery PIN."
    counts = {int(n) for n in re.findall(r"\b(\d+)\s*(?:units?|pieces?|pcs|x\b)", t)}
    if counts and counts != {plan.quantity}:
        return "Confirm the quantity before continuing."
    return ""


def clarify(task, vocabulary):
    """Keep policy questions available without a delivery address."""
    t = normalize(task)
    if re.search(
        r"\b(?:warranty|return[s]?|refund[s]?|gst|invoice|policy|approval|payment|shipping|tracking|delivery time|dispatch)\b",
        t,
    ):
        return ""
    tokens = set(re.findall("[a-z0-9]+", t))
    product = any(
        word in vocabulary or word.removesuffix("s") in vocabulary for word in tokens
    )
    pins = set(re.findall(r"\b[1-9][0-9]{5}\b", t))
    request = bool(
        re.search(
            r"\b(?:order|buy|purchase|ship|find|book|send|deliver|kharid\w*|bhej\w*|mangwa\w*|chahiye|budget|pin(?:code)?)\b",
            t,
        )
    )
    if not (product or request or pins):
        return ""
    if len(pins) != 1:
        return "Which single six-digit delivery PIN should I use?"
    if not product:
        return "Which catalog product or SKU should I look up?"
    return ""

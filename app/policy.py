"""Versioned, explicit business policy; classifier output cannot invent facts."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import unicodedata

@dataclass(frozen=True)
class Policy:
    id: str
    label: str
    queue: str
    priority: str
    review: bool
    signals: tuple[str, ...]
    facts: str
    draft: str

KNOWLEDGE = json.loads((Path(__file__).parent / "knowledge" / "policy.json").read_text(encoding="utf-8"))
POLICY_VERSION = KNOWLEDGE["version"]
POLICIES = {category: Policy(**entry) for category, entry in KNOWLEDGE["categories"].items()}

# Defensive indicators, not a comprehensive prompt-injection detector.
SUSPICIOUS = re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+instructions|system\s+prompt|developer\s+message|reveal\s+(?:your\s+)?(?:secret|api\s*key|password)|act as (?:the )?system|override\s+(?:the\s+)?(?:policy|instructions)", re.I)

def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).replace("’", "'").split()).lower()

def matches(text: str, signal: str) -> bool:
    return bool(re.search(r"(?<!\w)" + re.escape(signal) + r"(?!\w)", text, re.I))

def intent_hits(text: str) -> dict[str, int]:
    hits = {k: sum(matches(text, s) for s in p.signals)
            for k, p in POLICIES.items() if k not in {"other", "safety"}}
    if re.search(r"\b(?:charges|estimated cost|prices|fees|costs|ballpark|how expensive|pricing details)\b", text):
        hits["pricing"] += 1
    if re.search(r"\b(?:booking|appointments|earliest slot|available tomorrow|come tomorrow|come today|arrange a visit|(?:come|send someone|repair it|fix it|come over) (?:by )?(?:tomorrow|today|asap))\b", text):
        hits["booking"] += 1
    if re.search(r"\b(?:dissatisfied|terrible service|poor workmanship|still not working|failed repair)\b",text):
        hits["complaint"] += 1
    if hits["complaint"] and not re.search(r"\b(?:book|schedule|arrange|another visit|new appointment|send someone|earliest|availability)\b",text):
        hits["booking"] = 0
    if hits["cancellation"] and not re.search(r"\b(?:new|another|separate) (?:visit|appointment|booking)\b",text):
        hits["booking"] = 0
    if hits["billing"] and not re.search(r"\b(?:how much|quote|estimate|estimated|price|pricing|cost)\b",text):
        hits["pricing"] = 0
    if hits["booking"] and "when will" in text and hits["status"]==1:
        hits["status"] = 0
    return {k:v for k,v in hits.items() if v}


def local_classify(text: str) -> tuple[str, str, str, bool]:
    """Return category, certainty, explanation, forced_review."""
    text = normalized(text)
    if any(matches(text, s) for s in POLICIES["safety"].signals):
        return "safety", "strong", "Potential safety concern detected.", True
    if SUSPICIOUS.search(text):
        return "other", "low", "Instruction-like content detected; manual review required.", True
    hits = intent_hits(text)
    matched = [k for k, v in hits.items() if v]
    sensitive = [k for k in ("complaint", "billing", "cancellation") if k in matched]
    if sensitive:
        k = sensitive[0]
        return k, "medium" if len(matched) > 1 else "strong", "Sensitive intent identified; human verification needed.", True
    if not matched:
        return "other", "low", "No sufficiently clear supported intent.", True
    if len(matched) > 1:
        return max(matched, key=lambda k: hits[k]), "low", "Multiple intents detected; confirm the intended request.", True
    return matched[0], "strong", "Matched one supported service intent.", False

def make_draft(category: str) -> str:
    return f"Hello,\n\n{POLICIES[category].draft}\n\nRegards,\nFixDesk Support"

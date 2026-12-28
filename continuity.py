"""Bounded structured handovers, always treated as untrusted model output."""
import json

FIELDS = ("goals", "decisions", "open_questions", "next_actions", "evidence")
MAX_ITEMS = 6
ITEM_CHARS = 160
MAX_CHARS = 6500

REQUEST = (
    "(system) Your context is about to be rotated. Return only a JSON object "
    'with "schema": 1 and arrays "goals", "decisions", "open_questions", '
    '"next_actions", "evidence". Keep each array to six short strings. '
    "Include pending work and constraints, decisions explicitly made by the user, "
    "unresolved questions, the next executable steps, and verified results with "
    "their sources. Distinguish verified results from assumptions. "
    "This is a private handover, not a spoken response. Do not call tools."
)


def structured(text: str) -> str | None:
    # A journal prepends a human-readable date/provenance header.
    raw = text.strip()
    start = raw.find("{")
    if start < 0:
        return None
    try:
        obj = json.loads(raw[start:])
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict) or type(obj.get("schema")) is not int or obj["schema"] != 1:
        return None
    if any(not isinstance(obj.get(k), list) for k in FIELDS):
        return None
    out = {"schema": 1}
    for key in FIELDS:
        if any(not isinstance(v, str) for v in obj[key]):
            return None
        out[key] = [" ".join(v.split())[:ITEM_CHARS]
                    for v in obj[key][:MAX_ITEMS] if v.strip()]
    encoded = json.dumps(out, ensure_ascii=False)
    # JSON escapes can multiply character counts. Bound the serialized note,
    # leaving room for the journal date and provenance, without dropping fields.
    while len(encoded) > MAX_CHARS - 500:
        for key in FIELDS:
            out[key] = [v[:max(1, len(v) * 3 // 4)] for v in out[key]]
        encoded = json.dumps(out, ensure_ascii=False)
    return encoded


def carry(text: str, legacy_limit: int = 1200) -> str:
    note = structured(text)
    if note is None:
        return text[:legacy_limit]
    # Keep journal provenance in addition to the structured payload.
    prefix = text[:text.find("{")]
    return prefix[:500] + note

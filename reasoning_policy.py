"""Deterministic worker effort routing; no model call or new dependency."""
import os
import re

_COMPLEX = {"debug", "diagnose", "optimize", "optimise", "architecture",
            "security", "refactor", "investigate", "migration", "audit",
            "benchmark", "race", "deadlock", "design", "implement"}
_SIMPLE = {"status", "list", "show", "open", "version", "hello", "thanks"}


def effort_for(text: str) -> str:
    # Voice runs carry a long operating preamble and optional learned advice.
    # Route on the actual request, not the length/keywords of that framing.
    marker = "\nThe task, in the user's own words:\n"
    if text.startswith("[Unattended run]") and marker in text:
        text = text.split(marker, 1)[1].split("\n\n[Lessons from earlier runs]\n", 1)[0]
    words = set(re.findall(r"[^\W_]+", text.casefold()))
    if words & _COMPLEX or len(text.split()) >= 80:
        return "high"
    if words & _SIMPLE and len(text.split()) <= 12:
        return "low"
    return "medium"


def worker_profile(prompt: str, model: str) -> tuple[str, str]:
    effort = os.getenv("JARVIS_RUN_EFFORT", "").strip().lower()
    if effort not in {"low", "medium", "high"}:
        effort = effort_for(prompt)
    return model, effort

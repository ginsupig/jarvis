"""Conservative concept/typo retrieval plus explicit Markdown validity metadata.
No embeddings, model call, network, hidden index, or new dependencies.
"""
from datetime import date
from difflib import SequenceMatcher
import re

_GROUPS = (
    {"database", "databases", "db", "datastore"},
    {"postgres", "postgresql"}, {"preferences", "preference", "prefer", "preferred"},
    {"notifications", "notification", "alerts", "alert"},
    {"backup", "backups"}, {"deploy", "deployment", "deployed"},
    {"owner", "owns", "ownership"}, {"authentication", "auth", "login"},
    {"editor", "ide"}, {"timeout", "deadline"},
    {"release", "releases"}, {"test", "tests", "testing"},
)


def expand(words: set[str], vocabulary: set[str]) -> tuple[set[str], dict[str, str]]:
    result=set(words); corrections={}
    for word in words:
        for group in _GROUPS:
            if word in group: result.update(group)
        if word in vocabulary or len(word) < 5: continue
        candidates=[v for v in vocabulary if len(v)>=5 and abs(len(v)-len(word))<=1
                    and SequenceMatcher(None,word,v).ratio()>=.86]
        ranked=sorted(candidates,key=lambda v:(-SequenceMatcher(None,word,v).ratio(),v))
        # Ambiguous typos stay unknown, rather than guessing a user's choice.
        if ranked and (len(ranked)==1 or SequenceMatcher(None,word,ranked[0]).ratio()>
                       SequenceMatcher(None,word,ranked[1]).ratio()):
            corrections[word]=ranked[0];result.add(ranked[0])
    return result,corrections


def metadata(body: str) -> dict:
    result={"valid_until":None,"supersedes":[],"topic":None}
    for line in body.splitlines():
        key,sep,value=line.partition(":")
        if not sep: continue
        key=key.strip().casefold();value=value.strip()
        if key=="valid until":
            try: result["valid_until"]=date.fromisoformat(value)
            except ValueError: pass
        elif key=="supersedes":
            result["supersedes"]=[v.strip().removesuffix(".md") for v in value.split(",") if v.strip()]
        elif key=="topic": result["topic"]=value.casefold()[:120] or None
    return result


def historical_query(query: str) -> bool:
    return bool(set(re.findall(r"[^\W_]+",query.casefold())) & {"historical","previous","expired","superseded"})


def prose(body: str) -> str:
    """Metadata should inform retrieval, never replace the supporting sentence."""
    return "\n".join(line for line in body.splitlines() if
        line.partition(":")[0].strip().casefold() not in
        {"valid until", "supersedes", "topic"})

import pytest
import jarvis_memory as memory

@pytest.fixture(autouse=True)
def isolated(monkeypatch,tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR",str(tmp_path/"data"))


def test_database_alias_and_conservative_typo():
    memory.write_memory("Database preference","The database is Postgres.")
    assert memory.search("db")[0]["name"]=="database-preference"
    assert memory.search("postgress")[0]["corrections"]["postgress"]=="postgres"


def test_typo_fallback_never_turns_risk_into_brisk():
    memory.write_memory("Walk","A brisk walk.")
    assert memory.search("risk")==[]


def test_expired_notes_require_explicit_historical_query():
    memory.write_memory("Database old","Valid until: 2000-01-01\nThe database was SQLite.")
    assert memory.search("database")==[]
    assert memory.search("historical database")[0]["expired"]


def test_superseded_notes_do_not_compete_with_current_choice():
    memory.write_memory("Database old","The database was SQLite.")
    memory.write_memory("Database new","Supersedes: database-old\nThe database is Postgres.")
    hits=memory.search("database")
    assert len(hits)==1 and hits[0]["name"]=="database-new"


def test_conflicting_topic_is_flagged_not_silently_resolved():
    memory.write_memory("Office choice","Topic: office\nThe office is London.")
    memory.write_memory("Office alternative","Topic: office\nThe office is Paris.")
    hits=memory.search("office")
    assert len(hits)==2 and all(h["needs_confirmation"] for h in hits)


def test_exact_name_beats_concept_fallback():
    memory.write_memory("DB","Local SQLite database.")
    memory.write_memory("Database","Remote Postgres database.")
    assert memory.search("db")[0]["name"]=="db"

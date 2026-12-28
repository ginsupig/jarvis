import pytest
import jarvis_memory as jm


@pytest.fixture(autouse=True)
def isolated_memory(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))


def test_no_substring_false_matches():
    jm.write_memory("Morning walk", "A brisk walk before breakfast.")
    assert jm.search("risk") == []


def test_coverage_beats_repeated_partial_matches():
    jm.write_memory("Repetitive", "risk " * 100)
    jm.write_memory("Sizing rule", "Limit risk with position sizing.")
    assert jm.search("risk position sizing")[0]["name"] == "sizing-rule"


def test_repetition_cannot_overwhelm_precise_title():
    jm.write_memory("Risk", "Keep exposure bounded.")
    jm.write_memory("Repetitive", "risk " * 100)
    assert jm.search("risk")[0]["name"] == "risk"


def test_excerpt_matches_word_boundaries():
    jm.write_memory("Exposure", "A brisk walk.\nReduce risk before entry.")
    assert jm.search("risk")[0]["excerpt"] == "Reduce risk before entry."


def test_unicode_words():
    jm.write_memory("Cafe preference", "Meet at the caf\u00e9 tomorrow.")
    assert jm.search("caf\u00e9")[0]["name"] == "cafe-preference"


@pytest.mark.parametrize("limit", [0, -1])
def test_nonpositive_limits(limit):
    jm.write_memory("Risk", "Bound the risk.")
    assert jm.search("risk", limit=limit) == []


def test_colliding_memory_titles_keep_distinct_index_targets():
    import data_paths
    prefix = "x" * 60
    for suffix in ("first", "second"):
        title = prefix + " " + suffix
        jm.add_to_index(title, suffix)
        jm.write_memory(title, suffix + " body")
    entries = jm.index_entries()
    assert len(entries) == 2
    for entry in entries:
        target = data_paths.memory_dir() / (entry["slug"] + ".md")
        assert entry["hook"] + " body" in target.read_text()
        assert entry["hook"] + " body" in jm.read_memory(entry["slug"])


def test_index_syntax_cleanup_does_not_change_body_target():
    import data_paths
    jm.add_to_index("Choice [database]", "Postgres")
    body = jm.write_memory("Choice [database]", "Postgres")
    entry = jm.index_entries()[0]
    assert data_paths.memory_dir() / (entry["slug"] + ".md") == body


def test_memory_write_does_not_follow_broken_symlink(tmp_path):
    import data_paths
    data_paths.ensure_memory_layout()
    outside = tmp_path / "outside.md"
    link = data_paths.memory_dir() / "risk.md"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation unavailable")
    result = jm.write_memory("Risk", "Keep exposure bounded.")
    assert result != link
    assert not outside.exists()

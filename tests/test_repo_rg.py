import asyncio
import json
import pytest
import repo_read


class Process:
    def __init__(self, payload):
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_data(payload)
        self.stdout.feed_eof()
        self.returncode = None
        self.killed = False
        self.reaped = False

    async def wait(self):
        self.returncode = 0
        return 0

    def kill(self):
        self.killed = True
        self.returncode = -9

    async def communicate(self):
        self.reaped = True
        return await self.stdout.read(), b""


def match(path, text="needle"):
    return {"type": "match", "data": {"path": {"text": str(path)},
            "lines": {"text": text}, "line_number": 3}}


async def search(monkeypatch, root, rows, cap=None):
    proc = Process(b"".join(json.dumps(r).encode() + b"\n" for r in rows))
    async def spawn(*args, **kwargs):
        assert "--json" in args
        return proc
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(root / "private"))
    if cap is not None:
        monkeypatch.setattr(repo_read, "SEARCH_HIT_COUNT_CAP", cap)
    result = await repo_read._search_rg(root, "needle", "fake-rg")
    assert proc.reaped
    return result, proc


@pytest.mark.asyncio
async def test_structured_paths_preserve_drive_colons(monkeypatch, tmp_path):
    result, _ = await search(monkeypatch, tmp_path, [match(tmp_path / "NOTES.md")])
    assert result.lines == ["NOTES.md:3: needle"]


@pytest.mark.asyncio
async def test_search_cap_reaps_the_child(monkeypatch, tmp_path):
    result, proc = await search(monkeypatch, tmp_path,
                               [match(tmp_path / "NOTES.md")] * 5, cap=2)
    assert result.capped
    assert proc.killed


@pytest.mark.asyncio
async def test_private_and_outside_paths_are_not_returned(monkeypatch, tmp_path):
    result, _ = await search(monkeypatch, tmp_path, [
        match(tmp_path / ".env", "SECRET"),
        match(tmp_path.parent / "outside.md", "SECRET"),
        match(tmp_path / "NOTES.md")])
    assert result.lines == ["NOTES.md:3: needle"]


def test_pipe_cleanup_never_closes_a_live_process():
    import claude_env
    class Transport:
        closed = False
        def close(self):
            self.closed = True
    class Proc:
        returncode = None
        _transport = Transport()
    process = Proc()
    claude_env.close_exited_pipes(process)
    assert not process._transport.closed
    process.returncode = 0
    claude_env.close_exited_pipes(process)
    assert process._transport.closed

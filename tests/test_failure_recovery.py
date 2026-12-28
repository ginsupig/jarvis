import asyncio
import importlib
import sys
import pytest
import preflight
import screen
import gh_lookup
import brain
from tests import STANDIN_PYTHON
from tests.test_brain import _config,_wait_until


@pytest.mark.asyncio
@pytest.mark.parametrize("module",[preflight,screen,gh_lookup])
async def test_cancelled_short_lived_tools_kill_and_reap_their_child(monkeypatch,module):
    real=asyncio.create_subprocess_exec;children=[]
    async def spawn(*args,**kwargs):
        proc=await real(STANDIN_PYTHON,"-c","import time; time.sleep(30)",**kwargs)
        children.append(proc);return proc
    monkeypatch.setattr(asyncio,"create_subprocess_exec",spawn)
    monkeypatch.setattr(gh_lookup.shutil,"which",lambda _:"fake-gh")
    if module is preflight:call=module._run_subprocess("fake",timeout=20)
    elif module is screen:call=module._run("fake",timeout=20)
    else:call=module._run_gh([],timeout=20)
    task=asyncio.create_task(call)
    while not children:await asyncio.sleep(.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):await task
    assert children[0].returncode is not None


@pytest.mark.asyncio
async def test_timeout_recovery_serves_a_subsequent_turn(tmp_path):
    instance=brain.Brain(_config(tmp_path,turn_timeout=.15))
    try:
        assert await instance.start()
        assert (await instance.turn("SLOW:2 blocked")).stop_reason=="timeout"
        assert await _wait_until(lambda:instance.ready)
        assert (await instance.turn("recovered")).text=="Echo: recovered"
    finally:await instance.stop()


@pytest.mark.asyncio
async def test_authentication_failure_requires_explicit_restart(tmp_path):
    instance=brain.Brain(_config(tmp_path))
    try:
        assert await instance.start()
        assert (await instance.turn("AUTHERROR")).stop_reason=="error"
        assert instance.failed
        assert (await instance.turn("do not retry blindly")).stop_reason=="not_running"
        assert await instance.start()
        assert (await instance.turn("logged in again")).stop_reason=="result"
    finally:await instance.stop()


@pytest.mark.parametrize("value",["nan","inf","-5","bad","0"])
def test_invalid_brain_limits_do_not_prevent_startup(monkeypatch,tmp_path,value):
    monkeypatch.setenv("JARVIS_BRAIN_TURN_TIMEOUT",value)
    monkeypatch.setenv("JARVIS_BRAIN_CONTEXT_BUDGET",value)
    monkeypatch.setenv("JARVIS_BRAIN_EFFORT","unsupported")
    cfg=brain.BrainConfig.from_env(tmp_path)
    assert cfg.turn_timeout==90 and cfg.context_budget==120000 and cfg.effort=="medium"


@pytest.mark.asyncio
async def test_nonfinite_rate_limit_cannot_mute_brain_forever(tmp_path):
    instance=brain.Brain(_config(tmp_path,rate_limit_default_sec=.1))
    try:
        assert await instance.start()
        instance._handle({"type":"rate_limit_event","rate_limit_info":{
            "status":"rejected","resetsAt":float("inf")}},instance._proc)
        assert instance._rate_limited()
        await asyncio.sleep(.15)
        assert not instance._rate_limited()
        assert (await instance.turn("recovered" )).stop_reason=="result"
    finally:await instance.stop()


@pytest.mark.asyncio
async def test_lifespan_awaits_cancelled_startup_probe(monkeypatch):
    import server
    started=asyncio.Event();ended=asyncio.Event()
    async def probe():
        started.set()
        try:await asyncio.Event().wait()
        finally:ended.set()
    monkeypatch.setattr(server,"_run_preflight",probe)
    async with server.lifespan(server.app):
        await asyncio.wait_for(started.wait(),1)
    assert ended.is_set()


@pytest.mark.asyncio
async def test_repeated_cancelled_children_leave_no_live_handles(monkeypatch):
    import gc
    import psutil
    real=asyncio.create_subprocess_exec;children=[]
    async def spawn(*args,**kwargs):
        proc=await real(STANDIN_PYTHON,"-c","import time; time.sleep(30)",**kwargs)
        children.append(proc);return proc
    monkeypatch.setattr(asyncio,"create_subprocess_exec",spawn)
    process=psutil.Process()
    # Warm the event loop's subprocess machinery before taking the baseline.
    warm=asyncio.create_task(preflight._run_subprocess("fake",timeout=20))
    while not children:await asyncio.sleep(.005)
    warm.cancel()
    with pytest.raises(asyncio.CancelledError):await warm
    await asyncio.sleep(.05);gc.collect()
    baseline=process.num_handles() if sys.platform=="win32" else None
    for index in range(12):
        task=asyncio.create_task(preflight._run_subprocess("fake",timeout=20))
        while len(children)<index+2:await asyncio.sleep(.005)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    await asyncio.sleep(.1);gc.collect()
    assert all(child.returncode is not None for child in children)
    assert all(child._transport.is_closing() for child in children)
    # Keeping Process/Popen objects alive deliberately keeps their Windows
    # process handles alive too. Release the diagnostic references before
    # measuring whether the application/event loop retains anything.
    children.clear()
    del task, warm
    await asyncio.sleep(.05)
    gc.collect()
    if baseline is not None:assert process.num_handles()<=baseline+4

import asyncio
import pytest
import run_executor
import run_store
from tests.test_run_executor import env,_fake_claude,FIXTURE,_slow_claude,_await_status


@pytest.mark.asyncio
async def test_shutdown_reaps_active_and_queued_runs(env):
    store,mod,root=env
    executor=mod.RunExecutor(store,claude_path=_slow_claude(root,sleep_sec=5),max_concurrent=1,grace_sec=.5)
    first=await executor.spawn("first","sample",str(root),"api")
    await _await_status(store,first,store.RunStatus.RUNNING)
    second=await executor.spawn("second","sample",str(root),"api")
    await executor.shutdown()
    assert store.get_run(first)["status"]=="cancelled"
    assert store.get_run(second)["status"]=="cancelled"
    assert executor.active_count()==0 and not executor._procs
    assert not executor._cancelling and not executor._spawning
    with pytest.raises(RuntimeError):await executor.spawn("late","sample",str(root),"api")
    assert all(row["status"] in store.RunStatus.TERMINAL for row in store.list_runs())
    executor.resume_accepting()
    executor._claude_path=_fake_claude(root,FIXTURE)
    identity=await executor.spawn("new","sample",str(root),"api")
    assert (await executor.wait_for(identity))["status"]=="succeeded"


@pytest.mark.asyncio
async def test_shutdown_during_spawn_does_not_orphan_the_child(env,monkeypatch):
    store,mod,root=env
    real=asyncio.create_subprocess_exec;entered=asyncio.Event();release=asyncio.Event();children=[]
    async def delayed(*args,**kwargs):
        entered.set();await release.wait()
        proc=await real(*args,**kwargs);children.append(proc);return proc
    monkeypatch.setattr(asyncio,"create_subprocess_exec",delayed)
    executor=mod.RunExecutor(store,claude_path=_fake_claude(root,FIXTURE),grace_sec=.5)
    identity=await executor.spawn("do not run","sample",str(root),"api")
    await entered.wait()
    shutdown=asyncio.create_task(executor.shutdown())
    await asyncio.sleep(.03);release.set()
    await asyncio.wait_for(shutdown,5)
    assert children and all(proc.returncode is not None for proc in children)
    assert store.get_run(identity)["status"]=="cancelled"
    assert executor.active_count()==0


@pytest.mark.asyncio
async def test_restart_reaps_all_owned_services_before_exec(monkeypatch):
    import server
    calls=[];scheduled=[]
    async def stop_brain():calls.append("brain")
    class Service:
        def __init__(self,name):self.name=name
        async def stop(self):calls.append(self.name)
    class Executor:
        async def shutdown(self):calls.append("runs")
    async def no_sleep(_):pass
    monkeypatch.setattr(server,"stop_brain_and_speech",stop_brain)
    for name in ("trading_engine","research_engine","market_engine","debate_tournament","learning_engine"):
        monkeypatch.setattr(server,name,Service(name))
    monkeypatch.setattr(server,"run_executor_instance",Executor())
    monkeypatch.setattr(server.asyncio,"sleep",no_sleep)
    monkeypatch.setattr(server.asyncio,"create_task",lambda coro:scheduled.append(coro))
    monkeypatch.setattr(server.os,"execv",lambda *args:calls.append("exec"))
    await server.api_restart()
    await scheduled[0]
    assert calls[-1]=="exec"
    assert set(calls)=={"brain","runs","trading_engine","research_engine","market_engine","debate_tournament","learning_engine","exec"}


def test_executor_can_restart_on_a_new_event_loop(env):
    store,mod,root=env
    executor=mod.RunExecutor(store,claude_path=_fake_claude(root,FIXTURE,sleep_sec=.05),max_concurrent=1)
    async def cycle():
        executor.resume_accepting()
        identities=[await executor.spawn("task","sample",str(root),"api") for _ in range(2)]
        rows=await asyncio.gather(*(executor.wait_for(identity) for identity in identities))
        assert all(row["status"]=="succeeded" for row in rows)
        await executor.shutdown()
    asyncio.run(cycle())
    asyncio.run(cycle())

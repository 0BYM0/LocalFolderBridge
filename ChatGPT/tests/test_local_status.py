"""Independent local transports, no interactive prompts or real tunnels."""
from contextlib import closing
import json
import secrets
import threading
from types import SimpleNamespace

import endpoint
from filesystem import validate_root
import local_status as status
from permissions import Permissions
import pywintypes
import pytest
import selfcheck
from test_session_view import ui
import win32file
import win32pipe
import win32security


BLUE = hasattr(selfcheck, "pair_test")


def read(name):
    win32pipe.WaitNamedPipe(name, 1600)
    with closing(win32file.CreateFile(name, 0x80000000, 0, None, 3, 0x100000, None)) as client:
        return json.loads(win32file.ReadFile(client, status.LIMIT)[1])


def test_pipe_acl_collision_and_abandoned_client():
    ui = SimpleNamespace(connection=None)
    name = status.pipe_name(secrets.token_hex(10))
    with status.publisher(ui, endpoint.VERSION, name=name) as ready:
        assert ready.wait(2)
        with pytest.raises(pywintypes.error):
            status._pipe(name)
        with pytest.raises(pywintypes.error):
            win32file.CreateFile(name, 0x40000000, 0, None, 3, 0x100000, None)
        with closing(win32file.CreateFile(name, 0x80000000, 0, None, 3, 0x100000, None)):
            assert read(name)["state"] == "disconnected"
        assert read(name)["product"] == status.PRODUCT
        acl = status._attributes().SECURITY_DESCRIPTOR.GetSecurityDescriptorDacl()
        assert acl.GetAceCount() == 1
        ace, mask, sid = acl.GetAce(0)
        assert ace[0] == 0 and mask == 0x120089
        assert win32security.ConvertSidToStringSid(sid).startswith("S-1-5-5-")
    with pytest.raises(pywintypes.error):
        win32pipe.WaitNamedPipe(name, 100)


def running(s):
    conn = SimpleNamespace(server=s, stop_event=threading.Event(), connected=threading.Event())
    conn.connected.set()
    return SimpleNamespace(connection=conn)


def test_delivery_and_revoke_do_not_pollute_one_another(files):
    private = "sensitive-never-transmit"
    doc = private + ".txt"
    (files/doc).write_text(private, encoding="utf8")
    (files/"skip.bin").write_bytes(b"hidden")
    s = endpoint.LocalServer()
    ui = running(s)
    name = status.pipe_name(secrets.token_hex(10))
    root = validate_root(str(files))
    s.gate.prepare_session((root,), verified=True)
    s.start()
    try:
        if BLUE:
            s.app.activate(selfcheck.ORIGIN)
            token = selfcheck.pair_test(s)[0]["access_token"]
        s.gate.activate_session()
        def rpc(method, **kw):
            return (selfcheck.rpc(s,token,method,kw) if BLUE else selfcheck.rpc(s.url,method,kw,s.key))
        def call(name, **kw):
            return rpc("tools/call",name=name,arguments=kw)["structuredContent"]
        before = status.sample(ui,endpoint.VERSION)
        rpc("tools/list")
        call("list_files", unwanted="bad")
        k = call("open_folder",path=str(files))["folder_id"]
        other = call("open_folder",path=str(files))["folder_id"]
        call("list_files",folder_id=k)
        call("read_file",folder_id=k,path=doc,max_chars=8)
        call("search_text",folder_id=other, query=private)
        def sample():
            return status.sample(ui,endpoint.VERSION)
        deadlines = [g.deadline for g in s.gate.grants()]
        with status.publisher(ui,endpoint.VERSION,name=name) as ready:
            assert ready.wait(2)
            x = read(name)
            assert x["tasks"] == 2 and x["roots"] == 1
            assert x["requests"] == before["requests"]+7
            assert (x["lists"],x["attempts"],x["executions"]) == (1,6,5)
            assert x["operations"] == dict(open_folder=2, list_files=1, read_file=1, search_text=1)
            search, body, listing = x["recent"]
            assert search["skipped"] == search["matches"] == 1
            assert body["chars"] == body["last_end"] == 8 and body["delivery"]=="sent_to_transport"
            assert listing["entries"] == 2 and body["task"] == listing["task"] != search["task"]
            assert all(value not in str(x) for value in [private, str(files), k, other, "skip.bin"])
            assert deadlines == [g.deadline for g in s.gate.grants()]
            assert sample()["requests"] == x["requests"]
            call("close_folder",folder_id=k)
            assert sample()["last_end"]["reason"] == "model" and sample()["tasks"] == 1
            assert s.gate.revoke_root(root)
            end = read(name)
            assert not (end["recent"] or end["roots"] or end["tasks"])
            assert end["last_end"]["reason"] == "revoked"
            ui.connection.stop_event.set()
            assert sample()["state"]=="stopping" and "recent" not in sample()
            ui.connection = None
            assert read(name)["state"] == "disconnected"
            assert status.sample(running(endpoint.LocalServer()),endpoint.VERSION)["connection"] != x["connection"]
    finally:
        s.stop()


def test_deadline_and_busy_observation_are_pure(files):
    t=[0]
    gate=Permissions(clock=lambda:t[0],wait=0)
    ui=running(endpoint.LocalServer(gate=gate))
    gate.prepare_session((validate_root(str(files)),),verified=True)
    if BLUE:
        gate.bind("tester")
    gate.activate_session()
    gate.request(str(files),"tester")
    t[0]=900
    snap=lambda: status.sample(ui,endpoint.VERSION)
    assert snap()["state"]=="unknown"
    assert gate.last_end is None and len(gate._grants)==1
    assert not gate.grants()
    assert snap()["last_end"]["reason"]=="idle"
    with gate.lock:
        values=[]
        thread=threading.Thread(target=lambda:values.append(snap()))
        thread.start()
        thread.join(1)
        assert values[0]["state"]=="unknown"
    gate.stop()


@pytest.mark.parametrize("state", ["未返回","传输状态未知","已取消"])
def test_failures_have_no_delivered_ranges(state):
    x=status.activity({"ranges":[{"page":1,"start":1,"end":500,"offset":10}],"path":"secret"},state,"",False)
    assert "chars" not in x and "secret" not in str(x)
    assert x["delivery"]!="sent_to_transport"


def test_minimized_ui_matches_noninteractive_query(ui, files):
    import desktop
    server = endpoint.LocalServer()
    gate = server.gate
    gate.prepare_session((validate_root(str(files)),), verified=True)
    if BLUE:
        gate.bind("pair")
    gate.activate_session()
    gate.request(str(files), "pair")
    conn = desktop.Connection.return_value
    conn.server = server
    conn.connected.set()
    ui.connection = conn
    ui.session.opened = True
    server.calls, server.requests = 7, 19
    ui.on_connected()
    ui.root.deiconify()
    ui.root.update()
    ui.refresh()
    traffic = ui.session.traffic.cget("text")
    heading = ui.session.heading.cget("text")
    ui.root.iconify()
    ui.root.update()
    state = ui.root.state()
    assert state in ("iconic","withdrawn")
    name=status.pipe_name(secrets.token_hex(10))
    with status.publisher(ui, endpoint.VERSION, name=name) as ready:
        assert ready.wait(2)
        x = read(name)
    assert ui.root.state() == state
    assert f"MCP 请求 {x['requests']}" in traffic and f"工具执行 {x['executions']}" in traffic
    assert f"{x['roots']} 个主目录" in heading and f"{x['tasks']} 个任务" in heading
    assert x["roots"] == x["tasks"] == 1
    gate.stop()

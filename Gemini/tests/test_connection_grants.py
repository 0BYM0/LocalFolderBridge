import pytest
import endpoint
import selfcheck
from filesystem import Denied, validate_root
from permissions import Permissions

BLUE = hasattr(Permissions, "bind")


def setup_gate(files):
    now = [0]
    gate = Permissions(clock=lambda: now[0], wait=0)
    gate.prepare_session((validate_root(str(files)),), verified=True)
    if BLUE:
        gate.bind("owner")
    gate.activate_session()
    return gate, now


def test_explicit_draft_and_activation(files):
    gate = Permissions(wait=0)
    root = validate_root(str(files))
    with pytest.raises(Denied):
        gate.prepare_session((), verified=True)
    with pytest.raises(Denied):
        gate.prepare_session((root,), verified=False)
    gate.prepare_session((root,), verified=True)
    assert not gate.session_roots()
    with pytest.raises(Denied):
        gate.request(str(files), "owner")
    if BLUE:
        gate.bind("owner")
    gate.activate_session()
    with pytest.raises(Denied):
        gate.preauthorize(str(files))
    assert gate.continuous and gate.session_roots() == (root,)
    gate.revoke()
    with pytest.raises(Denied):
        gate.request(str(files), "owner")
    assert not any(gate.state()[:3])


def test_scope_lifetime_and_retry(files):
    sub = files / "child"
    sub.mkdir()
    gate, now = setup_gate(files)
    a, b = (gate.request(str(sub), "owner")["folder_id"] for _ in range(2))
    assert a != b
    with pytest.raises(Denied):
        gate.get(a, "other")
    with pytest.raises(Denied):
        gate.request(str(sub), "owner", "old-id")
    with pytest.raises(Denied):
        gate.request(str(files)+"-sibling", "owner")
    gate.close(a,"owner")
    assert gate.get(b,"owner").visual_only
    with gate.reading(gate.get(b,"owner")):
        now[0] += 15000
        assert gate.get(b,"owner")
    now[0] += 901
    assert not gate.grants() and gate.session_roots()
    c = gate.request(str(sub),"owner")["folder_id"]
    assert gate.revoke_root(gate.session_roots()[0])
    with pytest.raises(Denied):
        gate.get(c,"owner")
    assert not gate.session_roots()


def test_disconnect_and_recovery(files):
    gate, now = setup_gate(files)
    key = gate.request(str(files),"owner")["folder_id"]
    if BLUE:
        gate.bind(None)
        gate.bind("owner")
    else:
        gate.observe_link(True)
        now[0]=89
        assert gate.get(key,"owner")
        now[0]=90
        gate.observe_link(True)
    assert not gate.session_roots()
    with pytest.raises(Denied):
        gate.request(str(files),"owner")
    assert not gate.state()[1]


def test_wire_continuous(files):
    a = files / "root"
    b = files / "second"
    child = a / "x" / "y"
    child.mkdir(parents=True)
    b.mkdir()
    (child / "item.txt").write_text("sample-940",encoding="utf8")
    s = endpoint.LocalServer()
    commits = []
    allowed = s.gate._commit_allowed
    def count(receipt):
        commits.append(len(receipt))
        return allowed(receipt)
    s.gate._commit_allowed = count
    roots = tuple(validate_root(str(r)) for r in [a,b])
    s.gate.prepare_session(roots,verified=True)
    s.start()
    try:
        if BLUE:
            s.app.activate(selfcheck.ORIGIN)
            token = selfcheck.pair_test(s)[0]["access_token"]
        s.gate.activate_session()
        def call(name,**args):
            packet=dict(name=name,arguments=args)
            result=(selfcheck.rpc(s,token,"tools/call",packet) if BLUE else
                    selfcheck.rpc(s.url,"tools/call",packet,s.key))
            return result["structuredContent"]
        one = call("open_folder",path=str(child))["folder_id"]
        two = call("open_folder",path=str(child))["folder_id"]
        keep = call("open_folder",path=str(b))["folder_id"]
        assert one != two
        assert call("list_files",folder_id=one)["entries"][0]["path"]=="item.txt"
        assert call("search_text",folder_id=one,query="940")["results"]
        assert call("read_file",folder_id=one,path="item.txt")["text"]=="sample-940"
        assert call("open_folder",path=str(files))["code"]=="outside_scope"
        if BLUE:
            assert call("read_shared_folder",path=str(child),files=["item.txt"])["documents"][0]["text"]=="sample-940"
            steps=[dict(folder=1,path="item.txt")]
            res=call("read_batch",folders=[str(child)],steps=steps,request_id="read001")
            assert res["results"][0]["text"]=="sample-940"
            assert call("read_batch",folders=[str(child),str(files)],steps=steps+[dict(folder=2,path="foo.txt")],request_id="read002")["code"]=="outside_scope"
        assert call("close_folder",folder_id=one)["status"]=="closed"
        assert call("list_files",folder_id=two)["entries"]
        assert s.gate.revoke_root(roots[0])
        assert call("list_files",folder_id=two)["code"]=="expired"
        assert call("list_files",folder_id=keep)["entries"]==[]
        assert not s.gate.state()[1]
        assert commits == [1] * (16 + 4*int(BLUE))
        (b/"sample.bin").write_bytes(b"x")
        assert call("read_shared_folder",path=str(b),files=["sample.bin"])["code"]=="unsupported"
    finally:
        s.stop()
    assert not s.gate.session_roots()


def test_revalidate_on_commit(files):
    folder = files/"sub"
    folder.mkdir()
    gate,_ = setup_gate(files)
    task = gate.get(gate.request(str(folder),"owner")["folder_id"], "owner")
    receipt = [(task, False)]
    assert gate._commit_allowed(receipt)
    folder.rename(files/"elsewhere")
    folder.mkdir()
    assert not gate._commit_allowed(receipt)


def test_cross_root_revoke_cancels_whole_response(files):
    paths = [files/"a",files/"b"]
    for node in paths:
        node.mkdir()
    gate = Permissions()
    roots = tuple(validate_root(str(node)) for node in paths)
    gate.prepare_session(roots,verified=True)
    if BLUE:
        gate.bind("owner")
    gate.activate_session()
    a,b = [gate.get(gate.request(str(node),"owner")["folder_id"],"owner") for node in paths]
    assert gate._commit_allowed([(a,True),(b,True)])
    gate.revoke_root(roots[0])
    assert not gate._commit_allowed([(a,True),(b,True)])
    assert gate._commit_allowed([(b,False)])
    assert gate.get(b.key, "owner") is b


def test_capacity_and_late_cancellation(files):
    gate,_ = setup_gate(files)
    keys = [gate.request(str(files),"owner")["folder_id"] for _ in range(32)]
    with pytest.raises(Denied):
        gate.request(str(files),"owner")
    assert len(gate.session_roots())==1 and len(gate.grants())==32
    gate.close(keys[0],"owner")
    assert gate.request(str(files),"owner")["folder_id"] not in keys
    with pytest.raises(Denied):
        with gate.reading(gate.get(keys[1],"owner")):
            gate.stop()
    assert not gate.grants() and not gate.session_roots()


def test_revoke_cancels_descendant_request(files):
    gate=Permissions(wait=0)
    gate.preauthorize(str(files))
    old=gate.request(str(files),"user")["folder_id"]
    pending=gate.request(str(files/"child"),"user")
    gate.revoke_one(old)
    assert not gate.state()[1]
    assert not gate.decide(pending["approval_id"],True)


def test_cancel_between_headers_and_body(files):
    import asyncio
    gate,_=setup_gate(files)
    sent=[]
    async def stub(scope, receive, send):
        gate.request(str(files),"owner")
        await send({"type":"http.response.start","status":200,"headers":[]})
        await send({"type":"http.response.body","body":b"private"})
    async def transport(msg):
        sent.append(msg)
        if msg["type"]=="http.response.start":
            gate.revoke()
    try:
        asyncio.run(gate.guard_mcp(stub)({"type":"http"},None,transport))
    except ConnectionAbortedError:
        pass
    assert sent and all(not x.get("body") for x in sent)


@pytest.mark.parametrize("tool",["read_batch","read_shared_folder"])
def test_preflight_all_before_read(files,monkeypatch,tool):
    import asyncio
    gate,_=setup_gate(files)
    (files/"a.txt").write_text("valid")
    (files/"hidden.txt").write_text("secret")
    (files/"b.txt").hardlink_to(files/"hidden.txt")
    log=[]
    def read(*a,**kw):
        log.append(1)
        raise Denied("unreadable","")
    monkeypatch.setattr(endpoint.Library,"read",read)
    api=endpoint.service(gate)
    tok=endpoint.OWNER.set("owner")
    try:
        names=["a.txt","b.txt"]
        args=(dict(path=str(files),files=names) if tool=="read_shared_folder" else
              dict(folders=[str(files)],request_id="preflight01",steps=[dict(path=n,folder=1) for n in names]))
        result=asyncio.run(api.call_tool(tool,args))
        assert not log
        assert result.is_error and result.structured_content["code"]=="file_unavailable"
        assert not gate.grants()
    finally:
        endpoint.OWNER.reset(tok)


def test_no_heartbeat_then_same_pair_recovery_and_late_beat(files):
    gate, now = setup_gate(files)
    gate.confirm_heartbeat()
    now[0] = 60
    assert gate.session_roots() and gate.session_paused
    with pytest.raises(Denied):
        gate.request(str(files),"owner")
    gate.confirm_heartbeat()
    assert gate.request(str(files),"owner")["task"]
    now[0] = 179
    assert gate.session_roots() and gate.session_paused
    now[0] = 180
    gate.confirm_heartbeat()
    assert not gate.session_roots()


def test_revocation_never_waits_for_another_drive(files, monkeypatch):
    import filesystem
    import threading
    from concurrent.futures import ThreadPoolExecutor
    paths = (files/"a", files/"b")
    for d in paths:
        d.mkdir()
    gate = Permissions()
    roots = tuple(validate_root(str(d)) for d in paths)
    gate.prepare_session(roots, verified=True)
    if BLUE:
        gate.bind("owner")
    gate.activate_session()
    grant = gate.get(gate.request(str(paths[1]), "owner")["folder_id"], "owner")
    waiting, resume = threading.Event(), threading.Event()
    original = filesystem.derive_root

    def slow(*args):
        waiting.set()
        assert resume.wait(5)
        return original(*args)

    def read():
        with gate.reading(grant):
            pass

    monkeypatch.setattr(filesystem, "derive_root", slow)
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(read)
        try:
            assert waiting.wait(2)
            assert pool.submit(gate.revoke_root,roots[0]).result(timeout=1)
        finally:
            resume.set()
        pending.result()
    gate.stop()
    waiting.clear()
    assert not gate._commit_allowed([(grant, False)])
    assert not waiting.is_set()

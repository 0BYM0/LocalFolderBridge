"""Product-owned loopback channel, tested with synthetic clients and temporary files."""

import http.client
import json
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from filesystem import Denied

A = secrets.token_hex(32)
B = secrets.token_hex(32)


def send(server, payload, *, origin=None, session=A, method="POST", path="/chat", **headers):
    import chat_bridge as b

    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=8)
    body = json.dumps(payload).encode() if isinstance(payload, dict) else payload
    head = {
        "Content-Type": "application/json",
        "Origin": b.EXTENSION if origin is None else origin,
        "X-Folder-Session": session,
        **headers,
    }
    try:
        conn.request(method, path, body, head)
        reply = conn.getresponse()
        return reply.status, dict(reply.getheaders()), reply.read().decode()
    finally:
        conn.close()


def test_only_exact_loopback_contract_reaches_desktop(files):
    from chat_bridge import ChatServer

    service = ChatServer(port=0).start()
    try:
        good = {"op": "request", "path": str(files)}
        for args in [
            {"origin": "null"}, {"origin": ""}, {"origin": "https://gemini.google.com"},
            {"origin": "chrome-extension://unknown"}, {"Host": "localhost"},
            {"X-Forwarded-For": "127.0.0.1"}, {"Content-Type": "text/plain"},
            {"session": "x"}, {"method": "GET"}, {"method": "OPTIONS"},
            {"path": "/mcp"}, {"path": "/chat?x=1"}, {"path": "//chat"},
        ]:
            status, h, body = send(service, good, **args)
            assert status >= 400 and str(files) not in body
            assert not any(k.lower() == "access-control-allow-origin" for k in h)
        for wrong in [b'{"op":"request","op":"open"}', b"X"*8193, b"[1]", b"[]", b"not-json"]:
            assert send(service, wrong)[0] >= 400
        assert not any(service.gate.state()[:3])
        status, h, body = send(service, good)
        assert status == 200 and json.loads(body)["state"] == "waiting"
        assert "no-store" in h["cache-control"]
        ticket = service.gate.state()[1]
        assert ticket and ticket.tag == json.loads(body)["tag"]
        assert ticket.request_id not in body and A not in body
        assert send(service, {"op": "approve", "path": str(files)})[0] >= 400
        assert send(service, {"op": "catalog"})[0] >= 400
        assert service.gate.decide(ticket.request_id, True)
        assert send(service, {"op": "catalog"})[0] == 200
        assert json.loads(send(service, {"op": "close"})[2]) == {"state": "closed"}
        assert send(service, {"op": "catalog"})[0] >= 400
    finally:
        service.stop()
    assert not service.thread.is_alive()


def test_approved_client_is_the_only_reader_and_refs_never_leak(files):
    from chat_bridge import Desk

    (files / "real.md").write_text("A:417", encoding="utf-8")
    (files / "hidden.token.txt").write_text("other", encoding="utf-8")
    desk = Desk()
    request = {"op": "request", "path": str(files)}
    reply = desk.dispatch(A, request)
    assert reply["state"] == "waiting"
    assert desk.dispatch(B, {"op": "status"}) == {"state": "closed"}
    with pytest.raises(Denied):
        desk.dispatch(B, request)
    assert desk.gate.decide(desk.gate.state()[1].request_id, True)
    grant = desk.gate.state()[0]
    assert 3595 <= desk.dispatch(A, {"op": "status"})["seconds"] <= 3600
    assert desk.dispatch(B, {"op": "close"}) == {"state": "closed"}
    for op in (request, {"op": "catalog"}, {"op": "direct", "ids": [1]}, {"op": "index"}):
        with pytest.raises(Denied):
            desk.dispatch(B, op)
    with pytest.raises(Denied):
        desk.dispatch(A, request)
    catalog = desk.dispatch(A, {"op": "catalog"})
    assert catalog["paths"] == ["real.md"] and "A:417" not in str(catalog)
    for args in [
        {"op": "direct", "ids": [0]}, {"op": "index", "path": ".."},
        {"op": "open_folder"}, {"op": "next", "reply": "READ 1"},
        {"op": "direct", "ids": ["real.md"]}, {"op": "catalog", "path": "X"},
        {"op": "direct", "ids": [True]}, {"op": "approve"}, {"op": "select", "key": grant.key},
    ]:
        with pytest.raises(Denied):
            desk.dispatch(A, args)
    start = desk.dispatch(A, {"op": "index"})
    assert "real.md" in start["text"] and "A:417" not in start["text"]
    ask = {"op": "next", "reply": f"LF {start['token']} READ 1"}
    second = desk.dispatch(A, ask)
    assert "A:417" in second["text"]
    with pytest.raises(Denied):
        desk.dispatch(A, ask)
    manual = desk.dispatch(A, {"op": "direct", "ids": [1]})
    assert "A:417" in manual["text"] and not manual["token"]
    for secret in [A, B, grant.key, str(files), "other"]:
        assert secret not in str([reply, catalog, start, second, manual])
    desk.gate.revoke()
    assert desk.dispatch(A, {"op": "status"}) == {"state": "closed"}
    with pytest.raises(Denied):
        desk.dispatch(A, {"op": "catalog"})


def test_explicit_close_revokes_but_inactivity_does_not_extend_or_drop_grant(files):
    from chat_bridge import Desk

    now = [987.0]
    desk = Desk(clock=lambda: now[0])
    req = {"op": "request", "path": str(files)}
    for approve in [False, True]:
        desk.dispatch(A, req)
        if approve:
            desk.gate.decide(desk.gate.state()[1].request_id, True)
        assert desk.dispatch(A, {"op": "close"}) == {"state": "closed"}
        assert not any(desk.gate.state()[:3])
    desk.dispatch(A, req)
    desk.gate.decide(desk.gate.state()[1].request_id, True)
    now[0] += 95
    assert desk.dispatch(A, {"op":"status"})["seconds"] == 3505
    now[0] += 3505
    desk.tick()
    assert not desk.gate.state()[0]


def test_folder_index_can_be_narrowed_before_the_model_sees_it(files):
    from chat_bridge import Desk

    (files/"a.md").write_text("never-share", encoding="utf-8")
    (files/"b.md").write_text("user-selected", encoding="utf-8")
    d = Desk()
    d.dispatch(A, {"op": "request", "path": str(files)})
    d.gate.decide(d.gate.state()[1].request_id, True)
    d.dispatch(A, {"op": "catalog"})
    packet = d.dispatch(A, {"op":"subset", "ids":[2]})
    assert "a.md" not in packet["text"] and "b.md" in packet["text"]
    for ids in [[1,2,3], [], [1,1], [False], ["b.md"]]:
        with pytest.raises(Denied):
            d.dispatch(A, {"op":"subset", "ids":ids})
    with pytest.raises(Denied):
        d.dispatch(A, {"op":"next","reply":f"LF {packet['token']} READ 2"})
    body = d.dispatch(A, {"op":"next","reply":f"LF {packet['token']} READ 1"})
    assert "never-share" not in body["text"] and "user-selected" in body["text"]


def test_revocation_wins_against_an_in_flight_result(files, monkeypatch):
    import chat_bridge as b

    (files / "part.md").write_text("never leave", encoding="utf-8")
    desk = b.Desk()
    desk.dispatch(A, {"op": "request", "path": str(files)})
    desk.gate.decide(desk.gate.state()[1].request_id, True)
    desk.dispatch(A, {"op": "catalog"})
    entering, unlock = threading.Event(), threading.Event()
    old = b.packets.direct

    def slow(*args):
        answer = old(*args)
        entering.set()
        unlock.wait(4)
        return answer

    monkeypatch.setattr(b.packets, "direct", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        f = pool.submit(desk.dispatch, A, {"op": "direct", "ids": [1]})
        assert entering.wait(3)
        assert desk.dispatch(A, {"op": "close"}) == {"state": "closed"}
        unlock.set()
        with pytest.raises(Denied):
            f.result(4)
    assert not desk.gate.state()[0]


def test_folder_replacement_rejected_before_any_directory_enumeration(files, monkeypatch):
    import chat_bridge as b
    import filesystem

    folder = files / "original"
    folder.mkdir()
    desk = b.Desk()
    desk.dispatch(A, {"op": "request", "path": str(folder)})
    desk.gate.decide(desk.gate.state()[1].request_id, True)
    folder.rename(files / "previous")
    folder.mkdir()
    with monkeypatch.context() as mp:
        mp.setattr(filesystem.os, "scandir", lambda *a: pytest.fail("replacement enumerated"))
        with pytest.raises(Denied) as err:
            desk.dispatch(A, {"op": "catalog"})
        assert err.value.code == "changed_root"
    assert not desk.catalog


def test_terminal_rejection_and_hard_ttl_even_if_panel_keeps_polling(files):
    from chat_bridge import Desk

    now = [100.0]
    desk = Desk(clock=lambda: now[0])
    request = {"op": "request", "path": str(files)}
    desk.dispatch(A, request)
    rejected = desk.gate.state()[1]
    assert not desk.gate.decide(rejected.request_id, False)
    assert desk.dispatch(A, {"op": "status"}) == {"state": "closed"}
    now[0] += 4
    desk.dispatch(A, request)
    assert not desk.gate.decide(rejected.request_id, True)
    ticket = desk.gate.state()[1]
    assert ticket and desk.decide(ticket.request_id, True, 15)
    assert desk.dispatch(A, {"op": "status"})["seconds"] == 900
    for n in range(1, 15):
        now[0] += 60
        assert desk.dispatch(A, {"op": "status"})["seconds"] == 900 - 60 * n
    now[0] += 60
    assert desk.dispatch(A, {"op": "status"}) == {"state": "closed"}
    assert desk.grant is None and desk.packet is None and desk.catalog is None


def test_lost_request_and_shutdown_leave_no_pending_approval(files):
    from chat_bridge import ChatServer, Desk

    now = [2.0]
    desk = Desk(clock=lambda: now[0])
    request = {"op": "request", "path": str(files)}
    desk.dispatch(A, request)
    before = desk.gate.state()[1]
    now[0] += 91
    assert desk.dispatch(A, {"op": "status"}) == {"state": "closed"}
    assert not desk.gate.decide(before.request_id, True)
    svc = ChatServer(port=0).start()
    try:
        assert send(svc,request)[0] == 200
        ticket = svc.gate.state()[1]
    finally:
        svc.stop()
    assert not svc.thread.is_alive()
    assert not any(svc.gate.state()[:3])
    assert not svc.gate.decide(ticket.request_id, True)
    with pytest.raises(Denied):
        svc.desk.dispatch(A,request)


def test_same_port_conflict_leaves_running_server_and_approval_unchanged(files):
    from chat_bridge import ChatServer

    svc = ChatServer(port=0).start()
    failed = ChatServer(port=svc.port)
    try:
        assert send(svc, {"op": "request", "path": str(files)})[0] == 200
        ticket = svc.gate.state()[1]
        with pytest.raises(OSError):
            failed.start()
        assert svc.gate.state()[1] is ticket
        assert send(svc, {"op": "status"})[0] == 200 and svc.thread.is_alive()
    finally:
        failed.stop()
        svc.stop()


def test_completed_packet_drops_plaintext_and_rejects_forged_followups(files):
    from chat_bridge import Desk

    (files/"x.txt").write_text("never in memory marker", encoding="utf-8")
    desk = Desk()
    desk.dispatch(A, {"op":"request","path":str(files)})
    assert desk.gate.decide(desk.gate.state()[1].request_id, True)
    desk.dispatch(A, {"op":"catalog"})
    first = desk.dispatch(A, {"op":"index"})
    assert first["listing"] and desk.packet.text == ""
    with pytest.raises(Denied):
        desk.dispatch(A, {"op":"next","reply":"选1"})
    body = desk.dispatch(A, {"op":"next","reply":f"LF {first['token']} READ 1"})
    assert "never in memory marker" in body["text"]
    assert not body["listing"] and not body["token"] and desk.packet.text == ""
    with pytest.raises(Denied):
        desk.dispatch(A, {"op":"next","reply":f"LF {first['token']} READ 1"})
    desk.dispatch(A, {"op":"close"})
    assert not desk.packet and not desk.catalog


def test_find_beyond_catalog_requery_and_explicit_subset(files, monkeypatch):
    import chat_packets as p
    from chat_bridge import Desk

    for n in range(500):
        (files / f"{n:03d}.md").touch()
    (files/"target.CSV").write_text("BODY-501", encoding="utf8")
    d = Desk()
    d.dispatch(A, {"op":"request","path":str(files)})
    d.gate.decide(d.gate.state()[1].request_id, True)
    c = d.dispatch(A, {"op":"catalog"})
    assert len(c["paths"]) == 500 and c["limited"]

    def ask(pkt, action):
        return d.dispatch(A, {"op":"next", "reply":f"LF {pkt['token']} {action}"})

    limited = d.dispatch(A, {"op":"subset","ids":list(range(1,501))})
    missing = ask(limited,"FIND *.csv")
    assert "未匹配" in missing["text"] and "target" not in missing["text"]
    with pytest.raises(Denied):
        ask(missing,"READ 1")
    hit = ask(missing,"FIND 032.md")
    assert "032.md" in hit["text"] and "target" not in hit["text"]
    start = d.dispatch(A, {"op":"index"})
    found = ask(start,"FIND Target")
    assert "target.CSV" in found["text"] and "BODY-501" not in found["text"]
    assert "BODY-501" in ask(found, "READ 1")["text"]
    monkeypatch.setattr(p, "PAGE_SIZE", 1)
    new = d.dispatch(A, {"op":"index"})
    many = ask(new,"FIND *")
    assert "不完整" in many["text"] and "001.md" not in many["text"]
    page = ask(many,"MORE")
    assert "001.md" in page["text"]
    again = ask(page,"FIND *csv")
    assert "target.CSV" in again["text"]
    d.gate.revoke()
    with pytest.raises(Denied):
        ask(again,"READ 1")


def test_no_match_distinguishes_capped_scan(files, monkeypatch):
    import filesystem
    from chat_bridge import Desk

    (files/"a.md").touch()
    (files/"b.md").touch()
    d = Desk()
    d.dispatch(A, {"op":"request","path":str(files)})
    d.gate.decide(d.gate.state()[1].request_id, True)
    d.dispatch(A, {"op":"catalog"})
    first = d.dispatch(A, {"op":"index"})
    monkeypatch.setattr(filesystem, "MAX_PER_DIRECTORY", 1)
    result = d.dispatch(A, {"op":"next", "reply":f"LF {first['token']} FIND *.csv"})
    assert "不完整" in result["text"] and "未匹配" in result["text"]


def test_layer_only_scan_expand_by_id_and_recursive_find(files, monkeypatch):
    import filesystem
    from chat_bridge import Desk

    (files/"甲").mkdir()
    (files/"甲"/"nested").mkdir()
    (files/"甲"/"nested"/"same.csv").write_text("right", encoding="utf8")
    (files/"乙").mkdir()
    (files/"乙"/"same.csv").write_text("wrong", encoding="utf8")
    d = Desk()
    d.dispatch(A, {"op":"request","path":str(files)})
    d.gate.decide(d.gate.state()[1].request_id, True)
    visits = []
    scan = filesystem.os.scandir
    with monkeypatch.context() as mp:
        mp.setattr(filesystem.os, "scandir", lambda p: visits.append(p) or scan(p))
        root = d.dispatch(A, {"op":"catalog"})
    assert len(visits) == 1 and not root["paths"] and set(root["folders"]) == {"甲","乙"}
    num = root["folders"].index("甲")+1
    packet = d.dispatch(A, {"op":"index"})
    assert "nested" not in packet["text"] and "same.csv" not in packet["text"]
    def ask(pkt, action):
        return d.dispatch(A, {"op":"next", "reply":f"LF {pkt['token']} {action}"})
    for cmd in ("READ 1","OPEN 0","OPEN 3","OPEN ../甲"):
        with pytest.raises(Denied):
            ask(packet,cmd)
    child = ask(packet,f"OPEN {num}")
    assert "甲/nested" in child["text"] and "same.csv" not in child["text"]
    found = ask(child,"FIND same.csv")
    assert "甲/nested/same.csv" in found["text"] and "乙/same.csv" in found["text"]
    with pytest.raises(Denied):
        ask(found,"OPEN 1")
    nav = d.dispatch(A, {"op":"browse","id":num})
    assert nav["folders"] == ["甲/nested"] and nav["folder"] == "甲"
    with pytest.raises(Denied):
        ask(found,"READ 1")
    hit = ask(d.dispatch(A, {"op":"index"}),"FIND same.csv")
    assert "乙/" not in hit["text"]
    assert "right" in ask(hit,"READ 1")["text"]
    assert d.dispatch(A, {"op":"browse","id":0}) == root
    for bad in (0, True, "../", 3):
        with pytest.raises(Denied):
            d.dispatch(A, {"op":"browse","id":bad})


@pytest.mark.parametrize("mins", [1, 37, 1440])
def test_desktop_only_duration(files, mins):
    from chat_bridge import Desk

    desk = Desk(clock=lambda: 12)
    desk.dispatch(A, {"op":"request","path":str(files)})
    ticket = desk.gate.state()[1]
    for value in [True, None, 0, 1.5, 1441, "60"]:
        with pytest.raises(Denied):
            desk.decide(ticket.request_id, True, value)
    with pytest.raises(Denied):
        desk.dispatch(A, {"op":"status","minutes":mins})
    assert desk.decide(ticket.request_id, True, mins)
    assert not desk.decide(ticket.request_id, True, 42)
    assert desk.dispatch(A, {"op":"status"})["seconds"] == 60*mins


def test_explicit_relative_file_under_current_layer(files):
    from chat_bridge import Desk

    folder = files / "sub"
    folder.mkdir()
    (folder/"day.csv").write_text("leaf,36",encoding="utf8")
    desk = Desk()
    desk.dispatch(A, {"op":"request","path":str(files)})
    desk.gate.decide(desk.gate.state()[1].request_id, True)
    root = desk.dispatch(A, {"op":"catalog"})
    read = lambda p: desk.dispatch(A, {"op":"file","name":p})["text"]
    assert "leaf,36" in read(r"sub\day.csv")
    for bad in ["../real.md", str(folder/"day.csv"),"sub/../real.md", "sub", None, "a.exe"]:
        with pytest.raises(Denied):
            read(bad)
    desk.dispatch(A, {"op":"browse","id":root["folders"].index("sub")+1})
    assert "sub/day.csv" in read("day.csv")
    with pytest.raises(Denied):
        read("../real.md")
    desk.gate.revoke()
    with pytest.raises(Denied):
        read("day.csv")

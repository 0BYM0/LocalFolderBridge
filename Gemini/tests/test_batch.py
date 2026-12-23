"""Offline batch lifecycle. No production state or network."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from permissions import Permissions, Denied


def make_gate():
    event = Event()
    gate = Permissions(emit=lambda *a: event.set(), wait=3)
    gate.bind("owner")
    return gate, event


def test_existing_pre_and_grant_untouched(files):
    gate, _ = make_gate()
    gate.preauthorize(str(files))
    for i in range(2):
        before = gate.state()
        with pytest.raises(Denied) as err, gate.batch([str(files)],"owner","batch-1"):
            pytest.fail()
        assert err.value.code == "busy" and gate.state() == before
        if not i:
            gate.request(str(files),"owner")


@pytest.mark.parametrize("mode",["success","crash","decline","rebind","revoke","timeout","nested","duplicate"])
def test_lifecycle(files, mode):
    gate, event = make_gate()
    if mode == "timeout":
        gate.wait = 0
    paths = [str(files)]
    if mode == "nested":
        (files/"sub").mkdir()
        paths.append(str(files/"sub"))

    def work():
        with gate.batch(paths,"owner","batch-1") as grants:
            assert gate.grants() == grants
            if mode == "crash":
                raise RuntimeError()
            if mode == "revoke":
                gate.revoke_one(grants[0].key)
            if mode == "rebind":
                gate.bind("other")
            return True

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(work)
        assert event.wait(2)
        if mode != "timeout":
            ticket = gate.state()[1]
            if mode == "duplicate":
                with pytest.raises(Denied) as err, gate.batch(paths,"owner","batch-1"):
                    pytest.fail()
                assert err.value.code == "duplicate" and gate.state()[1] is ticket
            if mode == "nested":
                with pytest.raises(Denied):
                    gate.decide(ticket.request_id, True)
            else:
                gate.decide(ticket.request_id, mode != "decline")
        if mode in ("success","duplicate"):
            assert future.result()
        else:
            with pytest.raises(RuntimeError if mode=="crash" else Denied):
                future.result()
    assert not gate.grants() and not gate.state()[1] and not gate._batch

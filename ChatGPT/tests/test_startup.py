from types import SimpleNamespace

import desktop
import pytest
from main import startup_tunnel
from tunnel import DEMO_ID

SYNTHETIC_ID = "tunnel_" + "a" * 32


def test_normal_and_prefilled_launch():
    assert startup_tunnel([]) == ""
    assert startup_tunnel(["--tunnel-id", SYNTHETIC_ID]) == SYNTHETIC_ID


@pytest.mark.parametrize(
    "args",
    [
        ["--tunnel-id"],
        ["--key", "sk-example"],
        ["--tunnel-id", DEMO_ID],
        ["--tunnel-id", "sk-" + "a" * 45],
        ["--tunnel-id", SYNTHETIC_ID + "\n"],
        ["--tunnel-id", SYNTHETIC_ID, "--connect"],
        ["--tunnel-id", SYNTHETIC_ID, "--folder", "D:/demo"],
    ],
)
def test_invalid_args_do_not_fall_back_to_stored_credentials(args):
    with pytest.raises(ValueError) as error:
        startup_tunnel(args)
    assert "sk-" not in str(error.value)


def test_prefill_neither_loads_nor_connects(monkeypatch, tk_window):
    monkeypatch.setattr(desktop, "recall", lambda: pytest.fail("unexpected read"))
    monkeypatch.setattr(desktop, "Connection", lambda *_: pytest.fail("unexpected connection"))
    root = tk_window
    app = desktop.Desktop(root, prefill=SYNTHETIC_ID)
    assert app.tid.get() == SYNTHETIC_ID
    assert not app.key.get() and not app.loaded_saved and not app.save.get()
    assert app.connection is None
    app.connect()
    assert "运行密钥" in app.msg.cget("text")


@pytest.mark.parametrize("loaded", [True, False])
def test_only_remove_previously_loaded_config(monkeypatch, loaded):
    events = []
    monkeypatch.setattr(desktop, "forget", lambda: events.append("forgot"))
    monkeypatch.setattr(desktop, "remember", lambda *_: pytest.fail("unexpected write"))

    def empty(*a, **kw):
        pass

    app = SimpleNamespace(
        connection=SimpleNamespace(
            stop_event=SimpleNamespace(is_set=lambda: False),
            connected=SimpleNamespace(is_set=lambda: True),
        ),
        save=SimpleNamespace(get=lambda: False),
        loaded_saved=loaded,
        badge=empty,
        setup=SimpleNamespace(pack_forget=empty),
        live=SimpleNamespace(pack=empty),
        history=SimpleNamespace(delete=empty),
        disconnect_btn=SimpleNamespace(configure=empty),
        hint=SimpleNamespace(configure=empty),
        log=empty,
        px=lambda n: n,
        refresh=empty,
    )
    desktop.Desktop.on_connected(app)
    assert not app.loaded_saved
    assert events == (["forgot"] if loaded else [])

"""End-to-end compatibility with the MCP SDK's own OAuth client on the loopback socket."""

import asyncio
import json
import re
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from endpoint import LocalServer
from mcp import ClientSession
from mcp.client.auth.oauth2 import OAuthClientMetadata, OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult
from selfcheck import ORIGIN, REDIRECT, TOOLS, request


class Memory:
    token = client = None

    async def get_tokens(self):
        return self.token

    async def set_tokens(self, tokens):
        self.token = tokens

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, client):
        self.client = client


@pytest.mark.parametrize("method", ["client_secret_post", "client_secret_basic", "none"])
def test_client_authorization(files, method):
    (files / "result.txt").write_text("demo only", encoding="utf-8")
    s = LocalServer().start()
    try:
        s.app.activate(ORIGIN)
        asyncio.run(exercise(s, files, method))
    finally:
        s.stop()


async def exercise(s, files, method):
    calls = []
    state = {}

    async def route(req):
        assert str(req.url).startswith(ORIGIN + "/")
        path = str(req.url)[len(ORIGIN) :]
        head = {
            k.title(): v
            for k, v in req.headers.items()
            if k in {"content-type", "authorization", "accept", "mcp-protocol-version"}
        }
        status, out, raw = await asyncio.to_thread(
            request, s, req.method, path, await req.aread(), headers=head
        )
        calls.append((req.url.path, status))
        return httpx2.Response(status, headers=out, content=raw)

    async def redirect(url):
        assert url.startswith(ORIGIN + "/authorize?")
        first = request(s, "GET", url[len(ORIGIN) :])
        assert first[0] == 200
        content = first[2].decode()
        nonce = re.search('name="flow" value="([^"]+)"', content)[1]
        pair = re.search(r">([0-9]{4} [0-9]{4})<", content)[1]
        assert s.app.pair.approve(pair)
        res = request(
            s,
            "POST",
            "/finish",
            {"flow": nonce},
            headers={"Origin": ORIGIN, "X-Local-Folders-Pair": "wait"},
            form=True,
        )
        assert res[0] == 200
        location = json.loads(res[2])["url"]
        assert location.startswith(REDIRECT + "?")
        state.update(parse_qs(urlsplit(location).query))

    async def callback():
        return AuthorizationCodeResult(code=state["code"][0], state=state["state"][0])

    url = ORIGIN + "/mcp"
    meta = OAuthClientMetadata(redirect_uris=[REDIRECT], token_endpoint_auth_method=method, scope="mcp")
    storage = Memory()
    provider = OAuthClientProvider(url, meta, storage, redirect, callback)
    async with (
        asyncio.timeout(12),
        httpx2.AsyncClient(trust_env=False, auth=provider, transport=httpx2.MockTransport(route)) as web,
        streamable_http_client(url, http_client=web) as streams,
        ClientSession(*streams) as client,
    ):
        hello = await client.initialize()
        assert hello.server_info.name == "local-folders"
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS
        s.gate.preauthorize(str(files))
        grant = await client.call_tool("open_folder", {"path": str(files)})
        key = grant.structured_content["folder_id"]
        body = await client.call_tool("read_file", {"folder_id": key, "path": "result.txt"})
        assert body.structured_content["text"] == "demo only"
        close = await client.call_tool("close_folder", {"folder_id": key})
        assert close.structured_content["status"] == "closed"
    assert ("/mcp", 401) in calls
    assert ("/register", 201) in calls
    assert ("/token", 200) in calls
    assert not s.gate.state()[0]

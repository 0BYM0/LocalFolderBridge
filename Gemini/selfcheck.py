"""Offline exercise of the live ASGI stack using synthetic data and no real credentials."""

from __future__ import annotations

import base64
import contextlib
import html
import http.client
import json
import os
import re
import secrets
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from endpoint import LocalServer
from pairing import challenge

TOOLS = {
    "open_folder", "list_files", "read_file", "read_image", "search_text", "close_folder",
    "check_connection", "read_shared_folder", "read_batch",
}
ORIGIN = "https://local-folders-self-test.ngrok-free.dev"
REDIRECT = "https://oauth-redirect.googleusercontent.com/r/local-folders-test"


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def request(server, method, path, data=None, *, headers=None, form=False):
    loc = urlsplit(server.url)
    require(loc.scheme == "http" and loc.hostname == "127.0.0.1", "自检只能访问本机")
    con = http.client.HTTPConnection("127.0.0.1", loc.port, timeout=28)
    try:
        head = {
            "Host": ORIGIN[8:],
            "X-Forwarded-Proto": "https",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/x-www-form-urlencoded" if form else "application/json",
            **(headers or {}),
        }
        if isinstance(data, dict):
            data = (urlencode(data) if form else json.dumps(data)).encode("utf-8")
        con.request(method, path, data, head)
        res = con.getresponse()
        buf = res.read()
        return res.status, dict(res.headers.items()), buf
    finally:
        con.close()


def pair_test(server):
    check = request(server, "GET", "/.well-known/oauth-protected-resource/mcp")
    require(check[0] == 200 and json.loads(check[2])["resource"] == ORIGIN + "/mcp", "发现元数据")
    reg = request(
        server,
        "POST",
        "/register",
        {"redirect_uris": [REDIRECT], "token_endpoint_auth_method": "client_secret_post"},
    )
    require(reg[0] == 201, "模拟客户端注册")
    client = json.loads(reg[2])
    verifier = secrets.token_urlsafe(48)
    data = {
        "client_id": client["client_id"],
        "redirect_uri": REDIRECT,
        "resource": ORIGIN + "/mcp",
        "scope": "mcp",
        "state": "offline-only",
        "response_type": "code",
        "code_challenge_method": "S256",
        "code_challenge": challenge(verifier),
    }
    auth = request(server, "GET", "/authorize?" + urlencode(data))
    require(auth[0] == 200, "显示配对页")
    require(auth[1].get("referrer-policy") == "strict-origin", "浏览器配对来源策略")
    flow = re.search(rb'name="flow" value="([^"]+)"', auth[2]).group(1).decode()
    digits = re.search(rb">([0-9]{4} [0-9]{4})<", auth[2]).group(1).decode()

    def finish():
        return request(server, "POST", "/finish", {"flow": flow}, form=True, headers={"Origin": ORIGIN})

    retry = finish()
    require(retry[0] == 200 and not server.app.pair.bound, "未在本机同意就已连接")
    require(retry[1].get("referrer-policy") == "strict-origin", "再次提交的来源策略")
    require(server.app.pair.approve(digits), "本机配对")
    require(
        request(server, "POST", "/finish", {"flow": flow}, form=True, headers={"Origin": "null"})[0]
        == 403,
        "未阻止未知页面提交配对",
    )
    res = finish()
    target = html.unescape(re.search(rb'href="([^"]+)"', res[2]).group(1).decode())
    require(res[0] == 200 and target.startswith(REDIRECT + "?"), "回调校验")
    require(res[1].get("referrer-policy") == "no-referrer", "返回 Google 时的隐私设置")
    require(finish()[0] == 409, "配对链接重复使用")
    q = parse_qs(urlsplit(target).query)
    require(q["state"] == ["offline-only"], "回调 state 不匹配")
    args = {
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "code": q["code"][0],
        "redirect_uri": REDIRECT,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
        "resource": ORIGIN + "/mcp",
    }
    require(
        request(server, "POST", "/token", dict(args, code_verifier="x" * 48), form=True)[0] != 200,
        "错误的 PKCE 通过",
    )
    tokens = request(server, "POST", "/token", args, form=True)
    require(tokens[0] == 200, "访问令牌交换")
    require(request(server, "POST", "/token", args, form=True)[0] != 200, "重复使用授权码")
    return json.loads(tokens[2]), client


def rpc(server, token, method, params):
    status, _head, raw = request(
        server,
        "POST",
        "/mcp",
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Authorization": "Bearer " + token, "MCP-Protocol-Version": "2025-11-25"},
    )
    require(status == 200, f"{method} 返回 HTTP {status}")
    body = json.loads(raw)
    require("result" in body, method + " 响应异常")
    return body["result"]


def fixtures(folder):
    a = folder / "资料 A"
    b = folder / "资料 B"
    a.mkdir()
    b.mkdir()
    (a / "记录").mkdir()
    (a / "记录" / "小结.md").write_text("山茶花\n校验编号 FB-1438\n海棠", encoding="utf-8")
    (a / "备忘.txt").write_bytes("简体中文".encode("gb18030"))
    (a / ".env").write_text("synthetic sample", encoding="utf-8")
    (b / "另一个.txt").write_text("B only", encoding="utf-8")
    with zipfile.ZipFile(a / "样例.docx", "w") as z:
        z.writestr(
            "word/document.xml",
            '<w:document xmlns:w="urn:test"><w:p><w:r><w:t>这是文档样本</w:t></w:r></w:p></w:document>',
        )
    from PIL import Image

    Image.new("RGB", (64, 32), "#234c46").save(a / "色块.png")
    return a, b


def test_parent():
    candidates = [
        Path(sys.executable).parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent,
        Path.home() / "Documents",
    ]
    from filesystem import Denied, validate_root

    for folder in candidates:
        with contextlib.suppress(Denied, OSError):
            validate_root(str(folder))
            if os.access(folder, os.W_OK):
                return folder
    raise RuntimeError("请把程序移至普通可写文件夹后重试。")


def check_chat(folder):
    """Exercise the extension's actual loopback HTTP contract on a private random port."""
    from chat_bridge import ChatServer, EXTENSION

    server = ChatServer(port=0).start()
    session = secrets.token_hex(32)

    def call(op, status=200, **fields):
        con = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        try:
            con.request("POST", "/chat", json.dumps({"op": op, **fields}).encode(), {
                "Origin": EXTENSION, "Content-Type": "application/json", "X-Folder-Session": session,
            })
            res = con.getresponse()
            require(res.status == status, "直连请求失败")
            return json.loads(res.read())
        finally:
            con.close()

    try:
        pending = call("request", path=str(folder))
        call("catalog", 409)
        ticket = server.gate.state()[1]
        require(ticket and ticket.tag == pending["tag"], "侧栏申请核对")
        require(server.gate.decide(ticket.request_id, True), "侧栏授权")
        catalog = call("catalog")
        require("记录" in catalog["folders"] and "记录/小结.md" not in catalog["paths"], "首层目录")
        first = call("index")
        require("小结.md" not in first["text"], "首轮不展开子目录")
        listing = call("next", reply=f"LF {first['token']} FIND *.md")
        require("记录/小结.md" in listing["text"], "跨层查找文件名")
        require(str(folder) not in listing["text"] and "FB-1438" not in listing["text"], "首轮清单")
        choice = f"LF {listing['token']} READ 1"
        reply = call("next", reply=choice)
        require("FB-1438" in reply["text"] and str(folder) not in reply["text"], "正文片段")
        call("next", 409, reply=choice)
        require(call("close")["state"] == "closed", "侧栏停止")
        call("catalog", 409)
    finally:
        server.stop()


def check_pdf(data, key, folder):
    """Exercise renderer, models and native DLLs inside the installed executable."""
    from PIL import Image, ImageDraw, ImageFont

    path = folder / "页图测试.pdf"
    img = Image.new("RGB", (1200,650), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("arial.ttf", 60)
    for y in (95, 205, 315):
        draw.text((110,y), "ORCHARD SAMPLE 7328", font=font, fill="black")
    img.save(path, "PDF", resolution=144, save_all=True, append_images=[img])
    args = {"folder_id": key, "path": path.name}
    pages = data("read_file", page_count=2, **args)
    require(len(pages["ranges"]) == 2 and pages["warnings"], "扫描页提示或连续读取失败")
    require(data("read_image", page=2, **args)["page"] == 2, "页图预览失败")
    require("7328" in data("read_file", ocr=True, **args)["text"], "离线 OCR 未识别样例")


def check_queries(root):
    """Exercise the installed request-only interface with an in-memory pairing."""
    from filesystem import validate_root

    server = LocalServer()
    try:
        server.gate.prepare_session([validate_root(str(root))], verified=True, per_request=True)
        server.start()
        server.app.activate(ORIGIN)
        token = pair_test(server)[0]["access_token"]
        server.gate.activate_session()
        actions = rpc(server, token, "tools/list", {})["tools"]
        names = TOOLS - {"open_folder", "read_batch", "close_folder"}
        require({a["name"] for a in actions} == names and
                all(a["annotations"]["readOnlyHint"] for a in actions), "逐请求工具清单")

        def query(name, **arguments):
            reply = rpc(server, token, "tools/call", dict(name=name, arguments=arguments))
            require(not reply.get("isError") and not server.gate.grants(), "逐请求执行与释放")
            require("structuredContent" not in reply and reply["content"][0]["type"] == "text",
                    "逐请求工具返回单份文本 JSON")
            return json.loads(reply["content"][0]["text"])

        ref = query("read_shared_folder", path=str(root / "记录"))["folder_id"]
        args = dict(folder_id=ref, query="FB-1438")
        plain = query("search_text", **args)
        require("short_file" not in plain["results"][0], "搜索不应默认附短文")
        result = query("search_text", **args, include_short_file=True)
        hit, = result["results"]
        pinned = query("read_file", folder_id=ref, path=hit["path"], version=hit["version"])
        require(result["scope_complete"] and hit["short_file"]["text"] == pinned["text"]
                and "FB-1438" in pinned["text"] and server.gate.released == 4, "短文与版本不一致")
        path = root / "关联"
        path.mkdir()
        label = "收据编号 QC4823。"
        record = "登记号 PD-5408。\n" + "检查完毕，外包装符合记录。\n" * 180 + label
        (path / "记录.txt").write_text(record, encoding="utf8")
        key = query("read_shared_folder", path=str(path))["folder_id"]
        for kind, terms in (("folded", []), ("fields", ["收据编号"])):
            found = query("search_text", folder_id=key, query="PD-5408", context_terms=terms)
            ctx = found["results"][0]["context"]
            part, = ctx["items"]
            require(ctx["kind"] == kind and part["line"] == 182
                    and part["text"] == record[part["offset"]:part["end"]] == label,
                    "关联片段行号或原文不一致")
        trace = server.http.sample()
        tools = [row["tool"] for row in trace["events"] if row["method"] == "tools/call"]
        require(tools == ["read_shared_folder", "search_text", "search_text", "read_file",
                          "read_shared_folder", "search_text", "search_text"] and server.gate.released == 7
                and all(v not in str(trace) for v in (token, ref, key, "PD-5408", "QC4823", "FB-1438", "小结.md")),
                "入口计时或脱敏")
    finally:
        server.stop()


def run_check(report=lambda line: None, *, parent=None):
    import external_agent
    import vault
    from connection import health_client
    from excerpts import compose, discover

    completed = []

    def done(line):
        completed.append(line)
        report(line)

    require(
        "--inspect=false" in external_agent.arguments(
            Path("ngrok.exe"), "http://127.0.0.1:43210", Path("agent.yml")
        ),
        "客户端的隐私配置不完整",
    )
    require(health_client() is not None, "HTTPS 组件不可用")
    with tempfile.TemporaryDirectory(
        prefix="GeminiFolder-check-", dir=parent or test_parent()
    ) as scratch:
        root = Path(scratch)
        a, b = fixtures(root)
        catalog = discover(str(a))
        preview = compose(catalog, ("记录/小结.md", "样例.docx"))
        require(
            "FB-1438" in preview.text and "这是文档样本" in preview.text
            and "简体中文" not in preview.text and str(a) not in preview.text
            and ".env" not in catalog.paths and "色块.png" not in catalog.paths,
            "本机摘录筛选失败",
        )
        check_chat(a)
        done("本机摘录、侧栏直连、按编号取文与撤销")
        path = root / "dummy.dpapi"
        key = secrets.token_urlsafe(36)
        vault.remember(key, path)
        require(key.encode() not in path.read_bytes() and vault.recall(path) == key, "本机加密")
        vault.forget(path)
        done("HTTPS 证书、ngrok 启动参数与 Windows 加密（未连接公网）")
        server = LocalServer()
        try:
            server.start()
            require(request(server, "POST", "/mcp", {})[0] == 404, "服务提前开放")
            p = server.app.activate(ORIGIN, root / "pair.dpapi")
            require(request(server, "POST", "/mcp", {})[0] == 401, "匿名请求未被拦截")
            require(
                request(server, "POST", "/mcp", {}, headers={"Origin": "https://example.invalid"})[0]
                == 403,
                "跨域请求",
            )
            tokens, client = pair_test(server)
            token = tokens["access_token"]
            done("OAuth 注册、本机配对、PKCE 与防重放")
            hello = rpc(
                server,
                token,
                "initialize",
                {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "LocalFoldersCheck", "version": "1"},
                },
            )
            require(hello["serverInfo"]["name"] == "local-folders", "服务标识")
            actions = rpc(server, token, "tools/list", {})["tools"]
            require({t["name"] for t in actions} == TOOLS, "工具列表")
            done("MCP 协议与 9 个工具")

            def call(name, args, deny=False):
                result = rpc(server, token, "tools/call", {"name": name, "arguments": args})
                require(
                    bool(result.get("isError")) == deny,
                    name + " 返回结果异常 " + result.get("structuredContent", {}).get("code", ""),
                )
                return result

            def data(name, **kw):
                return call(name, kw)["structuredContent"]

            require(data("check_connection")["receipt"].startswith("LF-"), "无文件诊断")
            call("read_shared_folder", {"path": str(a)}, True)
            server.gate.share_chat(str(a))
            result = data("read_shared_folder", path=str(a), files=["记录/小结.md"])
            require("FB-1438" in result["documents"][0]["text"], "Chat 只读共享")
            server.gate.revoke()
            call("read_shared_folder", {"path": str(a)}, True)
            require(server.lists == 1 and server.attempts == server.calls == 4, "请求计数")
            call("list_files", {"folder_id": "fake"}, True)
            server.gate.preauthorize(str(a))
            key = data("open_folder", path=str(a))["folder_id"]
            listing = data("list_files", folder_id=key, recursive=True)
            names = [i["path"] for i in listing["entries"]]
            require("记录/小结.md" in names and ".env" not in names, "目录筛选失败")
            found = data("search_text", folder_id=key, query="校验编号", pattern="*.md")
            require(found["results"][0]["matches"][0]["line"] == 2, "内容定位失败")
            require(
                data("read_file", folder_id=key, path="备忘.txt")["text"] == "简体中文",
                "中文编码失败",
            )
            require(
                "FB-1438" in data("read_file", folder_id=key, path="记录/小结.md")["text"],
                "读取失败",
            )
            done("中文路径、列目录、搜索与读取")
            require(
                data("read_file", folder_id=key, path="样例.docx")["text"] == "这是文档样本",
                "文档解析失败",
            )
            image = call("read_image", {"folder_id": key, "path": "色块.png"})
            require(
                base64.b64decode(image["content"][1]["data"]).startswith(b"\xff\xd8"), "图片预览失败"
            )
            check_pdf(data, key, a)
            done("文档与图片解析")
            for path in ["../资料 B/另一个.txt", ".env", "C:/Windows/win.ini", "备忘.txt:hidden"]:
                call("read_file", {"folder_id": key, "path": path}, True)
            done("越界路径、敏感名称与越权拒绝")
            server.gate.preauthorize(str(b))
            key_b = data("open_folder", path=str(b))["folder_id"]
            call("list_files", {"folder_id": key}, True)
            require(
                data("read_file", folder_id=key_b, path="另一个.txt")["text"] == "B only",
                "切换目录失败",
            )
            data("close_folder", folder_id=key_b)
            call("list_files", {"folder_id": key_b}, True)
            from filesystem import validate_root
            roots = (validate_root(str(a)), validate_root(str(b)))
            server.gate.prepare_session(roots, verified=True)
            server.gate.activate_session()
            child = str(a / "记录")
            first = data("open_folder", path=child)["folder_id"]
            second = data("open_folder", path=child)["folder_id"]
            require(first != second, "任务编号未隔离")
            data("close_folder", folder_id=first)
            require("FB-1438" in data("read_file", folder_id=second, path="小结.md")["text"],
                    "子目录继承失效")
            require(server.gate.revoke_root(roots[0]), "主目录撤销失败")
            call("list_files", {"folder_id":second}, True)
            call("open_folder", {"path":child}, True)
            require(server.gate.session_roots() == (roots[1],), "撤销范围错误")
            server.gate.revoke()
            require(not server.gate.session_roots(), "活动目录残留")
            done("目录切换、持续只读、子目录继承与撤销")

            fresh = request(
                server,
                "POST",
                "/token",
                {
                    "grant_type": "refresh_token",
                    "client_id": client["client_id"],
                    "client_secret": client["client_secret"],
                    "refresh_token": tokens["refresh_token"],
                },
                form=True,
            )
            require(fresh[0] == 200 and not p.verify("Bearer " + token), "访问令牌刷新")
            p.unlink()
            newtoken = json.loads(fresh[2])["access_token"]
            require(not p.verify("Bearer " + newtoken) and not p.path.exists(), "解除配对")
            done("令牌轮换与解除配对")
        finally:
            server.stop()
        check_queries(a)
        done("逐请求只读、短文与关联片段、自动释放与分段计时")
    return completed

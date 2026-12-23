"""Executable offline checks. The only preauthorized paths are temporary test fixtures."""

from __future__ import annotations

import base64
import contextlib
import http.client
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from endpoint import KEY_HEADER, LocalServer
from tunnel import offline_proxy

TOOLS = {"open_folder", "list_files", "read_file", "read_image", "search_text", "close_folder"}


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def rpc(url, method, params, key=None, extra=None, plain=False):
    loc = urlsplit(url)
    require(loc.scheme == "http" and loc.hostname == "127.0.0.1", "本机测试地址无效")
    con = http.client.HTTPConnection("127.0.0.1", loc.port, timeout=25)
    try:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **(extra or {}),
        }
        if key:
            headers[KEY_HEADER] = key
        body = json.dumps({"jsonrpc": "2.0", "id": 11, "method": method, "params": params}).encode(
            "utf-8"
        )
        con.request("POST", loc.path + ("?" + loc.query if loc.query else ""), body, headers)
        res = con.getresponse()
        buf = res.read()
        if plain:
            return res.status
        require(res.status == 200, f"{method} 返回 HTTP {res.status}")
        data = json.loads(buf)
        require("result" in data, f"{method} 响应异常")
        return data["result"]
    finally:
        con.close()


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


def run_check(report=lambda line: None, *, parent=None):
    completed = []

    def done(line):
        completed.append(line)
        report(line)

    with tempfile.TemporaryDirectory(
        prefix="FolderBridge-check-", dir=parent or test_parent()
    ) as scratch:
        a, b = fixtures(Path(scratch))
        server = LocalServer()
        try:
            server.start()
            require(rpc(server.url, "tools/list", {}, plain=True) == 404, "未拦截无本机令牌的请求")
            require(
                rpc(
                    server.url, "tools/list", {}, server.key, {"Origin": "https://example.invalid"}, True
                )
                == 404,
                "未拦截跨域请求",
            )
            done("本机端口与访问限制")
            with offline_proxy(server, scratch) as url:
                hello = rpc(
                    url,
                    "initialize",
                    {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "FolderBridgeCheck", "version": "1"},
                    },
                )
                require(hello["serverInfo"]["name"] == "folderbridge", "服务标识不匹配")
                actions = rpc(url, "tools/list", {})["tools"]
                require({t["name"] for t in actions} == TOOLS, "工具列表不完整")
                done("官方模拟隧道与 6 个工具")

                def call(name, args, deny=False, session="offline"):
                    result = rpc(
                        url,
                        "tools/call",
                        {
                            "name": name,
                            "arguments": args,
                            "_meta": {"openai/session": session, "openai/subject": "local-check"},
                        },
                    )
                    require(bool(result.get("isError")) == deny, name + " 返回结果与预期不符")
                    return result

                def data(name, **kw):
                    return call(name, kw)["structuredContent"]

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
                call("list_files", {"folder_id": key}, True, session="different")
                done("越界路径、敏感名称与跨对话拒绝")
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
        finally:
            server.stop()
    return completed

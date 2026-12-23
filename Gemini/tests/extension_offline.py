"""Optional end-to-end regression for the actual MV3 package, never a real user profile.

Requires Playwright's Chromium and the app dependencies. All HTTPS documents
are locally fulfilled or blocked. No account, real Gemini requests or ngrok.
Run from the Gemini folder: python tests/extension_offline.py
Optional --quill path/to/quill/dist/quill.js uses a local Quill 2.x test editor.
"""
from __future__ import annotations

import argparse
import contextlib
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from chat_bridge import EXTENSION, PORT, ChatServer
from playwright.sync_api import expect, sync_playwright

# Representative *synthetic* DOM. This code is neither shipped with the
# extension nor executed on a third-party page.
SHELL = """<!doctype html><html><head><meta charset="utf-8"><title>Local fixture</title></head>
<body>
<button aria-pressed="true" id="chat">Chat</button>
<button data-test-id="bard-mode-menu-button" aria-label="Open mode picker, currently Neon High">High</button>
<div id="stream"></div>
<input-area-v2><rich-textarea>
<div role="textbox" contenteditable="true" style="white-space:pre-wrap"><p><br></p></div>
</rich-textarea><button aria-label="Send message" id="send">Go</button></input-area-v2>
<script>
const el = document.querySelector('[role=textbox]');
let total = 0;
document.getElementById('send').onclick = () => {
  const input=el.innerText;
  const msg=document.createElement('user-query');
  const q=document.createElement('div'); q.className='query-text';msg.append(q);
  for (const l of input.split('\\n')) {
    const line=document.createElement('p');line.className='query-text-line';line.textContent=l;q.append(line);
  }
  document.querySelector('#stream').append(msg); el.replaceChildren();
  if (!total++) history.pushState({},'', '/app/fixture-one');
};
</script></body></html>"""


def mock_reply(page, line):
    page.evaluate("""args=>{
        const m=document.createElement('model-response');
        const a=document.createElement('message-content');
        const text=document.createElement('div');
        text.className='markdown markdown-main-panel';
        text.style.whiteSpace='pre-wrap';
        text.textContent=args;
        a.append(text);m.append(a);
        const ok=document.createElement('button');ok.setAttribute('aria-label','Good response');
        ok.textContent='ok';m.append(ok);
        document.querySelector('#stream').append(m);
    }""", line)


def wait_for(predicate, explanation, seconds=6):
    deadline = time.monotonic()+seconds
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(explanation)
        time.sleep(.08)


def real_side_panel(controller, chat, server, folder):
    """Exercise the real Chrome SIDE_PANEL view in our isolated test profile.

    Chrome does not expose side panels as Playwright pages. One extension
    page can reach another running view of the *same test extension* using
    the documented getViews API. No extra permissions or fixture code ship
    in the extension itself.
    """
    controller.bring_to_front()
    controller.evaluate("""async()=>{
        const {id}=await chrome.windows.getCurrent();
        await chrome.sidePanel.open({windowId:id});
    }""")
    chat.bring_to_front()

    def view(op="", value=""):
        return controller.evaluate("""async ([op,value])=>{
          const contexts=await chrome.runtime.getContexts({contextTypes:["SIDE_PANEL"]});
          const views=chrome.extension.getViews().filter(w=>w!==window &&
            w.location.href===chrome.runtime.getURL("panel.html"));
          if (contexts.length!==1 || views.length!==1) return {};
          const doc=views[0].document, node=k=>doc.getElementById(k);
          const active=k=>!!node(k)?.getClientRects().length && !node(k).disabled;
          if (op==="path" || op==="question") node(op).value=value;
          if (["request","askIndex","auto","insert","disconnect"].includes(op)) {
            if(!active(op))throw Error("side panel control unavailable: "+op);
            node(op).click();
          }
          return {visible:doc.visibilityState==="visible",
            width:doc.documentElement?.clientWidth,scroll:doc.documentElement?.scrollWidth,
            request:active("request"),tag:node("tag")?.textContent,files:node("files")?.childElementCount,
            preview:node("preview")?.textContent,receipt:node("receipt")?.textContent,
            heading:node("trackingTitle")?.textContent};
        }""",[op,value])

    def ready():
        state=view()
        return state.get("request") and state["visible"] and state["width"]>=200

    wait_for(ready,"Chrome did not show the installed side panel",10)
    view("path",str(folder))
    view("request")
    wait_for(lambda:bool(view().get("tag")),"side panel did not request access")
    ticket = server.gate.state()[1]
    assert ticket and ticket.path == str(folder) and ticket.tag == view()["tag"]
    assert server.gate.decide(ticket.request_id, True)
    wait_for(lambda:view().get("files")==2,"side panel did not load the test catalog")
    view("question","Which entry contains the number?")
    view("askIndex")
    wait_for(lambda:"alpha.md" in view()["preview"],"side panel has no preview")
    preview=view()
    assert "A041" not in preview["preview"] and str(folder) not in preview["preview"]
    assert preview["scroll"]<=preview["width"]
    view("auto")
    view("insert")
    expect(chat.get_by_role("textbox")).to_contain_text("beta.csv")
    assert chat.locator("user-query").count()==0
    chat.locator("#send").click()
    mock_reply(chat,"选1")
    expect(chat.locator("user-query")).to_have_count(2,timeout=12000)
    supplied=chat.locator("user-query").last.inner_text()
    assert "A041" in supplied and "leaf,36" not in supplied and str(folder) not in supplied
    mock_reply(chat,"The answer is A041.")
    wait_for(lambda:view().get("heading")=="Gemini 已回复","side panel lost the answer",12)
    assert "清单 1 条 · 正文 1 条" in view()["receipt"]
    assert not chat.get_by_role("textbox").inner_text().strip()
    view("disconnect")
    wait_for(lambda:ready() and not any(server.gate.state()[:3]),"side panel retained access")
    print("PASS real SIDE_PANEL context / path approval / narrow preview / scoped read / receipt / end",flush=True)


def test_document(quill):
    if not quill:
        return SHELL
    # The isolated fixture can also use Quill's *actual* document model and
    # simulate the site's capture from the editor rather than its innerText.
    return SHELL.replace(
        '<script>\nconst el = document.querySelector(\'[role=textbox]\');',
        """<script src="/test-editor.js"></script><script>
        const wrapper=document.querySelector('rich-textarea');
        wrapper.replaceChildren();
        const field=new Quill(wrapper,{modules:{toolbar:false}});
        const el=field.root;
        el.setAttribute("role","textbox");
        el.style.whiteSpace="pre-wrap";"""
    ).replace("const input=el.innerText;", 'const input=field.getText();').replace(
        "el.replaceChildren();", 'field.setText("");'
    )


def run(output=None, quill=None):
    build = HERE / "build"
    build.mkdir(exist_ok=True)
    if output:
        output.mkdir(exist_ok=True, parents=True)
    with contextlib.ExitStack() as stack:
        profile = stack.enter_context(tempfile.TemporaryDirectory(dir=build, prefix="isolated-browser-"))
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=build, prefix="演练-")))
        (folder/"alpha.md").write_text("test A041", encoding="utf-8")
        (folder/"beta.csv").write_text("leaf,36", encoding="utf-8")
        (folder/"my.token.txt").write_text("not in scope", encoding="utf-8")
        (folder/".env").write_text("not in scope", encoding="utf-8")
        server = ChatServer().start()
        stack.callback(server.stop)
        pw = stack.enter_context(sync_playwright())
        ext = HERE / "chrome"
        context = pw.chromium.launch_persistent_context(
            profile, channel="chromium", headless=True, viewport={"width":372, "height":820},
            args=["--window-size=1440,992", f"--disable-extensions-except={ext}", f"--load-extension={ext}",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                  "--disable-background-networking", "--disable-sync", "--disable-component-update"],
        )
        stack.callback(context.close)
        context.set_default_timeout(6000)
        unexpected = []

        def route(r):
            url = r.request.url
            if url == "https://gemini.google.com/app":
                r.fulfill(body=test_document(quill), content_type="text/html; charset=utf-8")
            elif quill and url == "https://gemini.google.com/test-editor.js":
                r.fulfill(path=quill, content_type="application/javascript")
            elif url.startswith(EXTENSION+"/") or url == f"http://127.0.0.1:{PORT}/chat":
                r.continue_()
            else:
                unexpected.append(url.split(":")[0])
                r.abort()

        context.route("**/*",route)
        panel = context.new_page()
        chat = context.new_page()
        errors = []
        panel.on("pageerror",lambda e: errors.append(str(e)))
        chat.on("pageerror",lambda e: errors.append(str(e)))
        chat.goto("https://gemini.google.com/app")
        panel.goto(EXTENSION+"/panel.html")
        chat.bring_to_front()
        el = chat.get_by_role("textbox")
        loc = lambda k: panel.locator("#"+k)
        click = lambda k: loc(k).click()
        note = lambda: loc("notice").text_content(timeout=1000)
        capture = lambda name: panel.screenshot(path=output/(name+".png"), full_page=True) if output else None

        def approve(expected=2):
            expect(loc("request")).to_be_enabled()
            loc("path").fill(str(folder))
            click("request")
            try:
                expect(loc("tag")).to_have_text(re.compile("^[0-9A-F]{4}$"), timeout=5000)
            except AssertionError as exc:
                raise AssertionError("no desktop request: "+note()) from exc
            ticket = server.gate.state()[1]
            assert ticket.path == str(folder) and ticket.tag == loc("tag").text_content()
            assert not server.gate.state()[0]
            capture("waiting")
            assert server.gate.decide(ticket.request_id, True)
            expect(loc("files").locator("label")).to_have_count(expected)
            assert "token" not in loc("files").inner_text()
            expect(loc("search")).to_be_enabled()

        def review():
            loc("question").fill("Which entries matter?")
            click("askIndex")
            expect(loc("preview")).to_contain_text("alpha.md")
            preview = loc("preview").text_content()
            assert str(folder) not in preview and "A041" not in preview
            return re.search(r"资料目录（([A-F0-9]{12})）", preview)[1]

        def draft():
            click("insert")
            expect(loc("tracking")).to_be_visible()
            expect(el).not_to_be_empty()
            if quill:
                assert el.evaluate("b=>b.classList.contains('ql-editor')")
            assert chat.locator("user-query").count() == 0

        def start_auto():
            chat.goto("https://gemini.google.com/app")
            approve()
            tag = review()
            loc("auto").check()
            draft()
            chat.locator("#send").click()
            return tag

        def closed():
            expect(loc("connect")).to_be_visible(timeout=8000)
            wait_for(lambda:not any(server.gate.state()[:3]),"an active session was left behind")
            assert not loc("files").text_content() and not loc("preview").text_content()

        try:
            expect(loc("connect")).to_be_visible()
            assert panel.evaluate("chrome.runtime.id") == EXTENSION.rsplit("/",1)[1]
            expect(loc("request")).to_be_enabled()
            wait_for(lambda:panel.evaluate(
                "async()=> (await chrome.sidePanel.getPanelBehavior()).openPanelOnActionClick"),
                "service worker did not enable the side panel")
            capture("entry")
            loc("path").fill(str(folder))
            click("request")
            expect(loc("pending")).to_be_visible()
            ticket = server.gate.state()[1]
            panel.bring_to_front()
            expect(loc("paused")).to_be_visible()
            assert server.desk.decide(ticket.request_id, True, 1440)
            assert not loc("files").text_content()
            chat.bring_to_front()
            expect(loc("workspace")).to_be_visible(timeout=8000)
            expect(loc("remaining")).to_have_text(re.compile("2[34]:[0-5]\\d:[0-5]\\d"))
            click("disconnect")
            closed()
            print("PASS approval while tab hidden and 24-hour deadline",flush=True)
            # New files appear only after a local refresh. Old selection
            # numbers cannot silently move onto the newly inserted item.
            chat.goto("https://gemini.google.com/app")
            approve()
            loc("files").get_by_text("alpha.md").click()
            loc("search").fill("alpha")
            expect(loc("direct")).to_be_enabled()
            long_file = folder / "000-long.txt"
            long_file.write_text("A"*86400+"FINAL-TAIL", encoding="utf8")
            click("refresh")
            expect(loc("files").locator("label")).to_have_count(3)
            expect(loc("search")).to_have_value("")
            expect(loc("direct")).to_be_disabled()
            loc("files").get_by_text("000-long.txt").click()
            loc("question").fill("Read this record in order.")
            click("askIndex")
            expect(loc("preview")).to_contain_text("000-long.txt")
            assert "alpha.md" not in loc("preview").text_content()
            loc("auto").check()
            draft()
            chat.locator("#send").click()
            for step in range(6):
                mock_reply(chat, "选1" if not step else f"LF {label} READ 1:1:{step*14400}")
                if step >= 2:
                    expect(loc("next")).to_be_visible(timeout=10000)
                    assert chat.locator("user-query").count() == step + 1
                    click("next")
                    expect(loc("preview")).to_contain_text(f"从字符 {step*14400}")
                    click("insert")
                    expect(loc("tracking")).to_be_visible()
                    chat.locator("#send").click()
                expect(chat.locator("user-query")).to_have_count(step+2,timeout=10000)
                sent = chat.locator("user-query").last.inner_text()
                assert f"从字符 {step*14400}" in sent and "FINAL-TAIL" not in sent
                if step < 5:
                    label = re.search(r"LF ([A-F0-9]{12}) READ", sent)[1]
            assert "未读" in sent and " READ " not in sent and "提供完毕" not in sent
            mock_reply(chat, "I need more.")
            expect(loc("next")).to_have_text("手动预览下一段", timeout=10000)
            click("next")
            expect(loc("preview")).to_contain_text("FINAL-TAIL")
            assert not el.inner_text().strip() and chat.locator("user-query").count() == 7
            assert loc("autoBox").is_hidden()
            click("insert")
            expect(el).to_contain_text("FINAL-TAIL")
            assert chat.locator("user-query").count() == 7
            chat.locator("#send").click()
            mock_reply(chat, "Done")
            expect(loc("trackingTitle")).to_have_text("Gemini 已回复", timeout=10000)
            assert loc("next").is_hidden()
            click("disconnect")
            closed()
            long_file.unlink()
            chat.goto("https://gemini.google.com/app")
            print("PASS refresh / stale selection cleared / step six capped / explicit manual tail",flush=True)
            # Session memory holds a binding, never previews, answers or auto consent.
            approve()
            grant = server.gate.state()[0]
            chat.reload()
            expect(loc("resume")).to_be_visible(timeout=8000)
            assert not loc("files").text_content()
            click("resume")
            expect(loc("workspace")).to_be_visible()
            el.fill("I am still writing")
            panel.bring_to_front()
            expect(loc("paused")).to_be_visible()
            assert not loc("files").text_content() and not loc("preview").text_content()
            chat.bring_to_front()
            expect(loc("workspace")).to_be_visible(timeout=8000)
            assert server.gate.state()[0] is grant
            assert el.inner_text()=="I am still writing" and not chat.locator("user-query").count()
            panel.reload()
            expect(loc("workspace")).to_be_visible(timeout=8000)
            assert server.gate.state()[0] is grant
            print("PASS tab pause, same-chat resume, refresh reconfirmation, panel reopen",flush=True)
            click("askIndex")
            expect(loc("preview")).to_contain_text("I am still writing")
            el.fill("Edited question")
            click("insert")
            expect(loc("notice")).to_contain_text("草稿")
            assert el.inner_text()=="Edited question"
            click("restart")
            loc("filename").fill("beta.csv")
            click("byName")
            expect(loc("preview")).to_contain_text("leaf,36")
            assert "A041" not in loc("preview").text_content()
            draft()
            expect(el).to_contain_text("leaf,36")
            assert el.inner_text().count("Edited question")==1
            chat.locator("#send").click()
            mock_reply(chat,"Day seven")
            expect(loc("trackingTitle")).to_have_text("Gemini 已回复",timeout=10000)
            click("newQuestion")
            el.press_sequentially("Next question")
            click("askIndex")
            expect(loc("preview")).to_contain_text("Next question")
            assert "Edited question" not in loc("preview").text_content()
            stored = str(panel.evaluate("chrome.storage.session.get(null)"))
            assert "Next question" not in stored and "leaf,36" not in stored and "Edited question" not in stored
            assert panel.evaluate("chrome.storage.local.get(null)") == {}
            click("disconnect")
            closed()
            print("PASS native draft guard, exact path, next question and no stored content",flush=True)
            start_auto()
            expect(loc("receipt")).to_contain_text("清单 1 条",timeout=7000)
            panel.bring_to_front()
            expect(loc("paused")).to_be_visible()
            mock_reply(chat,"选1")
            chat.bring_to_front()
            expect(loc("workspace")).to_be_visible(timeout=8000)
            assert loc("tracking").is_hidden() and not loc("auto").is_checked()
            assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
            panel.goto("about:blank")
            chat.close()
            for _ in range(50):
                if not server.gate.state()[0]:
                    break
                panel.wait_for_timeout(100)  # Service worker POST also passes through the test router.
            assert not server.gate.state()[0],"worker did not revoke with closed panel"
            chat=context.new_page()
            chat.on("pageerror",lambda e: errors.append(str(e)))
            chat.goto("https://gemini.google.com/app")
            el=chat.get_by_role("textbox")
            panel.goto(EXTENSION+"/panel.html")
            chat.bring_to_front()
            closed()
            print("PASS background never sends, worker revokes on original tab close",flush=True)
            start_auto()
            mock_reply(chat,"查文件名 *.CSV")
            expect(chat.locator("user-query")).to_have_count(2, timeout=10000)
            matches = chat.locator("user-query").last.inner_text()
            assert "文件名匹配" in matches and "beta.csv" in matches and "alpha.md" not in matches
            assert "leaf,36" not in matches and "A041" not in matches
            mock_reply(chat,"选1")
            expect(chat.locator("user-query")).to_have_count(3, timeout=10000)
            selected = chat.locator("user-query").last.inner_text()
            assert "leaf,36" in selected and "A041" not in selected
            mock_reply(chat,"Read beta.csv")
            expect(loc("receipt")).to_contain_text("清单 2 条 · 正文 1 条",timeout=9500)
            assert loc("halt").is_hidden()
            click("disconnect")
            closed()
            print("PASS name lookup / separate selection / bounded sends / revoke",flush=True)
            start_auto()
            el.fill("draft-a")
            mock_reply(chat,"查文件名 beta")
            expect(loc("notice")).to_contain_text("草稿",timeout=10000)
            assert el.inner_text()=="draft-a" and chat.locator("user-query").count()==1
            click("disconnect")
            closed()
            print("PASS draft during lookup",flush=True)
            nested = folder/"数据"
            nested.mkdir()
            (nested/"beta.csv").write_text("seed,47",encoding="utf8")
            chat.goto("https://gemini.google.com/app")
            approve()
            expect(loc("files")).not_to_contain_text("数据/beta.csv")
            loc("files").get_by_text("数据").click()
            expect(loc("files")).to_contain_text("数据/beta.csv")
            click("up")
            expect(loc("files")).to_contain_text("alpha.md")
            loc("question").fill("请读取 数据/beta.csv")
            click("askIndex")
            expect(loc("preview")).to_contain_text('D1 "数据"')
            assert "数据/beta.csv" not in loc("preview").text_content().split("资料目录（")[-1]
            loc("auto").check()
            draft()
            chat.locator("#send").click()
            mock_reply(chat,"查文件名 beta.csv")
            expect(loc("preview")).to_contain_text("文件名匹配",timeout=10500)
            expect(loc("preview")).to_contain_text("数据/beta.csv")
            assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
            click("insert")
            expect(el).to_contain_text("文件名匹配")
            expect(loc("tracking")).to_be_visible()
            chat.locator("#send").click()
            mock_reply(chat,"选2")
            expect(loc("next")).to_be_visible(timeout=9500)
            click("next")
            expect(loc("preview")).to_contain_text("seed,47")
            assert "leaf,36" not in loc("preview").text_content()
            click("disconnect")
            closed()
            print("PASS current layer / browse / search across folders / confirm new name / choose exact path",flush=True)
            chat.goto("https://gemini.google.com/app")
            approve()
            review()
            loc("auto").check()
            draft()
            chat.locator("#send").click()
            mock_reply(chat,"展开1")
            expect(loc("next")).to_be_visible(timeout=9500)
            click("next")
            expect(loc("preview")).to_contain_text("数据/beta.csv")
            assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
            click("disconnect")
            closed()
            (nested/"beta.csv").unlink()
            nested.rmdir()
            print("PASS explicit child folder expansion needs preview",flush=True)
            # Gemini hides Chat/Task as soon as the first question is sent.
            # The conversation URL may be assigned several polls later.
            def delayed_chat():
                chat.goto("https://gemini.google.com/app")
                approve()
                review()
                loc("auto").check()
                draft()
                chat.evaluate("""() => {
                    document.getElementById("chat").hidden=true;
                    const send=document.getElementById("send");
                    const original=send.onclick;
                    send.onclick=()=>{total=1;original()};
                    send.click();
                }""")
                mock_reply(chat,"选1")
                expect(loc("trackingTitle")).to_contain_text("建立对话",timeout=5000)
                assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
                assert server.desk.packet.listing

            delayed_chat()
            chat.evaluate("history.pushState({},'', '/app/late-one')")
            expect(chat.locator("user-query")).to_have_count(2,timeout=10000)
            assert "A041" in chat.locator("user-query").last.inner_text()
            click("disconnect")
            closed()
            print("PASS delayed initial Chat URL / verified selection resumes once",flush=True)

            delayed_chat()
            chat.locator(".query-text-line").first.evaluate("n=>n.textContent='different'")
            chat.evaluate("history.pushState({},'', '/app/late-other')")
            closed()
            assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
            print("PASS delayed URL with different first question stops sharing",flush=True)
            delayed_chat()
            expect(loc("connect")).to_be_visible(timeout=14500)
            closed()
            expect(loc("notice")).to_contain_text("无法确认新对话")
            assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
            print("PASS absent conversation ID times out without sending",flush=True)
            chat.goto("https://gemini.google.com/app")
            approve()
            capture("ready")
            for width in (280, 360, 520):
                panel.set_viewport_size({"width":width,"height":710})
                assert panel.evaluate("document.documentElement.scrollWidth<=innerWidth")
            panel.set_viewport_size({"width":372,"height":820})
            panel.emulate_media(color_scheme="dark")
            capture("dark")
            panel.emulate_media(color_scheme="light")
            print("PASS real MV3 + loopback / pending / approval / narrow layout",flush=True)
            tag = review()
            capture("preview")
            el.fill("unrelated draft")
            click("insert")
            expect(loc("notice")).to_contain_text("草稿")
            assert el.inner_text() == "unrelated draft"
            el.fill("")
            draft()
            chat.locator("#send").click()
            mock_reply(chat,"选2")
            expect(loc("next")).to_be_visible(timeout=9500)
            click("next")
            expect(loc("preview")).to_contain_text("leaf,36")
            assert "A041" not in loc("preview").text_content() and not el.inner_text().strip()
            click("insert")
            expect(el).to_contain_text("leaf,36")
            assert chat.locator("user-query").count() == 1
            click("disconnect")
            wait_for(lambda:server.gate.state()[0] is None,"not explicitly revoked")
            print("PASS existing draft / selection / manual continuation / revoke",flush=True)

            chat.goto("https://gemini.google.com/app")
            approve()
            loc("files").get_by_text("alpha.md").click()
            loc("question").fill("What does it contain?")
            click("direct")
            expect(loc("preview")).to_contain_text("A041")
            assert "leaf,36" not in loc("preview").text_content()
            click("insert")
            expect(el).to_contain_text("A041")
            assert not chat.locator("user-query").count()
            click("disconnect")
            wait_for(lambda:not server.gate.state()[0],"not revoked after direct")
            print("PASS chosen documents, no autonomous first send",flush=True)

            chat.reload()
            approve()
            tag = review()
            loc("auto").check()
            draft()
            chat.locator("#send").click()
            for n in (1,2,3):
                mock_reply(chat,"选1" if n == 1 else f"LF {tag} READ 2")
                if n < 3:
                    expect(chat.locator("user-query")).to_have_count(n+1,timeout=9500)
                    text = chat.locator("user-query").last.inner_text()
                    assert ("A041" if n == 1 else "leaf,36") in text
                    tag = re.search(r"LF ([A-F0-9]{12}) READ",text)[1]
                else:
                    expect(loc("next")).to_be_visible(timeout=9500)
                    assert chat.locator("user-query").count() == 3
            print("PASS exactly two opted-in replies allowed, then pause",flush=True)
            chat.evaluate("history.pushState({},'', '/app/another')")
            expect(loc("connect")).to_be_visible(timeout=7000)
            wait_for(lambda:not server.gate.state()[0],"chat switch retained grant")
            print("PASS navigation revokes, no accidental cross-chat send",flush=True)
            start_auto()
            mock_reply(chat,"选1,2")
            expect(chat.locator("user-query")).to_have_count(2,timeout=10000)
            full=chat.locator("user-query").last.inner_text()
            assert "A041" in full and "leaf,36" in full and " READ " not in full
            mock_reply(chat,"选1")
            expect(loc("trackingTitle")).to_have_text("Gemini 已回复",timeout=9000)
            assert chat.locator("user-query").count() == 2
            assert loc("next").is_hidden() and loc("halt").is_hidden()
            click("disconnect")
            closed()
            print("PASS natural short choice, complete materials disarm further requests",flush=True)

            start_auto()
            click("halt")
            mock_reply(chat,"选2")
            expect(loc("next")).to_be_visible(timeout=9500)
            assert not el.inner_text().strip() and chat.locator("user-query").count()==1
            chat.locator('[data-test-id="bard-mode-menu-button"]').evaluate(
                "b=>b.setAttribute('aria-label','Open mode picker, currently Hydrogen High')")
            click("next")
            closed()
            print("PASS explicit pause and model change, no reuse of old selection",flush=True)

            start_auto()
            el.fill("My own question in progress")
            mock_reply(chat,"选1")
            expect(loc("notice")).to_contain_text("草稿",timeout=10000)
            assert el.inner_text()=="My own question in progress" and chat.locator("user-query").count()==1
            assert loc("preview").is_visible()
            server.gate.revoke()
            click("insert")
            closed()
            print("PASS user draft wins during automatic transfer and desktop revoke clears preview",flush=True)

            start_auto()
            mock_reply(chat, "选1\nplease use another directory")
            expect(loc("trackingTitle")).to_have_text("Gemini 已回复",timeout=9000)
            assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
            click("restart")
            expect(loc("question")).to_have_value("Which entries matter?")
            chat.goto("https://gemini.google.com/app")
            closed()
            print("PASS ambiguous answer ends automation, question retained for manual fallback",flush=True)

            start_auto()
            mock_reply(chat,"我只是一个语言模型，无法提供这方面的帮助。")
            expect(loc("trackingTitle")).to_have_text("Gemini 未回答本题",timeout=9500)
            expect(loc("receipt")).to_contain_text("清单 1 条 · 正文 0 条")
            expect(loc("trail")).to_contain_text("未自动补充正文")
            assert loc("halt").is_hidden() and loc("next").is_hidden()
            assert not el.inner_text().strip() and chat.locator("user-query").count()==1
            assert not server.desk.packet.text and server.desk.packet.listing
            capture("declined")
            click("restart")
            expect(loc("question")).to_have_value("Which entries matter?")
            loc("files").get_by_text("beta.csv").click()
            click("direct")
            expect(loc("preview")).to_contain_text("leaf,36")
            assert "A041" not in loc("preview").text_content() and loc("autoBox").is_hidden()
            click("insert")
            expect(el).to_contain_text("leaf,36")
            assert chat.locator("user-query").count()==1
            chat.locator("#send").click()
            mock_reply(chat,"我是一个语言模型，这超出了我的设计用途。")
            expect(loc("trackingTitle")).to_have_text("Gemini 未回答本题",timeout=9500)
            expect(loc("receipt")).to_contain_text("清单 0 条 · 正文 1 条")
            expect(loc("trail")).to_contain_text("正文已出现在对话中")
            assert chat.locator("user-query").count()==2 and not el.inner_text().strip()
            click("restart")
            loc("question").fill("Which entries matter?")
            click("direct")
            expect(loc("preview")).to_contain_text("leaf,36")
            click("insert")
            expect(el).to_contain_text("leaf,36")
            expect(loc("tracking")).to_be_visible()
            assert chat.locator("user-query").count()==2
            # Catch accidentally matching an older answer while a duplicate is still a draft.
            for _ in range(3):
                panel.wait_for_timeout(1200)
            expect(loc("trackingTitle")).to_contain_text("核对并发送")
            expect(loc("receipt")).to_contain_text("尚未")
            click("disconnect")
            closed()
            print("PASS refusal receipt / pick specific text / repeated draft never adopts old reply",flush=True)

            start_auto()
            # Wait until the extension has proved the newly assigned conversation URL.
            # Earlier edits are deliberately handled as an unverified chat switch.
            expect(loc("receipt")).to_contain_text("清单 1 条 · 正文 0 条",timeout=9500)
            el.fill("I will ask something else")
            chat.locator("#send").click()
            mock_reply(chat, "选2")
            expect(loc("trackingTitle")).to_have_text("对话内容已变化",timeout=9500)
            assert loc("halt").is_hidden() and loc("next").is_hidden()
            assert chat.locator("user-query").count()==2 and not el.inner_text().strip()
            assert server.desk.packet.listing
            click("disconnect")
            closed()
            print("PASS superseding user message disarms even when its reply looks like a choice",flush=True)

            start_auto()
            chat.locator(".query-text-line").first.evaluate("n=>n.textContent='Edited at navigation'")
            mock_reply(chat, "选2")
            closed()
            assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
            print("PASS no access after a non-matching first turn during navigation",flush=True)

            start_auto()
            chat.evaluate("""()=>{
                 const f=document.createElement("button");
                 f.setAttribute("aria-label","Remove file test.md");
                 f.innerText="attachment";
                 document.querySelector('input-area-v2').append(f);
            }""")
            mock_reply(chat, "选1")
            expect(loc("notice")).to_contain_text("附件",timeout=10000)
            assert not el.inner_text().strip() and chat.locator("user-query").count()==1
            click("disconnect")
            closed()
            print("PASS attachments added during a reply prevent automatic transfer",flush=True)

            chat.goto("https://gemini.google.com/app")
            # The ordinary Chat page can mark the gem-button host while the
            # accessible model name lives on its child. Only the latter changes.
            def wrap_picker():
                chat.locator('button[data-test-id="bard-mode-menu-button"]').evaluate("""b=>{
                    const host=document.createElement("gem-button");
                    host.setAttribute("data-test-id",b.getAttribute("data-test-id"));
                    b.removeAttribute("data-test-id");
                    b.replaceWith(host);
                    host.append(b);
                }""")

            wrap_picker()
            approve()
            expect(loc("mode")).to_have_text("Neon High")
            review()
            loc("auto").check()
            draft()
            chat.locator("#send").click()
            chat.locator("gem-button button").evaluate(
                "b=>b.setAttribute('aria-label','Open mode picker, currently Neon Low')")
            mock_reply(chat,"选1")
            closed()
            assert chat.locator("user-query").count()==1 and not el.inner_text().strip()
            print("PASS wrapped picker / intensity change stops transfer",flush=True)

            chat.goto("https://gemini.google.com/app")
            wrap_picker()
            chat.locator("gem-button").evaluate("b=>b.after(b.cloneNode(true))")
            loc("path").fill(str(folder))
            click("request")
            expect(loc("notice")).to_contain_text("无法唯一识别")
            assert not any(server.gate.state()[:3])
            chat.locator("gem-button").last.evaluate("b=>b.hidden=true")
            print("PASS duplicate visible model controls block access",flush=True)
            real_side_panel(panel,chat,server,folder)
            chat.goto("https://gemini.google.com/app")
            for n in range(110):
                (folder/f"sample{n:03}.txt").write_text(f"not shared {n}",encoding="utf-8")
            approve(112)
            review()
            original = loc("preview").text_content()
            assert "下一批" in original
            loc("auto").check()
            draft()
            chat.locator("#send").click()
            mock_reply(chat, "下一批")
            expect(loc("next")).to_be_visible(timeout=9500)
            assert chat.locator("user-query").count()==1 and loc("halt").is_hidden()
            assert not el.inner_text().strip()
            click("next")
            expect(loc("preview")).to_contain_text("第 101 至 112 项")
            assert not el.inner_text().strip() and loc("autoBox").is_hidden()
            click("disconnect")
            closed()
            print("PASS unseen file names require a new preview, even with auto enabled",flush=True)
            chat.goto("https://gemini.google.com/app")
            approve(112)
            review()
            loc("auto").check()
            draft()
            chat.locator("#send").click()
            mock_reply(chat,"查文件名 sample109")
            expect(loc("preview")).to_contain_text("sample109.txt",timeout=10000)
            assert not el.inner_text().strip() and chat.locator("user-query").count()==1
            assert "not shared" not in loc("preview").text_content()
            click("disconnect")
            closed()
            print("PASS unseen name in result stops automatic sending",flush=True)
            print("PASS isolated extension fixture:", "Quill" if quill else "contenteditable", flush=True)
            assert not errors,errors
            assert not unexpected,unexpected
        except Exception:
            print("panel status:",note() if loc("notice").count() else "closed",flush=True)
            print("runtime exceptions:",errors,flush=True)
            capture("diagnostic")
            raise


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--screens",type=Path)
    parser.add_argument("--quill",type=Path)
    args=parser.parse_args()
    run(args.screens, args.quill)

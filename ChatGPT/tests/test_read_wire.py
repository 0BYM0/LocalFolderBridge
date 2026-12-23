"""Run new read parameters over the local MCP wire, not just Python calls."""
from pathlib import Path

import endpoint
import selfcheck


def test_wire_resume_and_search(files):
    (files / "a.txt").write_text("item " * 6100)
    (files / "b.txt").write_text("abc")
    s = endpoint.LocalServer().start()
    try:
        if hasattr(selfcheck, "pair_test"):
            s.app.activate(selfcheck.ORIGIN)
            token = selfcheck.pair_test(s)[0]["access_token"]
            def invoke(args):
                return selfcheck.rpc(s,token,"tools/call",args)
        else:
            def invoke(args):
                return selfcheck.rpc(s.url,"tools/call",args,s.key)
        def call(name, **args):
            return invoke(dict(name=name, arguments=args))["structuredContent"]
        s.gate.preauthorize(str(files))
        folder = call("open_folder",path=str(files))["folder_id"]
        ls = call("list_files",folder_id=folder,limit=1)
        assert call("list_files",folder_id=folder,snapshot=ls["snapshot"],offset=1)["entries"][0]["path"]=="b.txt"
        res=call("read_file",folder_id=folder,path="a.txt",page_count=64,max_chars=24000)
        assert len(res["text"])==24000
        assert len(call("read_file",folder_id=folder,path="a.txt",**res["next"])["text"])==6500
        sr=call("search_text",folder_id=folder,query="item",snippets=False)
        assert sr["results"][0]["match_count"]==6100
        assert "excerpt" not in sr["results"][0]["matches"][0]
        assert call("read_file",folder_id=folder,path="a.txt",max_chars=32001)["code"]=="invalid_input"
    finally:
        s.stop()

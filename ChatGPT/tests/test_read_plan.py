import pytest
from filesystem import Denied
from local_status import activity


@pytest.mark.parametrize("content", [
    "开头\n" + "abc😀" * 150 + "\n修订: 59",
    "首行\n" + "天地玄黄\n"*51 + "最后\n",
    "甲"*128+"乙",
], ids=["long_line","lines","small_gap"])
def test_bookend_ranges(files, grant, content):
    lib, g = grant
    file = files / "测试.txt"
    file.write_bytes(content.replace("\n", "\r\n").encode("utf-16"))
    both = lib.read(g, file.name, max_chars=128, bookends=True)
    a,b = both["ranges"]
    assert len(both["text"]) <= 128
    assert both["text"].startswith(content[:8]) and both["text"].endswith(content[-8:])
    for part in (a,b):
        count = part["end"] - part["start"]
        assert both["text"][part["start"]:part["end"]] == content[part["offset"]:part["offset"]+count]
        assert part["first_line"] == 1 + content.count("\n", 0, part["offset"])
    assert both["omitted"] == {"start":a["end"], "end":b["offset"]}
    assert not a["unit_end"] and b["unit_end"]
    summary = activity(both, "已交给本机传输层", "", False)
    assert summary["gap_start"] == a["end"] and summary["gap_end"] == b["offset"]
    assert summary["chars"] == both["returned_chars"] == len(content)-(b["offset"]-a["end"])
    assert "gap_start" not in activity(both, "传输状态未知", "", False)
    item = next(iter(g.progress.values()))
    assert item["missing"] == b["offset"]-a["end"]
    middle = lib.read(g, file.name, **both["next"])
    assert middle["text"] == content[a["end"]:b["offset"]]
    assert middle["next"] is middle["next_offset"] is None
    assert next(iter(g.progress.values()))["missing"] == 0
    file.write_text("已变更", encoding="utf8")
    with pytest.raises(Denied) as changed:
        lib.read(g, file.name, **both["next"])
    assert changed.value.code == "file_changed"


def test_bookend_budget_and_ordinary_reads(files, grant):
    lib,g = grant
    name = "log.csv"
    (files/name).write_bytes(b"t,v\n"+b"a,1\n"*8000+b"b,2\n"*2000)
    first = lib.read(g,name)
    assert len(first["ranges"]) == 1 and first["returned_chars"] <= 7000
    both = lib.read(g,name,bookends=True,max_chars=129)
    assert both["next"]["max_chars"] == 32000
    cursor = both["next"]
    parts = []
    while cursor:
        item = lib.read(g, name, **cursor)
        parts.append(item["text"])
        cursor = item["next"]
        assert len(parts) <= 3
    gap = both["omitted"]
    assert "".join(parts) == (files/name).read_text()[gap["start"]:gap["end"]]
    with pytest.raises(Denied):
        lib.read(g, name, offset=1, stop_offset=20)
    assert both["records"]["complete"]*4 == both["ranges"][0]["end"]
    for args in (dict(offset=1), dict(page_count=2), dict(max_chars=127), dict(page=2)):
        with pytest.raises(Denied):
            lib.read(g, name, bookends=True, **args)
    (files/"small.md").write_bytes(b"a"*128)
    whole = lib.read(g, "small.md", bookends=True, max_chars=128)
    assert "omitted" not in whole and whole["next"] is None and whole["text"] == "a"*128

def test_wire(files):
    from endpoint import LocalServer
    from selfcheck import rpc
    server = LocalServer()
    try:
        server.start()
        server.gate.preauthorize(str(files))
        def call(name, **args):
            result = rpc(server.url, "tools/call", {
                "name":name, "arguments":args,
                "_meta":{"openai/session":"fixture", "openai/subject":"local-check"}
            },server.key)
            return result["structuredContent"]
        check_query(call, files)
    finally:
        server.stop()


def check_query(call, directory):
    TOOL = "open_folder"
    name = "log.txt"
    (directory / name).write_text("START"+"x"*400+"END",encoding="utf8")
    selection = call(TOOL,path=str(directory))
    args = dict(folder_id=selection["folder_id"])
    result = call("read_file",**args,path=name,bookends=True,max_chars=130)
    assert result["omitted"] and result["text"].endswith("END")
    hit = call("search_text",**args,pattern=name,query="START",also=["END"])
    assert hit["match_count"] == 2
    assert call("search_text",**args,query="x",also=["a"]*4)["code"] == "invalid_input"
    assert call("read_file",**args,path=name,bookends="on")["code"] == "invalid_input"

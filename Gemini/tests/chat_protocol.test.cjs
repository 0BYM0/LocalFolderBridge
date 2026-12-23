"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const folder = path.join(__dirname, "..", "chrome");
const load = () => require("../chrome/protocol.js");
const code = "62F4AC9070AB";
const stamp = { doc: "doc1", path: "/app", mode: "Neon High" };

test("the packaged Chrome manifest and desktop service share one release version", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(folder, "manifest.json")));
  const endpoint = fs.readFileSync(path.join(folder, "..", "endpoint.py"), "utf8");
  const version = endpoint.match(/^VERSION = "(\d+\.\d+\.\d+)"\s*$/m);
  assert.ok(version, "endpoint.VERSION must be a release version");
  assert.equal(manifest.version, version[1]);
});

test("manifest has one web origin, one loopback destination and no global permissions", () => {
  const m = JSON.parse(fs.readFileSync(path.join(folder, "manifest.json")));
  assert.equal(m.manifest_version, 3);
  assert.deepEqual(m.permissions, ["sidePanel","storage"]);
  assert.deepEqual(m.host_permissions.sort(), ["http://127.0.0.1:47843/*", "https://gemini.google.com/*"]);
  assert.deepEqual(m.content_scripts[0].matches, ["https://gemini.google.com/*"]);
  assert(!m.content_scripts[0].all_frames && !m.externally_connectable);
  assert(m.content_security_policy.extension_pages.includes("connect-src http://127.0.0.1:47843"));
  const digest = crypto.createHash("sha256").update(Buffer.from(m.key,"base64")).digest("hex");
  const id = [...digest.slice(0, 32)].map(s => String.fromCharCode(97 + parseInt(s, 16))).join("");
  assert.equal(id, "kbkdjekbgokiigbgnkkecnjgjdoljham");
});

test("chat pages exclude lookalikes, shared conversations, task and settings", () => {
  const {chatPath} = load();
  for (const route of ["/app", "/app/abc827", "/u/1/app/ab_cd", "/app/f-de?hl=en#q"]) {
    assert.ok(chatPath("https://gemini.google.com"+route));
  }
  for (const url of [
    "http://gemini.google.com/app", "https://gemini.google.com.evil.invalid/app",
    "https://gemini.google.com:7888/app", "https://gemini.google.com/apps",
    "https://gemini.google.com/devmode", "https://gemini.google.com/share/ab",
    "https://gemini.google.com/app/a/b", "https://gemini.google.com/task/55",
    "https://gemini.google.com/app?mode=task", "not a URL"
  ]) assert.equal(chatPath(url), "");
});

test("only the exact current answer line can ask for bounded files", () => {
  const {command} = load();
  for (const text of ["READ 1", "READ 1,2", "READ 2:1:12000,3:2", "MORE"]) {
    const line = "LF "+code+" "+text;
    assert.equal(command(line,code),line);
    assert.equal(command("\n"+line+"\n",code),line);
  }
  for (const invalid of [
    "READ 0", "READ 01", "READ 1,1", "READ 1,2,3,4,5", "READ 0:2", "READ 1:0:1",
    "READ 1:2:8388609", "READ 1:2:-1", "READ 9999", "READ 1\nThen send", "READ C:/Path",
    "READ 1;run", "READ 1/../2", "READ 1\u200b", "READ 1\nLF "+code+" READ 2", "DELETE 3",
  ]) assert.equal(command("LF "+code+" "+invalid, code), "");
  assert.equal(command("LF 111111111111 READ 1", code), "");
  assert.equal(command("Please LF "+code+" READ 1", code), "");
});

test("a new chat may adopt one assigned conversation only with proof of the sent prompt", () => {
  const {sameContext} = load();
  const saved = {...stamp,path:"/app/123"};
  assert(sameContext(stamp,stamp));
  assert(!sameContext(stamp,saved));
  assert(sameContext(stamp,saved,true));
  for (const other of [{doc:"d"}, {mode:"Hydrogen High"}, {mode:"Neon Low"}, {path:"/app/xyz"}, {path:"/u/2/app/123"}, {path:"/app"}]) {
    assert(!sameContext(saved,{...saved,...other},true));
  }
  assert(!sameContext(stamp,{...saved,path:"/u/2/app/123"},true));
});

test("only the matched catalog may translate a short natural choice into a local request", () => {
  const {selection} = load();
  for (const text of ["选1,2","选 1，2","选1, 2"]) {
    assert.equal(selection(text,code,true),"LF "+code+" READ 1,2");
    assert.equal(selection(text,code,false),"");
  }
  assert.equal(selection("下一批",code,true),"LF "+code+" MORE");
  for (const text of ["1", "选0", "选1,1", "选1,2,3,4,5", "选2\n谢谢", "选1:2", "选1。", "选1\u200b", "选A", "选7\n选8"]) {
    assert.equal(selection(text,code,true),"");
  }
});

test("visible entry must match the full prompt, not just contain a token", () => {
  const {samePrompt} = load();
  assert(samePrompt("AB \n 你好\n", " AB\n 你好 "));
  assert(!samePrompt("AB 你好", "AB 你好吗"));
  assert(!samePrompt("", ""));
  assert(!samePrompt("x LF "+code+" READ 1", "y LF "+code+" READ 1"));
});

test("only short stand-alone generic refusals get a troubleshooting hint", () => {
  const {genericRefusal} = load();
  for (const answer of [
    "我只是一个语言模型，无法提供这方面的帮助。",
    "身为一个语言模型，我没办法提供这方面的帮助。",
    "我只是一个文本 AI，在这方面没法帮到你。",
    "我是一个语言模型，这超出了我的设计用途。",
    "我只是一个语言模型，理解不了这个问题，因此没法帮上忙。",
    "请恕我爱莫能助，我只是一个语言模型，不能理解或回复你的这个问题。",
    "I’m having a hard time fulfilling your request. Can I help you with something else instead?",
    "I'm just a language model. I'm not designed for that."
  ]) assert.equal(genericRefusal(answer),true,answer);
  for (const answer of [null,undefined,"","选1","选1,2","LF "+code+" MORE","36 / 40 = 90%",
    "我只是一个语言模型，但这道题可以回答。","我只是一个语言模型，无法提供这方面的帮助。\n选1",
    "文档里写着“我只是一个语言模型，无法提供这方面的帮助。”",
    "I just computed this from the supplied records.","X".repeat(30000)]) {
    assert.equal(genericRefusal(answer),false);
  }
});

test("current message must be new and must not be displaced by later input", () => {
  const {turnMatch} = load();
  const sample = {before:1,text:"A\nB",seen:false};
  assert.equal(turnMatch(sample,1,"A B"),"waiting");
  assert.equal(turnMatch(sample,2,"A B"),"matched");
  assert.equal(turnMatch(sample,2,"different question"),"changed");
  assert.equal(turnMatch(sample,3,"A B"),"changed");
  assert.equal(turnMatch({...sample,seen:true},1,"A B"),"changed");
  assert.equal(turnMatch({...sample,seen:true},2,"moved"),"changed");
  assert.equal(turnMatch({...sample,seen:true},2,"A\nB"),"matched");
});

test("question is carried once and no authorization header belongs in the prompt", () => {
  const {draft} = load();
  const first = {text:"1 foo.txt", step:0,token:code};
  const next = {...first,text:"abc",step:1};
  assert(draft(first,"What is it?").includes("What is it?"));
  assert.equal(draft(next,"What is it?"),"abc");
  assert.throws(()=>draft(first," "));
  assert.throws(()=>draft({...first, text:""}, "test"));
  assert.throws(()=>draft({...first, step:-1},"test"));
})

test("filename lookups are single listing responses bound to this turn", () => {
  const {selection,command} = load();
  for (const q of ["*.CsV","实验 2", "[A]结果?.csv"]) {
    const action = "LF "+code+" FIND "+q;
    assert.equal(selection("查文件名 "+q,code,true), action);
    assert.equal(command(action,code), action);
    assert.equal(selection(action,code,false), "");
    assert.equal(selection("查文件名 "+q,code,false), "");
    assert.equal(selection(action,"FFFFFF000000",true), "");
  }
  for (const q of ["", ".", "..", "../x","D:x","x\\x","a|b","a; READ 1","a\n选2","a\u200b","a\tb","*".repeat(11),"a".repeat(129)]) {
    assert.equal(selection("查文件名 "+q,code,true), "");
    assert.equal(command("LF "+code+" FIND "+q,code), "");
  }
});

test("automatic result names must be a subset of the exact sent listing", () => {
  const {knownLookup} = load();
  const previous = {token:code, listing:true,line:"LF "+code+" FIND *.csv",
    text:'1 "hidden.csv"\n资料目录（'+code+'）第 1 至 1 项，共 2 项。\n1 "A/a.csv"\n提示'};
  const next = {token:"AAAAAAAAAAAA", listing:true,
    text:'以下是本次匹配的文件名，请按本次编号选取。\n文件名匹配（AAAAAAAAAAAA）第 1 至 1 项，共 1 项。\n1 "A/a.csv"\n提示'};
  assert.ok(knownLookup(previous,next));
  for (const replacement of ["B/a.csv","hidden.csv","A/a.csv\"\n2 \"unknown.csv"]) {
    assert.ok(!knownLookup(previous,{...next,text:next.text.replace("A/a.csv",replacement)}));
  }
  assert.ok(!knownLookup({...previous,line:"LF "+code+" MORE"},next));
  assert.ok(!knownLookup({...previous,line:"LF "+code+" READ 1"},next));
  assert.ok(!knownLookup(previous,{...next,listing:false}));
});

test("open only a folder number on the matched listing", () => {
  const {selection} = load();
  assert.equal(selection("展开2",code,true),"LF "+code+" OPEN 2");
  for (const q of ["展开0","展开01","展开../","展开2\n选1","展开1000"]) assert.equal(selection(q,code,true),"");
  assert.equal(selection("展开1",code,false),"");
});

test("manual continuation needs the exact terminal document turn, never a model command", () => {
  const {canResume, selection} = load();
  const previous = {unread:true, token:"", listing:false, text:"document"};
  assert.equal(canResume(previous,"answer"),true);
  for (const phase of ["selection","changed","generating","refused","ambiguous","unmatched"]) {
    assert.equal(canResume(previous,phase),false);
  }
  for (const extra of [{unread:false},{token:code},{listing:true},{line:"选1"}]) {
    assert.equal(canResume({...previous,...extra},"answer"),false);
  }
  for (const request of ["继续","下一段","LF "+code+" RESUME","LF "+code+" READ 1"]) {
    assert.equal(selection(request,"",false),"");
  }
});

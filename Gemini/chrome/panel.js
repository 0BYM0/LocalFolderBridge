"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const P = globalThis.FolderProtocol;
  const URL_LOCAL = "http://127.0.0.1:47843/chat";
  const DEFAULT = "Gemini 普通 Chat";
  const END = "本机共享已结束。若要继续，请重新申请。";
  const NO_PAGE = "请在 Chrome 打开或刷新 Gemini 普通 Chat，再重新申请。";
  const NO_SERVER = "未连上蓝色桌面程序。请先点击「Neon Chat 直连」，确认显示「直连就绪」。";
  let session = null;
  let disconnecting = false;
  let connecting = false;
  let windowId = null;
  const key = () => Array.from(crypto.getRandomValues(new Uint8Array(32)),
    n => n.toString(16).padStart(2,"0")).join("");
  const time = seconds => [Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60]
    .slice(seconds>=3600 ? 0 : 1).map(n => String(n).padStart(2,"0")).join(":");
  const valid = s => s !== null && s === session && !s.abort.signal.aborted;
  function requireLive(s) {
    if (!valid(s)) throw new Error(END);
  }
  function note(text = "", bad = false) {
    $("notice").textContent = text;
    $("notice").classList.toggle("error",bad);
    if (bad) $("notice").scrollIntoView({block:"nearest"});
  }
  function show(id) {
    for (const part of ["connect","pending","workspace","paused"]) $(part).hidden = id !== part;
    $("disconnect").hidden = id === "connect";
    $("disconnect").textContent = id === "pending" ? "取消申请" : "结束共享";
  }

  // Only trusted extension pages have the session identifier. Neither a content
  // script nor a site gets a general-purpose method to relay HTTP requests.
  async function local(s, body) {
    const close = body.op === "close";
    if (!close) requireLive(s);
    const controller = new AbortController();
    const abort = () => controller.abort();
    if (!close) s.abort.signal.addEventListener("abort",abort,{once:true});
    const timer = setTimeout(abort, close ? 2000 : ["request","status"].includes(body.op) ? 6000 : 55000);
    try {
      const response = await fetch(URL_LOCAL,{
        method:"POST", headers:{"Content-Type":"application/json","X-Folder-Session":s.key},
        body:JSON.stringify(body), credentials:"omit", cache:"no-store",
        redirect:"error", referrerPolicy:"no-referrer", signal:controller.signal, keepalive:close
      });
      if (!close) requireLive(s);
      const data = await response.json();
      if (!response.ok) {
        if (data.code === "expired") throw new Error(END);
        throw new Error(data.error || NO_SERVER);
      }
      return data;
    } catch (error) {
      if (error instanceof TypeError || error.name === "AbortError") throw new Error(NO_SERVER);
      throw error;
    } finally {
      clearTimeout(timer);
      s.abort.signal.removeEventListener("abort",abort);
    }
  }

  async function current() {
    const [t] = await chrome.tabs.query({currentWindow:true,active:true});
    if (!t?.id || t.incognito || !P.chatPath(t.url)) throw new Error(NO_PAGE);
    return t;
  }
  function post(tab, msg) {
    return chrome.tabs.sendMessage(tab,{product:"local-folders-v1",...msg},{frameId:0});
  }
  async function page(s, msg) {
    const t = await current();
    requireLive(s);
    if (t.id !== s.tab || t.windowId !== s.windowId) throw new Error("已切换标签页。");
    const answer = await post(s.tab,msg).catch(()=>{ throw new Error(NO_PAGE); });
    requireLive(s);
    if (!answer?.ok) throw new Error(answer?.error || NO_PAGE);
    return answer;
  }

  function clearDraft() {
    $("auto").checked = false;
    $("preview").textContent = $("choice").textContent = $("trail").textContent = $("receipt").textContent = "";
    $("review").hidden = $("tracking").hidden = $("restart").hidden = true;
    $("halt").hidden = $("next").hidden = true;
    $("prepare").hidden = false;
    $("question").readOnly = false;
    for (const id of ["insert","restart","next","auto","search","copy"]) $(id).disabled = false;
    document.body.classList.remove("compact");
  }
  function end(message, bad=false) {
    const prev = session;
    session = null;
    if (prev) {
      if (prev.bound) chrome.storage.session.remove(slot(prev));
      prev.abort.abort();
      clearTimeout(prev.timer);
      post(prev.tab,{op:"reset"}).catch(()=>{});
      disconnecting = true;
      local(prev,{op:"close"}).catch(()=>{}).finally(()=>{
        disconnecting = false;
        $("request").disabled = connecting;
      });
      prev.packet = prev.previous = prev.plan = null;
      prev.paths = [];
      prev.checked.clear();
    }
    $("request").disabled = disconnecting || connecting;
    $("mode").textContent = DEFAULT;
    $("files").replaceChildren();
    $("tag").textContent = $("folder").textContent = $("awaitPath").textContent = "";
    $("filename").value = $("path").value = $("question").value = $("search").value = "";
    clearDraft();
    show("connect");
    note(message,bad);
  }
  function fileIds(s) {
    const filter = $("search").value.trim().toLocaleLowerCase();
    return s.paths.flatMap((p,i) => p.toLocaleLowerCase().includes(filter) ? [i+1] : []);
  }
  function counts(s) {
    const count = s.checked.size, n = fileIds(s).length;
    $("summary").textContent = ($("search").value.trim() ? "筛选后 " : s.folders.length+" 个目录 · ")+
      n+" 份文件"+(count ? " · 已选 "+count : "");
    $("clear").disabled = !count || s.busy;
    const named = Boolean($("filename").value.trim());
    $("search").disabled = named || s.busy;
    $("filename").disabled = s.busy || Boolean(count || $("search").value.trim());
    $("byName").disabled = $("filename").disabled || !named;
    $("direct").disabled = named || s.busy || count < 1 || count > 8;
    const filter = $("search").value.trim();
    $("askIndex").disabled = named || s.busy || (!count && !n && (Boolean(filter) || !s.folders.length));
    $("up").hidden = !s.folder;
    $("up").disabled = s.busy;
    $("refresh").disabled = s.busy;
    if (named) {
      $("scope").textContent = "仅预览这一个文件。清空路径即可让模型选择。";
      return;
    }
    $("scope").textContent = count
      ? "仅使用勾选的 "+count+" 份，包括已选但被筛选隐藏的文件。直接带入最多 8 份。"
      : filter ? "查找限于筛选出的 "+n+" 份文件。"
      : "首批只列当前层。可在问题里写相对路径，模型能跨层查文件名，无需勾选。";
  }
  function setLayer(s, data) {
    if (!Array.isArray(data.folders) || !/^[a-f0-9]{32}$/.test(data.revision))
      throw new Error("请更新桌面程序并重新加载扩展。");
    s.revision = data.revision;
    s.paths = data.paths;
    s.folders = data.folders;
    s.folder = data.folder;
    s.checked.clear();
    $("filename").value = $("search").value = "";
    $("limits").textContent = data.limited ? "当前层清单不完整，仍可按名查找。" : "";
    $("folder").textContent = s.path + (s.folder ? " / "+s.folder : "");
    renderFiles(s);
  }
  async function browse(s,id) {
    if (!valid(s) || s.busy || s.plan || s.track || $("prepare").hidden) return;
    hold(s,true);
    try {
      await contextStillMatches(s);
      const refreshing = id === null;
      const data = await local(s,refreshing
        ? {op:"refresh",revision:s.revision} : {op:"browse",id,revision:s.revision});
      requireLive(s);
      s.resumeKey = "";
      setLayer(s,data);
      note(refreshing ? "已刷新当前层，勾选和筛选已清空。请重新核对范围。" : "已切换目录，之前的勾选已清空。");
    } catch(err) {
      if (valid(s)) note(err.message,true);
    } finally {
      if (valid(s)) hold(s,false);
    }
  }
  $("up").onclick = ()=>browse(session,0);
  $("refresh").onclick = ()=>browse(session,null);
  function renderFiles(s) {
    const wrap = document.createDocumentFragment();
    if (!$("search").value.trim()) s.folders.forEach((folder,i)=>{
      const btn = document.createElement("button");
      btn.className = "link child";
      btn.textContent = "▸ "+folder.split("/").pop();
      btn.onclick = ()=>browse(s,i+1);
      wrap.append(btn);
    });
    for (const n of fileIds(s)) {
      const line = document.createElement("label");
      line.className = "check";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.disabled = Boolean($("filename").value.trim());
      box.checked = s.checked.has(n);
      box.addEventListener("change",()=>{
        if (!valid(s) || s.busy) { box.checked = s.checked.has(n); return; }
        if (box.checked) s.checked.add(n); else s.checked.delete(n);
        counts(s);
      });
      const name = document.createElement("span");
      name.textContent = s.paths[n-1];
      line.append(box,name);
      wrap.append(line);
    }
    $("files").replaceChildren(wrap);
    counts(s);
  }

  function armClock(s,delay) {
    if (!valid(s)) return;
    clearTimeout(s.timer);
    s.timer = setTimeout(()=>poll(s),delay);
  }
  // On first send the Chat toggle disappears before /app receives its ID.
  // Treat only that gap as pending. Never retry a fill or a send, and do not
  // adopt the URL until page.js has matched the exact new user turn.
  async function observe(s,msg) {
    try {
      return await page(s,msg);
    } catch (err) {
      if (err.message !== "请打开 Gemini 普通新对话并选好模型。" ||
          !valid(s) || !s.track || !s.context.fresh || !s.context.confirmedChat ||
          !s.previous || s.previous.counted || s.adopting) throw err;
      return {phase:"settling"};
    }
  }
  async function contextStillMatches(s) {
    const info = await observe(s,{op:"context"});
    if (info.phase === "settling") return;
    const starting = Boolean(s.track && s.context.fresh && s.previous);
    if (!P.sameContext(s.context,info.context,starting) ||
        (s.adopting && info.context.path !== s.adopting)) {
      throw new Error("对话、页面或模型已改变，已停止共享。");
    }
    // A new URL may be assigned before the response renders. The location
    // is only bound after page.js also verifies the user's actual message.
    if (s.context.path !== info.context.path) s.adopting = info.context.path;
  }
  function checkStatus(s,data) {
    requireLive(s);
    if (data.state === "waiting") return false;
    if (data.state !== "ready" || !Number.isInteger(data.seconds) || data.seconds < 1 || data.seconds > 86400)
      throw new Error(END);
    $("remaining").textContent = time(data.seconds);
    s.expires = Date.now() + data.seconds * 1000;
    return true;
  }
  async function poll(s) {
    if (!valid(s)) return;
    try {
      const status = await local(s,{op:"status"});
      if (!checkStatus(s,status)) { armClock(s,1200); return; }
      if (s.paused) return await restore(s);
      requireLive(s);
      if (!s.ready) {
        const info = await page(s,{op:"context"});
        if (s.context.doc !== info.context.doc) return pause(s);
        if (!P.sameContext(s.context,info.context)) throw new Error("授权期间页面或模型已改变。");
        note("本机已同意，正在读取文件名…");
        const data = await local(s,{op:"snapshot"});
        requireLive(s);
        s.ready = true;
        setLayer(s,data);
        show("workspace");
        note();
      }
      if (!s.busy) {
        if (s.track) await track(s);
        else await contextStillMatches(s);
      }
      armClock(s,s.track ? 1250 : 4500);
    } catch (err) {
      if (!valid(s)) return;
      if (s.bound && [NO_PAGE,"已切换标签页。","请回到当前 Gemini 普通 Chat。","无法唯一识别模型选择器。请刷新 Gemini 后再试。"].includes(err.message)) {
        if (!s.paused) pause(s);
        else armClock(s,1800);
      } else end(err.message,true);
    }
  }

  const slot = s => "folder:"+s.tab;
  function binding({tab,windowId,path,key,context}) {
    return {tab,windowId,path,key,context};
  }
  async function remember(s) {
    requireLive(s);
    s.bound = true;
    await chrome.storage.session.set({[slot(s)]:binding(s)});
    requireLive(s);
  }
  function pause(s) {
    if (!valid(s) || s.paused || !s.bound) return;
    s.abort.abort();
    clearTimeout(s.timer);
    post(s.tab,{op:"reset"}).catch(()=>{});
    suspended(binding(s));
  }
  function suspended(saved) {
    const s = session = {...saved,bound:true,paused:true,abort:new AbortController(),
      paths:[],checked:new Set(),ready:false,busy:false,track:false,auto:0};
    clearDraft();
    $("filename").value = $("path").value = $("question").value = $("search").value = "";
    $("folder").textContent = $("tag").textContent = $("awaitPath").textContent = "";
    $("files").replaceChildren();
    $("mode").textContent = DEFAULT;
    $("confirm").hidden = $("resume").hidden = true;
    show("paused");
    note();
    armClock(s,350);
  }
  async function restore(s) {
    const [tab] = await chrome.tabs.query({active:true,windowId:s.windowId});
    requireLive(s);
    if (tab?.id !== s.tab || tab.status === "loading") {
      $("confirm").hidden = $("resume").hidden = true;
      s.confirmDoc = null;
      return armClock(s,1400);
    }
    if (P.chatPath(tab.url) !== s.context.path) return end("已离开原对话，已停止共享。",true);
    const info = await page(s,{op:"context"});
    const now = info.context;
    if (!info.workspace || now.path !== s.context.path || now.mode !== s.context.mode) {
      return end("对话或模型已变化，已停止共享。",true);
    }
    if (now.doc !== s.context.doc && s.accepted !== now.doc) {
      s.confirmDoc = now.doc;
      $("confirm").hidden = $("resume").hidden = false;
      return armClock(s,1800);
    }
    s.context = now;
    await remember(s);
    s.paused = false;
    $("mode").textContent = now.mode.replace(/^Open mode picker, currently /i,"");
    armClock(s,0);
  }
  $("resume").onclick = ()=>{
    const s = session;
    if (s?.paused && s.confirmDoc) {
      s.accepted = s.confirmDoc;
      $("confirm").hidden = $("resume").hidden = true;
      armClock(s,0);
    }
  };

  async function request(event) {
    event.preventDefault();
    if (session || connecting || disconnecting) return;
    const path = $("path").value.trim().replace(/^"([^"]+)"$/,"$1");
    if (!/^[A-Za-z]:[\\/][^\\/]/.test(path)) return note("请填写带盘符的完整子目录。",true);
    connecting = $("request").disabled = true;
    note("正在核对标签页和本机程序…");
    let s;
    try {
      const t = await current();
      windowId = t.windowId;
      session = s = {
        tab:t.id, windowId, path, key:key(), abort:new AbortController(),
        checked:new Set(), paths:[], ready:false, busy:false, track:false, auto:0
      };
      const info = await page(s,{op:"context"});
      if (!info.workspace) throw new Error("请在 Chrome 扩展管理页重新加载扩展，然后刷新 Gemini。");
      s.context = info.context;
      $("mode").textContent = info.context.mode.replace(/^Open mode picker, currently /i,"");
      const reply = await local(s,{op:"request",path});
      requireLive(s);
      if (reply.state !== "waiting" || !/^[A-F0-9]{4}$/.test(reply.tag)) throw new Error(NO_SERVER);
      await remember(s);
      $("tag").textContent = reply.tag;
      $("awaitPath").textContent = s.path;
      show("pending");
      note();
      armClock(s,700);
    } catch (err) {
      if (!s || valid(s)) end(err.message,true);
    } finally {
      connecting = false;
      $("request").disabled = disconnecting;
    }
  }

  // Nothing on a newly opened web page can request a folder. Only a toolbar
  // action followed by an explicit form submission starts the desktop request.
  $("connect").addEventListener("submit",request);
  $("disconnect").onclick = () => end("已关闭侧栏会话。已填入网页的内容不会被删除。");
  $("clear").onclick = () => {
    if (session?.ready && !session.busy) {session.checked.clear();renderFiles(session);}
  };
  $("search").oninput = () => {if (session?.ready) renderFiles(session);};

  function renderPreview(s) {
    const part = s.packet;
    $("previewTitle").textContent = part.step ? "核对补充资料" : part.token ? "核对首批清单" : "核对所选正文";
    $("length").textContent = s.plan.length.toLocaleString()+" 字符";
    $("preview").textContent = s.plan;
    $("autoBox").hidden = !(part.token && !part.step && s.context.fresh && s.context.confirmedChat);
    $("auto").checked = false;
    $("review").hidden = $("restart").hidden = false;
    $("tracking").hidden = $("prepare").hidden = true;
    $("question").readOnly = true;
    document.body.classList.add("compact");
    $("review").scrollIntoView({block:"nearest"});
  }
  function hold(s,busy) {
    s.busy = busy;
    for (const id of ["insert","restart","next","auto","search","copy"]) $(id).disabled = busy;
    $("question").readOnly = busy || Boolean(s.plan);
    counts(s);
  }

  async function prepare(s,op,automatic=false) {
    if (!valid(s) || !s.ready || s.busy) return;
    const manualResume = op === "resume";
    let q = op === "next" || manualResume ? s.question : $("question").value.trim();
    hold(s,true);
    note(op === "index" ? "正在准备文件名清单…" : "正在本机生成预览…");
    try {
      const ids = s.checked.size ? [...s.checked].sort((a,b)=>a-b) : fileIds(s);
      let body;
      if (manualResume) {
        if (automatic || s.auto || !s.resumeKey) throw new Error("请手动选择要继续阅读的内容。");
        const view = await page(s,{op:"inspect",context:s.context,previous:s.previous});
        if (!P.canResume(s.previous,view.phase)) throw new Error("上一条消息已变化，未继续读取。");
        s.context = view.context;
        body = {op,key:s.resumeKey};
      } else if (op === "next") {
        const ask = s.previous;
        if (!ask || !P.command(ask.line,ask.token)) throw new Error("请核对此轮选择。");
        const view = await page(s,{op:"inspect",context:s.context,previous:ask});
        if (view.phase !== "selection" || view.line !== ask.line) throw new Error("选择已变化，请重新提问。");
        s.context = view.context;
        body = {op,reply:ask.line};
      } else {
        const info = await page(s,{op:"context"});
        if (!P.sameContext(s.context,info.context)) throw new Error("当前对话或模型已变化，请重新申请。");
        s.original = "";
        if (!q) {
          const native = await page(s,{op:"question",context:s.context});
          q = s.original = native.question;
        }
        s.question = q;
        const limited = s.checked.size || $("search").value.trim();
        if (op === "file" && limited) throw new Error("请先清空筛选和勾选。");
        body = op === "file" ? {op,name:$("filename").value.trim()} : op === "direct" ? {op,ids} : limited ? {op:"subset",ids} : {op:"index"};
        body.revision = s.revision;
      }
      const packet = await local(s,body);
      requireLive(s);
      s.plan = P.draft(packet,q);
      if (!packet.step && s.original) s.plan = s.original+"\n\n"+packet.text;
      s.packet = {...packet,manualResume};
      note();
      if (automatic && packet.listing && !P.knownLookup(s.previous,packet)) {
        s.auto = 0;
        post(s.tab,{op:"disarm"}).catch(()=>{});
        note("请核对本次查找结果，再手动发送。");
      }
      if (!automatic || !s.auto) renderPreview(s);
      else await writeDraft(s,true);
    } catch (err) {
      if (valid(s)) {
        s.track = false;
        s.auto = 0;
        $("halt").hidden = true;
        if (automatic && s.plan) renderPreview(s);
        note(err.message,true);
      }
    } finally {
      if (valid(s)) hold(s,false);
    }
  }
  async function writeDraft(s,automatic) {
    requireLive(s);
    if (!s.packet || !s.plan) throw new Error("请先生成预览。");
    if (automatic && !s.auto) return renderPreview(s);
    if (!checkStatus(s,await local(s,{op:"status"}))) throw new Error(END);
    if (automatic && !s.auto) return renderPreview(s);
    const previous = s.packet.step ? s.previous : null;
    const arm = !automatic && !s.packet.manualResume && !$("autoBox").hidden && $("auto").checked;
    const unread = Boolean(s.packet.resume);
    const info = await page(s,{
      op:"fill",context:s.context,text:s.plan,token:s.packet.token,listing:s.packet.listing,
      previous,arm,submit:automatic,original:s.packet.step ? "" : s.original,
      manualResume:s.packet.manualResume,unread
    });
    s.context = info.context;
    s.auto = automatic ? Math.min(s.auto,info.remaining) : info.remaining;
    if (!s.packet.step) s.receipts = {lists:0,texts:0};
    // Only the trusted panel retains the one-use continuation key.
    s.resumeKey = s.packet.resume || "";
    s.previous = {text:s.plan,token:s.packet.token,listing:s.packet.listing,unread};
    s.settlingAt = null;
    s.plan = s.packet = null;
    s.check = "";
    s.repeats = 0;
    s.track = true;
    s.began = Date.now();
    $("preview").textContent = $("choice").textContent = "";
    $("auto").checked = false;
    $("review").hidden = $("next").hidden = true;
    $("tracking").hidden = $("restart").hidden = false;
    $("halt").hidden = !s.auto;
    $("trackingTitle").textContent = automatic ? "已请求发送本次补充" : "请在 Chat 核对并发送";
    showReceipt(s,false);
    $("trail").textContent = s.auto ? "限本题自动补充，还可发送 "+s.auto+" 条。" : "等待本轮回答。不会自动发送下一条。";
    note();
    armClock(s,1100);
  }

  function showReceipt(s,matched) {
    const {lists,texts} = s.receipts;
    const total = "本题已匹配 · 清单 "+lists+" 条 · 正文 "+texts+" 条";
    $("receipt").textContent = matched ? total : total+"。尚未确认本条已发出。";
  }

  function stopTracking(s,title,message) {
    s.track = false;
    s.auto = 0;
    s.resumeKey = "";
    $("halt").hidden = $("next").hidden = true;
    $("trackingTitle").textContent = title;
    $("trail").textContent = message;
    post(s.tab,{op:"reset"}).catch(()=>{});
    s.previous = null;
  }

  async function track(s) {
    const reply = await observe(s,{op:"inspect",context:s.context,previous:s.previous});
    if (!s.track || s.busy) return;
    if (s.adopting && s.adopting !== reply.context.path) throw new Error("对话已切换，已停止共享。");
    if (reply.phase === "settling") {
      s.check = "";
      $("trackingTitle").textContent = "正在等待 Gemini 建立对话";
      s.settlingAt ||= Date.now();
      if (Date.now()-s.settlingAt > 10000) throw new Error("无法确认新对话中的原始提问，已停止共享。");
      return;
    }
    s.adopting = s.settlingAt = null;
    if (Date.now()-s.began > 300000) {
      return stopTracking(s,"等待超时，已停止检测","请先查看网页中的消息。侧栏不会重发。");
    }
    const adopted = s.context.path !== reply.context.path;
    s.context = reply.context;
    if (adopted) await remember(s);
    if (reply.phase === "changed") {
      return stopTracking(s,"对话内容已变化","本轮与预览不再匹配。已停止自动补充，未采用其他问题的回答。");
    }
    if (!s.previous.counted && ["generating","answer","refused","selection"].includes(reply.phase)) {
      s.previous.counted = true;
      if (s.previous.listing) s.receipts.lists++;
      else s.receipts.texts++;
      showReceipt(s,true);
    }
    if (reply.phase === "unmatched" || reply.phase === "generating") {
      s.check = "";
      if (reply.phase === "generating") $("trackingTitle").textContent = "正在等 Gemini 回答";
      return;
    }
    if (reply.phase === "ambiguous") throw new Error("无法区分当前回复，已停止。");
    const sig = reply.phase+":"+(reply.line || "");
    if (sig !== s.check) {s.check = sig; return;}
    s.track = false;
    if (reply.phase === "refused") {
      return stopTracking(s,"Gemini 未回答本题",s.previous.listing
        ? "本条清单已出现在对话中，未自动补充正文。可返回文件列表，勾选所需文档后点「直接带上所选」。"
        : "正文已出现在对话中。侧栏不会重发。可在新对话问一个不含资料的简单问题，检查当前模型能否正常回答。");
    }
    if (reply.phase === "answer") {
      if (s.resumeKey && P.canResume(s.previous,reply.phase)) {
        s.auto = 0;
        $("halt").hidden = true;
        $("trackingTitle").textContent = "还有未读内容";
        $("trail").textContent = "本轮选读已结束。可以从上次停下的位置手动续读，每段都需核对后发送。";
        $("next").textContent = "手动预览下一段";
        $("next").hidden = false;
        post(s.tab,{op:"disarm"}).catch(()=>{});
        return;
      }
      return stopTracking(s,"Gemini 已回复",s.previous.listing
        ? "没有识别到本轮选择，已停止自动补充。可返回文件列表，勾选文件并点「直接带上所选」。"
        : "请在普通 Chat 查看。没有新的有效选择，已停止自动补充。");
    }
    if (reply.phase !== "selection" || !P.command(reply.line,s.previous.token)) {
      throw new Error("模型未按本轮清单选择，已停止。");
    }
    s.previous.line = reply.line;
    const action = reply.line.slice(("LF "+s.previous.token+" ").length);
    const find = action.startsWith("FIND ");
    const more = action === "MORE" || action.startsWith("OPEN ");
    $("trackingTitle").textContent = more ? "模型申请下一批清单" : "模型已选出文件";
    $("choice").textContent = more ? "下一批" : "选择编号 "+reply.line.split(" READ ")[1];
    $("trail").textContent = more ? "下一批包含尚未核对的文件名，请手动预览。" : "请预览将要补充的资料。";
    $("next").textContent = more ? "核对下一批文件名" : "预览模型选取的内容";
    if (find || action.startsWith("OPEN ")) {
      $("trackingTitle").textContent = find ? "模型请求查找文件名" : "模型请求展开子目录";
      $("choice").textContent = find ? action.slice(5) : "子目录 D"+action.slice(5);
      $("next").textContent = find ? "查找并预览文件名" : "核对子目录清单";
    }
    $("next").hidden = false;
    if (more) {
      s.auto = 0;
      $("halt").hidden = true;
      post(s.tab,{op:"disarm"}).catch(()=>{});
      return;
    }
    if (s.auto) {
      $("trail").textContent = "正在准备下一条补充。";
      await prepare(s,"next",true);
    }
  }

  $("filename").oninput = ()=>{
    const s = session;
    if (!s?.ready) return;
    renderFiles(s);
  };
  $("byName").onclick = ()=>prepare(session,"file");
  $("askIndex").onclick = () => prepare(session,"index");
  $("direct").onclick = () => prepare(session,"direct");
  $("next").onclick = () => prepare(session,session?.resumeKey ? "resume" : "next");
  $("insert").onclick = async()=>{
    const s = session;
    if (!s || s.busy || !s.plan) return;
    hold(s,true);
    try {
      await writeDraft(s,false);
    } catch (err) {
      if (valid(s)) {
        s.auto = 0;
        note(err.message,true);
      }
    } finally { if (valid(s)) hold(s,false); }
  };
  $("copy").onclick = async()=>{
    const s = session;
    if (!s || !s.plan || !s.ready || s.busy) return;
    try {
      if (!checkStatus(s,await local(s,{op:"status"}))) throw new Error(END);
      requireLive(s);
      await navigator.clipboard.writeText(s.plan);
      if (valid(s)) note("已复制。剪贴板可能保留历史，手动粘贴后请核对。不会检测手动发送的内容。");
    } catch {
      if (valid(s)) note("无法复制，请核对本机权限或手动选中预览文字。",true);
    }
  };
  $("halt").onclick = ()=>{
    const s = session;
    if (!s) return;
    s.auto = 0;
    $("halt").hidden = true;
    $("trail").textContent = "已停止自动补充。仍可手动预览。";
    post(s.tab,{op:"disarm"}).catch(()=>{});
  };
  $("restart").onclick = ()=>{
    const s = session;
    if (!s?.ready || s.busy) return;
    s.track = false;
    s.auto = 0;
    s.packet = s.previous = s.plan = null;
    s.resumeKey = "";
    post(s.tab,{op:"reset"}).catch(()=>{});
    clearDraft();
    s.question = s.original = "";
    $("filename").value = "";
    renderFiles(s);
    note("已返回列表。网页草稿不会被清除。");
  };
  $("newQuestion").onclick = ()=>{
    if (!session?.ready || session.busy) return;
    $("restart").click();
    $("question").value = $("search").value = "";
    session.checked.clear();
    renderFiles(session);
    note("目录已保留。可在 Gemini 写下一题。");
  };

  chrome.tabs.onActivated.addListener(({tabId,windowId:id})=>{
    if (!session || id !== windowId) return;
    if (tabId !== session.tab) pause(session);
    else if (session.paused) armClock(session,100);
  });
  chrome.runtime.onMessage.addListener((msg,sender)=>{
    const s = session;
    if (s && sender.id === chrome.runtime.id && sender.tab?.id === s.tab &&
        sender.frameId === 0 && msg.op === "pause" && msg.doc === s.context?.doc) pause(s);
  });
  chrome.tabs.onRemoved.addListener(id=>{if (session?.tab === id) end("原标签页已关闭。");});
  chrome.tabs.onUpdated.addListener((id,change)=>{
    const s = session;
    if (!s || s.tab !== id) return;
    if (change.url && !P.chatPath(change.url)) {
      end("页面已刷新或离开普通 Chat，已停止共享。");return;
    }
    if (change.url && s.context && s.context.path !== P.chatPath(change.url) &&
        !(s.track && s.context.fresh && s.previous)) {
      end("对话已切换，已停止共享。");return;
    }
    // history.pushState also reports "loading". Revalidate the isolated
    // document identity on completion, including on a same-URL refresh.
    if (s.context && !s.paused && (change.status === "complete" || change.url)) {
      contextStillMatches(s).catch(()=>{if (valid(s)) pause(s);});
    }
  });
  window.addEventListener("pagehide",()=>{
    const s = session;
    if (!s?.bound) return end("");
    session = null;
    s.abort.abort();
    clearTimeout(s.timer);
    post(s.tab,{op:"reset"}).catch(()=>{});
  });
  setInterval(()=>{
    const s = session;
    if (!s?.ready || !s.expires) return;
    const seconds = Math.round((s.expires-Date.now())/1000);
    if (seconds<=0) end(END);
    else $("remaining").textContent = time(seconds);
  },1000);
  show("connect");
  $("request").disabled = true;
  (async()=>{
    try {
      windowId = (await chrome.windows.getCurrent()).id;
      const saved = Object.entries(await chrome.storage.session.get(null))
        .find(([k,b])=>k.startsWith("folder:") && b.windowId === windowId)?.[1];
      if (saved && !session) suspended(saved);
    } catch { note("无法读取 Chrome 会话，请重新加载扩展。",true); }
    finally { $("request").disabled = false; }
  })();
})();

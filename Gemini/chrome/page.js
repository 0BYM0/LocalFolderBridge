"use strict";

// This isolated content script has no file access, no server address and no
// session key. It never accepts a window.postMessage or observes typed keys.
(() => {
  if (window.top !== window || location.origin !== "https://gemini.google.com") return;
  const {chatPath, sameContext, samePrompt, selection, turnMatch, genericRefusal} = globalThis.FolderProtocol;
  const doc = crypto.randomUUID();
  const visible = node => node.getClientRects().length && !node.closest('[hidden],[aria-hidden="true"]') &&
    getComputedStyle(node).visibility !== "hidden";
  const nodes = selector => Array.from(document.querySelectorAll(selector)).filter(visible);
  const label = b => (b.getAttribute("aria-label") || b.innerText || "").trim();
  const buttons = re => nodes('button,[role="button"]').filter(b => re.test(label(b)));
  const busy = () => buttons(/^(Stop response|Stop generating|停止回答|停止生成|停止回复|停止回覆|停止回应)$/i).length > 0;
  const no = note => { throw new Error(note); };
  const session = () => {
    const path = chatPath(location.href);
    if (!path || document.visibilityState !== "visible") no("请回到当前 Gemini 普通 Chat。");
    // Gemini also places the identifier on a gem-button wrapper. Read the
    // actual button in both layouts so its accessible label includes effort.
    const model = nodes('button[data-test-id="bard-mode-menu-button"],' +
      'gem-button[data-test-id="bard-mode-menu-button"] > button');
    if (model.length !== 1) no("无法唯一识别模型选择器。请刷新 Gemini 后再试。");
    const mode = (model[0].getAttribute("aria-label") || model[0].innerText).replace(/\s+/g, " ").trim();
    const pressed = buttons(/^(Chat|聊天|对话|對話|Task|任务|任務)$/).filter(b =>
      b.getAttribute("aria-pressed") === "true" || b.getAttribute("aria-checked") === "true");
    if (!mode || pressed.some(b => /^(Task|任务|任務)$/.test(label(b)))) no("请切换到普通 Chat。");
    const fresh = /^\/(?:u\/[0-9]+\/)?app$/.test(path);
    const confirmedChat = pressed.length === 1 && /^(Chat|聊天|对话|對話)$/.test(label(pressed[0]));
    if (fresh && !confirmedChat) no("请打开 Gemini 普通新对话并选好模型。");
    return {doc,path,mode,fresh,confirmedChat};
  };

  function editor() {
    const editors = nodes('rich-textarea [contenteditable="true"][role="textbox"]');
    if (editors.length !== 1) no("无法确认唯一输入框，请手动复制预览。");
    return editors[0];
  }

  function hasExtras(el) {
    return el.querySelector('img,[contenteditable="false"]') ||
      nodes('input-area-v2 [data-test-id*="attachment-preview"],input-area-v2 file-preview,'+
            'input-area-v2 .attachment-container, input-area-v2 [aria-label^="Remove file"],'+
            'input-area-v2 [aria-label^="移除文件"],input-area-v2 [aria-label^="移除檔案"]').length;
  }
  function nativeEditor(expected) {
    const el = editor();
    if (busy() || hasExtras(el) || el.querySelector("strong,a,code,em,pre,ul,ol") ||
        !el.innerText.trim() || el.innerText.length > 2400 ||
        (expected !== undefined && el.innerText !== expected)) {
      no("请检查 Gemini 草稿。仅支持未改动的纯文本问题，最多 2400 字，不能含附件。");
    }
    return el;
  }

  function emptyEditor() {
    const el = editor();
    if (busy() || el.innerText.trim() || el.querySelector('strong') || hasExtras(el)) {
      no("当前有草稿、附件或正在生成，未覆盖输入框。");
    }
    return el;
  }

  // Inspect just the last visible user/assistant pair. No unrelated transcript
  // crosses the isolated world, even when another conversation was opened.
  function lastReply(previous) {
    const queries = nodes("user-query");
    const query = queries.at(-1);
    if (!pending || !previous?.text) return {phase:"unmatched"};
    if (!query || queries.length <= pending.before) return {phase:pending.seen ? "changed" : "unmatched"};
    const block = query.querySelector(".query-text");
    if (!block) return {phase:"unmatched"};
    const lines = [...block.querySelectorAll(".query-text-line")].map(e=>e.textContent);
    const body = lines.length ? lines.join("\n") : block.innerText;
    if (!body.trim() && !pending.seen) return {phase:"unmatched"};
    if (turnMatch(pending,queries.length,body) !== "matched") return {phase:"changed"};
    pending.seen = true;
    const responses = nodes("model-response").filter(r=>
      Boolean(query.compareDocumentPosition(r) & Node.DOCUMENT_POSITION_FOLLOWING));
    if (busy() || !responses.length) return {phase:"generating"};
    if (responses.length !== 1) return {phase:"ambiguous"};
    const answer = responses[0];
    const pieces = Array.from(answer.querySelectorAll("message-content .markdown-main-panel")).filter(visible);
    const done = Array.from(answer.querySelectorAll("button")).some(b => !b.closest("message-content") &&
      /^(Good response|Bad response|Copy|赞|踩|复制|回覆良好|複製|回答得不错|回答得不好)$/i.test(label(b)));
    if (!done || !pieces.length) return {phase:"generating"};
    const text = pieces.length === 1 ? pieces[0].innerText : "";
    const line = selection(text, previous.token, previous.listing);
    if (!line && genericRefusal(text)) return {phase:"refused"};
    return line ? {phase:"selection",line} : {phase:"answer"};
  }

  let remaining = 0;
  let pending = null;
  let revision = 0;
  const nextFrame = () => new Promise(resolve => requestAnimationFrame(resolve));
  function matchesPrevious(req) {
    return pending && req?.token === pending.token && req.listing === pending.listing &&
      samePrompt(req.text,pending.text);
  }
  function boundary(msg) {
    const now = session();
    if (now.doc !== msg.context?.doc || now.mode !== msg.context.mode) no("页面或模型已改变。");
    const answer = matchesPrevious(msg.previous) ? lastReply(msg.previous) : {phase:"unmatched"};
    const matched = ["generating","selection","answer","refused"].includes(answer.phase);
    if (msg.op === "inspect" && matchesPrevious(msg.previous) && answer.phase === "unmatched" &&
        now.path !== msg.context.path && sameContext(msg.context,now,true)) {
      return {now,answer:{phase:"settling"}};
    }
    if (!sameContext(msg.context,now,matched)) no("未能确认还是原对话，已停止。");
    return {now,answer};
  }
  async function insert(msg) {
    const {now,answer} = boundary(msg);
    if (typeof msg.text !== "string" || !msg.text.trim() || msg.text.length > 54000) no("资料不完整。");
    if (msg.manualResume) {
      if (msg.submit || msg.arm || msg.token || msg.listing || !msg.previous?.unread ||
          !globalThis.FolderProtocol.canResume(pending,answer.phase)) {
        no("无法确认上一段已发送，已停止续读。");
      }
    } else if (msg.previous && (answer.phase !== "selection" || answer.line !== msg.previous.line)) {
      no("上一条选择已经变化，未写入。");
    }
    const auto = msg.submit === true;
    if (auto) {
      const read = msg.previous?.line?.startsWith("LF "+msg.previous.token+" READ ") &&
        !msg.listing && msg.text.startsWith("以下是你所选的文档片段。");
      if (remaining <= 0 || (!read && !globalThis.FolderProtocol.knownLookup(msg.previous,msg)))
        no("自动补充已停止。");
    }
    const append = Boolean(msg.original);
    if (append && (auto || msg.previous || !msg.text.startsWith(msg.original+"\n\n"))) {
      no("草稿与预览不一致。");
    }
    const el = append ? nativeEditor(msg.original) : emptyEditor();
    const before = nodes("user-query").length;
    if (msg.arm && before !== 0) no("自动补充仅支持空白的新对话。");
    const id = ++revision;
    if (!auto) remaining = msg.arm === true && now.fresh && now.confirmedChat ? 2 : 0;
    el.focus({preventScroll:true});
    if (el !== document.activeElement || (append ? el.innerText !== msg.original : el.innerText.trim())) no("请先清空普通对话的输入框。");
    const range = document.createRange();
    range.selectNodeContents(el);
    if (append) {
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      let tail;
      while (walker.nextNode()) tail = walker.currentNode;
      if (!tail) no("无法定位草稿末尾。");
      range.setStart(tail,tail.length);
    }
    range.collapse(true);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    if (!document.execCommand("insertText", false, append ? msg.text.slice(msg.original.length) : msg.text)) no("浏览器未接受输入，请复制预览。");
    await nextFrame();
    await nextFrame();
    if (id !== revision || !sameContext(now,session()) || editor() !== el || nodes("user-query").length !== before ||
        !samePrompt(el.innerText,msg.text) || hasExtras(el)) {
      remaining = 0;
      no("草稿与预览不一致，已停止，请在网页核对。");
    }
    if (auto) {
      const latest = lastReply(msg.previous);
      const send = buttons(/^(Send message|发送消息|傳送訊息|发送|送出)$/).filter(b =>
        !b.disabled && b.getAttribute("aria-disabled") !== "true" &&
        b.closest("input-area-v2, input-area, .input-area")?.contains(el));
      if (latest.phase !== "selection" || latest.line !== msg.previous.line ||
          send.length !== 1 || remaining <= 0 || document.activeElement !== el || busy()) {
        remaining = 0;
        no("资料已填入，未能安全确认发送按钮，请手动核对并发送。");
      }
      remaining--;
      send[0].click();
    }
    pending = {text:msg.text,token:msg.token,listing:msg.listing,unread:msg.unread,before,seen:false};
    if (!msg.token) remaining = 0;
    return {context:now,remaining,submitted:auto};
  }

  async function receive(msg) {
    switch (msg.op) {
      case "disarm":
        revision++;
        remaining = 0;
        return {};
      case "reset":
        revision++;
        remaining = 0;
        pending = null;
        return {};
      case "context":
        return {context:session(),lookup:true,workspace:true};
      case "question": {
        const {now} = boundary(msg);
        return {context:now,question:nativeEditor().innerText};
      }
      case "inspect": {
        const {now,answer} = boundary(msg);
        return {context:now,...answer};
      }
      case "fill":
        return insert(msg);
      default: no("未知操作。");
    }
  }

  chrome.runtime.onMessage.addListener((msg, sender, send) => {
    if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL("panel.html") ||
        !msg || msg.product !== "local-folders-v1") return false;
    receive(msg).then(result=>send({ok:true,...result})).catch(err=>send({ok:false,error:err.message}));
    return true;
  });
  function leave() {
    revision++;
    remaining = 0;
    pending = null;
    if (chrome.runtime.id) chrome.runtime.sendMessage({op:"pause",doc}).catch(()=>{});
  }
  document.addEventListener("visibilitychange",()=>{if (document.hidden) leave();});
  window.addEventListener("pagehide",leave);
})();

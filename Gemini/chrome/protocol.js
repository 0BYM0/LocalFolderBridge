"use strict";

(() => {
  const chatRoute = /^\/(?:u\/[0-9]+\/)?app(?:\/[a-zA-Z0-9_-]+)?$/;
  const startRoute = /^\/(?:u\/[0-9]+\/)?app$/;
  const token = /^[0-9A-F]{12}$/;

  function chatPath(raw) {
    try {
      const url = new URL(raw);
      const path = url.pathname.replace(/\/$/, "");
      if (url.origin !== "https://gemini.google.com" || url.username || url.password ||
          !chatRoute.test(path) || /task/i.test(url.searchParams.get("mode") || "")) return "";
      return path;
    } catch {
      return "";
    }
  }

  function command(raw, label) {
    if (typeof raw !== "string" || raw.length > 180 || !token.test(label)) return "";
    const line = raw.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, "");
    const prefix = "LF " + label + " ";
    if (!line.startsWith(prefix)) return "";
    const action = line.slice(prefix.length);
    if (action === "MORE") return line;
    if (/^OPEN [1-9][0-9]{0,2}$/.test(action)) return line;
    if (action.startsWith("FIND ")) {
      const q = action.slice(5);
      if (raw !== line || !q || q === "." || q === ".." || q !== q.trim() ||
          [...q].length > 128 || q.split("*").length > 11 ||
          /[;\/\\:<>|"\p{C}\p{Zl}\p{Zp}]|[^\S ]/u.test(q)) return "";
      return line;
    }
    if (!action.startsWith("READ ")) return "";
    const ids = new Set();
    const parts = action.slice(5).split(",");
    if (parts.length > 4) return "";
    for (const part of parts) {
      const m = /^([1-9][0-9]{0,2})(?::[1-9][0-9]{0,4}(?::([0-9]{1,7}))?)?$/.exec(part);
      if (!m || m[0] !== part || ids.has(m[1]) || Number(m[2] || 0) > 8388608) return "";
      ids.add(m[1]);
    }
    return line;
  }

  // The natural-language form is available only for a verified catalog
  // question. Do not treat numeric answers in ordinary prose as requests.
  function selection(raw,label,listing) {
    if (typeof raw !== "string" || raw.length > 180 || !token.test(label)) return "";
    const line = raw.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g,"");
    if (listing === true) {
      if (/^展开 ?[1-9][0-9]{0,2}$/.test(line)) return "LF "+label+" OPEN "+line.slice(2).trim();
      if (line.startsWith("查文件名 ")) return command("LF "+label+" FIND "+line.slice(5),label);
      if (line === "下一批") return "LF "+label+" MORE";
      const m = /^选 ?[1-9][0-9]{0,2}(?: ?[,，] ?[1-9][0-9]{0,2}){0,3}$/.exec(line);
      if (m && m[0] === line) {
        return command("LF "+label+" READ "+line.slice(1).replace(/ /g,"").replace(/，/g,","),label);
      }
    }
    if (listing !== true && /^LF [A-F0-9]{12} (FIND|OPEN) /.test(line)) return "";
    return command(line,label);
  }

  // Extract only numbered file rows below the exact catalog header. Never
  // take a file name from the user's question or from a directory row.
  function rows(packet, title) {
    if (!packet?.listing || !token.test(packet.token) || typeof packet.text !== "string") return null;
    const lines = packet.text.split("\n");
    const i = lines.findLastIndex(s => s.startsWith(title+"（"+packet.token+"）第 "));
    if (i < 0 || (title === "文件名匹配" && i !== 1)) return null;
    const data = lines.slice(i+1,-1);
    if (!data.length || data.length > 100) return null;
    const names = new Set();
    for (const row of data) {
      const match = /^(D?)[1-9][0-9]{0,2} ("[^"]+")$/u.exec(row);
      if (!match || (match[1] && title === "文件名匹配")) return null;
      if (!match[1]) names.add(match[2]);
    }
    return names;
  }

  function knownLookup(previous, packet) {
    if (!previous?.line?.startsWith("LF "+previous.token+" FIND ") ||
        !command(previous.line,previous.token) ||
        !packet?.text?.startsWith("以下是本次匹配的文件名，请按本次编号选取。\n")) return false;
    const before = rows(previous,"资料目录");
    const after = rows(packet,"文件名匹配");
    return Boolean(before && after?.size && [...after].every(name=>before.has(name)));
  }

  function sameContext(before, now, sent = false) {
    if (!before || !now || !before.doc || before.doc !== now.doc ||
        !before.mode || before.mode !== now.mode ||
        !chatRoute.test(before.path) || !chatRoute.test(now.path)) return false;
    if (before.path === now.path) return true;
    return sent && startRoute.test(before.path) && now.path.startsWith(before.path + "/");
  }

  function samePrompt(left, right) {
    const plain = text => typeof text === "string" ? text.replace(/[\s\u00a0]+/gu, " ").trim() : "";
    return Boolean(plain(left)) && plain(left) === plain(right);
  }

  // A duplicate draft must not adopt a reply from a previous identical question.
  // When the site virtualizes away a turn, fail closed instead of guessing.
  function turnMatch(pending, count, text) {
    if (count <= pending.before) return pending.seen ? "changed" : "waiting";
    if (count !== pending.before + 1) return "changed";
    return samePrompt(text,pending.text) ? "matched" : "changed";
  }

  function canResume(previous, phase) {
    return phase === "answer" && previous?.unread === true && previous.token === "" &&
      previous.listing === false && !previous.line && Boolean(previous.text);
  }

  // Presentation only. A short canned response never triggers a file read,
  // grants access, switches models, resends a message or leaves this tab.
  function genericRefusal(raw) {
    if (typeof raw !== "string" || raw.length > 180) return false;
    const text = raw.trim().replace(/’/g,"'").replace(/[ \t]+/g," ");
    return /^(?:请恕我爱莫能助，)?(?:身为|我只?是)一个(?:语言模型|文本 ?AI)[，,](?:在这方面)?(?:我)?(?:没法帮到你|没办法提供这方面的帮助|无法提供这方面的帮助|理解不了这个问题，因此没法帮上忙|不能理解或回复你的这个问题|这超出了我的设计用途)[。！!]?$/u.test(text) ||
      /^(?:I'm having a hard time fulfilling your request\. Can I help you with something else instead\?|I'm just a language model\. I'm not designed for that\.)$/i.test(text);
  }

  function draft(part, question) {
    if (!part || typeof part.text !== "string" || !part.text.trim() || part.text.length > 50000 ||
        !Number.isInteger(part.step) || part.step < 0 || part.step > 6 ||
        !(part.token === "" || token.test(part.token)) || !question?.trim() || question.length > 2400) {
      throw new Error("请填写问题并重新生成预览。");
    }
    return part.step ? part.text : "我的问题\n" + question.trim() + "\n\n" + part.text;
  }

  const api = Object.freeze({ chatPath, command, selection, knownLookup, sameContext, samePrompt, turnMatch, canResume, genericRefusal, draft });
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else globalThis.FolderProtocol = api;
})();

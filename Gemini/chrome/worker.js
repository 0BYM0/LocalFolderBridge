"use strict";

// Opening the side panel is always a browser toolbar action. Only cleanup runs in the background.
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {
  chrome.action.setTitle({title: "请从 Chrome 侧栏打开 LocalFolderBridge Side Panel"});
});

// Trusted extension contexts only. The browser discards this store on exit.
chrome.tabs.onRemoved.addListener(async tab => {
  const slot = "folder:"+tab;
  const binding = (await chrome.storage.session.get(slot))[slot];
  if (!binding || binding.tab !== tab) return;
  await chrome.storage.session.remove(slot);
  try {
    await fetch("http://127.0.0.1:47843/chat",{
      method:"POST",headers:{"Content-Type":"application/json","X-Folder-Session":binding.key},
      credentials:"omit",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer",
      body:JSON.stringify({op:"close"}),signal:AbortSignal.timeout(3000)
    });
  } catch { /* The desktop deadline remains authoritative on transport failure. */ }
});

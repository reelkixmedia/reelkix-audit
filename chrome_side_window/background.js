// One chat window on the right half of the screen, our page on the left half. The next chat opens in that same window.
// It never reads a page, types, or presses anything on Facebook, Instagram or TikTok.
const HOSTS = ["m.me", "ig.me", "www.facebook.com", "www.instagram.com", "www.tiktok.com"];
let last = Promise.resolve();

async function show(url, scr, page) {
  const u = new URL(url);
  if (u.protocol !== "https:" || !HOSTS.includes(u.hostname)) return;
  const { tabId } = await chrome.storage.session.get("tabId");
  if (tabId) {
    try {
      const tab = await chrome.tabs.update(tabId, { url, active: true });
      await chrome.windows.update(tab.windowId, { focused: true });
      return;
    } catch (e) { /* that window was closed: make a new one */ }
  }
  const half = Math.floor(scr.width / 2);
  await chrome.windows.update(page.windowId, { state: "normal" });
  await chrome.windows.update(page.windowId, { left: scr.left, top: scr.top, width: half, height: scr.height });
  const win = await chrome.windows.create({
    url, type: "popup", focused: true, left: scr.left + half, top: scr.top, width: scr.width - half, height: scr.height,
  });
  await chrome.storage.session.set({ tabId: win.tabs[0].id });
}

chrome.runtime.onMessage.addListener((m, sender) => {
  // one at a time, so two quick presses can't open two windows
  if (sender.tab) last = last.then(() => show(m.url, m.screen, sender.tab)).catch((e) => console.warn("side window:", e.message));
});

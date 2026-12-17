// Runs only on our own Messages page: tells the page the helper is here, and passes "open this chat" on.
document.documentElement.dataset.side = "1";
document.addEventListener("reelkix-open", (e) => {
  chrome.runtime.sendMessage({
    url: String(e.detail),
    screen: { left: screen.availLeft || 0, top: screen.availTop || 0, width: screen.availWidth, height: screen.availHeight },
  });
});

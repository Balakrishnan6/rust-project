const EVENT_ENDPOINT = "http://127.0.0.1:8765/events/domain";
const lastDomainByTab = new Map();

async function reportTab(tabId, tab) {
  if (!tab || !tab.url || !/^https?:\/\//i.test(tab.url)) return;

  let domain;
  try {
    domain = new URL(tab.url).hostname.toLowerCase();
  } catch {
    return;
  }
  if (!domain || lastDomainByTab.get(tabId) === domain) return;

  try {
    const response = await fetch(EVENT_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain }),
    });
    if (response.status === 202) {
      lastDomainByTab.set(tabId, domain);
      return;
    }
    if (response.status === 409) {
      lastDomainByTab.delete(tabId);
      return;
    }
    if (!response.ok && response.status !== 409) {
      console.warn("Laptop Usage Tracker rejected a website event:", response.status);
    }
  } catch (error) {
    console.warn("Laptop Usage Tracker desktop app is unavailable:", error.message);
  }
}

chrome.tabs.onActivated.addListener(({ tabId }) => {
  chrome.tabs.get(tabId).then((tab) => reportTab(tabId, tab)).catch((error) => {
    console.warn("Could not read active tab:", error.message);
  });
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (tab.active && (changeInfo.url || changeInfo.status === "complete")) {
    reportTab(tabId, tab);
  }
});

chrome.tabs.onRemoved.addListener((tabId) => lastDomainByTab.delete(tabId));

chrome.alarms.create("tracker-session-check", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name !== "tracker-session-check") return;
  chrome.tabs.query({ active: true, lastFocusedWindow: true }).then((tabs) => {
    for (const tab of tabs) {
      if (tab.id !== undefined) reportTab(tab.id, tab);
    }
  }).catch((error) => {
    console.warn("Could not check the current active tab:", error.message);
  });
});

chrome.tabs.query({ active: true, lastFocusedWindow: true }).then((tabs) => {
  for (const tab of tabs) {
    if (tab.id !== undefined) reportTab(tab.id, tab);
  }
}).catch((error) => {
  console.warn("Could not inspect the current active tab:", error.message);
});

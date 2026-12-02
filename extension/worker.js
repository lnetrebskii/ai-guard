const host = "com.lnetrebskii.aiguard";
const ruleId = 2;
let connection;
let lease;
let updates = Promise.resolve();

function allowRequests(allowed) {
  const allow = {
    id: ruleId,
    priority: 2,
    action: {type: "allow"},
    condition: {regexFilter: "^https?://", excludedResourceTypes: ["websocket"]},
  };
  updates = updates.catch(() => {}).then(() => chrome.declarativeNetRequest.updateSessionRules({
    removeRuleIds: [ruleId],
    addRules: allowed ? [allow] : [],
  }));
  return updates;
}

function connect() {
  if (connection) return;
  allowRequests(false).catch(console.error);
  const port = chrome.runtime.connectNative(host);
  connection = port;
  port.onMessage.addListener(({allowed}) => {
    clearTimeout(lease);
    allowRequests(allowed === true).then(() => {
      if (connection === port) port.postMessage({type: "applied"});
    }).catch(() => port.disconnect());
    if (allowed === true) lease = setTimeout(() => allowRequests(false).catch(console.error), 8000);
  });
  port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    connection = undefined;
    clearTimeout(lease);
    allowRequests(false).catch(console.error);
    chrome.alarms.create("reconnect", {delayInMinutes: 0.5});
  });
  port.postMessage({type: "connect"});
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "reconnect") connect();
});
connect();

// WebSocket connection
let ws = null;
let reconnectTimer = null;

function connectWs() {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${protocol}//${location.host}/ws`);

    ws.onopen = () => {
        setConnectionStatus(true);
        if (reconnectTimer) {
            clearInterval(reconnectTimer);
            reconnectTimer = null;
        }
    };

    ws.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        if (msg.type === "status") {
            updateUI(msg.data);
        }
    };

    ws.onclose = () => {
        setConnectionStatus(false);
        if (!reconnectTimer) {
            reconnectTimer = setInterval(connectWs, 3000);
        }
    };

    ws.onerror = () => {
        ws.close();
    };
}

function setConnectionStatus(connected) {
    const dot = document.getElementById("statusDot");
    const text = document.getElementById("statusText");
    dot.className = `connection-dot ${connected ? "connected" : "disconnected"}`;
    text.textContent = connected ? "Connected" : "Disconnected";
}

function updateUI(data) {
    // Counters
    document.getElementById("countAvailable").textContent = data.available || 0;
    document.getElementById("countUsed").textContent = data.used || 0;
    document.getElementById("countBad").textContent = data.bad || 0;

    // Current state
    document.getElementById("currentProxy").textContent = data.current_proxy || "—";
    document.getElementById("currentUa").textContent = data.current_ua || "—";

    // Disable buttons if no proxies available
    const noProxies = (data.available || 0) === 0;
    document.getElementById("btnProxy").disabled = noProxies;
    document.getElementById("btnBoth").disabled = noProxies;

    // Browser status
    if (data.browser_alive === false) {
        document.getElementById("btnUa").disabled = true;
    } else {
        document.getElementById("btnUa").disabled = false;
    }

    // Proxy table
    renderProxyTable(data.proxies || []);

    // Event log
    renderLog(data.history || []);
}

function renderProxyTable(proxies) {
    const tbody = document.getElementById("proxyTable");
    if (!proxies.length) {
        tbody.innerHTML = '<tr><td colspan="2" class="empty-msg">No proxies loaded</td></tr>';
        return;
    }
    tbody.innerHTML = proxies.map(p => `
        <tr>
            <td>${escapeHtml(p.proxy)}</td>
            <td><span class="badge ${p.status}">${p.status}</span></td>
        </tr>
    `).join("");
}

function renderLog(history) {
    const container = document.getElementById("logEntries");
    if (!history.length) {
        container.innerHTML = '<div class="empty-msg">No events yet</div>';
        return;
    }
    // Show newest first
    container.innerHTML = history.slice().reverse().map(e => `
        <div class="log-entry">
            <span class="time">[${e.time}]</span>
            <span class="action ${e.action}">${e.action}</span>
            ${escapeHtml(e.proxy)}
        </div>
    `).join("");
}

function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str || "";
    return div.innerHTML;
}

// --- Actions ---

async function apiCall(url, btn) {
    const button = document.getElementById(btn);
    button.classList.add("loading");
    button.disabled = true;

    try {
        const resp = await fetch(url, { method: "POST" });
        const data = await resp.json();

        if (!resp.ok) {
            showNotification(data.error || "Request failed", "error");
        } else {
            if (data.ip) {
                document.getElementById("currentIp").textContent = data.ip;
            }
            showNotification("OK", "success");
        }
    } catch (e) {
        showNotification("Network error", "error");
    } finally {
        button.classList.remove("loading");
        button.disabled = false;
    }
}

function switchProxy() { apiCall("/switch-proxy", "btnProxy"); }
function switchUa() { apiCall("/switch-ua", "btnUa"); }
function switchBoth() { apiCall("/switch-both", "btnBoth"); }
function clearCache() { apiCall("/clear-cache", "btnClear"); }
function relaunchBrowser() { apiCall("/relaunch", "btnRelaunch"); }

// --- Notification ---

let notifTimer = null;

function showNotification(msg, type) {
    const el = document.getElementById("notification");
    el.textContent = msg;
    el.className = `notification ${type} show`;
    if (notifTimer) clearTimeout(notifTimer);
    notifTimer = setTimeout(() => {
        el.classList.remove("show");
    }, 3000);
}

// --- Init ---
connectWs();

// Fetch initial status via REST as fallback
fetch("/status")
    .then(r => r.json())
    .then(data => updateUI(data))
    .catch(() => {});

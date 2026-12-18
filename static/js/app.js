import { api, setAuthHandler } from "/static/js/api.js";
import { closeModal, copyText, esc, openModal, toast } from "/static/js/utils.js";
import { renderDashboard } from "/static/js/views/dashboard.js";
import { renderFiles } from "/static/js/views/files.js?v=publish1";
import { renderWorkspaceCenter } from "/static/js/views/workspace.js";
import { renderTvCenter } from "/static/js/views/tv.js";
import { renderAiCenter } from "/static/js/views/ai.js";
import { renderMemory } from "/static/js/views/memory.js";
import { renderSync } from "/static/js/views/sync.js";
import { renderNodes } from "/static/js/views/nodes.js";

import {renderPublish} from "/static/js/views/publish.js?v=studio5";
const views = {
  publish: renderPublish,
  dashboard: renderDashboard,
  files: renderFiles,
  workspace: renderWorkspaceCenter,
  tv: renderTvCenter,
  ai: renderAiCenter,
  memory: renderMemory,
  sync: renderSync,
  nodes: renderNodes,
};

const appState = {
  currentView: "dashboard",
  viewParams: {},
  systemInfo: null,
};

export function navigate(viewName, params = {}) {
  if (!views[viewName]) return;
  if (document.querySelector('#pub[data-uploading]')) return toast('正在缓存视频，请稍候');
  if (viewName==='publish' || location.hash==='#publish') history.replaceState(null,'',location.pathname+location.search+(viewName==='publish'?'#publish':''));
  appState.currentView = viewName;
  appState.viewParams = params;
  document.querySelectorAll("[data-view]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  renderCurrentView();
}

export async function renderCurrentView() {
  const container = document.getElementById("view-container");
  container.innerHTML = `<div class="muted" style="padding: 40px; text-align: center;">加载中...</div>`;
  try {
    await views[appState.currentView](container, {
      navigate,
      params: appState.viewParams,
      reloadSystem: loadSystemInfo,
    });
  } catch (err) {
    if (err.message !== "需要 PIN 验证") {
      container.innerHTML = `<div class="card"><p class="error-text">加载失败: ${esc(err.message)}</p></div>`;
    }
  }
}

async function loadSystemInfo() {
  try {
    appState.systemInfo = await api("/api/system/info");
  } catch {
    appState.systemInfo = null;
  }
}

function showPinLock() {
  document.getElementById("pin-lock-screen").classList.remove("hidden");
  document.getElementById("pin-login-input").focus();
}

function hidePinLock() {
  document.getElementById("pin-lock-screen").classList.add("hidden");
  document.getElementById("pin-login-error").textContent = "";
}

async function openLanInfoModal() {
  try {
    const info = await api("/api/system/info");
    const urlsHtml = (info.access_urls || [])
      .map(
        (u) => `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;">
        <span class="mono">${esc(u)}</span>
        <button class="btn btn-sm" data-copy-url="${esc(u)}">复制</button>
      </div>`
      )
      .join("");
    const body = openModal(
      "局域网访问与服务信息",
      `
      <div class="form-row">
        <label>电脑 / 手机浏览器访问地址（同一局域网内打开）</label>
        <div class="card" style="padding:12px;">${urlsHtml}</div>
      </div>
      <div class="form-row">
        <label>AI MCP 服务地址 (Streamable HTTP)</label>
        <div style="display:flex;align-items:center;gap:8px;">
          <input class="mono" style="flex:1;" readonly value="${esc(info.mcp_url)}" />
          <button class="btn btn-sm" id="copy-mcp-url-btn">复制</button>
        </div>
      </div>
      <div class="form-row">
        <label>📺 电视 / 播放器 WebDAV 聚合地址 (只读)</label>
        <div style="display:flex;align-items:center;gap:8px;">
          <input class="mono" style="flex:1;" readonly value="${esc(info.webdav_tv_url || "")}" />
          <button class="btn btn-sm" id="copy-tv-dav-btn">复制</button>
        </div>
      </div>
      <div class="card" style="padding:12px;font-size:12px;color:var(--text-muted);">
        <div>主机名: <strong style="color:var(--text);">${esc(info.hostname)}</strong> · 系统: ${esc(info.platform)}</div>
        <div>fnOS 挂载目录: <span class="mono">${esc(info.fnos_mount_root)}</span> (${info.fnos_mount_exists ? `已识别 ${info.fnos_volumes.length} 个卷` : "未挂载"})</div>
      </div>
    `
    );
    body.querySelectorAll("[data-copy-url]").forEach((btn) => {
      btn.addEventListener("click", () => copyText(btn.dataset.copyUrl));
    });
    body.querySelector("#copy-mcp-url-btn")?.addEventListener("click", () => copyText(info.mcp_url));
    body.querySelector("#copy-tv-dav-btn")?.addEventListener("click", () => copyText(info.webdav_tv_url || ""));
  } catch (err) {
    toast(err.message, "err");
  }
}

async function openPinSettingsModal() {
  try {
    const st = await api("/api/system/auth/status");
    const body = openModal(
      "Web 访问 PIN 锁设置",
      `
      <p class="muted" style="margin-top:0;">开启后，局域网设备打开 Web 控制台需先输入 PIN 码（MCP 接口仍使用独立 Bearer Token）。</p>
      <form id="pin-setup-form">
        <div class="form-row">
          <label class="form-check">
            <input type="checkbox" id="pin-enabled-chk" ${st.pin_enabled ? "checked" : ""} />
            <span>启用 Web 访问 PIN 码保护</span>
          </label>
        </div>
        ${
          st.pin_enabled
            ? `<div class="form-row"><label>当前 PIN 码</label><input id="pin-current" type="password" inputmode="numeric" required /></div>`
            : ""
        }
        <div class="form-row" id="pin-new-row">
          <label>${st.pin_enabled ? "新 PIN 码（至少 4 位，不改则留空或填原 PIN）" : "设置 PIN 码（至少 4 位）"}</label>
          <input id="pin-new" type="password" inputmode="numeric" placeholder="例如 123456" />
        </div>
        <div style="display:flex;gap:8px;justify-content:flex-end;">
          ${st.pin_enabled ? `<button type="button" class="btn btn-ghost" id="btn-logout-pin">立即锁定</button>` : ""}
          <button type="submit" class="btn btn-primary">保存设置</button>
        </div>
      </form>
    `
    );
    const chk = body.querySelector("#pin-enabled-chk");
    const newRow = body.querySelector("#pin-new-row");
    const syncVis = () => {
      newRow.style.display = chk.checked ? "flex" : "none";
    };
    chk.addEventListener("change", syncVis);
    syncVis();

    body.querySelector("#btn-logout-pin")?.addEventListener("click", async () => {
      await api("/api/system/auth/logout", { method: "POST" });
      closeModal();
      showPinLock();
    });

    body.querySelector("#pin-setup-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const enabled = chk.checked;
        const current_pin = body.querySelector("#pin-current")?.value || "";
        const pin = body.querySelector("#pin-new")?.value || "";
        await api("/api/system/auth/setup", {
          method: "POST",
          body: { enabled, pin, current_pin },
        });
        toast(enabled ? "PIN 锁已更新" : "PIN 锁已关闭", "ok");
        closeModal();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  } catch (err) {
    toast(err.message, "err");
  }
}

function initTheme() {
  const saved = localStorage.getItem("nas_hub_theme") || "dark";
  document.documentElement.setAttribute("data-theme", saved);
  document.getElementById("btn-theme-toggle").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("nas_hub_theme", next);
  });
}

async function bootstrap() {
  initTheme();
  setAuthHandler(showPinLock);

  document.getElementById("modal-close").addEventListener("click", closeModal);
  document.getElementById("modal-backdrop").addEventListener("click", (e) => {
    if (e.target.id === "modal-backdrop") closeModal();
  });

  document.querySelectorAll("[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => navigate(btn.dataset.view));
  });
  document.getElementById("sidebar-mcp-pill").addEventListener("click", () => navigate("ai"));
  document.getElementById("btn-lan-info").addEventListener("click", openLanInfoModal);
  document.getElementById("btn-pin-settings").addEventListener("click", openPinSettingsModal);

  document.getElementById("global-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = document.getElementById("global-search-input").value.trim();
    navigate("files", { searchQuery: q });
  });

  document.getElementById("pin-login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pin = document.getElementById("pin-login-input").value;
    try {
      await api("/api/system/auth/login", { method: "POST", body: { pin } });
      document.getElementById("pin-login-input").value = "";
      hidePinLock();
      await loadSystemInfo();
      await renderCurrentView();
    } catch (err) {
      document.getElementById("pin-login-error").textContent = err.message;
    }
  });

  const auth = await api("/api/system/auth/status");
  if (auth.pin_enabled && !auth.authenticated) {
    showPinLock();
    return;
  }
  await loadSystemInfo();
  if(location.hash==='#publish') return navigate('publish');
  await renderCurrentView();
}

bootstrap();

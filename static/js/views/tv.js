import { api } from "/static/js/api.js";
import { copyText, esc, formatTime, toast } from "/static/js/utils.js";

const tvState = {
  selectedHost: "",
  customHost: "",
  lastTest: null,
  draftConfig: null,
};

function syncDraftFromDom(container) {
  if (!tvState.draftConfig) return;
  const enabledChk = container.querySelector("#tv-enabled-chk");
  const authChk = container.querySelector("#tv-auth-chk");
  const hideSysChk = container.querySelector("#tv-hide-sys-chk");
  const mediaOnlyChk = container.querySelector("#tv-media-only-chk");
  const modeRadio = container.querySelector('input[name="tv-mode"]:checked');
  const userInp = container.querySelector("#tv-username-inp");
  const pwdInp = container.querySelector("#tv-password-inp");

  if (enabledChk) tvState.draftConfig.enabled = enabledChk.checked;
  if (authChk) tvState.draftConfig.auth_enabled = authChk.checked;
  if (hideSysChk) tvState.draftConfig.hide_system_files = hideSysChk.checked;
  if (mediaOnlyChk) tvState.draftConfig.media_only_filter = mediaOnlyChk.checked;
  if (modeRadio) tvState.draftConfig.mode = modeRadio.value;
  if (userInp) tvState.draftConfig.username = userInp.value.trim() || "tv";
  if (pwdInp && pwdInp.value) tvState.draftConfig.password = pwdInp.value;

  const rows = container.querySelectorAll("[data-share-idx]");
  if (rows.length > 0) {
    const shares = [];
    rows.forEach((row) => {
      const idx = Number(row.dataset.shareIdx);
      const orig = (tvState.draftConfig.shares || [])[idx] || {};
      const en = row.querySelector("[data-share-enabled]")?.checked ?? true;
      const name = row.querySelector("[data-share-name]")?.value.trim() || "";
      const nodeId = row.querySelector("[data-share-node]")?.value || "";
      const subPath = row.querySelector("[data-share-path]")?.value.trim() || "";
      if (nodeId) {
        shares.push({
          id: orig.id || "",
          name: name || "媒体目录",
          node_id: nodeId,
          sub_path: subPath,
          enabled: en,
        });
      }
    });
    tvState.draftConfig.shares = shares;
  }
}

export async function renderTvCenter(container) {
  const hostParam = tvState.selectedHost === "__custom__" ? tvState.customHost.trim() : tvState.selectedHost;
  const qs = hostParam ? `?host=${encodeURIComponent(hostParam)}` : "";

  const [tvData, nodesRes] = await Promise.all([
    api(`/api/tv/config${qs}`),
    api("/api/nodes"),
  ]);

  const nodes = nodesRes.nodes || [];
  const serverCfg = tvData.config || {};
  if (!tvState.draftConfig) {
    tvState.draftConfig = {
      ...serverCfg,
      password: "",
      clear_password: false,
      shares: (serverCfg.shares || []).map((s) => ({ ...s })),
    };
  }
  const cfg = tvState.draftConfig;
  const mounts = tvData.mounts || [];
  const clients = tvData.recent_clients || [];
  const candidates = tvData.host_candidates || [];
  const activeHost = tvData.target_host || "192.168.1.98";
  const port = tvData.port || 8765;
  if (!tvState.selectedHost) {
    tvState.selectedHost = activeHost;
  }
  const davUrl = `http://${activeHost}:${port}/dav`;

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">📺 电视 / 播放器媒体接入（聚合 WebDAV）</h1>
        <div class="muted" style="font-size:12px;">电视、Apple TV、盒子只需填这一个只读 WebDAV 地址，即可扫描并播放所有已挂载 NAS 与电脑里的电影、电视剧和音乐</div>
      </div>
      <div class="page-actions">
        <button class="btn" id="tv-refresh-btn">⟳ 刷新</button>
        <button class="btn btn-primary" id="tv-test-btn">🧪 测试电视入口</button>
        <a class="btn" href="/dav/" target="_blank" rel="noopener">🌐 浏览器预览 /dav</a>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">
        <span>📡 电视端连接参数（只读安全模式）</span>
        <span class="badge ${serverCfg.enabled ? "badge-green" : "badge-red"}">${serverCfg.enabled ? "● 服务已开启" : "● 服务已停用"}</span>
      </div>

      <div class="form-grid" style="margin-bottom:12px;">
        <div class="form-row" style="margin-bottom:0;">
          <label>选择电视连接地址（同一局域网选局域网 IP；远程观影选 ZeroTier）</label>
          <div style="display:flex;gap:8px;">
            <select id="tv-host-select" style="flex:1;">
              ${candidates
                .map(
                  (c) =>
                    `<option value="${esc(c.host)}" ${tvState.selectedHost === c.host ? "selected" : ""}>${esc(c.host)} · ${esc(c.label)}</option>`
                )
                .join("")}
              <option value="__custom__" ${tvState.selectedHost === "__custom__" ? "selected" : ""}>自定义域名 / IP...</option>
            </select>
            <input id="tv-custom-host" class="${tvState.selectedHost === "__custom__" ? "" : "hidden"}" style="width:180px;" placeholder="例如 nas.example.com" value="${esc(tvState.customHost)}" />
            <button class="btn btn-sm" id="tv-apply-host">应用</button>
          </div>
        </div>
        <div class="form-row" style="margin-bottom:0;">
          <label>完整 WebDAV 地址（支持直接粘贴的播放器）</label>
          <div style="display:flex;gap:8px;">
            <input class="mono" style="flex:1;" readonly value="${esc(davUrl)}" />
            <button class="btn btn-sm btn-primary" id="copy-dav-url">📋 复制地址</button>
          </div>
        </div>
      </div>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;padding:12px;background:var(--bg-elev);border-radius:8px;font-size:12px;">
        <div><span class="muted">协议：</span><strong>HTTP (WebDAV)</strong></div>
        <div><span class="muted">服务器 IP：</span><span class="mono"><strong>${esc(activeHost)}</strong></span></div>
        <div><span class="muted">端口：</span><span class="mono"><strong>${esc(port)}</strong></span></div>
        <div><span class="muted">路径：</span><span class="mono"><strong>/dav</strong></span></div>
        <div><span class="muted">认证：</span><strong>${serverCfg.auth_enabled ? `账号密码 (${esc(serverCfg.username)})` : "局域网免密（匿名）"}</strong></div>
        <div><span class="muted">权限：</span><strong>仅只读（防误删）</strong></div>
      </div>

      <div id="tv-test-result" class="card ${tvState.lastTest ? "" : "hidden"}" style="background:var(--bg-elev);padding:10px 12px;margin-top:12px;font-size:12px;">
        ${
          tvState.lastTest
            ? `<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
                <div>
                  <span class="badge ${tvState.lastTest.ok ? "badge-green" : "badge-red"}">${tvState.lastTest.ok ? "● WebDAV 媒体网关正常" : "● 检测异常"}</span>
                  <span style="margin-left:8px;">已发布 <strong>${tvState.lastTest.mount_count}</strong> 个目录${tvState.lastTest.sample_mount ? ` · 首目录「${esc(tvState.lastTest.sample_mount)}」含 <strong>${tvState.lastTest.sample_items}</strong> 项` : ""} · 耗时 <strong>${tvState.lastTest.latency_ms} ms</strong></span>
                  ${tvState.lastTest.error ? `<div class="error-text" style="margin-top:4px;">${esc(tvState.lastTest.error)}</div>` : ""}
                </div>
                <span class="muted">${formatTime(tvState.lastTest.checked_at)}</span>
              </div>`
            : ""
        }
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">
        <span>🎛️ 共享范围与过滤设置</span>
        <button class="btn btn-sm btn-primary" id="tv-save-btn">💾 保存设置</button>
      </div>

      <div style="display:flex;flex-wrap:wrap;gap:18px;margin-bottom:14px;">
        <label class="form-check">
          <input type="checkbox" id="tv-enabled-chk" ${cfg.enabled ? "checked" : ""} />
          <span>启用电视 WebDAV 入口</span>
        </label>
        <label class="form-check">
          <input type="checkbox" id="tv-hide-sys-chk" ${cfg.hide_system_files ? "checked" : ""} />
          <span>自动隐藏系统/垃圾文件（推荐，跳过 <span class="mono">._*</span> / <span class="mono">.DS_Store</span> / <span class="mono">$RECYCLE.BIN</span>）</span>
        </label>
        <label class="form-check">
          <input type="checkbox" id="tv-media-only-chk" ${cfg.media_only_filter ? "checked" : ""} />
          <span>仅显示影音/字幕/海报文件（过滤文档、安装包等非媒体文件）</span>
        </label>
        <label class="form-check">
          <input type="checkbox" id="tv-auth-chk" ${cfg.auth_enabled ? "checked" : ""} />
          <span>要求账号密码登录（关闭则局域网免密直接连）</span>
        </label>
      </div>

      <div id="tv-auth-fields" class="form-grid ${cfg.auth_enabled ? "" : "hidden"}" style="margin-bottom:14px;padding:12px;background:var(--bg-elev);border-radius:8px;">
        <div class="form-row" style="margin-bottom:0;">
          <label>WebDAV 用户名</label>
          <input id="tv-username-inp" value="${esc(cfg.username || "tv")}" placeholder="例如 tv" />
        </div>
        <div class="form-row" style="margin-bottom:0;">
          <label>WebDAV 密码</label>
          <div style="display:flex;gap:8px;">
            <input id="tv-password-inp" type="password" style="flex:1;" value="${esc(cfg.password || "")}" placeholder="${cfg.has_password ? "已设置密码（留空保持不变）" : "请输入密码"}" />
            ${cfg.has_password ? `<button class="btn btn-sm" id="tv-clear-pwd-btn" type="button">清空密码</button>` : ""}
          </div>
        </div>
      </div>

      <div class="form-row">
        <label>共享模式</label>
        <div style="display:flex;flex-wrap:wrap;gap:16px;">
          <label class="form-check">
            <input type="radio" name="tv-mode" value="all_nodes" ${cfg.mode !== "custom" ? "checked" : ""} />
            <span>全部已挂载存储节点（开箱即用，包含所有 NAS 和电脑磁盘）</span>
          </label>
          <label class="form-check">
            <input type="radio" name="tv-mode" value="custom" ${cfg.mode === "custom" ? "checked" : ""} />
            <span>自定义媒体目录（推荐：只暴露电影/音乐文件夹，扫库最快）</span>
          </label>
        </div>
      </div>

      <div id="tv-custom-panel" class="${cfg.mode === "custom" ? "" : "hidden"}" style="padding:12px;background:var(--bg-elev);border-radius:8px;">
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
          <strong style="font-size:13px;">自定义影视 / 音乐目录映射（电视里看到的就是这里的名称）</strong>
          <div style="display:flex;gap:8px;">
            <button class="btn btn-sm btn-primary" id="tv-autodetect-btn" type="button">✨ 一键智能识别媒体目录</button>
            <button class="btn btn-sm" id="tv-add-share-btn" type="button">+ 添加目录</button>
          </div>
        </div>

        ${
          (cfg.shares || []).length === 0
            ? `<div class="muted" style="font-size:12px;">尚未添加自定义目录，可点击右上角「✨ 一键智能识别媒体目录」自动扫描各设备里的 Movie / Media / music / 源视频 等文件夹。</div>`
            : `<div class="table-wrap"><table>
                <thead><tr><th>启用</th><th>电视端显示名称</th><th>所属存储设备</th><th>设备内子路径（留空=整盘）</th><th>操作</th></tr></thead>
                <tbody>
                  ${(cfg.shares || [])
                    .map(
                      (s, idx) => `<tr data-share-idx="${idx}">
                        <td><input type="checkbox" data-share-enabled ${s.enabled !== false ? "checked" : ""} /></td>
                        <td><input data-share-name style="width:180px;" value="${esc(s.name || "")}" placeholder="例如 群晖电影" /></td>
                        <td>
                          <select data-share-node>
                            ${nodes
                              .map(
                                (n) =>
                                  `<option value="${esc(n.id)}" ${s.node_id === n.id ? "selected" : ""}>${esc(n.name)}</option>`
                              )
                              .join("")}
                          </select>
                        </td>
                        <td><input class="mono" data-share-path style="width:200px;" value="${esc(s.sub_path || "")}" placeholder="例如 Movie 或 Media/电影" /></td>
                        <td><button class="btn btn-xs btn-danger" type="button" data-del-share="${idx}">删除</button></td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      </div>
    </div>

    <div class="form-grid" style="margin-bottom:16px;">
      <div class="card">
        <div class="card-title">
          <span>📂 当前电视可见顶层目录（${mounts.length} 个）</span>
        </div>
        ${
          mounts.length === 0
            ? `<div class="muted">当前没有对外暴露的目录</div>`
            : `<div class="table-wrap" style="max-height:280px;overflow-y:auto;"><table>
                <thead><tr><th>电视端目录名</th><th>来源节点</th><th>子路径</th></tr></thead>
                <tbody>
                  ${mounts
                    .map(
                      (m) => `<tr>
                        <td><strong>📁 ${esc(m.name)}</strong></td>
                        <td>${esc(m.node_name)}</td>
                        <td class="mono muted">${esc(m.sub_path || "/（根目录）")}</td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      </div>

      <div class="card">
        <div class="card-title">🎬 最近接入播放记录（本次运行）</div>
        ${
          clients.length === 0
            ? `<div class="muted">暂无播放器访问记录。用电视或手机播放器连接 <span class="mono">${esc(davUrl)}</span> 后会显示在这里。</div>`
            : `<div class="table-wrap" style="max-height:280px;overflow-y:auto;"><table>
                <thead><tr><th>播放器 / User-Agent</th><th>来源 IP</th><th>最近路径</th><th>请求数</th><th>时间</th></tr></thead>
                <tbody>
                  ${clients
                    .map(
                      (c) => `<tr>
                        <td><div style="max-width:200px;word-break:break-all;font-size:12px;"><strong>${esc(c.user_agent)}</strong></div></td>
                        <td>
                          <div class="mono" style="font-size:12px;">${esc(c.client_ip)}</div>
                          <span class="badge badge-green">${esc(c.network_zone)}</span>
                        </td>
                        <td class="mono" style="font-size:11px;max-width:180px;word-break:break-all;">${esc(c.last_path || "/")}</td>
                        <td>${c.hit_count}</td>
                        <td class="muted" style="white-space:nowrap;">${formatTime(c.last_seen_at)}</td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      </div>
    </div>

    <div class="card">
      <div class="card-title">📖 主流电视 / 盒子播放器填写指南</div>
      <div style="font-size:13px;line-height:1.8;">
        <div><strong>1. Kodi（安卓电视 / 盒子通用）：</strong>进入「视频 / 音乐 → 文件 → 添加视频 → 浏览 → 添加网络位置」，协议选 <span class="mono">WebDAV server (HTTP)</span>，服务器填 <span class="mono">${esc(activeHost)}</span>，端口填 <span class="mono">${esc(port)}</span>，远程路径填 <span class="mono">dav</span>。</div>
        <div><strong>2. 当贝播放器 / 网易爆米花 / Nova / VLC（智能电视）：</strong>「网络挂载 / 添加共享 → WebDAV」，协议 <span class="mono">HTTP</span>，地址填 <span class="mono">${esc(activeHost)}</span>（或完整地址 <span class="mono">${esc(davUrl)}</span>），端口 <span class="mono">${esc(port)}</span>，路径 <span class="mono">/dav</span>。</div>
        <div><strong>3. Infuse / VidHub（Apple TV / iPhone / iPad）：</strong>「新增文件来源 → 添加 WebDAV」，地址填 <span class="mono">${esc(activeHost)}</span>，端口 <span class="mono">${esc(port)}</span>，路径 <span class="mono">/dav</span>（若播放器要求填写用户名且未开启密码保护，可随便填一个字符，或开启上方账号密码认证）。</div>
      </div>
    </div>
  `;

  // Event bindings
  container.querySelector("#tv-refresh-btn").addEventListener("click", () => {
    tvState.draftConfig = null;
    renderTvCenter(container);
  });

  container.querySelector("#copy-dav-url").addEventListener("click", () => copyText(davUrl));

  container.querySelector("#tv-host-select").addEventListener("change", (e) => {
    syncDraftFromDom(container);
    tvState.selectedHost = e.target.value;
    if (e.target.value === "__custom__") {
      container.querySelector("#tv-custom-host").classList.remove("hidden");
      container.querySelector("#tv-custom-host").focus();
    } else {
      renderTvCenter(container);
    }
  });

  container.querySelector("#tv-apply-host").addEventListener("click", () => {
    syncDraftFromDom(container);
    tvState.selectedHost = container.querySelector("#tv-host-select").value;
    tvState.customHost = container.querySelector("#tv-custom-host").value.trim();
    renderTvCenter(container);
  });

  container.querySelector("#tv-auth-chk").addEventListener("change", (e) => {
    syncDraftFromDom(container);
    container.querySelector("#tv-auth-fields").classList.toggle("hidden", !e.target.checked);
  });

  container.querySelectorAll('input[name="tv-mode"]').forEach((r) => {
    r.addEventListener("change", (e) => {
      syncDraftFromDom(container);
      container.querySelector("#tv-custom-panel").classList.toggle("hidden", e.target.value !== "custom");
    });
  });

  container.querySelector("#tv-clear-pwd-btn")?.addEventListener("click", () => {
    syncDraftFromDom(container);
    tvState.draftConfig.password = "";
    tvState.draftConfig.has_password = false;
    tvState.draftConfig.clear_password = true;
    renderTvCenter(container);
  });

  container.querySelector("#tv-add-share-btn")?.addEventListener("click", () => {
    syncDraftFromDom(container);
    if (nodes.length === 0) {
      toast("暂无存储节点，请先在「设备与发现」中添加节点", "err");
      return;
    }
    tvState.draftConfig.shares = tvState.draftConfig.shares || [];
    tvState.draftConfig.shares.push({
      id: "",
      name: `${nodes[0].name} 媒体`,
      node_id: nodes[0].id,
      sub_path: "",
      enabled: true,
    });
    renderTvCenter(container);
  });

  container.querySelectorAll("[data-del-share]").forEach((btn) => {
    btn.addEventListener("click", () => {
      syncDraftFromDom(container);
      const idx = Number(btn.dataset.delShare);
      tvState.draftConfig.shares.splice(idx, 1);
      renderTvCenter(container);
    });
  });

  container.querySelector("#tv-autodetect-btn")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    syncDraftFromDom(container);
    btn.disabled = true;
    btn.textContent = "⏳ 正在扫描各设备媒体目录...";
    try {
      const res = await api("/api/tv/auto-detect", { method: "POST" });
      const detected = res.shares || [];
      const existing = tvState.draftConfig.shares || [];
      const existingKeys = new Set(existing.map((s) => `${s.node_id}|${s.sub_path}`));
      let added = 0;
      for (const item of detected) {
        const k = `${item.node_id}|${item.sub_path}`;
        if (!existingKeys.has(k)) {
          existing.push({
            id: item.id,
            name: item.name,
            node_id: item.node_id,
            sub_path: item.sub_path,
            enabled: true,
          });
          existingKeys.add(k);
          added += 1;
        }
      }
      tvState.draftConfig.shares = existing;
      tvState.draftConfig.mode = "custom";
      toast(added > 0 ? `已识别并加入 ${added} 个媒体目录，请点击「保存设置」生效` : "未发现新的媒体目录", added > 0 ? "ok" : "info");
      renderTvCenter(container);
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "✨ 一键智能识别媒体目录";
      toast(err.message, "err");
    }
  });

  container.querySelector("#tv-save-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    syncDraftFromDom(container);
    btn.disabled = true;
    btn.textContent = "保存中...";
    try {
      const payload = {
        enabled: Boolean(tvState.draftConfig.enabled),
        mode: tvState.draftConfig.mode === "custom" ? "custom" : "all_nodes",
        auth_enabled: Boolean(tvState.draftConfig.auth_enabled),
        username: tvState.draftConfig.username || "tv",
        password: tvState.draftConfig.password || null,
        clear_password: Boolean(tvState.draftConfig.clear_password),
        hide_system_files: Boolean(tvState.draftConfig.hide_system_files),
        media_only_filter: Boolean(tvState.draftConfig.media_only_filter),
        shares: tvState.draftConfig.shares || [],
      };
      await api("/api/tv/config", { method: "PUT", body: payload });
      tvState.draftConfig = null;
      toast("电视 WebDAV 设置已保存并生效", "ok");
      renderTvCenter(container);
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "💾 保存设置";
      toast(err.message, "err");
    }
  });

  container.querySelector("#tv-test-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "⏳ 测试中...";
    try {
      const res = await api("/api/tv/test", { method: "POST" });
      tvState.lastTest = res;
      toast(res.ok ? `电视入口就绪（${res.mount_count} 个目录，${res.latency_ms} ms）` : "电视入口异常，请检查设置", res.ok ? "ok" : "err");
      renderTvCenter(container);
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "🧪 测试电视入口";
      toast(err.message, "err");
    }
  });
}

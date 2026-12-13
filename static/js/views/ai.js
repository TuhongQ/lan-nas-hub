import { api } from "/static/js/api.js";
import { copyText, esc, formatBytes, formatTime, toast } from "/static/js/utils.js";

const aiState = {
  selectedHost: "",
  customHost: "",
  deviceName: "",
  lastHealth: null,
};

function formatAgo(sec) {
  const n = Number(sec || 0);
  if (n < 60) return "刚刚";
  if (n < 3600) return `${Math.floor(n / 60)} 分钟前`;
  if (n < 86400) return `${Math.floor(n / 3600)} 小时前`;
  return `${Math.floor(n / 86400)} 天前`;
}

function clientStatusBadge(status) {
  if (status === "active") return `<span class="badge badge-green">● 近期活跃</span>`;
  if (status === "idle") return `<span class="badge badge-amber">● 今日连过</span>`;
  return `<span class="badge">● 历史记录</span>`;
}

function networkZoneBadge(zone) {
  const z = String(zone || "");
  if (z.includes("ZeroTier")) return `<span class="badge badge-blue">${esc(z)}</span>`;
  if (z.includes("局域网") || z === "本机") return `<span class="badge badge-green">${esc(z)}</span>`;
  return `<span class="badge">${esc(z || "未知网络")}</span>`;
}

export async function renderAiCenter(container) {
  const hostParam = aiState.selectedHost === "__custom__" ? aiState.customHost.trim() : aiState.selectedHost;
  const qs = hostParam ? `?host=${encodeURIComponent(hostParam)}` : "";
  const [aiCfg, nodesRes, auditRes, trashRes, clientsRes] = await Promise.all([
    api(`/api/system/ai-config${qs}`),
    api("/api/nodes"),
    api("/api/system/audit-logs?limit=80"),
    api("/api/system/trash?limit=80"),
    api("/api/system/mcp-clients?limit=50"),
  ]);

  const nodes = nodesRes.nodes || [];
  const logs = auditRes.logs || [];
  const trash = trashRes.items || [];
  const mcpClients = clientsRes.clients || [];
  const clientSummary = clientsRes.summary || { total: 0, active: 0, idle: 0, offline: 0 };
  const candidates = aiCfg.host_candidates || [];
  const activeHost = aiCfg.target_host || "";
  if (!aiState.selectedHost) {
    aiState.selectedHost = activeHost;
  }

  const devSuffix = aiState.deviceName.trim()
    ? `&device=${encodeURIComponent(aiState.deviceName.trim())}`
    : "";
  const baseUrl = `http://${activeHost}:${aiCfg.port || 8765}`;
  const winCmd = `irm "${baseUrl}/api/system/setup-script.ps1?token=${aiCfg.token}&host=${activeHost}${devSuffix}" | iex`;
  const macCmd = `curl -fsSL "${baseUrl}/api/system/setup-script.sh?token=${aiCfg.token}&host=${activeHost}${devSuffix}" | bash`;

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">AI / MCP 接入与安全中心</h1>
        <div class="muted" style="font-size:12px;">支持任意局域网或异地组网电脑一键接入 Antigravity、Codex、Cursor 与 Claude，共享全部存储与统一记忆</div>
      </div>
      <div class="page-actions">
        <button class="btn" id="ai-refresh-btn">⟳ 刷新状态</button>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">
        <span>📡 已接入 AI 客户端与活跃状态</span>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <span class="badge">共 ${clientSummary.total || 0} 个</span>
          <span class="badge badge-green">活跃 ${clientSummary.active || 0}</span>
          <span class="badge badge-amber">今日 ${clientSummary.idle || 0}</span>
          <button class="btn btn-sm btn-primary" id="mcp-health-btn">🧪 自检 MCP 服务</button>
        </div>
      </div>
      <div class="muted" style="font-size:12px;margin-bottom:10px;">
        Streamable HTTP 为按次通信协议：各电脑的 AI 客户端只要握手或调用过工具即自动记录；15 分钟内活跃显示绿灯，24 小时内显示黄灯。
      </div>
      <div id="mcp-health-result" class="card ${aiState.lastHealth ? "" : "hidden"}" style="background:var(--bg-elev);padding:10px 12px;margin-bottom:12px;font-size:12px;">
        ${
          aiState.lastHealth
            ? `<div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
                <div>
                  <span class="badge ${aiState.lastHealth.ok ? "badge-green" : "badge-red"}">${aiState.lastHealth.ok ? "● MCP 服务正常" : "● 服务异常"}</span>
                  <span style="margin-left:8px;">已注册 <strong>${aiState.lastHealth.tool_count}</strong> 个工具 · 节点 <strong>${aiState.lastHealth.node_count}</strong> 个 · 耗时 <strong>${aiState.lastHealth.latency_ms} ms</strong></span>
                </div>
                <span class="muted">自检时间：${formatTime(aiState.lastHealth.checked_at)}</span>
              </div>`
            : ""
        }
      </div>
      ${
        mcpClients.length === 0
          ? `<div class="muted" style="font-size:13px;">尚无 AI 客户端接入记录。请在客户端执行一次工具调用（例如让 AI 查看存储节点或记忆）后点击「刷新状态」。</div>`
          : `<div class="table-wrap" style="max-height:320px;overflow-y:auto;"><table>
              <thead><tr><th>客户端</th><th>来源 IP / 网络</th><th>设备名</th><th>状态</th><th>最近动作</th><th>累计调用</th><th>最后活跃</th><th>操作</th></tr></thead>
              <tbody>
                ${mcpClients
                  .map(
                    (c) => `<tr>
                      <td title="${esc(c.user_agent || "")}">
                        <strong>${esc(c.client_name || "MCP Client")}</strong>
                        ${c.client_version ? `<span class="badge" style="margin-left:4px;">v${esc(c.client_version)}</span>` : ""}
                      </td>
                      <td>
                        <div class="mono" style="font-size:12px;">${esc(c.client_ip)}</div>
                        <div style="margin-top:2px;">${networkZoneBadge(c.network_zone)}</div>
                      </td>
                      <td>${c.device_name ? `<span class="badge badge-blue">${esc(c.device_name)}</span>` : `<span class="muted">-</span>`}</td>
                      <td>${clientStatusBadge(c.activity_status)}</td>
                      <td class="mono" style="font-size:12px;">${esc(c.last_tool || c.last_method || "-")}</td>
                      <td><strong>${Number(c.call_count || 0)}</strong> 次</td>
                      <td title="${esc(formatTime(c.last_seen_at))}">
                        <div>${formatAgo(c.last_seen_ago_sec)}</div>
                        <div class="muted" style="font-size:11px;">${formatTime(c.last_seen_at)}</div>
                      </td>
                      <td><button class="btn btn-xs btn-danger" data-del-client="${esc(c.client_key)}">移除</button></td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">
        <span>⚡ 其他电脑一键接入命令（自动配好 Antigravity + Codex MCP 与统一记忆规则）</span>
      </div>
      <div class="form-grid" style="margin-bottom:10px;">
        <div class="form-row" style="margin-bottom:0;">
          <label>选择连接地址（家里用局域网 IP；外出/公司电脑选 ZeroTier 组网 IP）</label>
          <div style="display:flex;gap:8px;">
            <select id="ai-host-select" style="flex:1;">
              ${candidates
                .map(
                  (c) =>
                    `<option value="${esc(c.host)}" ${aiState.selectedHost === c.host ? "selected" : ""}>${esc(c.host)} · ${esc(c.label)}</option>`
                )
                .join("")}
              <option value="__custom__" ${aiState.selectedHost === "__custom__" ? "selected" : ""}>自定义域名 / IP...</option>
            </select>
            <input id="ai-custom-host" class="${aiState.selectedHost === "__custom__" ? "" : "hidden"}" style="width:180px;" placeholder="例如 nas.example.com" value="${esc(aiState.customHost)}" />
          </div>
        </div>
        <div class="form-row" style="margin-bottom:0;">
          <label>目标电脑名称（留空则自动读取该电脑主机名）</label>
          <div style="display:flex;gap:8px;">
            <input id="ai-device-name" style="flex:1;" placeholder="例如 Office-PC / MacBook-Pro（可留空）" value="${esc(aiState.deviceName)}" />
            <button class="btn btn-sm" id="ai-apply-host">更新命令</button>
          </div>
        </div>
      </div>

      <div class="form-row">
        <label>Windows 一键接入（在新电脑 PowerShell 中粘贴回车即可）</label>
        <div style="display:flex;gap:8px;">
          <input id="ai-win-cmd" class="mono" style="flex:1;" readonly value="${esc(winCmd)}" />
          <button class="btn btn-sm btn-primary" id="copy-win-cmd">📋 复制 Windows 命令</button>
        </div>
      </div>
      <div class="form-row">
        <label>macOS / Linux 一键接入（在新电脑终端 Terminal 中粘贴回车即可）</label>
        <div style="display:flex;gap:8px;">
          <input id="ai-mac-cmd" class="mono" style="flex:1;" readonly value="${esc(macCmd)}" />
          <button class="btn btn-sm btn-primary" id="copy-mac-cmd">📋 复制 Mac/Linux 命令</button>
        </div>
      </div>

      <div class="card" style="background:var(--bg-elev);padding:12px;font-size:12px;line-height:1.7;">
        <div style="font-weight:600;margin-bottom:4px;">📖 使用说明</div>
        <div>1. <strong>同局域网电脑</strong>：上方地址选 <span class="mono">192.168.1.98</span>，复制对应系统的命令在新电脑终端运行即可。</div>
        <div>2. <strong>公司 / 出差异地电脑</strong>：新电脑先加入同一个 ZeroTier（或蒲公英）组网，上方地址切换为 <strong>ZeroTier IP</strong>（如 <span class="mono">192.168.191.179</span>）再复制运行。</div>
        <div>3. <strong>脚本会自动完成</strong>：保留并备份原配置（生成 <span class="mono">.bak</span>），向 Antigravity（<span class="mono">~/.gemini/config/mcp_config.json</span> + <span class="mono">GEMINI.md</span>）和 Codex（<span class="mono">~/.codex/config.toml</span> + <span class="mono">AGENTS.md</span>）写入当前飞牛 MCP 与全网存储路径规则。</div>
        <div>4. <strong>Cursor / Claude / Cherry Studio 等客户端</strong>：复制下方「通用配置」填入对应客户端的 Streamable HTTP MCP 设置，并到「🧠 统一记忆 → 多端接入规则」复制规则即可。</div>
      </div>
    </div>

    <div class="form-grid" style="margin-bottom:16px;">
      <div class="card">
        <div class="card-title">MCP 服务连接凭据</div>
        <div class="form-row">
          <label>Streamable HTTP MCP 地址</label>
          <div style="display:flex;gap:8px;">
            <input class="mono" style="flex:1;" readonly value="${esc(aiCfg.mcp_url)}" />
            <button class="btn btn-sm" id="copy-mcp-endpoint">复制</button>
          </div>
        </div>
        <div class="form-row">
          <label>Bearer API Token</label>
          <div style="display:flex;gap:8px;">
            <input id="ai-token-input" class="mono" type="password" style="flex:1;" readonly value="${esc(aiCfg.token)}" />
            <button class="btn btn-sm" id="toggle-token-btn">显示</button>
            <button class="btn btn-sm" id="copy-token-btn">复制</button>
            <button class="btn btn-sm btn-danger" id="rotate-token-btn">重置</button>
          </div>
        </div>
        <div class="muted" style="font-size:12px;">
          已内置 28 个 AI 工具：18 个文件与路径工具（全网节点路径清单、目录浏览、跨设备搜索、文本读写、移动/复制、查重、空间分析、同步）+ 6 个跨端统一记忆工具 + 4 个分布式 Workspace 联邦索引与差异定位工具。
        </div>
      </div>

      <div class="card">
        <div class="card-title">
          <span>一键复制 MCP 客户端配置</span>
          <div style="display:flex;gap:6px;">
            <button class="btn btn-xs btn-primary" id="copy-antigravity-json">复制 Antigravity JSON</button>
            <button class="btn btn-xs btn-primary" id="copy-codex-toml">复制 Codex TOML</button>
          </div>
        </div>
        <pre class="code-block" style="max-height:170px;margin:0 0 10px;">${esc(aiCfg.antigravity_config_json)}</pre>
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="muted" style="font-size:12px;">其他客户端 (Cursor / Claude / 通用 HTTP)：</span>
          <button class="btn btn-xs" id="copy-generic-json">复制通用配置</button>
        </div>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">各存储节点 AI 权限策略</div>
      ${
        nodes.length === 0
          ? `<div class="muted">暂无存储节点</div>`
          : `<div class="table-wrap"><table>
              <thead><tr><th>节点名称</th><th>协议</th><th>当前权限策略</th><th>说明</th></tr></thead>
              <tbody>
                ${nodes
                  .map(
                    (n) => `<tr>
                      <td><strong>${esc(n.name)}</strong></td>
                      <td>${esc(n.protocol.toUpperCase())}</td>
                      <td>
                        <select data-ai-node="${esc(n.id)}">
                          <option value="full" ${n.ai_access === "full" ? "selected" : ""}>全权限（可直接读写移动删除）</option>
                          <option value="safe_trash" ${n.ai_access === "safe_trash" ? "selected" : ""}>安全回收站（删除默认进可恢复回收站）</option>
                          <option value="read_only" ${n.ai_access === "read_only" ? "selected" : ""}>仅只读（仅允许搜索/查看/分析）</option>
                          <option value="disabled" ${n.ai_access === "disabled" ? "selected" : ""}>禁止访问</option>
                        </select>
                      </td>
                      <td class="muted">${esc(n.share_or_path || n.host)}</td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>

    <div class="form-grid">
      <div class="card">
        <div class="card-title">AI 操作审计日志（最近 80 条）</div>
        ${
          logs.length === 0
            ? `<div class="muted">尚无 AI 操作记录</div>`
            : `<div class="table-wrap" style="max-height:360px;overflow-y:auto;"><table>
                <thead><tr><th>工具</th><th>节点</th><th>路径/详情</th><th>状态</th><th>时间</th></tr></thead>
                <tbody>
                  ${logs
                    .map(
                      (l) => `<tr>
                        <td class="mono">${esc(l.tool_name)}</td>
                        <td>${esc(l.node_name || "-")}</td>
                        <td style="max-width:240px;word-break:break-all;">
                          <div class="mono" style="font-size:11px;">${esc(l.source_path)}${l.target_path ? ` → ${esc(l.target_path)}` : ""}</div>
                          <div class="muted" style="font-size:11px;">${esc(l.details)}</div>
                        </td>
                        <td><span class="badge ${l.status === "success" ? "badge-green" : "badge-red"}">${esc(l.status)}</span></td>
                        <td class="muted" style="white-space:nowrap;">${formatTime(l.created_at)}</td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      </div>

      <div class="card">
        <div class="card-title">回收站（软删除文件可一键还原）</div>
        ${
          trash.length === 0
            ? `<div class="muted">回收站为空</div>`
            : `<div class="table-wrap" style="max-height:360px;overflow-y:auto;"><table>
                <thead><tr><th>原路径</th><th>大小</th><th>来源</th><th>操作</th></tr></thead>
                <tbody>
                  ${trash
                    .map(
                      (t) => `<tr>
                        <td>
                          <div><strong>${esc(t.original_path)}</strong></div>
                          <div class="muted" style="font-size:11px;">${esc(t.node_name || t.node_id)} · ${formatTime(t.deleted_at)}</div>
                        </td>
                        <td>${t.is_dir ? "文件夹" : formatBytes(t.size)}</td>
                        <td><span class="badge">${esc(t.deleted_by)}</span></td>
                        <td style="white-space:nowrap;">
                          <button class="btn btn-xs btn-primary" data-restore="${esc(t.id)}">还原</button>
                          <button class="btn btn-xs btn-danger" data-purge="${esc(t.id)}">彻底删除</button>
                        </td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      </div>
    </div>
  `;

  container.querySelector("#ai-refresh-btn").addEventListener("click", () => renderAiCenter(container));
  container.querySelector("#mcp-health-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "⏳ 自检中...";
    try {
      const res = await api("/api/system/mcp-health", { method: "POST" });
      aiState.lastHealth = res;
      toast(res.ok ? `MCP 服务自检正常（${res.tool_count} 个工具，${res.latency_ms} ms）` : "MCP 服务自检异常", res.ok ? "ok" : "err");
      renderAiCenter(container);
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "🧪 自检 MCP 服务";
      toast(err.message, "err");
    }
  });
  container.querySelectorAll("[data-del-client]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/system/mcp-clients/${encodeURIComponent(btn.dataset.delClient)}`, { method: "DELETE" });
        toast("已移除该客户端记录", "ok");
        renderAiCenter(container);
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });
  container.querySelector("#copy-win-cmd").addEventListener("click", () => copyText(winCmd));
  container.querySelector("#copy-mac-cmd").addEventListener("click", () => copyText(macCmd));
  const applyHostAndDev = () => {
    aiState.selectedHost = container.querySelector("#ai-host-select").value;
    aiState.customHost = container.querySelector("#ai-custom-host").value.trim();
    aiState.deviceName = container.querySelector("#ai-device-name").value;
    renderAiCenter(container);
  };
  container.querySelector("#ai-host-select").addEventListener("change", (e) => {
    aiState.selectedHost = e.target.value;
    if (e.target.value === "__custom__") {
      container.querySelector("#ai-custom-host").classList.remove("hidden");
      container.querySelector("#ai-custom-host").focus();
    } else {
      renderAiCenter(container);
    }
  });
  container.querySelector("#ai-apply-host").addEventListener("click", applyHostAndDev);
  container.querySelector("#copy-mcp-endpoint").addEventListener("click", () => copyText(aiCfg.mcp_url));
  container.querySelector("#copy-token-btn").addEventListener("click", () => copyText(aiCfg.token));
  container.querySelector("#copy-antigravity-json").addEventListener("click", () => copyText(aiCfg.antigravity_config_json));
  container.querySelector("#copy-codex-toml").addEventListener("click", () => copyText(aiCfg.codex_config_toml || ""));
  container.querySelector("#copy-generic-json").addEventListener("click", () => copyText(aiCfg.generic_config_json));

  container.querySelector("#toggle-token-btn").addEventListener("click", (e) => {
    const input = container.querySelector("#ai-token-input");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    e.currentTarget.textContent = show ? "隐藏" : "显示";
  });

  container.querySelector("#rotate-token-btn").addEventListener("click", async () => {
    if (!confirm("重置后，旧 Token 将立即失效，已连接的 AI 客户端需更新配置。确定继续？")) return;
    try {
      await api("/api/system/ai-token/rotate", { method: "POST" });
      toast("API Token 已重置", "ok");
      renderAiCenter(container);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  container.querySelectorAll("[data-ai-node]").forEach((sel) => {
    sel.addEventListener("change", async () => {
      try {
        await api(`/api/nodes/${sel.dataset.aiNode}/ai-access`, {
          method: "PATCH",
          body: { ai_access: sel.value },
        });
        toast("AI 权限策略已更新", "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  container.querySelectorAll("[data-restore]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/system/trash/${btn.dataset.restore}/restore`, { method: "POST" });
        toast("文件已还原到原路径", "ok");
        renderAiCenter(container);
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  container.querySelectorAll("[data-purge]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("彻底删除后无法恢复，确认？")) return;
      try {
        await api(`/api/system/trash/${btn.dataset.purge}`, { method: "DELETE" });
        toast("已从回收站彻底删除", "ok");
        renderAiCenter(container);
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });
}

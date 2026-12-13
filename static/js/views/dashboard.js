import { api } from "/static/js/api.js";
import {
  aiAccessLabel,
  brandLabel,
  esc,
  formatBytes,
  formatTime,
  openModal,
  protocolLabel,
  statusBadge,
  toast,
} from "/static/js/utils.js";

function renderSparklineSvg(metrics) {
  if (!metrics || metrics.length < 2) {
    return `<div class="muted" style="font-size:12px;">暂无足够历史监控数据（系统每 5 分钟自动采样一次）</div>`;
  }
  const w = 520;
  const h = 130;
  const pad = 16;
  const usedPercents = metrics.map((m) =>
    m.total_bytes ? Math.min(100, (m.used_bytes / m.total_bytes) * 100) : 0
  );
  const pts = usedPercents
    .map((pct, idx) => {
      const x = pad + (idx / (usedPercents.length - 1)) * (w - pad * 2);
      const y = h - pad - (pct / 100) * (h - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");

  return `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:140px;background:var(--bg);border:1px solid var(--border);border-radius:8px;">
      <polyline fill="none" stroke="#3b82f6" stroke-width="2.5" points="${pts}" />
    </svg>
    <div class="muted" style="font-size:11px;margin-top:6px;">最近 ${metrics.length} 次容量使用率采样（%）</div>
  `;
}

export async function renderDashboard(container, ctx) {
  const [nodesRes, runsRes, auditRes] = await Promise.all([
    api("/api/nodes"),
    api("/api/sync/runs?limit=5"),
    api("/api/system/audit-logs?limit=6"),
  ]);
  const nodes = nodesRes.nodes || [];
  const runs = runsRes.runs || [];
  const audits = auditRes.logs || [];

  const totalCap = nodes.reduce((acc, n) => acc + (n.total_bytes || 0), 0);
  const totalUsed = nodes.reduce((acc, n) => acc + (n.used_bytes || 0), 0);
  const totalFree = nodes.reduce((acc, n) => acc + (n.free_bytes || 0), 0);
  const usedPct = totalCap > 0 ? Math.round((totalUsed / totalCap) * 100) : 0;
  const onlineCount = nodes.filter((n) => n.status === "online").length;

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">存储总览与健康监控</h1>
        <div class="muted" style="font-size:12px;">统一查看飞牛 fnOS 卷与局域网 NAS 容量、延迟及 AI 操作动态</div>
      </div>
      <div class="page-actions">
        <button class="btn" id="dash-scan-btn">📡 扫描局域网 NAS</button>
        <button class="btn btn-primary" id="dash-refresh-btn">⟳ 刷新全部状态</button>
      </div>
    </div>

    <div class="stats-row">
      <div class="stat-card">
        <div class="stat-label">局域网汇总容量</div>
        <div class="stat-value">${totalCap ? formatBytes(totalCap) : "-"}</div>
        <div class="progress-track" style="margin:8px 0 4px;">
          <div class="progress-fill ${usedPct > 88 ? "warn" : ""}" style="width:${usedPct}%"></div>
        </div>
        <div class="stat-sub">已用 ${formatBytes(totalUsed)} (${usedPct}%) · 剩余 ${formatBytes(totalFree)}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">存储节点状态</div>
        <div class="stat-value">${onlineCount} / ${nodes.length} <span style="font-size:13px;font-weight:500;">在线</span></div>
        <div class="stat-sub">${nodes.length === 0 ? "尚未添加设备，请前往设备中心" : "每 5 分钟自动健康探测"}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">AI 工具调用记录</div>
        <div class="stat-value">${audits.length}</div>
        <div class="stat-sub">最近操作: ${audits[0] ? esc(audits[0].tool_name) : "暂无"}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">最近同步任务</div>
        <div class="stat-value">${runs[0] ? (runs[0].status === "success" ? "成功" : runs[0].status) : "无记录"}</div>
        <div class="stat-sub">${runs[0] ? esc(runs[0].job_name || "") : "可前往「备份与同步」创建"}</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">
        <span>存储节点列表</span>
        <button class="btn btn-xs" id="dash-go-nodes">+ 管理设备</button>
      </div>
      ${
        nodes.length === 0
          ? `<div class="muted" style="padding:20px 0;text-align:center;">
              暂无存储节点。请点击右上角「扫描局域网 NAS」或前往「设备与发现」添加飞牛/群晖/SMB/WebDAV 存储。
            </div>`
          : `<div class="grid-cards">
              ${nodes
                .map((n) => {
                  const pct = n.total_bytes ? Math.round((n.used_bytes / n.total_bytes) * 100) : 0;
                  return `
                  <div class="card" style="background:var(--bg-elev);">
                    <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px;margin-bottom:8px;">
                      <div>
                        <div style="font-weight:600;font-size:15px;">${esc(n.name)}</div>
                        <div class="muted" style="font-size:12px;">
                          ${esc(brandLabel(n.nas_brand))} · ${esc(protocolLabel(n.protocol))}
                          ${n.host && n.protocol !== "local" ? `· ${esc(n.host)}` : ""}
                        </div>
                      </div>
                      ${statusBadge(n.status)}
                    </div>
                    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px;">
                      <span class="badge badge-blue">AI: ${esc(aiAccessLabel(n.ai_access))}</span>
                      ${n.latency_ms !== null && n.latency_ms !== undefined ? `<span class="badge">${n.latency_ms} ms</span>` : ""}
                    </div>
                    <div class="progress-track">
                      <div class="progress-fill ${pct > 88 ? "warn" : ""}" style="width:${pct}%"></div>
                    </div>
                    <div class="muted" style="font-size:12px;margin:6px 0 10px;">
                      ${
                        n.total_bytes
                          ? `已用 ${formatBytes(n.used_bytes)} / ${formatBytes(n.total_bytes)} (${pct}%)`
                          : n.last_error
                          ? `<span class="error-text">${esc(n.last_error)}</span>`
                          : "容量信息暂未获取"
                      }
                    </div>
                    <div style="display:flex;gap:6px;flex-wrap:wrap;">
                      <button class="btn btn-sm btn-primary" data-open-files="${esc(n.id)}">📁 浏览</button>
                      <button class="btn btn-sm" data-metrics="${esc(n.id)}" data-name="${esc(n.name)}">📈 趋势</button>
                      <button class="btn btn-sm" data-check="${esc(n.id)}">⟳ 检测</button>
                    </div>
                  </div>`;
                })
                .join("")}
            </div>`
      }
    </div>

    <div class="form-grid">
      <div class="card">
        <div class="card-title">
          <span>最近 AI 操作审计</span>
          <button class="btn btn-xs" id="dash-go-ai">查看全部</button>
        </div>
        ${
          audits.length === 0
            ? `<div class="muted">暂无 AI 工具调用记录</div>`
            : `<div class="table-wrap"><table>
                <thead><tr><th>工具</th><th>节点</th><th>状态</th><th>时间</th></tr></thead>
                <tbody>
                  ${audits
                    .map(
                      (a) => `<tr>
                        <td class="mono">${esc(a.tool_name)}</td>
                        <td>${esc(a.node_name || "-")}</td>
                        <td><span class="badge ${a.status === "success" ? "badge-green" : "badge-red"}">${esc(a.status)}</span></td>
                        <td class="muted">${formatTime(a.created_at)}</td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      </div>

      <div class="card">
        <div class="card-title">
          <span>最近备份与同步记录</span>
          <button class="btn btn-xs" id="dash-go-sync">管理同步</button>
        </div>
        ${
          runs.length === 0
            ? `<div class="muted">暂无同步运行记录</div>`
            : `<div class="table-wrap"><table>
                <thead><tr><th>任务</th><th>状态</th><th>摘要</th></tr></thead>
                <tbody>
                  ${runs
                    .map(
                      (r) => `<tr>
                        <td>${esc(r.job_name || r.job_id)}</td>
                        <td><span class="badge ${r.status === "success" ? "badge-green" : r.status === "running" ? "badge-blue" : "badge-red"}">${esc(r.status)}</span></td>
                        <td class="muted">${esc(r.summary)}</td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table></div>`
        }
      </div>
    </div>
  `;

  container.querySelector("#dash-scan-btn").addEventListener("click", () => ctx.navigate("nodes", { autoScan: true }));
  container.querySelector("#dash-go-nodes").addEventListener("click", () => ctx.navigate("nodes"));
  container.querySelector("#dash-go-ai").addEventListener("click", () => ctx.navigate("ai"));
  container.querySelector("#dash-go-sync").addEventListener("click", () => ctx.navigate("sync"));

  container.querySelector("#dash-refresh-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "检测中...";
    try {
      await api("/api/nodes/check-all", { method: "POST" });
      toast("全部节点状态已更新", "ok");
      renderDashboard(container, ctx);
    } catch (err) {
      toast(err.message, "err");
      btn.disabled = false;
      btn.textContent = "⟳ 刷新全部状态";
    }
  });

  container.querySelectorAll("[data-open-files]").forEach((btn) => {
    btn.addEventListener("click", () => ctx.navigate("files", { nodeId: btn.dataset.openFiles }));
  });

  container.querySelectorAll("[data-check]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        await api(`/api/nodes/${btn.dataset.check}/check`, { method: "POST" });
        toast("节点状态已刷新", "ok");
        renderDashboard(container, ctx);
      } catch (err) {
        toast(err.message, "err");
        btn.disabled = false;
      }
    });
  });

  container.querySelectorAll("[data-metrics]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api(`/api/nodes/${btn.dataset.metrics}/metrics`);
        openModal(`${btn.dataset.name} · 容量趋势`, renderSparklineSvg(res.metrics));
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });
}

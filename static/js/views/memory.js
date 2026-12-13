import { api } from "/static/js/api.js";
import { closeModal, copyText, esc, formatTime, openModal, toast } from "/static/js/utils.js";

const memState = {
  tab: "timeline", // timeline | memories | rules
  query: "",
  sourceAi: "",
  deviceName: "",
  category: "",
  ruleSourceAi: "antigravity",
  ruleDeviceName: "MY-DEVICE",
};

const CATEGORY_LABELS = {
  profile: "个人偏好",
  project: "项目背景",
  device: "设备拓扑",
  decision: "技术决策",
  note: "经验备忘",
  todo: "待办事项",
};

function aiBadge(source) {
  const s = (source || "unknown").toLowerCase();
  const cls = s.includes("codex")
    ? "badge-green"
    : s.includes("antigravity") || s.includes("agy")
    ? "badge-blue"
    : s.includes("cursor") || s.includes("claude")
    ? "badge-amber"
    : "";
  return `<span class="badge ${cls}">${esc(source || "unknown")}</span>`;
}

function openMemoryModal(item, onSaved) {
  const isEdit = Boolean(item);
  const body = openModal(
    isEdit ? "编辑长期记忆" : "新增长期记忆",
    `
    <form id="mem-form">
      <div class="form-row">
        <label>标题（简短明确，便于搜索）</label>
        <input id="mm-title" required value="${esc(item?.title || "")}" placeholder="例如：局域网 NAS 设备拓扑 / 代码风格偏好" />
      </div>
      <div class="form-grid">
        <div class="form-row">
          <label>分类</label>
          <select id="mm-cat">
            ${Object.entries(CATEGORY_LABELS)
              .map(([k, v]) => `<option value="${k}" ${(item?.category || "note") === k ? "selected" : ""}>${v}</option>`)
              .join("")}
          </select>
        </div>
        <div class="form-row">
          <label>重要度 (1-5)</label>
          <select id="mm-imp">
            ${[5, 4, 3, 2, 1]
              .map((n) => `<option value="${n}" ${(item?.importance || 3) === n ? "selected" : ""}>${n} 星</option>`)
              .join("")}
          </select>
        </div>
      </div>
      <div class="form-grid">
        <div class="form-row">
          <label>来源 AI / 渠道</label>
          <input id="mm-ai" value="${esc(item?.source_ai || "web")}" placeholder="web / antigravity / codex" />
        </div>
        <div class="form-row">
          <label>设备名称</label>
          <input id="mm-dev" value="${esc(item?.device_name || "")}" placeholder="例如：TUHOME / MacBook" />
        </div>
      </div>
      <div class="form-grid">
        <div class="form-row">
          <label>关联项目（可选）</label>
          <input id="mm-proj" value="${esc(item?.project_name || "")}" placeholder="例如：lan-nas-hub" />
        </div>
        <div class="form-row">
          <label>标签（逗号分隔）</label>
          <input id="mm-tags" value="${esc((item?.tags || []).join(", "))}" placeholder="nas, fnos, mcp" />
        </div>
      </div>
      <div class="form-row">
        <label>记忆内容（切勿写入明文密码/Token）</label>
        <textarea id="mm-content" rows="5" required>${esc(item?.content || "")}</textarea>
      </div>
      <div class="form-row">
        <label class="form-check">
          <input type="checkbox" id="mm-pin" ${item?.pinned ? "checked" : ""} />
          <span>置顶为常驻核心上下文（每次 AI 对话自动优先加载）</span>
        </label>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:8px;">
        <button type="submit" class="btn btn-primary">${isEdit ? "保存修改" : "保存记忆"}</button>
      </div>
    </form>
  `
  );
  body.querySelector("#mem-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      title: body.querySelector("#mm-title").value.trim(),
      category: body.querySelector("#mm-cat").value,
      importance: Number(body.querySelector("#mm-imp").value),
      source_ai: body.querySelector("#mm-ai").value.trim() || "web",
      device_name: body.querySelector("#mm-dev").value.trim(),
      project_name: body.querySelector("#mm-proj").value.trim(),
      tags: body
        .querySelector("#mm-tags")
        .value.split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      content: body.querySelector("#mm-content").value.trim(),
      pinned: body.querySelector("#mm-pin").checked,
    };
    try {
      if (isEdit) {
        await api(`/api/memory/items/${encodeURIComponent(item.id)}`, { method: "PUT", body: payload });
        toast("记忆已更新", "ok");
      } else {
        await api("/api/memory/items", { method: "POST", body: payload });
        toast("记忆已保存", "ok");
      }
      closeModal();
      onSaved();
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

function openActivityModal(onSaved) {
  const body = openModal(
    "手动记录跨端操作动态",
    `
    <form id="act-form">
      <div class="form-row">
        <label>做了什么（标题）</label>
        <input id="ac-title" required placeholder="例如：在公司电脑用 Codex 修好了登录鉴权 Bug" />
      </div>
      <div class="form-grid">
        <div class="form-row">
          <label>使用的 AI 工具</label>
          <input id="ac-ai" value="web" placeholder="codex / antigravity / cursor / claude" />
        </div>
        <div class="form-row">
          <label>所在设备</label>
          <input id="ac-dev" placeholder="例如：TUHOME / 公司电脑 / MacBook" />
        </div>
      </div>
      <div class="form-grid">
        <div class="form-row">
          <label>关联项目</label>
          <input id="ac-proj" placeholder="可选" />
        </div>
        <div class="form-row">
          <label>标签（逗号分隔）</label>
          <input id="ac-tags" placeholder="bugfix, auth" />
        </div>
      </div>
      <div class="form-row">
        <label>详细摘要</label>
        <textarea id="ac-summary" rows="4" required placeholder="关键改动、结论或待续步骤..."></textarea>
      </div>
      <div style="display:flex;justify-content:flex-end;">
        <button type="submit" class="btn btn-primary">记录动态</button>
      </div>
    </form>
  `
  );
  body.querySelector("#act-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/memory/activities", {
        method: "POST",
        body: {
          title: body.querySelector("#ac-title").value.trim(),
          summary: body.querySelector("#ac-summary").value.trim(),
          source_ai: body.querySelector("#ac-ai").value.trim() || "web",
          device_name: body.querySelector("#ac-dev").value.trim(),
          project_name: body.querySelector("#ac-proj").value.trim(),
          tags: body
            .querySelector("#ac-tags")
            .value.split(",")
            .map((s) => s.trim())
            .filter(Boolean),
        },
      });
      toast("动态已记录", "ok");
      closeModal();
      onSaved();
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

export async function renderMemory(container, ctx) {
  const qs = new URLSearchParams();
  if (memState.query) qs.set("q", memState.query);
  if (memState.sourceAi) qs.set("source_ai", memState.sourceAi);
  if (memState.deviceName) qs.set("device_name", memState.deviceName);

  const memQs = new URLSearchParams(qs);
  if (memState.category) memQs.set("category", memState.category);

  const [overview, memRes, actRes, ruleRes] = await Promise.all([
    api("/api/memory/overview"),
    api(`/api/memory/items?${memQs.toString()}&limit=100`),
    api(`/api/memory/activities?${qs.toString()}&limit=100`),
    api(
      `/api/memory/rules-snippet?source_ai=${encodeURIComponent(memState.ruleSourceAi)}&device_name=${encodeURIComponent(
        memState.ruleDeviceName
      )}`
    ),
  ]);

  const memories = memRes.items || [];
  const activities = actRes.items || [];
  const reload = () => renderMemory(container);

  // Group timeline activities by local date
  const grouped = new Map();
  for (const a of activities) {
    const d = new Date(a.created_at);
    const dayKey = Number.isNaN(d.getTime()) ? "未知日期" : d.toLocaleDateString("zh-CN");
    if (!grouped.has(dayKey)) grouped.set(dayKey, []);
    grouped.get(dayKey).push(a);
  }

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">跨端统一记忆与 AI 操作时间线</h1>
        <div class="muted" style="font-size:12px;">Antigravity、Codex、Cursor、Claude 等各设备共享同一份飞牛记忆库与动态记录</div>
      </div>
      <div class="page-actions">
        <button class="btn" id="mem-sync-storage">🔄 同步全部存储路径到记忆</button>
        <button class="btn" id="mem-add-act">+ 记录动态</button>
        <button class="btn btn-primary" id="mem-add-btn">+ 新增长期记忆</button>
      </div>
    </div>

    <div class="stats-row">
      <div class="stat-card">
        <div class="stat-label">长期记忆库</div>
        <div class="stat-value">${overview.memory_count}</div>
        <div class="stat-sub">已置顶核心记忆：${overview.pinned_count} 条</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">跨端动态记录</div>
        <div class="stat-value">${overview.activity_count}</div>
        <div class="stat-sub">按时间线可回溯所有操作</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">活跃 AI 来源</div>
        <div class="stat-value">${(overview.sources || []).length}</div>
        <div class="stat-sub">${esc((overview.sources || []).join(" / ") || "暂无")}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">关联设备</div>
        <div class="stat-value">${(overview.devices || []).length}</div>
        <div class="stat-sub">${esc((overview.devices || []).join(" / ") || "暂无")}</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;justify-content:space-between;margin-bottom:12px;">
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button class="btn btn-sm ${memState.tab === "timeline" ? "btn-primary" : ""}" data-tab="timeline">🕒 跨端时间线 (${activities.length})</button>
          <button class="btn btn-sm ${memState.tab === "memories" ? "btn-primary" : ""}" data-tab="memories">🧠 长期记忆库 (${memories.length})</button>
          <button class="btn btn-sm ${memState.tab === "rules" ? "btn-primary" : ""}" data-tab="rules">📜 多端接入规则</button>
        </div>

        <form id="mem-filter-form" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
          <input id="mf-q" type="search" value="${esc(memState.query)}" placeholder="中文/英文全文搜索..." style="width:190px;" />
          <select id="mf-ai">
            <option value="">全部 AI</option>
            ${(overview.sources || []).map((s) => `<option value="${esc(s)}" ${memState.sourceAi === s ? "selected" : ""}>${esc(s)}</option>`).join("")}
          </select>
          <select id="mf-dev">
            <option value="">全部设备</option>
            ${(overview.devices || []).map((d) => `<option value="${esc(d)}" ${memState.deviceName === d ? "selected" : ""}>${esc(d)}</option>`).join("")}
          </select>
          ${
            memState.tab === "memories"
              ? `<select id="mf-cat">
                  <option value="">全部分类</option>
                  ${Object.entries(CATEGORY_LABELS)
                    .map(([k, v]) => `<option value="${k}" ${memState.category === k ? "selected" : ""}>${v}</option>`)
                    .join("")}
                </select>`
              : ""
          }
          <button type="submit" class="btn btn-sm">搜索</button>
        </form>
      </div>

      ${
        memState.tab === "timeline"
          ? activities.length === 0
            ? `<div class="muted" style="padding:30px;text-align:center;">暂无符合条件的操作动态。接入 Antigravity / Codex 后，AI 完成任务会自动记录在这里。</div>`
            : Array.from(grouped.entries())
                .map(
                  ([day, list]) => `
                <div style="margin-bottom:16px;">
                  <div style="font-weight:600;color:var(--primary);margin-bottom:8px;font-size:13px;">📅 ${esc(day)}</div>
                  <div style="display:flex;flex-direction:column;gap:8px;border-left:2px solid var(--border);padding-left:14px;">
                    ${list
                      .map(
                        (a) => `
                      <div class="card" style="background:var(--bg-elev);padding:12px;">
                        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:4px;">
                          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                            <strong>${esc(a.title)}</strong>
                            ${aiBadge(a.source_ai)}
                            ${a.device_name ? `<span class="badge">💻 ${esc(a.device_name)}</span>` : ""}
                            ${a.project_name ? `<span class="badge">${esc(a.project_name)}</span>` : ""}
                          </div>
                          <div style="display:flex;align-items:center;gap:6px;">
                            <span class="muted" style="font-size:11px;white-space:nowrap;">${formatTime(a.created_at)}</span>
                            <button class="btn btn-xs btn-danger" data-del-act="${esc(a.id)}">删除</button>
                          </div>
                        </div>
                        <div style="font-size:13px;white-space:pre-wrap;">${esc(a.summary)}</div>
                        ${
                          a.workspace_path
                            ? `<div class="muted mono" style="font-size:11px;margin-top:4px;">工作目录: ${esc(a.workspace_path)}</div>`
                            : ""
                        }
                      </div>`
                      )
                      .join("")}
                  </div>
                </div>`
                )
                .join("")
          : memState.tab === "memories"
          ? memories.length === 0
            ? `<div class="muted" style="padding:30px;text-align:center;">暂无符合条件的长期记忆，点击右上角「+ 新增长期记忆」或让 AI 自动沉淀。</div>`
            : `<div class="grid-cards">
                ${memories
                  .map(
                    (m) => `
                  <div class="card" style="background:var(--bg-elev);">
                    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:6px;">
                      <strong>${m.pinned ? "📌 " : ""}${esc(m.title)}</strong>
                      <span class="badge badge-blue">${esc(CATEGORY_LABELS[m.category] || m.category)}</span>
                    </div>
                    <div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:8px;">
                      ${aiBadge(m.source_ai)}
                      ${m.device_name ? `<span class="badge">💻 ${esc(m.device_name)}</span>` : ""}
                      ${(m.tags || []).map((t) => `<span class="badge">#${esc(t)}</span>`).join("")}
                    </div>
                    <div style="font-size:13px;white-space:pre-wrap;margin-bottom:10px;max-height:150px;overflow-y:auto;">${esc(m.content)}</div>
                    <div style="display:flex;justify-content:space-between;align-items:center;">
                      <span class="muted" style="font-size:11px;">${formatTime(m.updated_at)}</span>
                      <div style="display:flex;gap:4px;">
                        <button class="btn btn-xs" data-pin-mem="${esc(m.id)}" data-pinned="${m.pinned ? "1" : "0"}">${m.pinned ? "取消置顶" : "置顶"}</button>
                        <button class="btn btn-xs" data-edit-mem="${esc(m.id)}">编辑</button>
                        <button class="btn btn-xs btn-danger" data-del-mem="${esc(m.id)}">删除</button>
                      </div>
                    </div>
                  </div>`
                  )
                  .join("")}
              </div>`
          : `
            <div class="form-grid" style="margin-bottom:12px;">
              <div class="form-row">
                <label>目标 AI 工具标识（用于生成对应规则）</label>
                <input id="rl-ai" value="${esc(memState.ruleSourceAi)}" placeholder="antigravity / codex / cursor / claude" />
              </div>
              <div class="form-row">
                <label>设备名称标识（例如公司电脑 / 家用台式 / MacBook）</label>
                <input id="rl-dev" value="${esc(memState.ruleDeviceName)}" placeholder="TUHOME / Office-PC" />
              </div>
            </div>
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:8px;">
              <span class="muted" style="font-size:12px;">提示：Windows / Mac 新电脑可直接去「AI / MCP 中心」复制一键接入命令自动写入以下规则与 MCP。</span>
              <div style="display:flex;gap:8px;">
                <button class="btn btn-sm" id="rl-go-ai">⚡ 去复制一键接入命令</button>
                <button class="btn btn-sm" id="rl-regen">刷新模板</button>
                <button class="btn btn-sm btn-primary" id="rl-copy">📋 复制规则</button>
              </div>
            </div>
            <pre class="code-block">${esc(ruleRes.markdown)}</pre>
          `
      }
    </div>
  `;

  container.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      memState.tab = btn.dataset.tab;
      reload();
    });
  });

  container.querySelector("#mem-filter-form").addEventListener("submit", (e) => {
    e.preventDefault();
    memState.query = container.querySelector("#mf-q").value.trim();
    memState.sourceAi = container.querySelector("#mf-ai").value;
    memState.deviceName = container.querySelector("#mf-dev").value;
    const catEl = container.querySelector("#mf-cat");
    if (catEl) memState.category = catEl.value;
    reload();
  });

  container.querySelector("#mem-sync-storage").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "同步中...";
    try {
      const res = await api("/api/memory/sync-storage-map", { method: "POST" });
      toast(`已同步 ${res.node_count} 个存储节点及顶层路径到置顶记忆`, "ok");
      reload();
    } catch (err) {
      toast(err.message, "err");
      btn.disabled = false;
      btn.textContent = "🔄 同步全部存储路径到记忆";
    }
  });
  container.querySelector("#mem-add-btn").addEventListener("click", () => openMemoryModal(null, reload));
  container.querySelector("#mem-add-act").addEventListener("click", () => openActivityModal(reload));

  const memMap = new Map(memories.map((m) => [m.id, m]));
  container.querySelectorAll("[data-edit-mem]").forEach((btn) => {
    btn.addEventListener("click", () => openMemoryModal(memMap.get(btn.dataset.editMem), reload));
  });
  container.querySelectorAll("[data-pin-mem]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const nextPin = btn.dataset.pinned !== "1";
      await api(`/api/memory/items/${encodeURIComponent(btn.dataset.pinMem)}`, {
        method: "PUT",
        body: { pinned: nextPin },
      });
      toast(nextPin ? "已置顶" : "已取消置顶", "ok");
      reload();
    });
  });
  container.querySelectorAll("[data-del-mem]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("确定删除这条记忆？")) return;
      await api(`/api/memory/items/${encodeURIComponent(btn.dataset.delMem)}`, { method: "DELETE" });
      toast("记忆已删除", "ok");
      reload();
    });
  });
  container.querySelectorAll("[data-del-act]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("确定删除这条操作动态？")) return;
      await api(`/api/memory/activities/${encodeURIComponent(btn.dataset.delAct)}`, { method: "DELETE" });
      toast("动态已删除", "ok");
      reload();
    });
  });

  container.querySelector("#rl-go-ai")?.addEventListener("click", () => ctx?.navigate?.("ai"));
  container.querySelector("#rl-regen")?.addEventListener("click", () => {
    memState.ruleSourceAi = container.querySelector("#rl-ai").value.trim() || "ai-client";
    memState.ruleDeviceName = container.querySelector("#rl-dev").value.trim() || "MY-DEVICE";
    reload();
  });
  container.querySelector("#rl-copy")?.addEventListener("click", () => copyText(ruleRes.markdown));
}

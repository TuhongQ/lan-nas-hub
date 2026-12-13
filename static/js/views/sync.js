import { api } from "/static/js/api.js";
import { closeModal, esc, formatBytes, formatTime, openModal, toast } from "/static/js/utils.js";

function openJobModal(nodes, job, onSaved) {
  const isEdit = Boolean(job);
  const excludesStr = (job?.exclude_patterns || []).join(", ");

  const nodeOptions = (selectedId) =>
    nodes
      .map((n) => `<option value="${esc(n.id)}" ${n.id === selectedId ? "selected" : ""}>${esc(n.name)}</option>`)
      .join("");

  const body = openModal(
    isEdit ? `编辑同步任务：${job.name}` : "新建备份与同步任务",
    `
    <form id="sync-job-form">
      <div class="form-row">
        <label>任务名称</label>
        <input id="sj-name" required value="${esc(job?.name || "")}" placeholder="例如：飞牛照片自动备份到群晖" />
      </div>
      <div class="form-grid">
        <div class="card" style="padding:12px;">
          <div style="font-weight:600;margin-bottom:8px;">源端 (Source)</div>
          <div class="form-row">
            <label>源类型</label>
            <select id="sj-src-type">
              <option value="node" ${(job?.source_type || "node") === "node" ? "selected" : ""}>存储节点</option>
              <option value="local" ${job?.source_type === "local" ? "selected" : ""}>服务器本地路径</option>
            </select>
          </div>
          <div class="form-row" id="sj-src-node-row">
            <label>源存储节点</label>
            <select id="sj-src-node">${nodeOptions(job?.source_node_id)}</select>
          </div>
          <div class="form-row">
            <label>源子路径 / 目录</label>
            <input id="sj-src-path" value="${esc(job?.source_path || "")}" placeholder="例如：Photos 或 /vol1/1000/Photos" />
          </div>
        </div>

        <div class="card" style="padding:12px;">
          <div style="font-weight:600;margin-bottom:8px;">目标端 (Target)</div>
          <div class="form-row">
            <label>目标类型</label>
            <select id="sj-dst-type">
              <option value="node" ${(job?.target_type || "node") === "node" ? "selected" : ""}>存储节点</option>
              <option value="local" ${job?.target_type === "local" ? "selected" : ""}>服务器本地路径</option>
            </select>
          </div>
          <div class="form-row" id="sj-dst-node-row">
            <label>目标存储节点</label>
            <select id="sj-dst-node">${nodeOptions(job?.target_node_id)}</select>
          </div>
          <div class="form-row">
            <label>目标子路径 / 目录</label>
            <input id="sj-dst-path" value="${esc(job?.target_path || "")}" placeholder="例如：Backup/Photos" />
          </div>
        </div>
      </div>

      <div class="form-grid" style="margin-top:12px;">
        <div class="form-row">
          <label>同步模式</label>
          <select id="sj-mode">
            <option value="incremental" ${(job?.mode || "incremental") === "incremental" ? "selected" : ""}>增量备份（仅新增和更新，不删目标文件）</option>
            <option value="mirror" ${job?.mode === "mirror" ? "selected" : ""}>完全镜像（目标与源严格一致，会删除多余文件）</option>
          </select>
        </div>
        <div class="form-row">
          <label>调度计划</label>
          <select id="sj-sched-type">
            <option value="manual" ${(job?.schedule_type || "manual") === "manual" ? "selected" : ""}>手动触发</option>
            <option value="interval" ${job?.schedule_type === "interval" ? "selected" : ""}>每隔 N 分钟</option>
            <option value="daily" ${job?.schedule_type === "daily" ? "selected" : ""}>每天定时 (HH:MM)</option>
          </select>
        </div>
      </div>

      <div class="form-grid">
        <div class="form-row" id="sj-sched-val-row">
          <label>调度参数（分钟数如 60，或时间如 02:00）</label>
          <input id="sj-sched-val" value="${esc(job?.schedule_value || "")}" placeholder="60 或 02:00" />
        </div>
        <div class="form-row">
          <label>排除规则（逗号分隔通配符）</label>
          <input id="sj-excludes" value="${esc(excludesStr)}" placeholder="*.tmp, @eaDir, .DS_Store" />
        </div>
      </div>

      <div class="form-row">
        <label class="form-check">
          <input type="checkbox" id="sj-enabled" ${job?.enabled !== false ? "checked" : ""} />
          <span>启用此定时任务</span>
        </label>
      </div>

      <div style="display:flex;justify-content:flex-end;gap:8px;">
        <button type="submit" class="btn btn-primary">${isEdit ? "保存修改" : "创建任务"}</button>
      </div>
    </form>
  `,
    { wide: true }
  );

  const toggleNodeRows = () => {
    body.querySelector("#sj-src-node-row").style.display =
      body.querySelector("#sj-src-type").value === "node" ? "flex" : "none";
    body.querySelector("#sj-dst-node-row").style.display =
      body.querySelector("#sj-dst-type").value === "node" ? "flex" : "none";
    body.querySelector("#sj-sched-val-row").style.display =
      body.querySelector("#sj-sched-type").value === "manual" ? "none" : "flex";
  };
  body.querySelector("#sj-src-type").addEventListener("change", toggleNodeRows);
  body.querySelector("#sj-dst-type").addEventListener("change", toggleNodeRows);
  body.querySelector("#sj-sched-type").addEventListener("change", toggleNodeRows);
  toggleNodeRows();

  body.querySelector("#sync-job-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      name: body.querySelector("#sj-name").value.trim(),
      source_type: body.querySelector("#sj-src-type").value,
      source_node_id: body.querySelector("#sj-src-type").value === "node" ? body.querySelector("#sj-src-node").value : null,
      source_path: body.querySelector("#sj-src-path").value.trim(),
      target_type: body.querySelector("#sj-dst-type").value,
      target_node_id: body.querySelector("#sj-dst-type").value === "node" ? body.querySelector("#sj-dst-node").value : null,
      target_path: body.querySelector("#sj-dst-path").value.trim(),
      mode: body.querySelector("#sj-mode").value,
      schedule_type: body.querySelector("#sj-sched-type").value,
      schedule_value: body.querySelector("#sj-sched-val").value.trim(),
      exclude_patterns: body
        .querySelector("#sj-excludes")
        .value.split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      enabled: body.querySelector("#sj-enabled").checked,
    };
    try {
      if (isEdit) {
        await api(`/api/sync/jobs/${encodeURIComponent(job.id)}`, { method: "PUT", body: payload });
        toast("同步任务已更新", "ok");
      } else {
        await api("/api/sync/jobs", { method: "POST", body: payload });
        toast("同步任务已创建", "ok");
      }
      closeModal();
      onSaved();
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function openRunLogModal(runId) {
  const body = openModal("同步执行日志", `<div class="muted">加载日志中...</div>`, { wide: true });
  let timer = null;
  const load = async () => {
    try {
      const res = await api(`/api/sync/runs/${encodeURIComponent(runId)}`);
      const r = res.run;
      body.innerHTML = `
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
          <span class="badge ${r.status === "success" ? "badge-green" : r.status === "running" ? "badge-blue" : "badge-red"}">${esc(r.status)}</span>
          ${r.dry_run ? `<span class="badge badge-amber">预演模式 (Dry-Run)</span>` : ""}
          <span class="muted">复制 ${r.files_copied} 个 · 删除 ${r.files_deleted} 个 · ${formatBytes(r.bytes_transferred)}</span>
        </div>
        <pre class="code-block">${esc(r.log_text || "正在运行，暂无输出...")}</pre>
      `;
      if (r.status !== "running" && timer) {
        clearInterval(timer);
        timer = null;
      }
    } catch (err) {
      body.innerHTML = `<p class="error-text">${esc(err.message)}</p>`;
      if (timer) clearInterval(timer);
    }
  };
  await load();
  timer = setInterval(load, 2000);
  const obs = new MutationObserver(() => {
    if (document.getElementById("modal-backdrop").classList.contains("hidden")) {
      if (timer) clearInterval(timer);
      obs.disconnect();
    }
  });
  obs.observe(document.getElementById("modal-backdrop"), { attributes: true });
}

export async function renderSync(container) {
  const [nodesRes, jobsRes, runsRes] = await Promise.all([
    api("/api/nodes"),
    api("/api/sync/jobs"),
    api("/api/sync/runs?limit=25"),
  ]);
  const nodes = nodesRes.nodes || [];
  const jobs = jobsRes.jobs || [];
  const runs = runsRes.runs || [];
  const nodeMap = new Map(nodes.map((n) => [n.id, n.name]));
  const reload = () => renderSync(container);

  const describeEp = (t, nid, p) => {
    if (t === "local") return `本地: ${p || "/"}`;
    return `${nodeMap.get(nid) || nid || "未知节点"}: /${p || ""}`;
  };

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">备份与跨设备同步</h1>
        <div class="muted" style="font-size:12px;">支持本地卷与局域网 SMB / WebDAV 互备，支持 Dry-Run 预演与定时调度</div>
      </div>
      <div class="page-actions">
        <button class="btn" id="sync-refresh-btn">⟳ 刷新</button>
        <button class="btn btn-primary" id="sync-new-btn">+ 新建同步任务</button>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">同步任务列表</div>
      ${
        jobs.length === 0
          ? `<div class="muted" style="padding:20px;text-align:center;">暂无同步任务，点击右上角「+ 新建同步任务」创建。</div>`
          : `<div class="grid-cards">
              ${jobs
                .map(
                  (j) => `
                <div class="card" style="background:var(--bg-elev);">
                  <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:8px;">
                    <strong>${esc(j.name)}</strong>
                    <span class="badge ${j.mode === "mirror" ? "badge-amber" : "badge-blue"}">${j.mode === "mirror" ? "完全镜像" : "增量备份"}</span>
                  </div>
                  <div class="muted" style="font-size:12px;margin-bottom:6px;word-break:break-all;">
                    <div>源：${esc(describeEp(j.source_type, j.source_node_id, j.source_path))}</div>
                    <div>至：${esc(describeEp(j.target_type, j.target_node_id, j.target_path))}</div>
                  </div>
                  <div style="font-size:12px;margin-bottom:10px;">
                    计划：${j.schedule_type === "manual" ? "手动" : j.schedule_type === "interval" ? `每 ${esc(j.schedule_value)} 分钟` : `每天 ${esc(j.schedule_value)}`}
                    · ${j.enabled ? "已启用" : "已停用"}
                  </div>
                  ${
                    j.last_summary
                      ? `<div class="muted" style="font-size:11px;margin-bottom:10px;">上次：${esc(j.last_status)} · ${esc(j.last_summary)}</div>`
                      : ""
                  }
                  <div style="display:flex;gap:6px;flex-wrap:wrap;">
                    ${
                      j.is_running
                        ? `<button class="btn btn-sm btn-danger" data-cancel="${esc(j.id)}">⏹ 取消</button>`
                        : `
                          <button class="btn btn-sm btn-primary" data-run="${esc(j.id)}">▶ 立即同步</button>
                          <button class="btn btn-sm" data-dry="${esc(j.id)}">🧪 预演</button>
                        `
                    }
                    <button class="btn btn-sm" data-edit="${esc(j.id)}">编辑</button>
                    <button class="btn btn-sm btn-danger" data-del="${esc(j.id)}">删除</button>
                  </div>
                </div>`
                )
                .join("")}
            </div>`
      }
    </div>

    <div class="card">
      <div class="card-title">最近执行历史</div>
      ${
        runs.length === 0
          ? `<div class="muted">暂无执行历史</div>`
          : `<div class="table-wrap"><table>
              <thead><tr><th>任务</th><th>模式</th><th>状态</th><th>摘要</th><th>开始时间</th><th>操作</th></tr></thead>
              <tbody>
                ${runs
                  .map(
                    (r) => `<tr>
                      <td><strong>${esc(r.job_name || r.job_id)}</strong></td>
                      <td>${r.dry_run ? `<span class="badge badge-amber">预演</span>` : "正式"}</td>
                      <td><span class="badge ${r.status === "success" ? "badge-green" : r.status === "running" ? "badge-blue" : "badge-red"}">${esc(r.status)}</span></td>
                      <td>${esc(r.summary)}</td>
                      <td class="muted">${formatTime(r.started_at)}</td>
                      <td><button class="btn btn-xs" data-log="${esc(r.id)}">查看日志</button></td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>
  `;

  container.querySelector("#sync-refresh-btn").addEventListener("click", reload);
  container.querySelector("#sync-new-btn").addEventListener("click", () => openJobModal(nodes, null, reload));

  const jobMap = new Map(jobs.map((j) => [j.id, j]));

  container.querySelectorAll("[data-run]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api(`/api/sync/jobs/${encodeURIComponent(btn.dataset.run)}/run?dry_run=false`, { method: "POST" });
        toast("同步任务已启动", "ok");
        await openRunLogModal(res.run.id);
        reload();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  container.querySelectorAll("[data-dry]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const res = await api(`/api/sync/jobs/${encodeURIComponent(btn.dataset.dry)}/run?dry_run=true`, { method: "POST" });
        toast("预演已启动", "ok");
        await openRunLogModal(res.run.id);
        reload();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  container.querySelectorAll("[data-cancel]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/sync/jobs/${encodeURIComponent(btn.dataset.cancel)}/cancel`, { method: "POST" });
      toast("已发送取消信号", "ok");
      reload();
    });
  });

  container.querySelectorAll("[data-edit]").forEach((btn) => {
    btn.addEventListener("click", () => openJobModal(nodes, jobMap.get(btn.dataset.edit), reload));
  });

  container.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("确定删除此同步任务？")) return;
      try {
        await api(`/api/sync/jobs/${encodeURIComponent(btn.dataset.del)}`, { method: "DELETE" });
        toast("任务已删除", "ok");
        reload();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  container.querySelectorAll("[data-log]").forEach((btn) => {
    btn.addEventListener("click", () => openRunLogModal(btn.dataset.log));
  });
}

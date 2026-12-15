import { api, uploadWithProgress } from "/static/js/api.js";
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

function openSnapshotRestoreModal(onRestored) {
  const body = openModal(
    "上传快照并恢复 LAN NAS Hub 数据",
    `
    <div class="card" style="padding:12px;margin-bottom:12px;border-color:var(--amber, #f59e0b);">
      <strong>⚠️ 容灾恢复提示</strong>
      <div class="muted" style="font-size:12px;margin-top:4px;">
        恢复将使用快照中的数据库替换当前系统记忆、存储节点、同步任务与 Workspace 索引（系统会自动留存一份恢复前保险备份到 data/pre_restore_backups/）。
      </div>
    </div>
    <form id="snap-restore-form">
      <div class="form-row">
        <label>选择快照文件 (.zip)</label>
        <input id="snap-file" type="file" accept=".zip" required />
      </div>
      <div class="form-row">
        <label class="form-check">
          <input type="checkbox" id="snap-restore-key" checked />
          <span>同时恢复加密主密钥 (.secret.key) — 新主机/重装容灾必选</span>
        </label>
      </div>
      <div id="snap-restore-progress" class="muted" style="font-size:12px;margin-bottom:8px;"></div>
      <div style="display:flex;justify-content:flex-end;gap:8px;">
        <button type="submit" class="btn btn-danger">确认验证并恢复</button>
      </div>
    </form>
  `
  );

  body.querySelector("#snap-restore-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fileInput = body.querySelector("#snap-file");
    const file = fileInput.files?.[0];
    if (!file) {
      toast("请选择 .zip 快照文件", "err");
      return;
    }
    if (!confirm(`确定使用快照「${file.name}」覆盖当前 LAN NAS Hub 数据库？`)) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("restore_secret_key", body.querySelector("#snap-restore-key").checked ? "true" : "false");
    const prog = body.querySelector("#snap-restore-progress");
    const btn = body.querySelector("button[type='submit']");
    btn.disabled = true;
    try {
      await uploadWithProgress("/api/system/snapshot/restore", fd, (pct) => {
        prog.textContent = `上传中 ${pct}%...`;
      });
      toast("快照恢复成功，正在刷新控制台...", "ok");
      closeModal();
      onRestored();
    } catch (err) {
      prog.textContent = "";
      toast(err.message, "err");
      btn.disabled = false;
    }
  });
}

export async function renderSync(container) {
  const [nodesRes, jobsRes, runsRes, snapRes] = await Promise.all([
    api("/api/nodes"),
    api("/api/sync/jobs"),
    api("/api/sync/runs?limit=25"),
    api("/api/system/snapshot/config").catch(() => null),
  ]);
  const nodes = nodesRes.nodes || [];
  const jobs = jobsRes.jobs || [];
  const runs = runsRes.runs || [];
  const snapCfg = snapRes?.config || {
    enabled: false,
    target_node_id: "",
    target_path: "LAN-NAS-Hub-Snapshots",
    schedule_type: "daily",
    schedule_value: "03:30",
    keep_count: 30,
    include_secret_key: true,
  };
  const remoteSnaps = snapRes?.remote_snapshots || [];
  const nodeMap = new Map(nodes.map((n) => [n.id, n.name]));
  const reload = () => renderSync(container);

  const describeEp = (t, nid, p) => {
    if (t === "local") return `本地: ${p || "/"}`;
    return `${nodeMap.get(nid) || nid || "未知节点"}: /${p || ""}`;
  };

  const snapStatusBadge =
    snapCfg.last_status === "success"
      ? `<span class="badge badge-green">上次备份成功</span>`
      : snapCfg.last_status === "failed"
        ? `<span class="badge badge-red">上次备份失败</span>`
        : `<span class="badge">尚未异机备份</span>`;

  const snapNodeOpts = [
    `<option value="">-- 请选择异机备份目标 NAS --</option>`,
    ...nodes.map(
      (n) => `<option value="${esc(n.id)}" ${n.id === snapCfg.target_node_id ? "selected" : ""}>${esc(n.name)}</option>`
    ),
  ].join("");

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">备份与跨设备同步</h1>
        <div class="muted" style="font-size:12px;">支持系统级 SQLite+密钥快照容灾、本地卷与局域网 SMB / WebDAV 互备</div>
      </div>
      <div class="page-actions">
        <button class="btn" id="sync-refresh-btn">⟳ 刷新</button>
        <button class="btn btn-primary" id="sync-new-btn">+ 新建同步任务</button>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:12px;">
        <div>
          <div class="card-title" style="margin-bottom:4px;">🛡️ 系统快照与异机自动容灾 ${snapStatusBadge}</div>
          <div class="muted" style="font-size:12px;">
            打包统一记忆、全部存储节点与加密凭据、同步任务及 Workspace 索引（DB ${formatBytes(snapRes?.db_size_bytes || 0)} · 密钥 ${snapRes?.key_exists ? "就绪" : "未生成"}）
            ${snapCfg.last_run_at ? ` · 最近: ${formatTime(snapCfg.last_run_at)} (${esc(snapCfg.last_filename || "-")})` : ""}
          </div>
          ${snapCfg.last_error ? `<div class="error-text" style="font-size:12px;margin-top:4px;">错误: ${esc(snapCfg.last_error)}</div>` : ""}
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn btn-sm" id="snap-download-btn">⬇️ 下载本地快照</button>
          <button class="btn btn-sm btn-primary" id="snap-push-btn">☁️ 立即备份到异机 NAS</button>
          <button class="btn btn-sm btn-danger" id="snap-restore-btn">♻️ 上传快照恢复</button>
        </div>
      </div>

      <form id="snap-config-form" style="border-top:1px solid var(--border);padding-top:12px;">
        <div class="form-grid">
          <div class="form-row">
            <label>异机目标存储节点（建议选小米 NAS 或群晖）</label>
            <select id="snap-target-node">${snapNodeOpts}</select>
          </div>
          <div class="form-row">
            <label>远程保存目录</label>
            <input id="snap-target-path" value="${esc(snapCfg.target_path || "LAN-NAS-Hub-Snapshots")}" placeholder="LAN-NAS-Hub-Snapshots" />
          </div>
          <div class="form-row">
            <label>自动备份频率</label>
            <select id="snap-sched-type">
              <option value="daily" ${snapCfg.schedule_type === "daily" ? "selected" : ""}>每天定时 (HH:MM)</option>
              <option value="interval" ${snapCfg.schedule_type === "interval" ? "selected" : ""}>每隔 N 分钟</option>
              <option value="manual" ${snapCfg.schedule_type === "manual" ? "selected" : ""}>仅手动</option>
            </select>
          </div>
          <div class="form-row" id="snap-sched-val-row">
            <label>调度时间 / 分钟数</label>
            <input id="snap-sched-val" value="${esc(snapCfg.schedule_value || "03:30")}" placeholder="03:30 或 1440" />
          </div>
          <div class="form-row">
            <label>远程保留份数（自动滚动清理旧快照）</label>
            <input id="snap-keep-count" type="number" min="1" max="365" value="${esc(String(snapCfg.keep_count || 30))}" />
          </div>
          <div class="form-row" style="justify-content:flex-end;">
            <label class="form-check">
              <input type="checkbox" id="snap-enabled" ${snapCfg.enabled ? "checked" : ""} />
              <span>启用异机自动容灾</span>
            </label>
            <label class="form-check">
              <input type="checkbox" id="snap-include-key" ${snapCfg.include_secret_key !== false ? "checked" : ""} />
              <span>包含加密主密钥 (.secret.key)</span>
            </label>
          </div>
        </div>
        <div style="display:flex;justify-content:flex-end;margin-top:6px;">
          <button type="submit" class="btn btn-sm">💾 保存容灾设置</button>
        </div>
      </form>

      ${
        snapRes?.remote_error
          ? `<div class="muted" style="font-size:12px;margin-top:8px;">⚠️ 暂时无法列出异机快照: ${esc(snapRes.remote_error)}</div>`
          : remoteSnaps.length > 0
            ? `<div style="margin-top:12px;">
                <div style="font-size:12px;font-weight:600;margin-bottom:6px;">异机 NAS 已有快照（共 ${remoteSnaps.length} 份）</div>
                <div class="table-wrap"><table>
                  <thead><tr><th>快照文件名</th><th>大小</th><th>备份时间</th><th>操作</th></tr></thead>
                  <tbody>
                    ${remoteSnaps
                      .slice(0, 10)
                      .map(
                        (s) => `<tr>
                          <td class="mono" style="font-size:12px;">${esc(s.name)}</td>
                          <td>${formatBytes(s.size)}</td>
                          <td class="muted">${formatTime(s.mtime)}</td>
                          <td><button class="btn btn-xs btn-danger" data-restore-remote="${esc(s.path)}">从此快照恢复</button></td>
                        </tr>`
                      )
                      .join("")}
                  </tbody>
                </table></div>
              </div>`
            : ""
      }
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

  const snapSchedSel = container.querySelector("#snap-sched-type");
  const snapSchedRow = container.querySelector("#snap-sched-val-row");
  const syncSnapSchedVis = () => {
    if (snapSchedRow && snapSchedSel) {
      snapSchedRow.style.display = snapSchedSel.value === "manual" ? "none" : "flex";
    }
  };
  snapSchedSel?.addEventListener("change", syncSnapSchedVis);
  syncSnapSchedVis();

  container.querySelector("#snap-download-btn")?.addEventListener("click", () => {
    const incKey = container.querySelector("#snap-include-key")?.checked !== false;
    window.location.href = `/api/system/snapshot/download?include_secret_key=${incKey ? "true" : "false"}`;
  });

  container.querySelector("#snap-push-btn")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const targetNodeId = container.querySelector("#snap-target-node")?.value || "";
    const targetPath = container.querySelector("#snap-target-path")?.value.trim() || "LAN-NAS-Hub-Snapshots";
    const keepCount = parseInt(container.querySelector("#snap-keep-count")?.value || "30", 10) || 30;
    const includeSecretKey = container.querySelector("#snap-include-key")?.checked !== false;
    if (!targetNodeId) {
      toast("请先在下方选择目标 NAS 节点", "err");
      return;
    }
    btn.disabled = true;
    btn.textContent = "⏳ 备份中...";
    try {
      const res = await api("/api/system/snapshot/push", {
        method: "POST",
        body: {
          target_node_id: targetNodeId,
          target_path: targetPath,
          keep_count: keepCount,
          include_secret_key: includeSecretKey,
        },
      });
      toast(`快照已备份至 ${res.node_name}: ${res.filename} (${formatBytes(res.size)})`, "ok");
      reload();
    } catch (err) {
      toast(err.message, "err");
      btn.disabled = false;
      btn.textContent = "☁️ 立即备份到异机 NAS";
    }
  });

  container.querySelector("#snap-restore-btn")?.addEventListener("click", () => {
    openSnapshotRestoreModal(() => window.location.reload());
  });

  container.querySelector("#snap-config-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      enabled: container.querySelector("#snap-enabled").checked,
      target_node_id: container.querySelector("#snap-target-node").value,
      target_path: container.querySelector("#snap-target-path").value.trim(),
      schedule_type: container.querySelector("#snap-sched-type").value,
      schedule_value: container.querySelector("#snap-sched-val").value.trim(),
      keep_count: parseInt(container.querySelector("#snap-keep-count").value || "30", 10) || 30,
      include_secret_key: container.querySelector("#snap-include-key").checked,
    };
    try {
      await api("/api/system/snapshot/config", { method: "PUT", body: payload });
      toast("异机自动容灾设置已保存", "ok");
      reload();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  container.querySelectorAll("[data-restore-remote]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const snapPath = btn.dataset.restoreRemote;
      if (!confirm(`确定从异机快照「${snapPath}」恢复 LAN NAS Hub 数据？系统会自动先保留一份恢复前保险备份。`)) {
        return;
      }
      btn.disabled = true;
      try {
        await api("/api/system/snapshot/restore-remote", {
          method: "POST",
          body: {
            node_id: snapCfg.target_node_id,
            path: snapPath,
            restore_secret_key: true,
          },
        });
        toast("异机快照恢复成功，正在刷新页面...", "ok");
        window.location.reload();
      } catch (err) {
        toast(err.message, "err");
        btn.disabled = false;
      }
    });
  });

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

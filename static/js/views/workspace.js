import { api } from "/static/js/api.js";
import { closeModal, copyText, esc, formatBytes, formatTime, openModal, toast } from "/static/js/utils.js";

const wsState = {
  currentPath: "",
  memberId: "",
  filterMode: "all",
  searchQuery: "",
};

function syncStateBadge(state, isDir) {
  if (isDir) {
    return state === "multi"
      ? `<span class="badge badge-blue">多端共享</span>`
      : `<span class="badge">单端目录</span>`;
  }
  if (state === "synced") return `<span class="badge badge-green">● 多端一致</span>`;
  if (state === "diff") return `<span class="badge badge-amber">● 版本差异</span>`;
  return `<span class="badge">● 单副本</span>`;
}

function replicaBadge(rep, isLatest, syncState) {
  let cls = "badge-blue";
  if (syncState === "synced") cls = "badge-green";
  else if (syncState === "diff" && isLatest) cls = "badge-amber";
  const tip = `${rep.device_name} | ${formatBytes(rep.size)} | ${formatTime(rep.modified_time)}`;
  return `<span class="badge ${cls}" title="${esc(tip)}" style="margin:2px;">${esc(rep.device_name)}${isLatest && syncState === "diff" ? " ★" : ""}</span>`;
}

async function openBindNodeModal(onDone) {
  const nodesRes = await api("/api/nodes");
  const nodes = nodesRes.nodes || [];
  if (nodes.length === 0) {
    toast("请先在「设备与发现」中添加存储节点", "err");
    return;
  }
  const body = openModal(
    "绑定存储节点作为分布式 Workspace",
    `
    <form id="ws-bind-form">
      <div class="form-row">
        <label>选择已挂载的存储节点</label>
        <select id="ws-bind-node" required>
          ${nodes.map((n) => `<option value="${esc(n.id)}">${esc(n.name)} (${esc(n.protocol.toUpperCase())})</option>`).join("")}
        </select>
      </div>
      <div class="form-row">
        <label>设备内 Workspace 子路径（例如 D/Workspace 或 Workspace，留空=节点根目录）</label>
        <input id="ws-bind-path" class="mono" placeholder="例如 D/Workspace 或 Workspace" />
      </div>
      <div class="form-row">
        <label>在中心显示的名称（留空则自动使用节点名称）</label>
        <input id="ws-bind-name" placeholder="例如 飞牛-Workspace / 群晖-Workspace / TUHOME-D盘" />
      </div>
      <div class="form-row" style="gap:12px;">
        <label class="form-check">
          <input type="checkbox" id="ws-bind-init" />
          <span>自动补齐创建标准 Workspace 目录骨架（00_Inbox ～ 99_Archive，仅新建缺失目录，不覆盖文件）</span>
        </label>
        <label class="form-check">
          <input type="checkbox" id="ws-bind-scan" checked />
          <span>绑定后立即扫描建立联邦索引</span>
        </label>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px;">
        <button type="submit" class="btn btn-primary" id="ws-bind-submit">确认绑定</button>
      </div>
    </form>
    `
  );
  body.querySelector("#ws-bind-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = body.querySelector("#ws-bind-submit");
    btn.disabled = true;
    btn.textContent = "处理中（正在扫描目录）...";
    try {
      const res = await api("/api/workspace/members/node", {
        method: "POST",
        body: {
          node_id: body.querySelector("#ws-bind-node").value,
          sub_path: body.querySelector("#ws-bind-path").value.trim(),
          device_name: body.querySelector("#ws-bind-name").value.trim(),
          init_skeleton: body.querySelector("#ws-bind-init").checked,
          scan_now: body.querySelector("#ws-bind-scan").checked,
        },
      });
      const filesCount = res.scan_result ? res.scan_result.indexed_files : 0;
      toast(`已绑定工作区「${res.member.device_name}」（索引 ${filesCount} 个文件）`, "ok");
      closeModal();
      onDone();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "确认绑定";
      toast(err.message, "err");
    }
  });
}

async function openPushCommandsModal() {
  const cfg = await api("/api/system/ai-config");
  const baseUrl = `http://${cfg.target_host}:${cfg.port || 8765}`;
  const winCmd = `python macos/scripts/python/workspace_cli.py hub-push --workspace "D:\\Workspace" --hub-url "${baseUrl}"`;
  const macCmd = `python3 macos/scripts/python/workspace_cli.py hub-push --workspace "$HOME/Workspace" --hub-url "${baseUrl}"`;
  const winCfgCmd = `python macos/scripts/python/workspace_cli.py hub-config --hub-url "${baseUrl}" --workspace "D:\\Workspace"`;

  const body = openModal(
    "其他电脑 / 移动设备索引推送命令（Workspace-OS CLI）",
    `
    <p class="muted" style="margin-top:0;font-size:12px;">
      适用于笔记本、公司电脑、MacBook 等不方便长期直连挂载的设备。运行后只推送目录结构与文件元数据到飞牛中心；即使设备关机或离线，中心索引依然保留可查。
    </p>
    <div class="form-row">
      <label>1. 保存默认连接配置（可选，配置后以后直接执行 hub-push 即可）</label>
      <div style="display:flex;gap:8px;">
        <input class="mono" style="flex:1;" readonly value="${esc(winCfgCmd)}" />
        <button class="btn btn-sm" id="copy-ws-cfg">复制</button>
      </div>
    </div>
    <div class="form-row">
      <label>2. Windows 立即扫描推送（或运行 .\\windows\\scripts\\Sync-WorkspaceHubIndex.ps1）</label>
      <div style="display:flex;gap:8px;">
        <input class="mono" style="flex:1;" readonly value="${esc(winCmd)}" />
        <button class="btn btn-sm btn-primary" id="copy-ws-win">复制</button>
      </div>
    </div>
    <div class="form-row">
      <label>3. macOS / Linux 立即扫描推送</label>
      <div style="display:flex;gap:8px;">
        <input class="mono" style="flex:1;" readonly value="${esc(macCmd)}" />
        <button class="btn btn-sm btn-primary" id="copy-ws-mac">复制</button>
      </div>
    </div>
    `,
    { wide: true }
  );
  body.querySelector("#copy-ws-cfg").addEventListener("click", () => copyText(winCfgCmd));
  body.querySelector("#copy-ws-win").addEventListener("click", () => copyText(winCmd));
  body.querySelector("#copy-ws-mac").addEventListener("click", () => copyText(macCmd));
}

async function openDiffModal(members, onDone) {
  if (members.length < 2) {
    toast("至少需要接入 2 个设备的工作区才能进行对比", "err");
    return;
  }
  const body = openModal(
    "跨设备 Workspace 差异对比",
    `
    <div class="form-grid" style="margin-bottom:12px;">
      <div class="form-row" style="margin-bottom:0;">
        <label>左侧设备</label>
        <select id="diff-left">
          ${members.map((m, i) => `<option value="${esc(m.member_id)}" ${i === 0 ? "selected" : ""}>${esc(m.device_name)}</option>`).join("")}
        </select>
      </div>
      <div class="form-row" style="margin-bottom:0;">
        <label>右侧设备</label>
        <select id="diff-right">
          ${members.map((m, i) => `<option value="${esc(m.member_id)}" ${i === 1 ? "selected" : ""}>${esc(m.device_name)}</option>`).join("")}
        </select>
      </div>
    </div>
    <div style="margin-bottom:12px;">
      <button class="btn btn-primary btn-sm" id="run-diff-btn">开始对比</button>
    </div>
    <div id="diff-result-box"><div class="muted">选择两个设备后点击「开始对比」</div></div>
    `,
    { wide: true }
  );

  const renderDiff = async () => {
    const left = body.querySelector("#diff-left").value;
    const right = body.querySelector("#diff-right").value;
    const box = body.querySelector("#diff-result-box");
    if (left === right) {
      box.innerHTML = `<div class="muted">请选择两台不同的设备</div>`;
      return;
    }
    box.innerHTML = `<div class="muted">正在对比...</div>`;
    try {
      const res = await api(`/api/workspace/diff?left=${encodeURIComponent(left)}&right=${encodeURIComponent(right)}&limit=100`);
      const c = res.counts || {};
      const canCopyL2R = res.left?.can_direct_sync && res.right?.can_direct_sync;
      box.innerHTML = `
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;">
          <span class="badge badge-blue">仅左端 (${esc(res.left?.device_name)}): ${c.left_only || 0}</span>
          <span class="badge badge-blue">仅右端 (${esc(res.right?.device_name)}): ${c.right_only || 0}</span>
          <span class="badge badge-amber">版本差异: ${c.diff || 0}</span>
          <span class="badge badge-green">一致: ${c.synced || 0}</span>
        </div>
        ${
          (res.left_only || []).length > 0
            ? `<div style="margin-bottom:10px;">
                <strong>仅在 ${esc(res.left?.device_name)}（前 ${(res.left_only || []).length} 条）：</strong>
                <div class="table-wrap" style="max-height:180px;overflow-y:auto;margin-top:4px;"><table>
                  <tbody>
                    ${res.left_only
                      .map(
                        (f) => `<tr>
                          <td class="mono" style="font-size:12px;">${esc(f.path)}</td>
                          <td>${formatBytes(f.size)}</td>
                          <td>${canCopyL2R ? `<button class="btn btn-xs btn-primary" data-copy-l2r="${esc(f.path)}">复制到右端</button>` : ""}</td>
                        </tr>`
                      )
                      .join("")}
                  </tbody>
                </table></div>
              </div>`
            : ""
        }
        ${
          (res.right_only || []).length > 0
            ? `<div style="margin-bottom:10px;">
                <strong>仅在 ${esc(res.right?.device_name)}（前 ${(res.right_only || []).length} 条）：</strong>
                <div class="table-wrap" style="max-height:180px;overflow-y:auto;margin-top:4px;"><table>
                  <tbody>
                    ${res.right_only
                      .map(
                        (f) => `<tr>
                          <td class="mono" style="font-size:12px;">${esc(f.path)}</td>
                          <td>${formatBytes(f.size)}</td>
                          <td>${canCopyL2R ? `<button class="btn btn-xs btn-primary" data-copy-r2l="${esc(f.path)}">复制到左端</button>` : ""}</td>
                        </tr>`
                      )
                      .join("")}
                  </tbody>
                </table></div>
              </div>`
            : ""
        }
        ${
          (res.diff || []).length > 0
            ? `<div>
                <strong>版本有差异（${(res.diff || []).length} 条，建议人工确认）：</strong>
                <div class="table-wrap" style="max-height:160px;overflow-y:auto;margin-top:4px;"><table>
                  <tbody>
                    ${res.diff
                      .map(
                        (d) => `<tr>
                          <td class="mono" style="font-size:12px;">${esc(d.path)}</td>
                          <td>左: ${formatBytes(d.left.size)}</td>
                          <td>右: ${formatBytes(d.right.size)}</td>
                        </tr>`
                      )
                      .join("")}
                  </tbody>
                </table></div>
              </div>`
            : ""
        }
      `;

      box.querySelectorAll("[data-copy-l2r]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          try {
            await api("/api/workspace/sync-file", {
              method: "POST",
              body: {
                rel_path: btn.dataset.copyL2r,
                source_member_id: left,
                target_member_id: right,
                allow_overwrite: false,
              },
            });
            toast("已安全复制到目标设备", "ok");
            await renderDiff();
            onDone();
          } catch (err) {
            btn.disabled = false;
            toast(err.message, "err");
          }
        });
      });

      box.querySelectorAll("[data-copy-r2l]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          try {
            await api("/api/workspace/sync-file", {
              method: "POST",
              body: {
                rel_path: btn.dataset.copyR2l,
                source_member_id: right,
                target_member_id: left,
                allow_overwrite: false,
              },
            });
            toast("已安全复制到目标设备", "ok");
            await renderDiff();
            onDone();
          } catch (err) {
            btn.disabled = false;
            toast(err.message, "err");
          }
        });
      });
    } catch (err) {
      box.innerHTML = `<div class="error-text">${esc(err.message)}</div>`;
    }
  };

  body.querySelector("#run-diff-btn").addEventListener("click", renderDiff);
  renderDiff();
}

async function openSafeCopyModal(item, allMembers, onDone) {
  const onlineSources = (item.replicas || []).filter((r) => r.can_direct_sync);
  const existingIds = new Set((item.replicas || []).map((r) => r.member_id));
  const onlineTargets = allMembers.filter((m) => m.can_direct_sync && (m.member_id !== onlineSources[0]?.member_id || onlineSources.length > 1));

  if (onlineSources.length === 0 || onlineTargets.length === 0) {
    toast("跨设备直传要求源端与目标端均为已挂载且在线的存储节点", "err");
    return;
  }

  const body = openModal(
    `安全复制文件到其他设备：${item.name}`,
    `
    <form id="ws-copy-form">
      <div class="form-row">
        <label>相对路径</label>
        <input class="mono" readonly value="${esc(item.path)}" />
      </div>
      <div class="form-row">
        <label>选择源副本（读取端）</label>
        <select id="ws-copy-src">
          ${onlineSources
            .map(
              (s) => `<option value="${esc(s.member_id)}">${esc(s.device_name)} (${formatBytes(s.size)} · ${formatTime(s.modified_time)})</option>`
            )
            .join("")}
        </select>
      </div>
      <div class="form-row">
        <label>选择目标设备（写入端）</label>
        <select id="ws-copy-dst">
          ${onlineTargets
            .map(
              (m) =>
                `<option value="${esc(m.member_id)}">${esc(m.device_name)}${existingIds.has(m.member_id) ? "（已有同名文件）" : "（尚无此文件）"}</option>`
            )
            .join("")}
        </select>
      </div>
      <div class="form-row">
        <label class="form-check">
          <input type="checkbox" id="ws-copy-overwrite" />
          <span>允许覆盖目标设备上的同名文件（默认关闭，仅补齐缺失文件）</span>
        </label>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:8px;">
        <button type="submit" class="btn btn-primary" id="ws-copy-submit">执行安全复制</button>
      </div>
    </form>
    `
  );
  body.querySelector("#ws-copy-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = body.querySelector("#ws-copy-submit");
    btn.disabled = true;
    btn.textContent = "复制中...";
    try {
      const res = await api("/api/workspace/sync-file", {
        method: "POST",
        body: {
          rel_path: item.path,
          source_member_id: body.querySelector("#ws-copy-src").value,
          target_member_id: body.querySelector("#ws-copy-dst").value,
          allow_overwrite: body.querySelector("#ws-copy-overwrite").checked,
        },
      });
      toast(`已复制到 ${res.target_device}（${formatBytes(res.size)}）`, "ok");
      closeModal();
      onDone();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "执行安全复制";
      toast(err.message, "err");
    }
  });
}

export async function renderWorkspaceCenter(container) {
  const isSearchMode = Boolean(wsState.searchQuery.trim());
  const [membersRes, dataRes] = await Promise.all([
    api("/api/workspace/members"),
    isSearchMode
      ? api(
          `/api/workspace/search?q=${encodeURIComponent(wsState.searchQuery.trim())}&member_id=${encodeURIComponent(
            wsState.memberId
          )}&filter_mode=${encodeURIComponent(wsState.filterMode)}&limit=120`
        )
      : api(
          `/api/workspace/tree?path=${encodeURIComponent(wsState.currentPath)}&member_id=${encodeURIComponent(
            wsState.memberId
          )}&filter_mode=${encodeURIComponent(wsState.filterMode)}`
        ),
  ]);

  const members = membersRes.members || [];
  const items = dataRes.items || [];
  const counts = dataRes.counts || {};
  const breadcrumbs = dataRes.breadcrumbs || [{ name: "Workspace 根目录", path: "" }];

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">🗂️ 分布式 Workspace 联邦索引中心</h1>
        <div class="muted" style="font-size:12px;">
          汇总全部设备的同构 Workspace 根目录（00_Inbox ～ 99_Archive），在一个视图看清每份文件分布在哪台设备上
        </div>
      </div>
      <div class="page-actions">
        <button class="btn btn-primary" id="ws-bind-btn">+ 绑定存储节点</button>
        <button class="btn" id="ws-push-cmd-btn">📡 推送命令</button>
        <button class="btn" id="ws-diff-btn">⚖️ 两端对比</button>
        <button class="btn" id="ws-refresh-btn">⟳ 刷新</button>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">
        <span>🖥️ 已接入分布式 Workspace 设备（${members.length} 台）</span>
        ${wsState.memberId ? `<button class="btn btn-xs" id="ws-clear-member-btn">查看全部设备合并视图</button>` : ""}
      </div>
      ${
        members.length === 0
          ? `<div class="muted" style="font-size:13px;">
              尚未接入任何 Workspace。你可以点击右上角「<strong>+ 绑定存储节点</strong>」直接扫入飞牛 / 群晖 / 本机挂载盘，或点击「<strong>📡 推送命令</strong>」从任意电脑使用 <span class="mono">Workspace-OS</span> 推送索引。
            </div>`
          : `<div class="grid-cards">
              ${members
                .map(
                  (m) => `<div class="card" style="padding:12px;border-color:${
                    wsState.memberId === m.member_id ? "var(--primary)" : "var(--border)"
                  };">
                    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
                      <strong>${esc(m.device_name)}</strong>
                      <span class="badge ${m.source_type === "node" ? "badge-green" : "badge-blue"}">${
                        m.source_type === "node" ? "在线挂载节点" : "CLI 推送缓存"
                      }</span>
                    </div>
                    <div class="mono muted" style="font-size:11px;word-break:break-all;margin-bottom:6px;">${esc(
                      m.workspace_root || m.member_id
                    )}</div>
                    <div style="font-size:12px;margin-bottom:8px;">
                      文件 <strong>${Number(m.total_files || 0)}</strong> · 目录 <strong>${Number(
                        m.total_dirs || 0
                      )}</strong> · 大小 <strong>${formatBytes(m.total_bytes || 0)}</strong>
                    </div>
                    <div class="muted" style="font-size:11px;margin-bottom:8px;">最近更新：${formatTime(m.last_indexed_at)}</div>
                    <div style="display:flex;gap:6px;flex-wrap:wrap;">
                      <button class="btn btn-xs ${wsState.memberId === m.member_id ? "btn-primary" : ""}" data-focus-member="${esc(
                        m.member_id
                      )}">${wsState.memberId === m.member_id ? "已筛选" : "只看此设备"}</button>
                      ${
                        m.source_type === "node"
                          ? `<button class="btn btn-xs" data-scan-member="${esc(m.member_id)}">⟳ 重扫索引</button>`
                          : ""
                      }
                      <button class="btn btn-xs btn-danger" data-del-member="${esc(m.member_id)}">移除</button>
                    </div>
                  </div>`
                )
                .join("")}
            </div>`
      }
    </div>

    <div class="card">
      <div style="display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <form id="ws-search-form" style="display:flex;gap:8px;flex:1;min-width:240px;max-width:460px;">
          <input id="ws-search-input" style="flex:1;" placeholder="跨设备定位文件名 / 路径 / 项目名..." value="${esc(
            wsState.searchQuery
          )}" />
          <button class="btn btn-sm btn-primary" type="submit">🔍 定位</button>
          ${wsState.searchQuery ? `<button class="btn btn-sm" type="button" id="ws-search-clear">清除</button>` : ""}
        </form>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button class="btn btn-sm ${wsState.filterMode === "all" ? "btn-primary" : ""}" data-filter-mode="all">全部合并 (${
            isSearchMode ? items.length : counts.total || 0
          })</button>
          <button class="btn btn-sm ${wsState.filterMode === "single" ? "btn-primary" : ""}" data-filter-mode="single">仅单副本${
            !isSearchMode ? ` (${counts.single || 0})` : ""
          }</button>
          <button class="btn btn-sm ${wsState.filterMode === "diff" ? "btn-primary" : ""}" data-filter-mode="diff">版本差异${
            !isSearchMode ? ` (${counts.diff || 0})` : ""
          }</button>
        </div>
      </div>

      ${
        isSearchMode
          ? `<div class="muted" style="font-size:12px;margin-bottom:10px;">跨设备索引检索「<strong>${esc(
              wsState.searchQuery
            )}</strong>」：共找到 <strong>${items.length}</strong> 条匹配</div>`
          : `<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:12px;font-size:13px;">
              ${breadcrumbs
                .map(
                  (b, i) =>
                    `${i > 0 ? `<span class="muted">/</span>` : ""}<button class="btn btn-xs ${
                      i === breadcrumbs.length - 1 ? "btn-primary" : "btn-ghost"
                    }" data-crumb="${esc(b.path)}">${esc(b.name)}</button>`
                )
                .join("")}
            </div>`
      }

      ${
        items.length === 0
          ? `<div class="muted" style="padding:20px 0;">当前视图下暂无文件或目录记录</div>`
          : `<div class="table-wrap"><table>
              <thead>
                <tr>
                  <th>名称${isSearchMode ? " / 相对路径" : ""}</th>
                  <th>所在设备（副本归属）</th>
                  <th>状态</th>
                  <th>最新大小</th>
                  <th>最新修改</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                ${items
                  .map((item) => {
                    const isDir = Boolean(item.is_dir);
                    const icon = isDir ? "📁" : "📄";
                    const canCopy =
                      !isDir &&
                      (item.replicas || []).some((r) => r.can_direct_sync) &&
                      members.filter((m) => m.can_direct_sync).length >= 2;
                    return `<tr>
                      <td>
                        ${
                          isDir
                            ? `<button class="btn btn-ghost btn-xs" style="padding:2px 4px;font-size:13px;" data-open-dir="${esc(
                                item.path
                              )}">${icon} <strong>${esc(item.name)}</strong></button>`
                            : `<div>${icon} <strong>${esc(item.name)}</strong></div>`
                        }
                        ${
                          isSearchMode
                            ? `<div class="mono muted" style="font-size:11px;">${esc(item.path)}</div>`
                            : ""
                        }
                      </td>
                      <td>
                        ${(item.replicas || [])
                          .map((r) => replicaBadge(r, r.member_id === item.latest_member_id, item.sync_state))
                          .join("")}
                      </td>
                      <td>${syncStateBadge(item.sync_state, isDir)}</td>
                      <td>${isDir ? "-" : formatBytes(item.size)}</td>
                      <td class="muted" style="white-space:nowrap;">${formatTime(item.modified_time)}</td>
                      <td>
                        ${
                          canCopy
                            ? `<button class="btn btn-xs btn-primary" data-safe-copy="${esc(item.path)}">↗️ 安全复制</button>`
                            : `<span class="muted">-</span>`
                        }
                      </td>
                    </tr>`;
                  })
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>
  `;

  container.querySelector("#ws-refresh-btn").addEventListener("click", () => renderWorkspaceCenter(container));
  container.querySelector("#ws-bind-btn").addEventListener("click", () => openBindNodeModal(() => renderWorkspaceCenter(container)));
  container.querySelector("#ws-push-cmd-btn").addEventListener("click", () => openPushCommandsModal());
  container.querySelector("#ws-diff-btn").addEventListener("click", () => openDiffModal(members, () => renderWorkspaceCenter(container)));

  container.querySelector("#ws-clear-member-btn")?.addEventListener("click", () => {
    wsState.memberId = "";
    renderWorkspaceCenter(container);
  });

  container.querySelectorAll("[data-focus-member]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.focusMember;
      wsState.memberId = wsState.memberId === id ? "" : id;
      renderWorkspaceCenter(container);
    });
  });

  container.querySelectorAll("[data-scan-member]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      btn.textContent = "扫描中...";
      try {
        const res = await api(`/api/workspace/members/${encodeURIComponent(btn.dataset.scanMember)}/scan`, {
          method: "POST",
        });
        toast(`扫描完成：共索引 ${res.scan_result?.indexed_files || 0} 个文件`, "ok");
        renderWorkspaceCenter(container);
      } catch (err) {
        toast(err.message, "err");
        renderWorkspaceCenter(container);
      }
    });
  });

  container.querySelectorAll("[data-del-member]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("仅从中心索引库移除该设备视图（不会删除设备上的任何真实文件），确认继续？")) return;
      try {
        await api(`/api/workspace/members/${encodeURIComponent(btn.dataset.delMember)}`, { method: "DELETE" });
        if (wsState.memberId === btn.dataset.delMember) wsState.memberId = "";
        toast("已移除该工作区索引", "ok");
        renderWorkspaceCenter(container);
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  container.querySelector("#ws-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    wsState.searchQuery = container.querySelector("#ws-search-input").value.trim();
    renderWorkspaceCenter(container);
  });

  container.querySelector("#ws-search-clear")?.addEventListener("click", () => {
    wsState.searchQuery = "";
    renderWorkspaceCenter(container);
  });

  container.querySelectorAll("[data-filter-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      wsState.filterMode = btn.dataset.filterMode;
      renderWorkspaceCenter(container);
    });
  });

  container.querySelectorAll("[data-crumb]").forEach((btn) => {
    btn.addEventListener("click", () => {
      wsState.currentPath = btn.dataset.crumb;
      wsState.searchQuery = "";
      renderWorkspaceCenter(container);
    });
  });

  container.querySelectorAll("[data-open-dir]").forEach((btn) => {
    btn.addEventListener("click", () => {
      wsState.currentPath = btn.dataset.openDir;
      wsState.searchQuery = "";
      renderWorkspaceCenter(container);
    });
  });

  container.querySelectorAll("[data-safe-copy]").forEach((btn) => {
    const item = items.find((i) => i.path === btn.dataset.safeCopy);
    if (item) {
      btn.addEventListener("click", () => openSafeCopyModal(item, members, () => renderWorkspaceCenter(container)));
    }
  });
}

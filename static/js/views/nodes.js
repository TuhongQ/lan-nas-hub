import { api } from "/static/js/api.js";
import {
  aiAccessLabel,
  brandLabel,
  closeModal,
  copyText,
  esc,
  openModal,
  protocolLabel,
  statusBadge,
  toast,
} from "/static/js/utils.js";

function openNodeModal(node, onSaved, prefill = null) {
  const isEdit = Boolean(node);
  const src = node || prefill || {};
  const proto = src.protocol || "smb";

  const body = openModal(
    isEdit ? `编辑设备：${src.name}` : "添加局域网存储设备",
    `
    <form id="node-form">
      <div class="form-grid">
        <div class="form-row">
          <label>设备名称</label>
          <input id="nd-name" required value="${esc(src.name || "")}" placeholder="例如：飞牛 fnOS 影视库 / 群晖备份" />
        </div>
        <div class="form-row">
          <label>NAS 类型</label>
          <select id="nd-brand">
            <option value="fnos" ${src.nas_brand === "fnos" ? "selected" : ""}>飞牛 fnOS</option>
            <option value="synology" ${src.nas_brand === "synology" ? "selected" : ""}>群晖 Synology</option>
            <option value="truenas" ${src.nas_brand === "truenas" ? "selected" : ""}>TrueNAS</option>
            <option value="qnap" ${src.nas_brand === "qnap" ? "selected" : ""}>威联通 QNAP</option>
            <option value="xiaomi" ${src.nas_brand === "xiaomi" ? "selected" : ""}>小米 NAS</option>
            <option value="local" ${src.nas_brand === "local" ? "selected" : ""}>本地卷</option>
            <option value="generic" ${!src.nas_brand || src.nas_brand === "generic" ? "selected" : ""}>通用设备</option>
          </select>
        </div>
      </div>

      <div class="form-grid">
        <div class="form-row">
          <label>连接协议</label>
          <select id="nd-proto">
            <option value="smb" ${proto === "smb" ? "selected" : ""}>SMB 共享 (局域网推荐)</option>
            <option value="webdav" ${proto === "webdav" ? "selected" : ""}>WebDAV</option>
            <option value="local" ${proto === "local" ? "selected" : ""}>本地挂载目录 (fnOS 容器卷)</option>
          </select>
        </div>
        <div class="form-row">
          <label>AI 访问权限</label>
          <select id="nd-ai">
            <option value="full" ${(src.ai_access || "full") === "full" ? "selected" : ""}>全权限（读写移动删除）</option>
            <option value="safe_trash" ${src.ai_access === "safe_trash" ? "selected" : ""}>安全回收站（删除进回收站）</option>
            <option value="read_only" ${src.ai_access === "read_only" ? "selected" : ""}>仅只读</option>
            <option value="disabled" ${src.ai_access === "disabled" ? "selected" : ""}>禁止 AI 访问</option>
          </select>
        </div>
      </div>

      <div class="form-grid" id="nd-net-row">
        <div class="form-row">
          <label>主机 IP / 域名</label>
          <input id="nd-host" value="${esc(src.host || "")}" placeholder="例如：192.168.1.50" />
        </div>
        <div class="form-row">
          <label>端口（0 使用默认：SMB 445 / WebDAV 80/443/5005）</label>
          <input id="nd-port" type="number" min="0" max="65535" value="${esc(src.port ?? 0)}" />
        </div>
      </div>

      <div class="form-row">
        <label id="nd-share-label">共享名或路径</label>
        <div style="display:flex;gap:8px;align-items:center;">
          <input id="nd-share" style="flex:1;" value="${esc(src.share_or_path || "")}" placeholder="SMB 可留空（自动枚举整台设备共享目录）；本地卷填 /mnt/fnos/vol1" />
          <button type="button" class="btn btn-sm" id="nd-probe-shares-btn">🔍 探测共享</button>
        </div>
        <div id="nd-shares-list" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;"></div>
      </div>

      <div id="nd-auth-section">
        <div class="form-grid">
          <div class="form-row">
            <label>用户名（可选）</label>
            <input id="nd-user" value="${esc(src.username || "")}" autocomplete="off" />
          </div>
          <div class="form-row">
            <label>${isEdit && src.has_password ? "密码（留空保留原密码）" : "密码（可选）"}</label>
            <input id="nd-pass" type="password" autocomplete="new-password" placeholder="${isEdit && src.has_password ? "••••••••" : ""}" />
          </div>
        </div>
      </div>

      <div id="nd-webdav-opts" style="display:flex;gap:16px;margin-bottom:12px;">
        <label class="form-check"><input type="checkbox" id="nd-https" ${src.use_https ? "checked" : ""} /> 使用 HTTPS</label>
        <label class="form-check"><input type="checkbox" id="nd-ssl" ${src.verify_ssl ? "checked" : ""} /> 校验证书</label>
      </div>

      <div class="form-row">
        <label>备注</label>
        <input id="nd-notes" value="${esc(src.notes || "")}" placeholder="可选备注信息" />
      </div>

      <div id="nd-test-result" class="muted" style="font-size:12px;margin-bottom:10px;"></div>

      <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;">
        <button type="button" class="btn" id="nd-test-btn">🔌 测试连接</button>
        <button type="submit" class="btn btn-primary">${isEdit ? "保存修改" : "添加设备"}</button>
      </div>
    </form>
  `
  );

  const syncVisibility = () => {
    const p = body.querySelector("#nd-proto").value;
    body.querySelector("#nd-net-row").style.display = p === "local" ? "none" : "grid";
    body.querySelector("#nd-auth-section").style.display = p === "local" ? "none" : "block";
    body.querySelector("#nd-webdav-opts").style.display = p === "webdav" ? "flex" : "none";
    body.querySelector("#nd-probe-shares-btn").style.display = p === "smb" ? "inline-flex" : "none";
    body.querySelector("#nd-shares-list").style.display = p === "smb" ? "flex" : "none";
    const shareInput = body.querySelector("#nd-share");
    shareInput.required = p === "local";
    const lbl = body.querySelector("#nd-share-label");
    if (p === "local") {
      lbl.textContent = "容器/本地绝对路径（如 /mnt/fnos/vol1）";
      shareInput.placeholder = "/mnt/fnos/vol1";
    } else if (p === "smb") {
      lbl.textContent = "SMB 共享名称（可留空，留空自动列出整台 NAS 的所有共享目录；小米 NAS 可直接留空）";
      shareInput.placeholder = "可留空，或点右侧「探测共享」选择具体共享目录";
    } else {
      lbl.textContent = "WebDAV 根路径（通常留空或 /dav）";
      shareInput.placeholder = "通常留空或填 /dav";
    }
  };
  body.querySelector("#nd-proto").addEventListener("change", syncVisibility);
  syncVisibility();

  const collectPayload = () => ({
    name: body.querySelector("#nd-name").value.trim(),
    nas_brand: body.querySelector("#nd-brand").value,
    protocol: body.querySelector("#nd-proto").value,
    ai_access: body.querySelector("#nd-ai").value,
    host: body.querySelector("#nd-host").value.trim(),
    port: Number(body.querySelector("#nd-port").value || 0),
    share_or_path: body.querySelector("#nd-share").value.trim(),
    username: body.querySelector("#nd-user").value.trim(),
    password: body.querySelector("#nd-pass").value,
    use_https: body.querySelector("#nd-https").checked,
    verify_ssl: body.querySelector("#nd-ssl").checked,
    notes: body.querySelector("#nd-notes").value.trim(),
  });

  body.querySelector("#nd-probe-shares-btn").addEventListener("click", async () => {
    const listBox = body.querySelector("#nd-shares-list");
    const hostVal = body.querySelector("#nd-host").value.trim();
    if (!hostVal) {
      toast("请先填写主机 IP / 域名", "err");
      return;
    }
    listBox.innerHTML = `<span class="muted" style="font-size:12px;">正在探测共享目录...</span>`;
    try {
      const payload = collectPayload();
      if (isEdit) payload.node_id = node.id;
      const res = await api("/api/nodes/smb-shares", { method: "POST", body: payload });
      const shares = res.shares || [];
      if (shares.length === 0) {
        listBox.innerHTML = `<span class="muted" style="font-size:12px;">未发现可见共享目录（也可保持留空直接添加）</span>`;
        return;
      }
      listBox.innerHTML = `<span class="muted" style="font-size:12px;">点击选择（或留空挂载全部）：</span>` +
        `<button type="button" class="btn btn-xs" data-pick-share="">全部共享(留空)</button>` +
        shares.map((s) => `<button type="button" class="btn btn-xs btn-primary" data-pick-share="${esc(s.name)}">${esc(s.name)}</button>`).join("");
      listBox.querySelectorAll("[data-pick-share]").forEach((b) => {
        b.addEventListener("click", () => {
          body.querySelector("#nd-share").value = b.dataset.pickShare;
        });
      });
    } catch (err) {
      listBox.innerHTML = `<span class="error-text">${esc(err.message)}</span>`;
    }
  });

  body.querySelector("#nd-test-btn").addEventListener("click", async () => {
    const out = body.querySelector("#nd-test-result");
    out.textContent = "正在测试连接...";
    try {
      const payload = collectPayload();
      if (isEdit) payload.node_id = node.id;
      const res = await api("/api/nodes/test", { method: "POST", body: payload });
      if (res.status === "online") {
        out.innerHTML = `<span style="color:var(--green);">✓ 连接成功！延迟 ${res.latency_ms ?? "-"} ms</span>`;
      } else {
        out.innerHTML = `<span class="error-text">✗ 连接失败 (${esc(res.status)}): ${esc(res.error)}</span>`;
      }
    } catch (err) {
      out.innerHTML = `<span class="error-text">✗ 测试报错: ${esc(err.message)}</span>`;
    }
  });

  body.querySelector("#node-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = collectPayload();
    if (isEdit && !payload.password) delete payload.password;
    try {
      if (isEdit) {
        await api(`/api/nodes/${encodeURIComponent(node.id)}`, { method: "PUT", body: payload });
        toast("设备已更新", "ok");
      } else {
        await api("/api/nodes", { method: "POST", body: payload });
        toast("设备已添加", "ok");
      }
      closeModal();
      onSaved();
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function openMountCommandsModal(nodeId) {
  try {
    const res = await api(`/api/nodes/${encodeURIComponent(nodeId)}/mount-commands`);
    const cmds = res.commands || {};
    const rows = Object.entries(cmds)
      .map(
        ([k, v]) => `
      <div class="form-row">
        <label>${esc(k.toUpperCase())}</label>
        <div style="display:flex;gap:8px;">
          <input class="mono" style="flex:1;" readonly value="${esc(v)}" />
          <button class="btn btn-sm" data-copy-cmd="${esc(v)}">复制</button>
        </div>
      </div>`
      )
      .join("");
    const body = openModal(`快捷挂载命令 · ${res.node.name}`, rows);
    body.querySelectorAll("[data-copy-cmd]").forEach((btn) => {
      btn.addEventListener("click", () => copyText(btn.dataset.copyCmd));
    });
  } catch (err) {
    toast(err.message, "err");
  }
}

export async function renderNodes(container, ctx) {
  const [nodesRes, devMapRes] = await Promise.all([
    api("/api/nodes"),
    api("/api/nodes/device-map").catch(() => ({ devices: {} })),
  ]);
  const nodes = nodesRes.nodes || [];
  const devEntries = Object.entries(devMapRes?.devices || {});
  const nodeMap = new Map(nodes.map((n) => [n.id, n]));
  const reload = () => renderNodes(container, ctx);

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">设备管理、局域网发现与快捷挂载</h1>
        <div class="muted" style="font-size:12px;">管理飞牛 fnOS 本地卷以及局域网内的群晖、TrueNAS、威联通 SMB / WebDAV 设备</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-primary" id="nodes-add-btn">+ 手动添加设备</button>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px;">
      <div class="card-title">已配置的存储节点 (${nodes.length})</div>
      ${
        nodes.length === 0
          ? `<div class="muted" style="padding:20px;text-align:center;">暂无已配置的节点，点击右上角添加或使用下方局域网扫描。</div>`
          : `<div class="table-wrap"><table>
              <thead><tr><th>名称</th><th>类型 / 协议</th><th>地址 / 路径</th><th>AI 权限</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                ${nodes
                  .map(
                    (n) => `<tr>
                      <td><strong>${esc(n.name)}</strong></td>
                      <td>${esc(brandLabel(n.nas_brand))} · ${esc(protocolLabel(n.protocol))}</td>
                      <td class="mono" style="font-size:12px;">${
                        n.protocol === "local"
                          ? esc(n.share_or_path)
                          : `${esc(n.host)}${n.port ? `:${n.port}` : ""}${n.share_or_path ? ` / ${esc(n.share_or_path)}` : " (全部共享)"}`
                      }</td>
                      <td><span class="badge badge-blue">${esc(aiAccessLabel(n.ai_access))}</span></td>
                      <td>${statusBadge(n.status)}</td>
                      <td style="white-space:nowrap;">
                        <button class="btn btn-xs" data-mount="${esc(n.id)}">挂载命令</button>
                        <button class="btn btn-xs" data-edit="${esc(n.id)}">编辑</button>
                        <button class="btn btn-xs btn-danger" data-del="${esc(n.id)}" data-name="${esc(n.name)}">删除</button>
                      </td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>

        <div class="card" style="margin-bottom:16px;">
      <div class="card-title" style="display:flex;justify-content:space-between;align-items:center;">
        <span>局域网动态设备 IP 映射 (${devEntries.length})</span>
        <span class="muted" style="font-size:12px;font-weight:400;">iPad 自动上报 + 支持手工修改（MacBook SSH 实时读取此表）</span>
      </div>
      ${
        devEntries.length === 0
          ? `<div class="muted" style="padding:16px;text-align:center;">暂无动态设备映射记录。</div>`
          : `<div class="table-wrap"><table>
              <thead><tr><th>设备</th><th>IP 地址（可修改）</th><th>SSH 端口</th><th>快捷服务</th><th>最后更新</th><th>操作</th></tr></thead>
              <tbody>
                ${devEntries
                  .map(([k, info]) => {
                    const svcs = Object.entries(info.services || {})
                      .map(([sk, su]) => `<a href="${esc(su)}" target="_blank" rel="noopener" class="badge badge-blue" style="text-decoration:none;margin-right:4px;">${esc(sk)}</a>`)
                      .join("");
                    return `<tr>
                      <td><strong>${esc(k)}</strong><div class="muted" style="font-size:11px;">${esc(info.hostname || "")}</div></td>
                      <td><input type="text" class="mono" data-dev-ip="${esc(k)}" value="${esc(info.ip || "")}" style="width:140px;padding:4px 8px;font-size:12px;" /></td>
                      <td><input type="number" class="mono" data-dev-port="${esc(k)}" value="${esc(info.port || 22)}" style="width:72px;padding:4px 8px;font-size:12px;" /></td>
                      <td>${svcs || `<span class="muted">-</span>`}</td>
                      <td class="mono muted" style="font-size:12px;">${esc(info.updated_at || "-")}</td>
                      <td><button class="btn btn-xs btn-primary" data-dev-save="${esc(k)}" data-dev-host="${esc(info.hostname || k)}">保存 IP</button></td>
                    </tr>`;
                  })
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>

<div class="card">
      <div class="card-title">
        <span>局域网 NAS 一键扫描发现</span>
        <div style="display:flex;gap:8px;align-items:center;">
          <input id="scan-subnet-input" placeholder="网段前缀（留空自动如 192.168.1）" style="width:210px;" />
          <button class="btn btn-sm btn-primary" id="btn-lan-scan">📡 开始扫描</button>
        </div>
      </div>
      <div id="scan-results-area" class="muted">点击「开始扫描」自动探测局域网内开放 SMB (445)、飞牛 (5666)、群晖 (5000/5001)、WebDAV (5005/5006) 的设备。</div>
    </div>
  `;

  container.querySelector("#nodes-add-btn").addEventListener("click", () => openNodeModal(null, reload));

  container.querySelectorAll("[data-mount]").forEach((btn) => {
    btn.addEventListener("click", () => openMountCommandsModal(btn.dataset.mount));
  });
  container.querySelectorAll("[data-edit]").forEach((btn) => {
    btn.addEventListener("click", () => openNodeModal(nodeMap.get(btn.dataset.edit), reload));
  });
  container.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm(`确定删除设备「${btn.dataset.name}」？（不会删除设备上的实际文件）`)) return;
      try {
        await api(`/api/nodes/${encodeURIComponent(btn.dataset.del)}`, { method: "DELETE" });
        toast("设备已移除", "ok");
        reload();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  const runScan = async () => {
    const area = container.querySelector("#scan-results-area");
    const btn = container.querySelector("#btn-lan-scan");
    const subnet_prefix = container.querySelector("#scan-subnet-input").value.trim() || null;
    btn.disabled = true;
    btn.textContent = "扫描中...";
    area.innerHTML = `<div class="muted">正在并发探测局域网设备（约 2-4 秒）...</div>`;
    try {
      const res = await api("/api/discovery/scan", { method: "POST", body: { subnet_prefix } });
      const devs = res.devices || [];
      if (devs.length === 0) {
        area.innerHTML = `<div class="muted">网段 ${esc(res.subnet)} 未发现开放常见 NAS 端口的设备。</div>`;
      } else {
        area.innerHTML = `
          <div class="muted" style="font-size:12px;margin-bottom:8px;">网段 ${esc(res.subnet)} 共发现 ${devs.length} 台活跃设备：</div>
          <div class="table-wrap"><table>
            <thead><tr><th>IP 地址</th><th>主机名</th><th>识别特征</th><th>开放端口</th><th>操作</th></tr></thead>
            <tbody>
              ${devs
                .map(
                  (d) => `<tr>
                    <td class="mono"><strong>${esc(d.ip)}</strong></td>
                    <td>${esc(d.hostname || "-")}</td>
                    <td>${(d.hints || []).map((h) => `<span class="badge badge-blue">${esc(h)}</span>`).join(" ")}</td>
                    <td class="mono" style="font-size:12px;">${esc((d.open_ports || []).join(", "))}</td>
                    <td>
                      ${
                        d.has_smb
                          ? `<button class="btn btn-xs btn-primary" data-add-smb="${esc(d.ip)}" data-brand="${esc(d.nas_brand)}" data-host="${esc(d.hostname || d.ip)}">+ 添加 SMB</button> `
                          : ""
                      }
                      ${
                        d.has_webdav
                          ? `<button class="btn btn-xs" data-add-dav="${esc(d.ip)}" data-brand="${esc(d.nas_brand)}" data-ports="${esc((d.open_ports || []).join(","))}">+ 添加 WebDAV</button>`
                          : ""
                      }
                    </td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table></div>
        `;
        area.querySelectorAll("[data-add-smb]").forEach((b) => {
          b.addEventListener("click", () => {
            openNodeModal(null, reload, {
              name: `${b.dataset.host} (SMB)`,
              nas_brand: b.dataset.brand,
              protocol: "smb",
              host: b.dataset.addSmb,
              port: 445,
            });
          });
        });
        area.querySelectorAll("[data-add-dav]").forEach((b) => {
          const ports = (b.dataset.ports || "").split(",").map(Number);
          const useHttps = ports.includes(5006);
          const port = useHttps ? 5006 : ports.includes(5005) ? 5005 : 80;
          b.addEventListener("click", () => {
            openNodeModal(null, reload, {
              name: `${b.dataset.addDav} (WebDAV)`,
              nas_brand: b.dataset.brand,
              protocol: "webdav",
              host: b.dataset.addDav,
              port,
              use_https: useHttps,
            });
          });
        });
      }
    } catch (err) {
      area.innerHTML = `<div class="error-text">扫描失败: ${esc(err.message)}</div>`;
    } finally {
      btn.disabled = false;
      btn.textContent = "📡 开始扫描";
    }
  };

  container.querySelectorAll("[data-dev-save]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const key = btn.dataset.devSave;
      const hostname = btn.dataset.devHost || key;
      const ipInput = container.querySelector(`[data-dev-ip="${key}"]`);
      const portInput = container.querySelector(`[data-dev-port="${key}"]`);
      const ip = (ipInput?.value || "").trim();
      const port = Number(portInput?.value || 22);
      if (!ip) {
        toast("请输入有效的 IP 地址", "error");
        return;
      }
      btn.disabled = true;
      btn.textContent = "保存中...";
      try {
        await api(`/api/nodes/device-map/${encodeURIComponent(key)}`, {
          method: "PUT",
          body: { ip, port, hostname },
        });
        toast(`已更新 ${key} IP 为 ${ip}`, "success");
        reload();
      } catch (err) {
        toast(`保存失败: ${err.message}`, "error");
        btn.disabled = false;
        btn.textContent = "保存 IP";
      }
    });
  });

  container.querySelector("#btn-lan-scan").addEventListener("click", runScan);
  if (ctx.params?.autoScan) {
    ctx.params.autoScan = false;
    runScan();
  }
}

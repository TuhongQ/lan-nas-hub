import { api, uploadWithProgress } from "/static/js/api.js";
import { closeModal, esc, fileIcon, formatBytes, formatTime, openModal, toast } from "/static/js/utils.js";

const fileState = {
  nodeId: "",
  path: "",
  viewMode: "list", // list | grid
  filterText: "",
  searchMode: false,
  searchQuery: "",
};

function isImage(ext) {
  return [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp"].includes((ext || "").toLowerCase());
}
function isVideo(ext) {
  return [".mp4", ".webm", ".mov", ".m4v", ".mkv"].includes((ext || "").toLowerCase());
}
function isAudio(ext) {
  return [".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac"].includes((ext || "").toLowerCase());
}
function isText(ext) {
  return [
    ".txt", ".md", ".json", ".yml", ".yaml", ".xml", ".csv", ".log", ".ini",
    ".conf", ".py", ".js", ".ts", ".html", ".css", ".sh", ".env", ".toml",
  ].includes((ext || "").toLowerCase());
}

async function openPreviewModal(nodeId, item, onReload) {
  const url = `/api/files/${encodeURIComponent(nodeId)}/download?path=${encodeURIComponent(item.path)}&inline=1`;
  const dlUrl = `/api/files/${encodeURIComponent(nodeId)}/download?path=${encodeURIComponent(item.path)}`;

  if (isImage(item.ext)) {
    openModal(
      item.name,
      `<div style="text-align:center;">
        <img src="${url}" style="max-width:100%;max-height:70vh;border-radius:8px;" />
        <div style="margin-top:12px;"><a class="btn btn-primary btn-sm" href="${dlUrl}">下载原图</a></div>
      </div>`,
      { wide: true }
    );
    return;
  }
  if (isVideo(item.ext)) {
    openModal(
      item.name,
      `<video controls autoplay style="width:100%;max-height:70vh;border-radius:8px;background:#000;" src="${url}"></video>`,
      { wide: true }
    );
    return;
  }
  if (isAudio(item.ext)) {
    openModal(
      item.name,
      `<div style="padding:20px 0;"><audio controls autoplay style="width:100%;" src="${url}"></audio></div>`
    );
    return;
  }
  if ((item.ext || "").toLowerCase() === ".pdf") {
    openModal(
      item.name,
      `<iframe src="${url}" style="width:100%;height:72vh;border:none;border-radius:8px;"></iframe>`,
      { wide: true }
    );
    return;
  }
  if (isText(item.ext) || item.size < 256 * 1024) {
    try {
      const data = await api(`/api/files/${encodeURIComponent(nodeId)}/preview-text?path=${encodeURIComponent(item.path)}`);
      const body = openModal(
        `${item.name} (${formatBytes(data.size)}${data.truncated ? " · 已截断前 512KB" : ""})`,
        `
        <textarea id="preview-editor" class="mono" style="width:100%;height:55vh;resize:vertical;">${esc(data.content)}</textarea>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px;">
          <a class="btn btn-sm" href="${dlUrl}">⬇ 下载文件</a>
          ${
            data.truncated
              ? `<span class="muted" style="font-size:12px;">文件过大，仅支持只读预览</span>`
              : `<button class="btn btn-sm btn-primary" id="save-text-btn">💾 保存修改</button>`
          }
        </div>
        `,
        { wide: true }
      );
      body.querySelector("#save-text-btn")?.addEventListener("click", async () => {
        try {
          const content = body.querySelector("#preview-editor").value;
          await api(`/api/files/${encodeURIComponent(nodeId)}/write-text`, {
            method: "POST",
            body: { path: item.path, content, append: false },
          });
          toast("文件已保存", "ok");
          closeModal();
          onReload();
        } catch (err) {
          toast(err.message, "err");
        }
      });
      return;
    } catch (err) {
      toast(err.message, "err");
    }
  }
  openModal(
    item.name,
    `<p>该文件类型暂不支持在线预览（大小：${formatBytes(item.size)}）。</p>
     <a class="btn btn-primary" href="${dlUrl}">⬇ 直接下载</a>`
  );
}

function openTransferModal(nodes, srcNodeId, item, onReload) {
  const defaultDstPath = item.path;
  const body = openModal(
    `复制 / 移动：${item.name}`,
    `
    <form id="transfer-form">
      <div class="form-row">
        <label>操作类型</label>
        <select id="tf-op">
          <option value="copy">复制 (Copy)</option>
          <option value="move">移动 (Move)</option>
        </select>
      </div>
      <div class="form-row">
        <label>目标存储节点（支持跨设备传输）</label>
        <select id="tf-dst-node">
          ${nodes.map((n) => `<option value="${esc(n.id)}" ${n.id === srcNodeId ? "selected" : ""}>${esc(n.name)}</option>`).join("")}
        </select>
      </div>
      <div class="form-row">
        <label>目标完整相对路径（含文件名）</label>
        <input id="tf-dst-path" value="${esc(defaultDstPath)}" required />
      </div>
      <div style="display:flex;justify-content:flex-end;gap:8px;">
        <button type="submit" class="btn btn-primary">确认执行</button>
      </div>
    </form>
  `
  );
  body.querySelector("#transfer-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = e.currentTarget.querySelector("button[type=submit]");
    btn.disabled = true;
    btn.textContent = "传输中...";
    try {
      await api("/api/files/transfer", {
        method: "POST",
        body: {
          source_node_id: srcNodeId,
          source_path: item.path,
          target_node_id: body.querySelector("#tf-dst-node").value,
          target_path: body.querySelector("#tf-dst-path").value.trim(),
          operation: body.querySelector("#tf-op").value,
        },
      });
      toast("传输完成", "ok");
      closeModal();
      onReload();
    } catch (err) {
      toast(err.message, "err");
      btn.disabled = false;
      btn.textContent = "确认执行";
    }
  });
}

async function openSpaceAnalyzerModal(nodeId, relPath, onJump) {
  const body = openModal("空间占用与大文件分析", `<div class="muted">正在扫描目录，请稍候...</div>`, { wide: true });
  try {
    const data = await api(`/api/files/${encodeURIComponent(nodeId)}/analyze?path=${encodeURIComponent(relPath)}&top_n=50`);
    const total = data.total_bytes || 1;
    const catsHtml = (data.categories || [])
      .map((c) => {
        const pct = Math.max(1, Math.round((c.bytes / total) * 100));
        return `
        <div style="margin-bottom:8px;">
          <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:3px;">
            <span><strong>${esc(c.category)}</strong> (${c.count} 个文件)</span>
            <span>${formatBytes(c.bytes)} (${pct}%)</span>
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
        </div>`;
      })
      .join("");

    const filesHtml = (data.largest_files || [])
      .map(
        (f) => `<tr>
          <td class="mono" style="max-width:340px;word-break:break-all;">${esc(f.path)}</td>
          <td style="white-space:nowrap;"><strong>${formatBytes(f.size)}</strong></td>
          <td><button class="btn btn-xs" data-jump="${esc(f.path)}">定位</button></td>
        </tr>`
      )
      .join("");

    body.innerHTML = `
      <div class="stats-row" style="margin-bottom:14px;">
        <div class="stat-card"><div class="stat-label">扫描文件总数</div><div class="stat-value">${data.total_files}</div></div>
        <div class="stat-card"><div class="stat-label">扫描目录数</div><div class="stat-value">${data.total_dirs}</div></div>
        <div class="stat-card"><div class="stat-label">累计占用空间</div><div class="stat-value">${formatBytes(data.total_bytes)}</div></div>
      </div>
      ${data.truncated ? `<div class="badge badge-amber" style="margin-bottom:10px;">目录较大，已按扫描超时限制截断</div>` : ""}
      <h4 style="margin:8px 0;">按文件类型分布</h4>
      <div class="card" style="margin-bottom:14px;">${catsHtml || `<span class="muted">空目录</span>`}</div>
      <h4 style="margin:8px 0;">Top ${data.largest_files.length} 最大文件</h4>
      <div class="table-wrap" style="max-height:300px;overflow-y:auto;">
        <table><thead><tr><th>文件路径</th><th>大小</th><th>操作</th></tr></thead><tbody>${filesHtml}</tbody></table>
      </div>
    `;
    body.querySelectorAll("[data-jump]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = btn.dataset.jump;
        const parent = p.includes("/") ? p.split("/").slice(0, -1).join("/") : "";
        closeModal();
        onJump(parent);
      });
    });
  } catch (err) {
    body.innerHTML = `<p class="error-text">分析失败: ${esc(err.message)}</p>`;
  }
}

async function openDuplicatesModal(nodeId, relPath, onReload) {
  const body = openModal("重复文件查重 (SHA-256)", `<div class="muted">正在比对文件大小与哈希值，请稍候...</div>`, { wide: true });
  try {
    const data = await api(`/api/files/${encodeURIComponent(nodeId)}/duplicates?path=${encodeURIComponent(relPath)}&min_size_kb=10&max_groups=50`);
    if (!data.groups || data.groups.length === 0) {
      body.innerHTML = `<div class="muted" style="padding:20px;text-align:center;">未发现重复文件（阈值 ≥ 10 KB）</div>`;
      return;
    }
    body.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <span>共发现 <strong>${data.group_count}</strong> 组重复文件，可释放空间：<strong style="color:var(--green);">${formatBytes(data.reclaimable_bytes)}</strong></span>
      </div>
      <div style="display:flex;flex-direction:column;gap:10px;max-height:60vh;overflow-y:auto;">
        ${data.groups
          .map(
            (g) => `
          <div class="card" style="padding:12px;">
            <div style="font-size:12px;margin-bottom:6px;">
              <strong>单文件 ${formatBytes(g.size)}</strong> · ${g.count} 份 · 可省 ${formatBytes(g.reclaimable_bytes)}
              <span class="muted mono">(${esc(g.sha256.slice(0, 12))})</span>
            </div>
            ${g.files
              .map(
                (fp, idx) => `
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:4px 0;border-top:1px solid var(--border);">
                <span class="mono" style="font-size:12px;word-break:break-all;">${esc(fp)}</span>
                ${
                  idx === 0
                    ? `<span class="badge badge-green">建议保留</span>`
                    : `<button class="btn btn-xs btn-danger" data-del-dup="${esc(fp)}">移入回收站</button>`
                }
              </div>`
              )
              .join("")}
          </div>`
          )
          .join("")}
      </div>
    `;
    body.querySelectorAll("[data-del-dup]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const targetPath = btn.dataset.delDup;
        btn.disabled = true;
        try {
          await api(`/api/files/${encodeURIComponent(nodeId)}/delete`, {
            method: "POST",
            body: { path: targetPath, use_trash: true },
          });
          btn.textContent = "已移入回收站";
          toast(`已移入回收站: ${targetPath}`, "ok");
          onReload();
        } catch (err) {
          toast(err.message, "err");
          btn.disabled = false;
        }
      });
    });
  } catch (err) {
    body.innerHTML = `<p class="error-text">查重失败: ${esc(err.message)}</p>`;
  }
}

export async function renderFiles(container, ctx) {
  const nodesRes = await api("/api/nodes");
  const nodes = nodesRes.nodes || [];

  if (ctx.params?.nodeId) {
    fileState.nodeId = ctx.params.nodeId;
    fileState.path = ctx.params.path || "";
    fileState.searchMode = false;
    ctx.params.nodeId = null;
  }
  if (ctx.params?.searchQuery !== undefined) {
    fileState.searchMode = true;
    fileState.searchQuery = ctx.params.searchQuery;
    ctx.params.searchQuery = undefined;
  }

  if (nodes.length === 0) {
    container.innerHTML = `
      <div class="card" style="text-align:center;padding:40px;">
        <h3>还没有可用的存储节点</h3>
        <p class="muted">请先前往「设备与发现」添加飞牛 fnOS 卷、SMB 共享或 WebDAV 存储。</p>
        <button class="btn btn-primary" id="files-go-nodes">前往添加存储设备</button>
      </div>`;
    container.querySelector("#files-go-nodes").addEventListener("click", () => ctx.navigate("nodes"));
    return;
  }

  if (!fileState.nodeId || !nodes.some((n) => n.id === fileState.nodeId)) {
    fileState.nodeId = nodes[0].id;
    fileState.path = "";
  }

  const reload = () => renderFiles(container, ctx);

  let items = [];
  let loadError = "";
  try {
    if (fileState.searchMode) {
      const res = await api(`/api/files/search?q=${encodeURIComponent(fileState.searchQuery)}&max_results=150`);
      items = res.results || [];
    } else {
      const res = await api(`/api/files/${encodeURIComponent(fileState.nodeId)}/list?path=${encodeURIComponent(fileState.path)}`);
      items = res.items || [];
    }
  } catch (err) {
    loadError = err.message;
  }

  const filtered = fileState.filterText
    ? items.filter((i) => i.name.toLowerCase().includes(fileState.filterText.toLowerCase()))
    : items;

  const segments = fileState.path ? fileState.path.split("/").filter(Boolean) : [];
  const breadcrumbsHtml = [
    `<button class="crumb-btn" data-crumb="">根目录</button>`,
    ...segments.map((seg, idx) => {
      const p = segments.slice(0, idx + 1).join("/");
      return `<span class="muted">/</span><button class="crumb-btn" data-crumb="${esc(p)}">${esc(seg)}</button>`;
    }),
  ].join("");

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">${fileState.searchMode ? `跨设备搜索：${esc(fileState.searchQuery || "全部")}` : "统一文件管理"}</h1>
      </div>
      <div class="page-actions">
        ${
          fileState.searchMode
            ? `<button class="btn" id="btn-exit-search">← 返回目录浏览</button>`
            : `
              <button class="btn btn-sm" id="btn-analyze">📊 空间分析</button>
              <button class="btn btn-sm" id="btn-duplicates">🧬 查重清理</button>
              <button class="btn btn-sm" id="btn-mkdir">📁 新建文件夹</button>
              <label class="btn btn-sm btn-primary" style="cursor:pointer;">
                ⬆ 上传文件
                <input id="file-upload-input" type="file" multiple style="display:none;" />
              </label>
            `
        }
      </div>
    </div>

    <div class="card dropzone" id="file-dropzone">
      <button id="publish-picked" class="btn btn-sm" hidden>发布所选视频</button><div class="file-toolbar">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <select id="files-node-select">
            ${nodes.map((n) => `<option value="${esc(n.id)}" ${n.id === fileState.nodeId ? "selected" : ""}>${esc(n.name)}</option>`).join("")}
          </select>
          ${fileState.searchMode ? "" : `<div class="breadcrumbs">${breadcrumbsHtml}</div>`}
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <input id="files-filter-input" type="search" placeholder="筛选当前列表..." value="${esc(fileState.filterText)}" style="width:160px;" />
          <button class="btn btn-sm" id="btn-view-toggle">${fileState.viewMode === "list" ? "⊞ 网格" : "☰ 列表"}</button>
          <button class="btn btn-sm" id="btn-refresh-dir">⟳</button>
        </div>
      </div>

      <div id="upload-progress-wrap" class="hidden" style="margin-bottom:12px;">
        <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;">
          <span>正在上传文件...</span>
          <span id="upload-pct-text">0%</span>
        </div>
        <div class="progress-track"><div class="progress-fill" id="upload-pct-bar" style="width:0%"></div></div>
      </div>

      ${
        loadError
          ? `<div class="error-text" style="padding:20px;">读取目录失败：${esc(loadError)}</div>`
          : filtered.length === 0
          ? `<div class="muted" style="padding:36px;text-align:center;">
              ${fileState.searchMode ? "没有找到匹配的文件" : "空文件夹（可直接把文件拖到这里上传）"}
            </div>`
          : fileState.viewMode === "grid"
          ? `<div class="file-grid">
              ${filtered
                .map(
                  (it) => `
                <div class="file-tile" data-open-item="${esc(it.path)}" data-node="${esc(it.node_id || fileState.nodeId)}" data-dir="${it.is_dir ? "1" : "0"}">
                  <div class="file-tile-icon">${fileIcon(it)}</div>
                  <div class="file-tile-name" title="${esc(it.name)}">${esc(it.name)}</div>
                  <div class="file-tile-meta">${it.is_dir ? "文件夹" : formatBytes(it.size)}</div>
                </div>`
                )
                .join("")}
            </div>`
          : `<div class="table-wrap"><table>
              <thead>
                <tr>
                  <th>名称</th>
                  ${fileState.searchMode ? "<th>设备 / 路径</th>" : ""}
                  <th>大小</th>
                  <th>修改时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                ${filtered
                  .map((it) => {
                    const nid = it.node_id || fileState.nodeId;
                    return `<tr>
                      <td>
                        <button class="crumb-btn" style="font-weight:500;color:var(--text);" data-open-item="${esc(it.path)}" data-node="${esc(nid)}" data-dir="${it.is_dir ? "1" : "0"}">
                          ${fileIcon(it)} ${esc(it.name)}
                        </button>
                      </td>
                      ${fileState.searchMode ? `<td class="muted mono" style="font-size:12px;">${esc(it.node_name || "")}: /${esc(it.path)}</td>` : ""}
                      <td>${it.is_dir ? "-" : formatBytes(it.size)}</td>
                      <td class="muted">${formatTime(it.mtime)}</td>
                      <td style="white-space:nowrap;">
                        ${
                          it.is_dir
                            ? ""
                            : `<a class="btn btn-xs" href="/api/files/${encodeURIComponent(nid)}/download?path=${encodeURIComponent(it.path)}">下载</a> `
                        }
                        ${!it.is_dir && /[.](mp4|mov|m4v|avi|webm|mkv)$/i.test(it.name) ? `<label><input type="checkbox" data-video="${esc(it.path)}" data-node="${esc(nid)}"> 发布</label> ` : ""}
                        <button class="btn btn-xs" data-rename="${esc(it.path)}" data-name="${esc(it.name)}" data-node="${esc(nid)}">重命名</button>
                        <button class="btn btn-xs" data-transfer="${esc(it.path)}" data-node="${esc(nid)}">复制/移动</button>
                        <button class="btn btn-xs btn-danger" data-delete="${esc(it.path)}" data-name="${esc(it.name)}" data-node="${esc(nid)}">删除</button>
                      </td>
                    </tr>`;
                  })
                  .join("")}
              </tbody>
            </table></div>`
      }
    </div>
  `;

  const pick=container.querySelector('#publish-picked');
  const chosen=()=>Array.from(container.querySelectorAll('[data-video]:checked'));
  container.querySelectorAll('[data-video]').forEach(el=>el.onchange=()=>{
    pick.hidden=!chosen().length;
    pick.textContent='发布所选视频 ('+chosen().length+')';
  });
  pick.onclick=()=>ctx.navigate('publish',{files:chosen().map(el=>({path:el.dataset.video,node_id:el.dataset.node}))});
  const byPath = new Map(filtered.map((i) => [`${i.node_id || fileState.nodeId}::${i.path}`, i]));

  container.querySelector("#files-node-select").addEventListener("change", (e) => {
    fileState.nodeId = e.target.value;
    fileState.path = "";
    fileState.searchMode = false;
    reload();
  });

  container.querySelector("#btn-exit-search")?.addEventListener("click", () => {
    fileState.searchMode = false;
    reload();
  });

  container.querySelectorAll("[data-crumb]").forEach((btn) => {
    btn.addEventListener("click", () => {
      fileState.path = btn.dataset.crumb;
      reload();
    });
  });

  container.querySelector("#files-filter-input").addEventListener("input", (e) => {
    fileState.filterText = e.target.value;
    reload();
  });

  container.querySelector("#btn-view-toggle").addEventListener("click", () => {
    fileState.viewMode = fileState.viewMode === "list" ? "grid" : "list";
    reload();
  });

  container.querySelector("#btn-refresh-dir").addEventListener("click", reload);

  container.querySelector("#btn-analyze")?.addEventListener("click", () => {
    openSpaceAnalyzerModal(fileState.nodeId, fileState.path, (targetDir) => {
      fileState.path = targetDir;
      reload();
    });
  });

  container.querySelector("#btn-duplicates")?.addEventListener("click", () => {
    openDuplicatesModal(fileState.nodeId, fileState.path, reload);
  });

  container.querySelector("#btn-mkdir")?.addEventListener("click", async () => {
    const name = prompt("请输入新文件夹名称：");
    if (!name) return;
    const newPath = fileState.path ? `${fileState.path}/${name.trim()}` : name.trim();
    try {
      await api(`/api/files/${encodeURIComponent(fileState.nodeId)}/mkdir`, {
        method: "POST",
        body: { path: newPath },
      });
      toast("文件夹已创建", "ok");
      reload();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  const handleUpload = async (fileList) => {
    if (!fileList || fileList.length === 0) return;
    const fd = new FormData();
    fd.append("path", fileState.path);
    for (const f of fileList) fd.append("files", f);
    const wrap = container.querySelector("#upload-progress-wrap");
    const pctText = container.querySelector("#upload-pct-text");
    const pctBar = container.querySelector("#upload-pct-bar");
    wrap.classList.remove("hidden");
    try {
      await uploadWithProgress(`/api/files/${encodeURIComponent(fileState.nodeId)}/upload`, fd, (pct) => {
        pctText.textContent = `${pct}%`;
        pctBar.style.width = `${pct}%`;
      });
      toast(`已上传 ${fileList.length} 个文件`, "ok");
      reload();
    } catch (err) {
      toast(err.message, "err");
      wrap.classList.add("hidden");
    }
  };

  container.querySelector("#file-upload-input")?.addEventListener("change", (e) => handleUpload(e.target.files));

  const dz = container.querySelector("#file-dropzone");
  if (!fileState.searchMode) {
    dz.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.classList.add("dragover");
    });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      handleUpload(e.dataTransfer.files);
    });
  }

  container.querySelectorAll("[data-open-item]").forEach((el) => {
    el.addEventListener("click", () => {
      const nid = el.dataset.node;
      const p = el.dataset.openItem;
      if (el.dataset.dir === "1") {
        fileState.nodeId = nid;
        fileState.path = p;
        fileState.searchMode = false;
        reload();
      } else {
        const item = byPath.get(`${nid}::${p}`);
        if (item) openPreviewModal(nid, item, reload);
      }
    });
  });

  container.querySelectorAll("[data-rename]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const newName = prompt("重命名为：", btn.dataset.name);
      if (!newName || newName.trim() === btn.dataset.name) return;
      try {
        await api(`/api/files/${encodeURIComponent(btn.dataset.node)}/rename`, {
          method: "POST",
          body: { path: btn.dataset.rename, new_name: newName.trim() },
        });
        toast("重命名成功", "ok");
        reload();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  container.querySelectorAll("[data-transfer]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nid = btn.dataset.node;
      const item = byPath.get(`${nid}::${btn.dataset.transfer}`);
      if (item) openTransferModal(nodes, nid, item, reload);
    });
  });

  container.querySelectorAll("[data-delete]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm(`确定删除「${btn.dataset.name}」？`)) return;
      try {
        await api(`/api/files/${encodeURIComponent(btn.dataset.node)}/delete`, {
          method: "POST",
          body: { path: btn.dataset.delete, use_trash: true },
        });
        toast("已移入回收站（可在 AI / 安全中心还原）", "ok");
        reload();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });
}

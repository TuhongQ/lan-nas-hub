// Formatting, escaping, modal, and toast utilities

export function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function formatBytes(bytes) {
  if (bytes === null || bytes === undefined || Number.isNaN(Number(bytes))) return "-";
  const n = Number(bytes);
  if (n === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  const i = Math.min(Math.floor(Math.log(n) / Math.log(1024)), units.length - 1);
  const val = n / Math.pow(1024, i);
  return `${val.toFixed(i === 0 ? 0 : val >= 100 ? 1 : 2)} ${units[i]}`;
}

export function formatTime(isoOrTs) {
  if (!isoOrTs) return "-";
  const d = typeof isoOrTs === "number" ? new Date(isoOrTs * 1000) : new Date(isoOrTs);
  if (Number.isNaN(d.getTime())) return String(isoOrTs);
  return d.toLocaleString("zh-CN", { hour12: false });
}

export function brandLabel(brand) {
  const map = {
    fnos: "飞牛 fnOS",
    synology: "群晖 Synology",
    truenas: "TrueNAS",
    qnap: "威联通 QNAP",
    xiaomi: "小米 NAS",
    local: "本地目录",
    generic: "通用 NAS",
  };
  return map[brand] || brand || "NAS";
}

export function protocolLabel(proto) {
  const map = { local: "本地卷", smb: "SMB", webdav: "WebDAV" };
  return map[proto] || proto;
}

export function aiAccessLabel(level) {
  const map = {
    full: "全权限",
    safe_trash: "安全回收站",
    read_only: "仅只读",
    disabled: "禁止访问",
  };
  return map[level] || level;
}

export function statusBadge(status) {
  if (status === "online") return `<span class="badge badge-green">● 在线</span>`;
  if (status === "offline") return `<span class="badge badge-red">● 离线</span>`;
  if (status === "error") return `<span class="badge badge-amber">● 异常</span>`;
  return `<span class="badge">● 未知</span>`;
}

export function fileIcon(item) {
  if (item.is_dir) return "📁";
  const ext = (item.ext || "").toLowerCase();
  if ([".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v"].includes(ext)) return "🎬";
  if ([".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".heic"].includes(ext)) return "🖼️";
  if ([".mp3", ".flac", ".wav", ".aac", ".m4a", ".ogg"].includes(ext)) return "🎵";
  if ([".zip", ".rar", ".7z", ".tar", ".gz", ".xz"].includes(ext)) return "🗜️";
  if ([".pdf"].includes(ext)) return "📕";
  if ([".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"].includes(ext)) return "📄";
  if ([".py", ".js", ".ts", ".json", ".yml", ".yaml", ".md", ".txt", ".log", ".html", ".css", ".sh"].includes(ext)) return "📝";
  return "📃";
}

export function toast(message, type = "info") {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type === "ok" ? "ok" : type === "err" ? "err" : ""}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3600);
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("已复制到剪贴板", "ok");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    toast("已复制到剪贴板", "ok");
  }
}

export function openModal(title, htmlContent, { wide = false } = {}) {
  const backdrop = document.getElementById("modal-backdrop");
  const box = document.getElementById("modal-box");
  document.getElementById("modal-title").textContent = title;
  const body = document.getElementById("modal-body");
  body.innerHTML = htmlContent;
  box.classList.toggle("wide", Boolean(wide));
  backdrop.classList.remove("hidden");
  return body;
}

export function closeModal() {
  document.getElementById("modal-backdrop").classList.add("hidden");
  document.getElementById("modal-body").innerHTML = "";
}

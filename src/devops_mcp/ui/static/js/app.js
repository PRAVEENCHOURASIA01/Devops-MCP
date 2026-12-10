import { h, icon, clear } from "./dom.js";
import { api, errorCode } from "./api.js";
import { VIEWS, disconnected } from "./views.js";

const RECENT_KEY = "devops-mcp.recent-projects";
const THEME_KEY = "devops-mcp.theme";

const NAVIGATION = [
  { group: "Workspace", items: [
    { id: "overview", label: "Overview", icon: "dashboard" },
    { id: "tools", label: "Tools", icon: "wrench", count: (s) => s.tools.length },
    { id: "resources", label: "Resources", icon: "database", count: (s) => s.resources.length },
    { id: "prompts", label: "Prompts", icon: "message", count: (s) => s.prompts.length },
  ] },
  { group: "Inspect", items: [
    { id: "protocol", label: "Live protocol", icon: "activity" },
    { id: "security", label: "Security lab", icon: "shield" },
  ] },
  { group: "Learn", items: [
    { id: "connect", label: "Connect an AI", icon: "plug" },
    { id: "how", label: "How it works", icon: "book" },
  ] },
];

const ctx = {
  session: null,
  health: null,
  tests: null,
  results: new Map(),
  forms: new Map(),
  security: new Map(),
  activity: [],
  wire: { messages: [], last: 0, live: true },
  connectClient: null,
  poller: null,
  inflight: 0,
};

const elements = {
  sidebar: document.getElementById("sidebar"),
  topbar: document.getElementById("topbar"),
  view: document.getElementById("view"),
  overlay: document.getElementById("overlay-root"),
  toasts: document.getElementById("toasts"),
};

ctx.toast = (message, tone = "ok") => {
  const toast = h("div", { class: `toast ${tone}` }, icon(tone === "ok" ? "checkCircle" : "alert"), h("div", message));
  elements.toasts.append(toast);
  setTimeout(() => toast.remove(), tone === "ok" ? 2600 : 6000);
};

ctx.setPoller = (handle) => {
  ctx.poller = handle;
};

ctx.call = async (kind, target, args = {}) => {
  ctx.inflight += 1;
  drawTopbar();
  try {
    const response = await api.call(kind, target, args);
    const ok = !response.error && !(response.result && response.result.isError);
    const message = response.error || (response.result && response.result.isError ? ((response.result.content || [])[0] || {}).text : "");
    ctx.activity.push({ kind, target, ok, duration: response.duration_ms, at: new Date(), code: ok ? null : errorCode((message || "").replace(/^Error executing tool [\w-]+: /, "")) });
    return response;
  } catch (error) {
    ctx.toast(error.message, "err");
    await refreshSession();
    return null;
  } finally {
    ctx.inflight -= 1;
    drawTopbar();
  }
};

function resetProjectState() {
  ctx.health = null;
  ctx.tests = null;
  ctx.results.clear();
  ctx.forms.clear();
  ctx.security.clear();
  ctx.activity = [];
  ctx.wire.messages = [];
}

async function adoptSession(session, message) {
  resetProjectState();
  ctx.session = session;
  if (session.project && !session.project.is_sample) rememberProject(session.project.root);
  if (message) ctx.toast(message, "ok");
  if (location.hash !== "#/overview") location.hash = "#/overview";
  else render();
}

ctx.openSample = async () => {
  try {
    await adoptSession(await api.openSample(), "Opened a fresh copy of the sample project");
  } catch (error) {
    ctx.toast(error.message, "err");
  }
};

async function refreshSession() {
  try {
    ctx.session = await api.state();
  } catch (error) {
    ctx.session = { connected: false, error: error.message, project: null };
  }
  drawChrome();
}

function recentProjects() {
  try {
    return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]").filter((item) => typeof item === "string").slice(0, 5);
  } catch {
    return [];
  }
}

function rememberProject(path) {
  const next = [path, ...recentProjects().filter((item) => item !== path)].slice(0, 5);
  localStorage.setItem(RECENT_KEY, JSON.stringify(next));
}

ctx.openProjectDialog = () => {
  const input = h("input", { class: "input mono", placeholder: "/Users/you/Projects/my-app", spellcheck: "false", autocomplete: "off" });
  const error = h("div");
  const open = h("button", { class: "btn primary", type: "button" }, icon("folder"), "Open project");
  const sample = h("button", { class: "btn", type: "button" }, icon("sparkles"), "Use the sample project");
  const close = () => overlay.remove();
  const busy = (flag) => { open.disabled = flag; sample.disabled = flag; input.disabled = flag; };
  const submit = async () => {
    const path = input.value.trim();
    if (!path) {
      input.focus();
      return;
    }
    busy(true);
    clear(error);
    try {
      const session = await api.openProject(path);
      close();
      await adoptSession(session, `Opened ${session.project.name}`);
    } catch (problem) {
      error.append(h("div", { class: "form-error" }, icon("alert"), problem.message));
      busy(false);
      input.focus();
    }
  };
  open.addEventListener("click", submit);
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") submit(); });
  sample.addEventListener("click", async () => {
    busy(true);
    try {
      const session = await api.openSample();
      close();
      await adoptSession(session, "Opened a fresh copy of the sample project");
    } catch (problem) {
      error.append(h("div", { class: "form-error" }, icon("alert"), problem.message));
      busy(false);
    }
  });
  const recent = recentProjects();
  const overlay = h("div", { class: "overlay", onMousedown: (event) => { if (event.target === overlay) close(); } },
    h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-labelledby": "project-dialog-title" },
      h("div", { class: "modal-head" }, h("h2", { id: "project-dialog-title" }, "Open a project"), h("p", "Paste the full path of a folder on this computer. The server will only ever see inside that folder.")),
      h("div", { class: "modal-body" },
        h("div", { class: "field" }, h("label", "Project folder"), input, h("div", { class: "help" }, "Tip: in Finder, select the folder and press ⌥⌘C to copy its path. Your home folder and the disk root are refused on purpose.")),
        error,
        recent.length ? h("div", h("div", { class: "section-title", style: { marginTop: 0 } }, "Recent"), h("div", { class: "recent" }, recent.map((path) => h("button", { type: "button", onClick: () => { input.value = path; submit(); } }, icon("folder"), path)))) : null,
      ),
      h("div", { class: "modal-foot" }, sample, h("div", { class: "row" }, h("button", { class: "btn ghost", type: "button", onClick: close }, "Cancel"), open)),
    ),
  );
  overlay.addEventListener("keydown", (event) => { if (event.key === "Escape") close(); });
  elements.overlay.append(overlay);
  input.focus();
};

function currentRoute() {
  const [, view = "overview", param] = location.hash.split("/");
  return { view: VIEWS[view] ? view : "overview", param: param ? decodeURIComponent(param) : undefined };
}

function drawSidebar() {
  const { view } = currentRoute();
  const session = ctx.session;
  const nav = h("nav", { class: "nav", "aria-label": "Main" });
  for (const group of NAVIGATION) {
    nav.append(h("div", { class: "nav-label" }, group.group));
    for (const item of group.items) {
      nav.append(h("a", { class: `nav-item ${item.id === view ? "active" : ""}`, href: `#/${item.id}`, "aria-current": item.id === view ? "page" : null },
        icon(item.icon), item.label,
        item.count && session && session.connected ? h("span", { class: "count" }, String(item.count(session))) : null,
      ));
    }
  }
  const server = session && session.connected ? session.server : null;
  clear(elements.sidebar, 
    h("a", { class: "brand", href: "#/overview" }, h("div", { class: "brand-mark" }, icon("pulse")), h("div", h("div", { class: "brand-name" }, "DevOps MCP"), h("div", { class: "brand-sub" }, "Control dashboard"))),
    nav,
    h("div", { class: "sidebar-foot" },
      h("div", { class: "row" }, h("span", "Server"), h("span", server && server.info ? `v${server.info.version}` : "—")),
      h("div", { class: "row" }, h("span", "Protocol"), h("span", server ? server.protocol_version : "—")),
      h("div", { class: "row" }, h("span", "Transport"), h("span", server ? server.transport : "—")),
    ),
  );
}

function drawTopbar() {
  const session = ctx.session;
  const project = session && session.project;
  const connected = session && session.connected;
  const theme = document.documentElement.dataset.theme;
  const statusDot = ctx.inflight > 0 ? "busy" : connected ? "ok" : "err";
  const statusText = ctx.inflight > 0 ? "Working…" : connected ? "Connected" : "Disconnected";
  clear(elements.topbar, 
    h("button", { class: "project-switch", type: "button", onClick: ctx.openProjectDialog, title: "Open a different project" },
      h("div", { class: "folder" }, icon("folder")),
      h("div", { class: "meta" },
        h("div", { class: "name" }, project ? project.name : "No project", project && project.is_sample ? h("span", { class: "badge accent" }, "sample") : null, icon("chevronDown")),
        h("div", { class: "path" }, project ? project.root : "Choose a folder to inspect"),
      ),
    ),
    h("div", { class: "spacer" }),
    h("span", { class: "status-pill", title: connected ? `Talking to the server over ${session.server.transport}` : (session && session.error) || "" },
      h("span", { class: `dot ${statusDot}` }), h("span", { class: "label" }, statusText),
      connected ? h("span", { class: "faint mono label" }, `· stdio · ${session.server.protocol_version}`) : null,
    ),
    h("button", { class: "btn ghost icon-only", type: "button", title: `Switch to ${theme === "dark" ? "light" : "dark"} theme`, "aria-label": "Toggle theme", onClick: toggleTheme }, icon(theme === "dark" ? "sun" : "moon")),
  );
}

function drawChrome() {
  drawSidebar();
  drawTopbar();
}

function render() {
  if (ctx.poller) {
    clearInterval(ctx.poller);
    ctx.poller = null;
  }
  drawChrome();
  const { view, param } = currentRoute();
  const inner = h("div", { class: "view-inner" });
  clear(elements.view, inner);
  elements.view.scrollTop = 0;
  if (!ctx.session || !ctx.session.connected) {
    disconnected(ctx, inner);
    return;
  }
  VIEWS[view](ctx, inner, param);
  document.title = `${NAVIGATION.flatMap((group) => group.items).find((item) => item.id === view).label} · DevOps MCP`;
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
}

function toggleTheme() {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem(THEME_KEY, next);
  applyTheme(next);
  drawTopbar();
}

async function start() {
  applyTheme(localStorage.getItem(THEME_KEY) || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"));
  drawChrome();
  elements.view.append(h("div", { class: "view-inner" }, h("div", { class: "card skeleton block" })));
  await refreshSession();
  window.addEventListener("hashchange", render);
  render();
}

start();

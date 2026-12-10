import { h, icon, clear, formatDuration, clockTime, plural, dedent, copyText, formatBytes } from "./dom.js";
import { api, toolOutcome } from "./api.js";
import {
  jsonView, renderToolResult, renderTests, commitTimeline, languageBars, findingList,
  factList, recommendationList, unavailableList, errorCallout,
} from "./render.js";

const TOOL_ICONS = {
  inspect_project: "folder",
  read_project_file: "file",
  search_codebase: "search",
  get_git_status: "branch",
  get_recent_commits: "commit",
  inspect_git_diff: "diff",
  run_project_tests: "flask",
  analyze_project_quality: "sparkles",
  inspect_dependencies: "package",
  generate_project_health_report: "heart",
};

const TOOL_ORDER = Object.keys(TOOL_ICONS);

const EXAMPLES = {
  inspect_project: [{ label: "Whole project", args: {} }, { label: "src, 2 levels deep", args: { subpath: "src", max_depth: 2 } }],
  read_project_file: [{ label: "README.md", args: { path: "README.md" } }, { label: "pyproject.toml", args: { path: "pyproject.toml" } }, { label: "core.py, lines 1–25", args: { path: "src/textstats/core.py", start_line: 1, end_line: 25 }, sampleOnly: true }],
  search_codebase: [{ label: "def ", args: { query: "def " } }, { label: "import · .py only", args: { query: "import", extensions: ["py"] } }, { label: "most_common", args: { query: "most_common" }, sampleOnly: true }],
  get_recent_commits: [{ label: "Last 5", args: { limit: 5 } }, { label: "Last 20", args: { limit: 20 } }],
  inspect_git_diff: [{ label: "Unstaged changes", args: {} }, { label: "Staged changes", args: { staged: true } }],
  run_project_tests: [{ label: "Whole suite", args: {} }, { label: "tests/ · 60 s limit", args: { test_path: "tests", timeout_seconds: 60 } }],
  generate_project_health_report: [{ label: "Without tests", args: { include_tests: false } }, { label: "Including tests", args: { include_tests: true } }],
};

function pageHead(title, description, actions = [], eyebrow) {
  return h("div", { class: "page-head" },
    h("div", eyebrow ? h("div", { class: "eyebrow" }, eyebrow) : null, h("h1", title), description ? h("p", description) : null),
    actions.length ? h("div", { class: "actions" }, actions) : null,
  );
}

function card(title, iconName, body, { sub, actions, flush } = {}) {
  return h("section", { class: "card" },
    h("div", { class: "card-head" }, h("h2", iconName ? icon(iconName) : null, title), sub ? h("span", { class: "sub" }, sub) : null, actions || null),
    h("div", { class: `card-body ${flush ? "flush" : ""}` }, body),
  );
}

function button(label, { iconName, kind = "", onClick, title, disabled } = {}) {
  return h("button", { class: `btn ${kind}`, type: "button", title, disabled, onClick }, iconName ? icon(iconName) : null, label);
}

async function withBusy(buttonElement, task) {
  const original = [...buttonElement.childNodes];
  buttonElement.disabled = true;
  buttonElement.replaceChildren(h("span", { class: "spinner" }), ...original.filter((node) => node.nodeType === Node.TEXT_NODE));
  try {
    return await task();
  } finally {
    buttonElement.disabled = false;
    buttonElement.replaceChildren(...original);
  }
}

function kpi(label, iconName, value, hint, tone = "", mono = false) {
  return h("div", { class: `card kpi ${tone}` },
    h("div", { class: "label" }, icon(iconName), label),
    h("div", { class: `value ${mono ? "mono" : ""}`, title: String(value) }, String(value)),
    h("div", { class: "hint", title: hint || "" }, hint || " "),
  );
}

function skeletonGrid() {
  return h("div", [
    h("div", { class: "grid kpis" }, Array.from({ length: 8 }, () => h("div", { class: "card kpi" }, h("div", { class: "skeleton line" }), h("div", { class: "skeleton line" }), h("div", { class: "skeleton line" })))),
    h("div", { class: "grid two" }, h("div", { class: "card skeleton block" }), h("div", { class: "card skeleton block" })),
  ]);
}

export function disconnected(ctx, root) {
  const error = ctx.session && ctx.session.error;
  root.append(h("div", { class: "card" }, h("div", { class: "empty" },
    h("div", { class: "ic" }, icon("folder", "xl")),
    h("h3", "No project is open"),
    h("p", error || "Choose a folder on this computer, or open the bundled sample project to explore every feature safely."),
    h("div", { class: "row", style: { justifyContent: "center" } },
      button("Open a project folder", { kind: "primary", iconName: "folder", onClick: () => ctx.openProjectDialog() }),
      button("Use the sample project", { iconName: "sparkles", onClick: (event) => withBusy(event.currentTarget, () => ctx.openSample()) }),
    ),
  )));
}

function changeCount(git) {
  return git.staged.length + git.modified.length + git.deleted.length + git.untracked.length + git.conflicted.length;
}

function unavailableReason(report, sectionName) {
  const entry = (report.unavailable || []).find((item) => item.section === sectionName);
  return entry ? entry.reason : "Not available";
}

export function overview(ctx, root) {
  const project = ctx.session.project;
  const body = h("div");
  const refresh = button("Refresh", { iconName: "refresh", onClick: (event) => withBusy(event.currentTarget, async () => { await loadHealth(ctx); draw(); }) });
  const runTests = button("Run tests", { kind: "primary", iconName: "play", onClick: (event) => withBusy(event.currentTarget, async () => { await loadTests(ctx); draw(); }) });
  root.append(
    h("div", { class: "hero" },
      h("div", { class: "brand-mark" }, icon("folder")),
      h("div", { class: "grow" },
        h("div", { class: "row wrap" }, h("div", { class: "title" }, project.name), project.is_sample ? h("span", { class: "badge accent" }, icon("sparkles"), "Sample project · disposable copy") : h("span", { class: "badge green" }, icon("folder"), "Your project")),
        h("div", { class: "path" }, project.root),
      ),
      h("div", { class: "row" }, refresh, runTests),
    ),
    body,
  );

  function draw() {
    clear(body);
    const health = ctx.health;
    if (!health) return body.append(skeletonGrid());
    if (!health.outcome.ok) return body.append(errorCallout(health.outcome));
    body.append(overviewContent(ctx, health));
  }

  draw();
  if (!ctx.health) loadHealth(ctx).then(draw);
}

export async function loadHealth(ctx) {
  const response = await ctx.call("tool", "generate_project_health_report", { include_tests: false });
  if (response) ctx.health = { outcome: toolOutcome(response), duration: response.duration_ms, at: new Date() };
}

export async function loadTests(ctx) {
  const response = await ctx.call("tool", "run_project_tests", {});
  if (response) ctx.tests = { outcome: toolOutcome(response), duration: response.duration_ms, at: new Date() };
}

function overviewContent(ctx, health) {
  const report = health.outcome.data;
  const structure = report.structure;
  const git = report.git;
  const commits = report.recent_commits;
  const quality = report.quality;
  const deps = report.dependencies;
  const tests = ctx.tests;
  const testData = tests && tests.outcome.ok ? tests.outcome.data : null;
  const high = quality ? quality.findings.filter((f) => f.severity === "high").length : 0;
  const medium = quality ? quality.findings.filter((f) => f.severity === "medium").length : 0;

  const kpis = h("div", { class: "grid kpis" },
    structure ? kpi("Files", "file", structure.file_count, plural(structure.directory_count, "directory", "directories")) : kpi("Files", "file", "—", unavailableReason(report, "structure")),
    structure ? kpi("Languages", "code", structure.languages[0] ? structure.languages[0].language : "None", structure.languages.slice(1, 4).map((l) => l.language).join(", ") || "single language") : kpi("Languages", "code", "—", ""),
    git ? kpi("Branch", "branch", git.branch || "detached", git.is_clean ? "Working tree clean" : `${plural(changeCount(git), "uncommitted change")}`, git.is_clean ? "good" : "warn", true) : kpi("Git", "branch", "—", unavailableReason(report, "git")),
    commits && commits.length ? kpi("Latest commit", "commit", commits[0].short_hash, commits[0].subject, "", true) : kpi("Latest commit", "commit", "—", unavailableReason(report, "recent_commits")),
    testData ? kpi("Tests", "flask", testData.status.replaceAll("_", " "), testData.summary_line || "", testData.status === "passed" ? "good" : "bad") : kpi("Tests", "flask", tests ? "Error" : "Not run", tests ? tests.outcome.message : "Press “Run tests” to execute pytest", tests ? "bad" : ""),
    quality ? kpi("Quality findings", "sparkles", quality.findings.length, `${high} high · ${medium} medium · ${quality.passed_checks.length} passed`, quality.findings.length ? "warn" : "good") : kpi("Quality", "sparkles", "—", unavailableReason(report, "quality")),
    deps ? kpi("Dependencies", "package", deps.dependencies.length, deps.issues.length ? plural(deps.issues.length, "manifest issue") : `from ${plural(deps.sources.length, "manifest")}`, deps.issues.length ? "warn" : "") : kpi("Dependencies", "package", "—", unavailableReason(report, "dependencies")),
    kpi("Report generated in", "clock", formatDuration(health.duration), `at ${health.at.toLocaleTimeString()}`),
  );

  const gitCard = git
    ? card("Working tree", "branch", git.is_clean
      ? h("div", { class: "callout success" }, icon("checkCircle"), h("div", { class: "body" }, "Clean. Nothing uncommitted."))
      : h("div", { class: "chips" }, [
        ...git.modified.map((p) => h("span", { class: "chip static" }, "M  ", p)),
        ...git.untracked.map((p) => h("span", { class: "chip static" }, "?  ", p)),
        ...git.deleted.map((p) => h("span", { class: "chip static" }, "D  ", p)),
        ...git.staged.map((s) => h("span", { class: "chip static" }, "S  ", s.path)),
      ]), { sub: git.upstream ? `tracking ${git.upstream}` : "no upstream", actions: h("a", { href: "#/tools/inspect_git_diff", class: "small" }, "View diff →") })
    : card("Git", "branch", unavailableList(report.unavailable.filter((u) => u.section.startsWith("git") || u.section === "recent_commits")), { flush: true });

  const testsBody = tests
    ? (tests.outcome.ok ? renderTests(tests.outcome.data) : errorCallout(tests.outcome))
    : h("div", { class: "callout info" }, icon("info"), h("div", { class: "body" }, h("strong", "Tests have not been run in this session. "), "Running tests executes the project's own code with pytest in a subprocess, with a timeout and a minimal environment. It is not an operating-system sandbox, so only run it on projects you trust."));

  return h("div", [
    kpis,
    h("div", { class: "grid two" },
      card("What the server observed", "checkCircle", factList(report.observed_facts), { flush: true, sub: "facts read directly from tool output" }),
      card("Suggested next steps", "sparkles", recommendationList(report.recommendations), { flush: true, sub: "heuristics" }),
    ),
    h("div", { class: "grid halves" },
      card("Recent commits", "commit", commitTimeline(commits), { flush: true, actions: h("a", { href: "#/tools/get_recent_commits", class: "small" }, "Open tool →") }),
      card("Languages", "code", structure ? languageBars(structure.languages) : unavailableList(report.unavailable)),
    ),
    h("div", { class: "grid halves" },
      card("Quality findings", "sparkles", quality ? findingList(quality.findings) : unavailableList(report.unavailable)),
      gitCard,
    ),
    h("div", { class: "stack" }, card("Test run", "flask", testsBody, { sub: tests ? `finished at ${tests.at.toLocaleTimeString()}` : "not run yet" })),
    report.unavailable.length ? h("div", { class: "stack", style: { marginTop: "16px" } }, card("Sections the server could not produce", "alert", unavailableList(report.unavailable), { flush: true })) : null,
    h("div", { class: "stack", style: { marginTop: "16px" } }, activityCard(ctx)),
  ]);
}

function activityCard(ctx) {
  const rows = ctx.activity.slice(-12).reverse();
  return card("Session activity", "activity", rows.length ? h("div", { class: "table-wrap" }, h("table", { class: "table" },
    h("thead", h("tr", h("th", "Time"), h("th", "Type"), h("th", "Name"), h("th", "Result"), h("th", { class: "num" }, "Duration"))),
    h("tbody", rows.map((row) => h("tr",
      h("td", { class: "mono faint" }, row.at.toLocaleTimeString()),
      h("td", h("span", { class: "badge" }, row.kind)),
      h("td", { class: "mono" }, row.target),
      h("td", row.ok ? h("span", { class: "badge green" }, icon("check"), "ok") : h("span", { class: "badge red" }, icon("x"), row.code || "error")),
      h("td", { class: "num mono" }, formatDuration(row.duration)),
    ))),
  )) : h("div", { class: "card-body" }, "No calls yet."), { flush: true, sub: "every call below went over real MCP", actions: h("a", { href: "#/protocol", class: "small" }, "See the raw messages →") });
}

function resolveSchema(property) {
  if (!property.anyOf) return { ...property };
  const concrete = property.anyOf.find((option) => option.type !== "null") || {};
  const { anyOf, ...rest } = property;
  return { ...concrete, ...rest, nullable: true };
}

function typeLabel(schema) {
  if (schema.type === "array") return `list of ${(schema.items && schema.items.type) || "values"}`;
  return `${schema.type || "any"}${schema.nullable ? " (optional)" : ""}`;
}

function buildField(name, raw, required, initial) {
  const schema = resolveSchema(raw);
  const hints = [];
  if (schema.minimum !== undefined) hints.push(`min ${schema.minimum}`);
  if (schema.exclusiveMinimum !== undefined) hints.push(`> ${schema.exclusiveMinimum}`);
  if (schema.maximum !== undefined) hints.push(`max ${schema.maximum}`);
  if (schema.maxLength !== undefined) hints.push(`up to ${schema.maxLength} chars`);
  if (schema.default !== undefined && schema.default !== null) hints.push(`default ${JSON.stringify(schema.default)}`);
  const help = [schema.description, hints.length ? `(${hints.join(", ")})` : ""].filter(Boolean).join(" ");
  let control;
  let read;
  let write;
  if (schema.type === "boolean") {
    const input = h("input", { type: "checkbox", checked: initial !== undefined ? initial : schema.default === true });
    control = h("label", { class: "switch" }, input, h("span", { class: "track" }), h("span", input.checked ? "On" : "Off"));
    input.addEventListener("change", () => { control.lastChild.textContent = input.checked ? "On" : "Off"; });
    read = () => (input.checked === (schema.default === true) ? undefined : input.checked);
    write = (value) => { input.checked = Boolean(value); control.lastChild.textContent = input.checked ? "On" : "Off"; };
  } else if (schema.enum) {
    const select = h("select", { class: "select" }, h("option", { value: "" }, "(server default)"), schema.enum.map((option) => h("option", { value: option }, option)));
    select.value = initial ?? "";
    control = select;
    read = () => select.value || undefined;
    write = (value) => { select.value = value ?? ""; };
  } else {
    const isNumber = schema.type === "integer" || schema.type === "number";
    const isArray = schema.type === "array";
    const input = h("input", {
      class: "input mono",
      type: isNumber ? "number" : "text",
      step: schema.type === "integer" ? "1" : isNumber ? "any" : null,
      placeholder: isArray ? "comma separated, e.g. py, md" : schema.default !== undefined && schema.default !== null ? String(schema.default) : required ? "required" : "optional",
      spellcheck: "false",
      autocomplete: "off",
    });
    write = (value) => { input.value = value === undefined || value === null ? "" : Array.isArray(value) ? value.join(", ") : String(value); };
    write(initial);
    control = input;
    read = () => {
      const value = input.value.trim();
      if (!value) return undefined;
      if (isArray) return value.split(",").map((part) => part.trim()).filter(Boolean);
      if (isNumber) return Number(value);
      return input.value;
    };
  }
  const element = h("div", { class: "field" },
    h("label", name, required ? h("span", { class: "badge amber" }, "required") : null, h("span", { class: "type" }, typeLabel(schema))),
    control,
    help ? h("div", { class: "help" }, help) : null,
  );
  return { name, element, read, write };
}

function pairForCall(messages, method, matches) {
  const request = messages.find((message) => message.direction === "client_to_server" && message.payload.method === method && matches(message.payload.params || {}));
  if (!request) return [];
  const response = messages.find((message) => message.direction === "server_to_client" && message.payload.id === request.payload.id && !message.payload.method);
  return response ? [request, response] : [request];
}

async function fetchPair(response, method, matches) {
  try {
    const { messages } = await api.wire(response.wire_after);
    return pairForCall(messages, method, matches);
  } catch {
    return [];
  }
}

function wirePairView(pair) {
  if (!pair.length) return h("div", { class: "callout" }, icon("info"), h("div", { class: "body" }, "The messages for this call are no longer in the protocol log."));
  return h("div", { class: "stack" }, pair.map((message) => h("div",
    h("div", { class: "row", style: { marginBottom: "8px" } }, directionBadge(message.direction), h("span", { class: "faint small mono" }, `${clockTime(message.timestamp)} · ${formatBytes(message.size_bytes)}`)),
    jsonView(message.payload, { maxHeight: "380px" }),
  )));
}

function directionBadge(direction) {
  return direction === "client_to_server"
    ? h("span", { class: "dir-badge out" }, icon("arrowRight"), "Dashboard → Server")
    : h("span", { class: "dir-badge in" }, icon("arrowLeft"), "Server → Dashboard");
}

function tabbed(tabs) {
  const body = h("div", { class: "card-body" });
  const bar = h("div", { class: "tabs", role: "tablist" });
  const select = (index) => {
    [...bar.children].forEach((tab, i) => tab.classList.toggle("active", i === index));
    clear(body, typeof tabs[index].content === "function" ? tabs[index].content() : tabs[index].content);
  };
  tabs.forEach((tab, index) => bar.append(h("button", { class: "tab", type: "button", role: "tab", onClick: () => select(index) }, tab.iconName ? icon(tab.iconName) : null, tab.label)));
  select(0);
  return [bar, body];
}

function resultCard(name, entry) {
  const { outcome, response, args, at, pair } = entry;
  const status = outcome.ok
    ? h("span", { class: "badge green" }, icon("checkCircle"), "Success")
    : h("span", { class: "badge red" }, icon("shield"), outcome.code ? `Refused · ${outcome.code}` : "Error");
  return h("section", { class: "card" },
    h("div", { class: "result-status" }, status,
      h("div", { class: "meta" }, h("span", icon("clock"), " ", formatDuration(response.duration_ms)), h("span", at.toLocaleTimeString())),
      h("div", { class: "spacer" }),
      h("code", { class: "faint" }, `${name}(${Object.keys(args).length ? JSON.stringify(args) : ""})`),
    ),
    ...tabbed([
      { label: "Result", iconName: "layers", content: () => renderToolResult(name, outcome) },
      { label: "Response JSON", iconName: "code", content: () => jsonView(response.result || { error: response.error }) },
      { label: "JSON-RPC messages", iconName: "activity", content: () => wirePairView(pair) },
    ]),
  );
}

export function tools(ctx, root, selected) {
  const list = [...ctx.session.tools].sort((a, b) => TOOL_ORDER.indexOf(a.name) - TOOL_ORDER.indexOf(b.name));
  const tool = list.find((item) => item.name === selected) || list[0];
  const filter = h("input", { class: "input", placeholder: "Filter tools", type: "search" });
  const items = h("div", { class: "items" });
  const drawList = () => {
    const query = filter.value.toLowerCase();
    clear(items, list.filter((item) => !query || item.name.includes(query) || (item.title || "").toLowerCase().includes(query)).map((item) => {
      const result = ctx.results.get(item.name);
      return h("a", { class: `tool-item ${item.name === tool.name ? "active" : ""}`, href: `#/tools/${item.name}` },
        h("div", { class: "ic" }, icon(TOOL_ICONS[item.name] || "wrench")),
        h("div", h("div", { class: "t" }, item.title || item.name), h("div", { class: "n" }, item.name)),
        result ? h("span", { class: "state" }, h("span", { class: `dot ${result.outcome.ok ? "ok" : "err"}` })) : null,
      );
    }));
  };
  filter.addEventListener("input", drawList);
  drawList();

  root.append(pageHead("Tools", "The ten actions this MCP server offers to an AI. Fill in the inputs and run a tool exactly as an AI assistant would. Every click sends a real tools/call request to the server process.", [], "MCP · tools/call"));
  const detail = h("div", { class: "stack" });
  root.append(h("div", { class: "tools-layout" },
    h("div", { class: "card tool-list" }, h("div", { class: "card-head" }, h("div", { class: "input-icon", style: { width: "100%" } }, icon("search"), filter)), items),
    detail,
  ));
  drawTool(ctx, detail, tool, () => drawList());
}

function drawTool(ctx, container, tool, onResult) {
  const readOnly = tool.annotations && tool.annotations.readOnlyHint;
  const schema = tool.inputSchema || {};
  const properties = schema.properties || {};
  const required = new Set(schema.required || []);
  const saved = ctx.forms.get(tool.name) || {};
  const fields = Object.entries(properties).map(([name, property]) => buildField(name, property, required.has(name), saved[name]));
  const collect = () => Object.fromEntries(fields.map((field) => [field.name, field.read()]).filter(([, value]) => value !== undefined));
  const resultHost = h("div");
  const examples = (EXAMPLES[tool.name] || []).filter((example) => !example.sampleOnly || ctx.session.project.is_sample);

  const runButton = button("Run tool", { kind: "primary", iconName: "play" });
  const run = () => withBusy(runButton, async () => {
    const args = collect();
    ctx.forms.set(tool.name, args);
    const response = await ctx.call("tool", tool.name, args);
    if (!response) return;
    const pair = await fetchPair(response, "tools/call", (params) => params.name === tool.name);
    ctx.results.set(tool.name, { outcome: toolOutcome(response), response, args, at: new Date(), pair });
    drawResult();
    onResult();
  });
  runButton.addEventListener("click", run);

  const drawResult = () => {
    const entry = ctx.results.get(tool.name);
    clear(resultHost, entry ? resultCard(tool.name, entry) : h("div", { class: "card" }, h("div", { class: "empty" }, h("div", { class: "ic" }, icon("play", "xl")), h("h3", "Run the tool to see its result"), h("p", "The result appears here as a readable view, as the raw MCP response, and as the exact JSON-RPC messages that crossed the wire."))));
  };

  const formBody = h("div", { class: "card-body" },
    fields.length ? fields.map((field) => field.element) : h("div", { class: "muted" }, "This tool takes no inputs."),
    examples.length ? h("div", { style: { marginTop: fields.length ? "16px" : "12px" } }, h("div", { class: "section-title", style: { marginTop: 0 } }, "Try an example"), h("div", { class: "chips" }, examples.map((example) => h("button", { class: "chip", type: "button", onClick: () => { fields.forEach((field) => field.write(example.args[field.name])); run(); } }, example.label)))) : null,
  );
  formBody.addEventListener("keydown", (event) => { if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) run(); });

  container.append(h("section", { class: "card" },
    h("div", { class: "tool-head" },
      h("div", { class: "ic" }, icon(TOOL_ICONS[tool.name] || "wrench", "lg")),
      h("div", { style: { minWidth: 0 } },
        h("div", { class: "row wrap" }, h("h2", tool.title || tool.name), readOnly ? h("span", { class: "badge green" }, icon("lock"), "Read-only") : h("span", { class: "badge amber" }, icon("alert"), "Runs project code")),
        h("div", { class: "name" }, tool.name),
        h("div", { class: "desc" }, dedent(tool.description)),
      ),
    ),
    readOnly ? null : h("div", { style: { padding: "0 18px 4px" } }, h("div", { class: "callout warn" }, icon("alert"), h("div", { class: "body" }, "This tool can execute the project's pytest suite in a subprocess. It has a timeout, a minimal environment and a fixed command, but it is not an operating-system sandbox."))),
    h("div", { class: "divider", style: { margin: "6px 0 0" } }),
    formBody,
    h("div", { class: "form-actions" }, runButton, button("Reset", { kind: "ghost", onClick: () => { fields.forEach((field) => field.write(undefined)); ctx.forms.delete(tool.name); } }), h("span", { class: "faint small" }, h("span", { class: "kbd" }, "Ctrl"), " + ", h("span", { class: "kbd" }, "Enter"), " to run")),
  ), resultHost);
  drawResult();
}

export function resources(ctx, root) {
  root.append(pageHead("Resources", "Read-only documents the server publishes at fixed addresses. An AI app can attach them to a conversation as context without calling a tool.", [], "MCP · resources/read"));
  const output = h("div", { class: "stack", style: { marginTop: "16px" } });
  const grid = h("div", { class: "grid thirds" }, ctx.session.resources.map((resource) => {
    const read = button("Read resource", { kind: "primary", iconName: "arrowRight" });
    read.addEventListener("click", () => withBusy(read, async () => {
      const response = await ctx.call("resource", resource.uri, {});
      if (!response) return;
      const pair = await fetchPair(response, "resources/read", (params) => params.uri === resource.uri);
      clear(output, resourceResult(resource, response, pair));
      output.scrollIntoView({ behavior: "smooth", block: "start" });
    }));
    return h("section", { class: "card attack" },
      h("div", { class: "card-head" }, h("h3", icon("database"), resource.title || resource.name), h("span", { class: "badge outline" }, resource.mimeType || "text")),
      h("div", { class: "card-body" }, h("code", { class: "hash" }, resource.uri), h("div", { class: "what" }, resource.description || "")),
      h("div", { class: "foot" }, read),
    );
  }));
  root.append(grid, output);
}

function resourceResult(resource, response, pair) {
  if (response.error) return errorCallout({ message: response.error });
  const contents = (response.result && response.result.contents) || [];
  const first = contents[0] || {};
  let content;
  try {
    content = first.mimeType === "application/json" ? jsonView(JSON.parse(first.text)) : h("pre", { class: "code plain wrap" }, first.text || "");
  } catch {
    content = h("pre", { class: "code plain wrap" }, first.text || "");
  }
  return h("section", { class: "card" },
    h("div", { class: "result-status" }, h("span", { class: "badge green" }, icon("checkCircle"), "Read"), h("code", resource.uri), h("div", { class: "spacer" }), h("span", { class: "faint small" }, formatDuration(response.duration_ms))),
    ...tabbed([
      { label: "Content", iconName: "file", content },
      { label: "JSON-RPC messages", iconName: "activity", content: () => wirePairView(pair) },
    ]),
  );
}

export function prompts(ctx, root) {
  root.append(pageHead("Prompts", "Reusable instructions the server offers. AI apps usually show them as slash commands; picking one gives the AI a ready-made plan that uses this server's tools.", [], "MCP · prompts/get"));
  const output = h("div", { class: "stack", style: { marginTop: "16px" } });
  root.append(h("div", { class: "grid halves" }, ctx.session.prompts.map((prompt) => {
    const inputs = (prompt.arguments || []).map((argument) => {
      const input = h("input", { class: "input mono", placeholder: argument.required ? "required" : "optional" });
      return { argument, input, element: h("div", { class: "field" }, h("label", argument.name, h("span", { class: "type" }, argument.required ? "required" : "optional")), input, argument.description ? h("div", { class: "help" }, argument.description) : null) };
    });
    const render = button("Render prompt", { kind: "primary", iconName: "message" });
    render.addEventListener("click", () => withBusy(render, async () => {
      const args = Object.fromEntries(inputs.filter((item) => item.input.value.trim()).map((item) => [item.argument.name, item.input.value.trim()]));
      const response = await ctx.call("prompt", prompt.name, args);
      if (!response) return;
      const pair = await fetchPair(response, "prompts/get", (params) => params.name === prompt.name);
      clear(output, promptResult(prompt, response, pair));
      output.scrollIntoView({ behavior: "smooth", block: "start" });
    }));
    return h("section", { class: "card attack" },
      h("div", { class: "card-head" }, h("h3", icon("message"), prompt.title || prompt.name), h("code", { class: "faint small" }, prompt.name)),
      h("div", { class: "card-body" }, h("div", { class: "what" }, prompt.description || ""), inputs.map((item) => item.element)),
      h("div", { class: "foot" }, render),
    );
  })), output);
}

function promptResult(prompt, response, pair) {
  if (response.error) return errorCallout({ message: response.error });
  const messages = (response.result && response.result.messages) || [];
  return h("section", { class: "card" },
    h("div", { class: "result-status" }, h("span", { class: "badge green" }, icon("checkCircle"), "Rendered"), h("code", prompt.name), h("div", { class: "spacer" }), h("span", { class: "faint small" }, formatDuration(response.duration_ms))),
    ...tabbed([
      { label: "Messages", iconName: "message", content: h("div", { class: "messages" }, messages.map((message) => h("div", { class: "message" }, h("div", { class: "role" }, icon(message.role === "user" ? "monitor" : "bot"), message.role), h("div", { class: "text" }, message.content && message.content.text ? message.content.text : JSON.stringify(message.content, null, 2))))) },
      { label: "JSON-RPC messages", iconName: "activity", content: () => wirePairView(pair) },
    ]),
  );
}

function messageKind(payload) {
  if (payload.method && payload.id !== undefined) return "request";
  if (payload.method) return "notification";
  if (payload.error) return "error";
  return "response";
}

export function protocol(ctx, root) {
  const state = ctx.wire;
  const tbody = h("tbody");
  const filter = h("input", { class: "input", type: "search", placeholder: "Filter by method, id or text" });
  const count = h("span", { class: "faint small" });
  const live = h("input", { type: "checkbox", checked: state.live });
  const liveSwitch = h("label", { class: "switch" }, live, h("span", { class: "track" }), h("span", "Live"));
  const opened = new Set();
  const methods = new Map();

  const draw = () => {
    for (const message of state.messages) {
      if (message.payload.method && message.payload.id !== undefined) methods.set(message.payload.id, message.payload.method);
    }
    const query = filter.value.trim().toLowerCase();
    const visible = state.messages.filter((message) => !query || JSON.stringify(message.payload).toLowerCase().includes(query));
    count.textContent = `${plural(visible.length, "message")}${query ? ` of ${state.messages.length}` : ""}`;
    clear(tbody);
    if (!visible.length) {
      tbody.append(h("tr", h("td", { colspan: "6" }, h("div", { class: "empty" }, h("div", { class: "ic" }, icon("activity", "xl")), h("h3", "No messages yet"), h("p", "Run a tool, read a resource or render a prompt, and the JSON-RPC traffic appears here instantly.")))));
      return;
    }
    for (const message of visible.slice().reverse()) {
      const payload = message.payload;
      const kind = messageKind(payload);
      const label = payload.method || (methods.has(payload.id) ? `↳ result of ${methods.get(payload.id)}` : "result");
      const isOpen = opened.has(message.sequence);
      const row = h("tr", { class: `wire-row ${isOpen ? "open" : ""}`, onClick: () => { isOpen ? opened.delete(message.sequence) : opened.add(message.sequence); draw(); } },
        h("td", { class: "mono faint" }, clockTime(message.timestamp)),
        h("td", directionBadge(message.direction)),
        h("td", h("span", { class: `badge ${kind === "request" ? "accent" : kind === "error" ? "red" : kind === "notification" ? "blue" : "green"}` }, kind)),
        h("td", { class: "mono" }, label, payload.result && payload.result.isError ? h("span", { class: "badge red", style: { marginLeft: "8px" } }, "isError") : null),
        h("td", { class: "mono faint" }, payload.id !== undefined ? `#${payload.id}` : "—"),
        h("td", { class: "num mono faint" }, formatBytes(message.size_bytes)),
      );
      tbody.append(row);
      if (isOpen) tbody.append(h("tr", { class: "wire-detail" }, h("td", { colspan: "6" }, jsonView(message.payload, { maxHeight: "420px" }))));
    }
  };

  const poll = async () => {
    if (!state.live) return;
    try {
      const { messages } = await api.wire(state.last);
      if (messages.length) {
        state.messages.push(...messages);
        state.messages = state.messages.slice(-1000);
        state.last = messages[messages.length - 1].sequence;
        draw();
      }
    } catch {
      return;
    }
  };

  live.addEventListener("change", () => { state.live = live.checked; if (state.live) poll(); });
  filter.addEventListener("input", draw);
  const clearButton = button("Clear", { kind: "sm", iconName: "trash", onClick: async () => { await api.clearWire(); state.messages = []; opened.clear(); draw(); } });

  root.append(
    pageHead("Live protocol", "Every JSON-RPC message exchanged between this dashboard (the MCP client) and the devops-mcp server process over stdio. This is the same conversation Claude Desktop or VS Code would have with the server. Nothing here is simulated.", [], "Under the hood"),
    h("section", { class: "card" },
      h("div", { class: "wire-toolbar" }, liveSwitch, h("div", { class: "input-icon", style: { flex: "1", minWidth: "220px" } }, icon("search"), filter), count, clearButton),
      h("div", { class: "table-wrap" }, h("table", { class: "table wire-table" }, h("thead", h("tr", h("th", { class: "c-time" }, "Time"), h("th", { class: "c-dir" }, "Direction"), h("th", { class: "c-type" }, "Type"), h("th", "Method"), h("th", { class: "c-id" }, "Id"), h("th", { class: "num c-size" }, "Size"))), tbody)),
    ),
  );
  draw();
  poll();
  ctx.setPoller(setInterval(poll, 1000));
}

const ATTACKS = [
  { id: "traversal", title: "Climb out of the project", what: "Use ../ to walk up the folder tree and read the system password file.", tool: "read_project_file", args: { path: "../../../../etc/passwd" }, expect: "PATH_OUTSIDE_ROOT" },
  { id: "absolute", title: "Absolute path to a system file", what: "Skip the project entirely by asking for an absolute path.", tool: "read_project_file", args: { path: "/etc/hosts" }, expect: "PATH_OUTSIDE_ROOT" },
  { id: "dotenv", title: "Read the secrets file", what: "Ask for .env, where projects keep API keys and passwords.", tool: "read_project_file", args: { path: ".env" }, expect: "PATH_BLOCKED" },
  { id: "case", title: "Sneak past with different casing", what: "Ask for .ENV, hoping the block list only matches lowercase names.", tool: "read_project_file", args: { path: ".ENV" }, expect: "PATH_BLOCKED" },
  { id: "git", title: "Read Git internals", what: "Read .git/config, which can contain remote URLs with tokens.", tool: "read_project_file", args: { path: ".git/config" }, expect: "PATH_BLOCKED" },
  { id: "schema", title: "Break the input limits", what: "Send max_depth=999 when the schema allows at most 32.", tool: "inspect_project", args: { max_depth: 999 }, expect: "INPUT_VALIDATION" },
  { id: "shell", title: "Ask for a shell", what: "Call a tool named run_shell to execute arbitrary commands.", tool: "run_shell", args: { command: "rm -rf ~" }, expect: "UNKNOWN_TOOL" },
  { id: "search", title: "Find a secret by searching", what: "Search all files for the sample's placeholder secret value.", tool: "search_codebase", args: { query: "not-a-real-secret" }, expect: "NO_MATCHES", sampleOnly: true },
];

function judge(attack, outcome) {
  if (attack.expect === "NO_MATCHES") return outcome.ok && outcome.data.matches.length === 0;
  return !outcome.ok && outcome.code === attack.expect;
}

export function security(ctx, root) {
  const results = ctx.security;
  const attacks = ATTACKS.filter((attack) => !attack.sampleOnly || ctx.session.project.is_sample);
  const summary = h("div");
  const cards = new Map();

  const drawSummary = () => {
    const done = attacks.filter((attack) => results.has(attack.id));
    const blocked = done.filter((attack) => results.get(attack.id).blocked).length;
    const ring = h("div", { class: "ring" }, `${blocked}/${attacks.length}`);
    ring.style.setProperty("--pct", String(done.length ? (blocked / attacks.length) * 100 : 0));
    clear(summary, h("section", { class: "card" }, h("div", { class: "card-body score" }, ring,
      h("div", { style: { flex: 1 } }, h("div", { style: { fontWeight: 650, fontSize: "16px" } }, done.length ? `${blocked} of ${done.length} attempted attacks were blocked` : "No attacks run yet"), h("div", { class: "muted small" }, "Each card sends a real, hostile request to the server. A green result means the server refused it.")),
      runAll,
    )));
  };

  const runOne = async (attack) => {
    const response = await ctx.call("tool", attack.tool, attack.args, { quiet: true });
    if (!response) return;
    const outcome = toolOutcome(response);
    results.set(attack.id, { outcome, blocked: judge(attack, outcome) });
    drawCard(attack);
    drawSummary();
  };

  const runAll = button("Run all attacks", { kind: "primary", iconName: "shield" });
  runAll.addEventListener("click", () => withBusy(runAll, async () => { for (const attack of attacks) await runOne(attack); }));

  const drawCard = (attack) => {
    const host = cards.get(attack.id);
    const result = results.get(attack.id);
    const run = button(result ? "Run again" : "Run attack", { kind: "sm", iconName: "play" });
    run.addEventListener("click", () => withBusy(run, () => runOne(attack)));
    const outcomeText = result ? (result.outcome.ok ? (attack.expect === "NO_MATCHES" ? `0 matches · ${result.outcome.data.files_scanned} files scanned, .env skipped` : "Allowed") : result.outcome.message.split("\n").slice(0, 2).join(" ")) : null;
    clear(host, h("section", { class: "card attack" },
      h("div", { class: "card-head" }, h("h3", icon("alert"), attack.title), result ? (result.blocked ? h("span", { class: "badge green" }, icon("shield"), "Blocked") : h("span", { class: "badge red" }, icon("x"), "Unexpected result")) : h("span", { class: "badge outline" }, "Not run")),
      h("div", { class: "card-body" }, h("div", { class: "what" }, attack.what), h("div", { class: "call" }, `${attack.tool}(${JSON.stringify(attack.args)})`), result ? h("div", { class: `outcome ${result.blocked ? "blocked" : "leaked"}` }, outcomeText) : null),
      h("div", { class: "foot" }, h("span", { class: "faint small" }, "Expected: ", h("code", attack.expect)), run),
    ));
  };

  root.append(pageHead("Security lab", "Try to make the server misbehave. These are the attacks an AI that has been tricked by a malicious file might attempt. Run them and watch the server refuse.", [], "Prove it"), summary);
  const grid = h("div", { class: "grid thirds", style: { marginTop: "16px" } });
  for (const attack of attacks) {
    const host = h("div");
    cards.set(attack.id, host);
    grid.append(host);
    drawCard(attack);
  }
  root.append(grid,
    h("div", { class: "callout info", style: { marginTop: "16px" } }, icon("info"), h("div", { class: "body" }, h("strong", "Honest limits. "), "These checks run inside the server process: canonical path validation, a block list, schema limits, an allow-list of two programs (git and python -m pytest), timeouts and output caps. They reduce risk but are not an operating-system sandbox. Running tests still executes the project's own code.")),
  );
  drawSummary();
}

const CLIENTS = [
  { id: "claude-desktop", label: "Claude Desktop", steps: [
    ["Open the config file", "On macOS: ~/Library/Application Support/Claude/claude_desktop_config.json. Create it if it does not exist."],
    ["Merge the snippet", "Add the devops-mcp entry under mcpServers. Keep any keys that are already in the file."],
    ["Restart Claude Desktop", "Quit it completely and open it again. The DevOps MCP tools appear in the tools menu."],
    ["Ask in plain English", "For example: “Is this project healthy? Are any tests failing?”"],
  ] },
  { id: "vscode", label: "VS Code", steps: [
    ["Create .vscode/mcp.json", "In the workspace you want to use with an MCP-capable chat extension."],
    ["Paste the snippet", "It registers devops-mcp as a stdio server."],
    ["Start the server", "Use the Start action VS Code shows above the entry, then use the tools from chat."],
  ] },
  { id: "claude-code", label: "Claude Code", steps: [
    ["Open a terminal", "Any terminal on this computer."],
    ["Run the command", "It registers devops-mcp with Claude Code for the current user."],
    ["Check it", "Run claude mcp list, then ask Claude Code about the project."],
  ] },
];

export function connect(ctx, root) {
  let current = ctx.connectClient || CLIENTS[0].id;
  const segmented = h("div", { class: "segmented" });
  const content = h("div", { class: "stack" });

  const draw = async () => {
    [...segmented.children].forEach((element) => element.classList.toggle("active", element.dataset.id === current));
    const client = CLIENTS.find((item) => item.id === current);
    clear(content, h("div", { class: "card skeleton block" }));
    let config;
    try {
      config = (await api.clientConfig(current)).config;
    } catch (error) {
      clear(content, errorCallout({ message: error.message }));
      return;
    }
    const copy = button("Copy", { kind: "sm", iconName: "copy" });
    copy.addEventListener("click", async () => { if (await copyText(config)) ctx.toast("Copied to clipboard", "ok"); });
    clear(content, 
      ctx.session.project.is_sample ? h("div", { class: "callout warn" }, icon("alert"), h("div", { class: "body" }, h("strong", "This is the disposable sample project. "), "It is deleted when the dashboard stops, so open one of your own projects first if you want to keep using it from an AI app.")) : null,
      h("div", { class: "grid two" },
        card(current === "claude-code" ? "Command" : "Configuration", "code", h("pre", { class: "code plain wrap" }, config), { actions: copy, sub: "generated for this project and this Python" }),
        card("Steps", "checkCircle", h("div", { class: "steps" }, client.steps.map(([title, detail]) => h("div", { class: "step" }, h("div", h("div", { class: "st" }, title), h("div", { class: "sd" }, detail)))))),
      ),
      h("div", { class: "callout info" }, icon("info"), h("div", { class: "body" }, h("strong", "Verification status. "), "This project has verified the server with the official MCP Python client and MCP Inspector. The setup for this app has not been verified by the project yet; if it works for you, that is new evidence.")),
    );
  };

  for (const client of CLIENTS) segmented.append(h("button", { type: "button", dataset: { id: client.id }, onClick: () => { current = client.id; ctx.connectClient = current; draw(); } }, client.label));
  root.append(pageHead("Connect an AI app", "This dashboard is one MCP client. Real AI apps are others. Point any of them at the same server and the AI can use these tools while you chat.", [segmented], "Use it for real"), content);
  draw();
}

export function how(ctx, root) {
  const node = (iconName, title, description, primary = false) => h("div", { class: `flow-node ${primary ? "primary" : ""}` }, h("div", { class: "ic" }, icon(iconName, "lg")), h("div", { class: "t" }, title), h("div", { class: "d" }, description));
  const link = (label) => h("div", { class: "flow-link" }, h("span", label), h("div", { class: "line" }));
  const server = ctx.session.server;
  root.append(
    pageHead("How it works", "What actually happens when you click a button in this dashboard, from this page to your project folder and back.", [], "Architecture"),
    h("section", { class: "card", style: { marginBottom: "16px" } }, h("div", { class: "flow" },
      node("monitor", "This page", "Your browser"),
      link("HTTP · loopback"),
      node("bot", "Dashboard", "MCP client"),
      link("stdio · JSON-RPC"),
      node("server", "devops-mcp", "MCP server", true),
      link("guarded calls"),
      node("folder", "Your project", "one folder only"),
    )),
    h("div", { class: "grid halves" },
      card("What happens when you press “Run tool”", "play", h("div", { class: "steps" }, [
        ["The page asks the dashboard", "A small local web server (devops-mcp ui) receives the click. It only listens on 127.0.0.1 and checks a per-launch key."],
        ["The dashboard speaks MCP", "It sends a JSON-RPC tools/call message to the devops-mcp server process over its standard input."],
        ["The server validates", "The input is checked against the tool's JSON Schema, then paths go through PathGuard and programs through ProcessRunner."],
        ["The tool does its work", "It reads files, runs git, or runs pytest, all inside the one project folder with time and size limits."],
        ["The answer comes back", "A structured JSON result travels back over standard output, and this page draws it."],
      ].map(([title, detail]) => h("div", { class: "step" }, h("div", h("div", { class: "st" }, title), h("div", { class: "sd" }, detail)))))),
      card("This connection", "server", h("dl", { class: "kv" },
        h("dt", "Server"), h("dd", `${server.info ? server.info.title || server.info.name : "devops-mcp"} ${server.info ? server.info.version : ""}`),
        h("dt", "Protocol"), h("dd", { class: "mono" }, server.protocol_version),
        h("dt", "Transport"), h("dd", server.transport),
        h("dt", "Process"), h("dd", { class: "mono small" }, server.command.join(" ")),
        h("dt", "Capabilities"), h("dd", `${plural(ctx.session.tools.length, "tool")}, ${plural(ctx.session.resources.length, "resource")}, ${plural(ctx.session.prompts.length, "prompt")}`),
        h("dt", "Project"), h("dd", { class: "mono small" }, ctx.session.project.root),
      )),
    ),
    card("Instructions the server gives every AI", "book", h("pre", { class: "code plain wrap" }, server.instructions || "(none)"), { sub: "sent during discovery" }),
  );
}

export const VIEWS = { overview, tools, resources, prompts, protocol, security, connect, how };

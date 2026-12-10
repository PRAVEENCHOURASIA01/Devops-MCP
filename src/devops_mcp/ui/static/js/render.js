import { h, icon, formatBytes, formatDate, formatDuration, relativeTime, plural } from "./dom.js";

const JSON_TOKEN = /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"(?:\s*:)?|\b(?:true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;
const MAX_JSON_CHARS = 400_000;
const MAX_TREE_ROWS = 800;

export function jsonView(value, { maxHeight } = {}) {
  let text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  let truncated = false;
  if (text.length > MAX_JSON_CHARS) {
    text = text.slice(0, MAX_JSON_CHARS);
    truncated = true;
  }
  const pre = h("pre", { class: "code plain" });
  if (maxHeight) pre.style.maxHeight = maxHeight;
  let last = 0;
  for (const match of text.matchAll(JSON_TOKEN)) {
    if (match.index > last) pre.append(text.slice(last, match.index));
    const token = match[0];
    let kind = "j-num";
    if (token.startsWith('"')) kind = token.trimEnd().endsWith(":") ? "j-key" : "j-str";
    else if (token === "true" || token === "false") kind = "j-bool";
    else if (token === "null") kind = "j-null";
    pre.append(h("span", { class: kind }, token));
    last = match.index + token.length;
  }
  pre.append(text.slice(last));
  if (truncated) pre.append(h("span", { class: "j-null" }, "\n… output truncated for display"));
  return pre;
}

export function codeView(text, { startLine = 1, classify, highlight, caseSensitive } = {}) {
  const lines = text.split("\n");
  if (lines.length > 1 && lines[lines.length - 1] === "") lines.pop();
  const pre = h("pre", { class: "code" });
  lines.forEach((line, index) => {
    const kind = classify ? classify(line) : "";
    pre.append(h("div", { class: `ln ${kind}` }, h("span", String(startLine + index)), h("span", highlightText(line, highlight, caseSensitive))));
  });
  return pre;
}

export function highlightText(text, query, caseSensitive = false) {
  if (!query) return text || " ";
  const haystack = caseSensitive ? text : text.toLowerCase();
  const needle = caseSensitive ? query : query.toLowerCase();
  const parts = [];
  let position = 0;
  let found = haystack.indexOf(needle);
  while (found !== -1 && needle) {
    parts.push(text.slice(position, found), h("mark", text.slice(found, found + needle.length)));
    position = found + needle.length;
    found = haystack.indexOf(needle, position);
  }
  parts.push(text.slice(position));
  return parts;
}

function classifyDiff(line) {
  if (line.startsWith("@@")) return "hunk";
  if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ") || line.startsWith("index ")) return "meta";
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "del";
  return "";
}

function classifyPytest(line) {
  if (/^(FAILED|ERROR)\b|^E\s|\bfailed\b|^_{3,}/.test(line)) return "fail";
  if (/\bpassed\b/.test(line) && !/failed/.test(line)) return "pass";
  return "";
}

export function stat(value, label, tone = "") {
  return h("div", { class: `stat ${tone}` }, h("div", { class: "v" }, String(value)), h("div", { class: "k" }, label));
}

function section(title, ...content) {
  return [h("div", { class: "section-title" }, title), ...content];
}

function emptyNote(text) {
  return h("div", { class: "callout" }, icon("info"), h("div", { class: "body" }, text));
}

export function languageBars(languages) {
  if (!languages || !languages.length) return emptyNote("No source files with a recognised language.");
  const total = languages.reduce((sum, item) => sum + item.file_count, 0) || 1;
  return h("div", { class: "bars" }, languages.slice(0, 8).map((item) => {
    const fill = h("span");
    fill.style.width = `${Math.max(3, (item.file_count / total) * 100)}%`;
    return h("div", { class: "bar-row" }, h("div", { class: "top" }, h("span", item.language), h("span", plural(item.file_count, "file"))), h("div", { class: "bar" }, fill));
  }));
}

function renderProject(data) {
  const entries = data.entries || [];
  const tree = h("div", { class: "tree" });
  entries.slice(0, MAX_TREE_ROWS).forEach((entry) => {
    const depth = entry.path.split("/").length - 1;
    const name = entry.path.split("/").pop();
    const row = h("div", { class: `tree-row ${entry.kind === "directory" ? "dir" : ""}` }, icon(entry.kind === "directory" ? "folder" : entry.kind === "symlink" ? "link" : "file"), name, entry.kind === "symlink" ? h("span", { class: "faint" }, " (symlink, not followed)") : null, h("span", { class: "size" }, formatBytes(entry.size_bytes)));
    row.style.paddingLeft = `${12 + depth * 18}px`;
    tree.append(row);
  });
  return h("div", [
    h("div", { class: "stat-row" }, stat(data.file_count, "files"), stat(data.directory_count, "directories"), stat((data.languages || []).length, "languages"), stat(data.max_depth, "depth listed")),
    data.scan_truncated || data.entries_truncated ? h("div", { class: "callout warn" }, icon("alert"), h("div", { class: "body" }, "The listing stopped at a configured limit, so it is partial.")) : null,
    section("Languages", languageBars(data.languages)),
    section(`Files and folders (${entries.length})`, entries.length ? tree : emptyNote("This directory is empty.")),
    data.skipped_excluded_dirs && data.skipped_excluded_dirs.length ? section("Skipped on purpose", h("div", { class: "chips" }, data.skipped_excluded_dirs.map((name) => h("span", { class: "chip static" }, name)))) : null,
  ]);
}

function renderFile(data) {
  return h("div", [
    h("div", { class: "stat-row" }, stat(data.path, "path"), stat(`${data.start_line}–${data.end_line}`, `of ${data.total_lines} lines`), stat(formatBytes(data.size_bytes), "size")),
    codeView(data.content, { startLine: data.start_line }),
  ]);
}

function renderSearch(data) {
  const groups = new Map();
  for (const match of data.matches) {
    if (!groups.has(match.path)) groups.set(match.path, []);
    groups.get(match.path).push(match);
  }
  return h("div", [
    h("div", { class: "stat-row" }, stat(data.matches.length, "matches", data.matches.length ? "" : "amber"), stat(groups.size, "files with matches"), stat(data.files_scanned, "files scanned")),
    data.truncated ? h("div", { class: "callout warn" }, icon("alert"), h("div", { class: "body" }, "Results were truncated at the configured limit.")) : null,
    data.matches.length ? null : emptyNote(`No text files contain “${data.query}”. Secret files such as .env are never searched.`),
    [...groups.entries()].map(([path, matches]) => h("div", { class: "file-group" },
      h("div", { class: "fh" }, icon("file"), path, h("span", { class: "badge" }, String(matches.length))),
      h("pre", { class: "code" }, matches.map((match) => h("div", { class: "ln" }, h("span", String(match.line_number)), h("span", highlightText(match.line, data.query, data.case_sensitive))))),
    )),
  ]);
}

function pathList(title, items, tone, label) {
  if (!items || !items.length) return null;
  return h("li", h("div", { class: `lead ${tone}` }, icon("file")), h("div", { class: "content" }, h("div", { class: "title" }, `${title} (${items.length})`), h("div", { class: "chips" }, items.map((item) => h("span", { class: "chip static" }, label ? label(item) : item)))));
}

function renderGitStatus(data) {
  return h("div", [
    h("div", { class: "stat-row" },
      stat(data.branch || "detached", "branch"),
      stat(data.head_commit ? data.head_commit.slice(0, 7) : "none", "HEAD"),
      stat(data.is_clean ? "clean" : "changed", "working tree", data.is_clean ? "green" : "amber"),
      data.upstream ? stat(`↑${data.ahead ?? 0} ↓${data.behind ?? 0}`, data.upstream) : stat("none", "upstream"),
    ),
    data.is_clean ? h("div", { class: "callout success" }, icon("checkCircle"), h("div", { class: "body" }, "Nothing to commit. Every tracked file matches the last commit.")) : h("div", { class: "card" }, h("ul", { class: "list" },
      pathList("Staged", data.staged, "green", (item) => `${item.change}: ${item.path}`),
      pathList("Modified", data.modified, "amber"),
      pathList("Deleted", data.deleted, "red"),
      pathList("Untracked", data.untracked, "blue"),
      pathList("Conflicted", data.conflicted, "red"),
    )),
  ]);
}

export function commitTimeline(commits) {
  if (!commits || !commits.length) return emptyNote("No commits yet.");
  return h("ul", { class: "timeline" }, commits.map((commit) => h("li",
    h("div", { class: "subject" }, commit.subject),
    h("div", { class: "meta" }, h("span", { class: "hash" }, commit.short_hash), h("span", commit.author_name), h("span", { title: formatDate(commit.authored_at) }, relativeTime(commit.authored_at))),
  )));
}

function renderDiff(data) {
  return h("div", [
    h("div", { class: "stat-row" }, stat(data.files.length, "files changed"), stat(`+${data.files.reduce((s, f) => s + (f.additions || 0), 0)}`, "additions", "green"), stat(`−${data.files.reduce((s, f) => s + (f.deletions || 0), 0)}`, "deletions", "red"), stat(data.staged ? "staged" : "unstaged", "changes")),
    data.diff ? codeView(data.diff, { classify: classifyDiff }) : emptyNote(data.staged ? "No staged changes." : "No unstaged changes."),
    data.truncated ? h("div", { class: "callout warn" }, icon("alert"), h("div", { class: "body" }, "The patch was truncated at the configured size limit.")) : null,
  ]);
}

const TEST_TONE = { passed: "green", failed: "red", no_tests_collected: "amber" };

export function renderTests(data) {
  const tone = TEST_TONE[data.status] || "amber";
  const counts = data.counts || {};
  return h("div", [
    h("div", { class: `banner ${tone}` }, icon(tone === "green" ? "checkCircle" : tone === "red" ? "xCircle" : "alert", "lg"),
      h("div", h("div", { class: "big" }, data.status.replaceAll("_", " ")), h("div", { class: "muted small" }, data.summary_line || `exit code ${data.exit_code}`)),
      h("div", { class: "spacer" }), h("span", { class: "badge outline" }, icon("clock"), formatDuration(data.duration_seconds * 1000))),
    h("div", { class: "stat-row" }, stat(counts.passed ?? 0, "passed", "green"), stat(counts.failed ?? 0, "failed", counts.failed ? "red" : ""), stat(counts.errors ?? 0, "errors", counts.errors ? "red" : ""), stat(counts.skipped ?? 0, "skipped")),
    section("Command the server ran", h("pre", { class: "code plain wrap" }, data.command.join(" "))),
    section("pytest output", codeView(data.stdout || "(no output)", { classify: classifyPytest })),
    data.stderr ? section("stderr", h("pre", { class: "code plain wrap" }, data.stderr)) : null,
  ]);
}

const SEVERITY_TONE = { high: "red", medium: "amber", low: "blue", info: "" };

export function findingList(findings) {
  if (!findings || !findings.length) return h("div", { class: "callout success" }, icon("checkCircle"), h("div", { class: "body" }, "No findings. Every heuristic check passed."));
  return h("div", findings.map((finding) => h("div", { class: "finding" },
    h("div", { class: "ft" }, h("span", { class: `badge ${SEVERITY_TONE[finding.severity]}` }, finding.severity), finding.title),
    h("p", finding.explanation),
    h("p", { class: "rec" }, "→ ", finding.recommendation),
    finding.evidence ? h("code", finding.evidence) : null,
  )));
}

function renderQuality(data) {
  const bySeverity = (level) => data.findings.filter((finding) => finding.severity === level).length;
  return h("div", [
    h("div", { class: "stat-row" }, stat(data.findings.length, "findings", data.findings.length ? "amber" : "green"), stat(bySeverity("high"), "high", bySeverity("high") ? "red" : ""), stat(bySeverity("medium"), "medium"), stat(data.passed_checks.length, "checks passed", "green")),
    findingList(data.findings),
    section("Checks that passed", h("div", { class: "chips" }, data.passed_checks.map((check) => h("span", { class: "chip static" }, "✓ ", check)))),
    h("div", { class: "callout info" }, icon("info"), h("div", { class: "body" }, data.disclaimer)),
  ]);
}

function renderDependencies(data) {
  return h("div", [
    h("div", { class: "stat-row" }, stat(data.dependencies.length, "dependencies"), stat(data.sources.length, "manifest files"), stat(data.issues.length, "issues", data.issues.length ? "amber" : "green")),
    section("Manifests read", h("div", { class: "chips" }, data.sources.map((source) => h("span", { class: "chip static" }, `${source.path} · ${source.status}`)))),
    data.dependencies.length ? section("Declared dependencies", h("div", { class: "card table-wrap" }, h("table", { class: "table" },
      h("thead", h("tr", h("th", "Name"), h("th", "Version rule"), h("th", "Group"), h("th", "Declared in"))),
      h("tbody", data.dependencies.map((dep) => h("tr", h("td", { class: "mono" }, dep.name, dep.extras.length ? `[${dep.extras.join(",")}]` : ""), h("td", { class: "mono" }, dep.specifier || "any"), h("td", h("span", { class: "badge" }, dep.group)), h("td", { class: "mono faint" }, dep.source)))),
    ))) : emptyNote("No pyproject.toml or requirements files declare dependencies."),
    data.issues.length ? section("Issues", h("ul", { class: "list card" }, data.issues.map((issue) => h("li", h("div", { class: "lead amber" }, icon("alert")), h("div", { class: "content" }, h("div", { class: "title" }, issue.problem), h("div", { class: "desc mono" }, `${issue.source} · ${issue.location}`)))))) : null,
  ]);
}

function renderHealthCompact(data) {
  return h("div", [
    h("div", { class: "stat-row" },
      data.structure ? stat(data.structure.file_count, "files") : null,
      data.git ? stat(data.git.branch || "detached", "branch") : null,
      data.quality ? stat(data.quality.findings.length, "findings", data.quality.findings.length ? "amber" : "green") : null,
      data.dependencies ? stat(data.dependencies.dependencies.length, "dependencies") : null,
      data.tests ? stat(data.tests.status.replaceAll("_", " "), "tests", TEST_TONE[data.tests.status] || "amber") : stat("not run", "tests"),
    ),
    section("Observed facts", factList(data.observed_facts)),
    section("Recommendations", recommendationList(data.recommendations)),
    data.unavailable.length ? section("Unavailable sections", unavailableList(data.unavailable)) : null,
  ]);
}

export function factList(facts) {
  if (!facts || !facts.length) return emptyNote("No facts were reported.");
  return h("ul", { class: "list" }, facts.map((fact) => h("li", h("div", { class: "lead accent" }, icon("check")), h("div", { class: "content" }, fact))));
}

export function recommendationList(recommendations) {
  if (!recommendations || !recommendations.length) return h("div", { class: "card-body" }, h("div", { class: "callout success" }, icon("checkCircle"), h("div", { class: "body" }, "Nothing to recommend right now.")));
  return h("ul", { class: "list" }, recommendations.map((item) => h("li", h("div", { class: "lead amber" }, icon("sparkles")), h("div", { class: "content" }, h("div", item.text), h("div", { class: "desc" }, h("span", { class: "badge outline" }, `based on: ${item.based_on}`))))));
}

export function unavailableList(items) {
  return h("ul", { class: "list" }, items.map((item) => h("li", h("div", { class: "lead red" }, icon("alert")), h("div", { class: "content" }, h("div", { class: "title" }, item.section), h("div", { class: "desc mono" }, item.reason)))));
}

const RENDERERS = {
  inspect_project: renderProject,
  read_project_file: renderFile,
  search_codebase: renderSearch,
  get_git_status: renderGitStatus,
  get_recent_commits: (data) => h("div", { class: "card" }, commitTimeline(data.commits)),
  inspect_git_diff: renderDiff,
  run_project_tests: renderTests,
  analyze_project_quality: renderQuality,
  inspect_dependencies: renderDependencies,
  generate_project_health_report: renderHealthCompact,
};

export function errorCallout(outcome) {
  return h("div", { class: "callout danger" }, icon("shield"), h("div", { class: "body" },
    h("strong", outcome.code ? `Refused · ${outcome.code}` : "The server returned an error"),
    h("pre", outcome.message),
  ));
}

export function renderToolResult(name, outcome) {
  if (!outcome.ok) return errorCallout(outcome);
  const renderer = RENDERERS[name];
  if (!renderer || !outcome.data) return outcome.data ? jsonView(outcome.data) : h("pre", { class: "code plain wrap" }, outcome.text);
  try {
    return renderer(outcome.data);
  } catch (error) {
    return h("div", [h("div", { class: "callout warn" }, icon("alert"), h("div", { class: "body" }, `This result could not be drawn (${error.message}). Showing the raw data instead.`)), jsonView(outcome.data)]);
  }
}

const token = document.querySelector('meta[name="dashboard-token"]').content;

export class ApiError extends Error {}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      ...options,
      headers: { "x-dashboard-token": token, "content-type": "application/json", ...(options.headers || {}) },
    });
  } catch {
    throw new ApiError("The dashboard server is not reachable. Is the terminal window still open?");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(body.error || `Request failed with status ${response.status}.`);
  return body;
}

export const api = {
  state: () => request("/api/state"),
  openProject: (path) => request("/api/project", { method: "POST", body: JSON.stringify({ path }) }),
  openSample: () => request("/api/project", { method: "POST", body: JSON.stringify({ sample: true }) }),
  call: (kind, target, args = {}) =>
    request("/api/call", { method: "POST", body: JSON.stringify({ kind, target, arguments: args }) }),
  wire: (after) => request(`/api/wire?after=${encodeURIComponent(after)}`),
  clearWire: () => request("/api/wire/clear", { method: "POST", body: "{}" }),
  clientConfig: (client) => request(`/api/client-config?client=${encodeURIComponent(client)}`),
};

export function toolOutcome(response) {
  if (response.error) return { ok: false, message: response.error, code: errorCode(response.error) };
  const result = response.result || {};
  const text = (result.content || []).filter((block) => block.type === "text").map((block) => block.text).join("\n");
  if (result.isError) {
    const message = text.replace(/^Error executing tool [\w-]+: /, "");
    return { ok: false, message, code: errorCode(message) };
  }
  return { ok: true, data: result.structuredContent, text };
}

export function errorCode(message) {
  const match = /^([A-Z][A-Z_]{3,}):/.exec(message || "");
  if (match) return match[1];
  if (/validation error/i.test(message || "")) return "INPUT_VALIDATION";
  if (/^Unknown tool/i.test(message || "")) return "UNKNOWN_TOOL";
  return null;
}

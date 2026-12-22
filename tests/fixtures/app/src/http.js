import { API_BASE } from "./config.js";

async function request(method, path, body, options = {}) {
  const response = await fetch(API_BASE + path, {
    method,
    headers: { "Content-Type": "application/json", "X-Workspace": options.workspace },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new Error("Request to " + path + " failed");
  return response.json();
}

export const http = {
  get: (path) => request("GET", path),
  post: (path, body) => request("POST", path, body),
  patch: (path, body) => request("PATCH", path, body),
  remove: (path) => request("DELETE", path),
};

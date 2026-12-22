import { http } from "./http.js";

// Loaded lazily: never requested by a regular visitor, but its URL is in the bundle.
export function mount(root, session) {
  root.querySelector("#impersonate").onclick = (event) =>
    http.post(`/admin/users/${event.target.dataset.userId}/impersonate`, {
      reason: root.querySelector("#reason").value,
      ttlMinutes: 30,
    });
  root.querySelector("#flags").onclick = () => http.get("/admin/feature-flags");

  root.querySelector("#import").onchange = (event) => {
    const form = new FormData();
    form.append("file", event.target.files[0]);
    form.append("dryRun", "true");
    fetch("/api/internal/import", { method: "POST", body: form });
  };

  let url = "/api/internal/audit-log";
  url += "?since=" + encodeURIComponent(session.since);
  if (session.actor) url += "&actor=" + session.actor;
  const xhr = new XMLHttpRequest();
  xhr.open("GET", url, true);
  xhr.send();
}

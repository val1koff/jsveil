import { billing } from "./billing.js";
import { DOCS } from "./config.js";
import { teamMembers } from "./graphql.js";
import { getUser, listUsers, removeUser, updateRole } from "./users.js";

export const routes = [
  { path: "/", component: () => listUsers(1) },
  { path: "/settings/profile", component: () => getUser("me") },
  { path: "/admin/console", component: () => import("./admin.js") },
];

// Everything below looks like a path to a regular expression and is none.
const NOISE = {
  mime: ["application/json", "text/html", "image/svg+xml"],
  dates: ["MM/DD/YYYY", "DD/MM/YYYY HH:mm"],
  zones: ["America/New_York", "Europe/Moscow"],
  svg: "http://www.w3.org/2000/svg",
  icon: "/static/img/logo.svg",
  error: "Minified React error, see https://reactjs.org/docs/error-decoder.html",
  cache: new Map([["a/b", 1]]).get("a/b"),
  docs: DOCS,
};

const sentry = { dsn: "https://0123456789abcdef0123456789abcdef@o11.ingest.sentry.io/42" };
const storage = { accessKeyId: "AKIAQ7DEMO5FAKE3KEY2", bucket: "acme-demo-uploads" };

window.addEventListener("load", async () => {
  const session = window.__SESSION__;
  const user = await getUser(session.userId);
  await updateRole(user.id, "owner");
  document.querySelector("#delete").onclick = () => removeUser(user);
  document.querySelector("#refund").onclick = () => billing.refund(session.invoiceId, 100);
  await billing.invoices(user.accountId);
  await teamMembers(user.teamId);
  if (location.pathname.startsWith("/admin")) (await import("./admin.js")).mount(document.body, session);
  console.log(NOISE, sentry, storage, routes);
});

// East Lyme Records discussion forum: the server side.
// Runs as a Cloudflare Pages Function for every /api/* request (site/static/_routes.json keeps it off all other
// pages). Data lives in a D1 database bound as DB. People sign in with Google. Tables are created on first use.
//
// Settings (Cloudflare Pages project "eastlyme" > Settings > Variables and secrets / Bindings):
//   DB                    D1 binding to the forum database
//   GOOGLE_CLIENT_ID      Google OAuth client (web application)
//   GOOGLE_CLIENT_SECRET  its secret (type: secret)
//   ADMIN_EMAILS          comma-separated Google addresses of moderators
//   DEV_LOGIN             "1" only for local testing; also requires a localhost address

const SESSION_DAYS = 30;
const LIMITS = { postsPerHour: 20, threadsPerDay: 5, title: [3, 150], body: [1, 5000] };

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, google_sub TEXT UNIQUE NOT NULL, email TEXT NOT NULL,
     name TEXT NOT NULL, created TEXT NOT NULL, banned INTEGER NOT NULL DEFAULT 0)`,
  `CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires TEXT NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS threads (id INTEGER PRIMARY KEY, title TEXT NOT NULL, page TEXT UNIQUE,
     user_id INTEGER NOT NULL, created TEXT NOT NULL, last_post TEXT NOT NULL, post_count INTEGER NOT NULL DEFAULT 0,
     locked INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0)`,
  `CREATE TABLE IF NOT EXISTS posts (id INTEGER PRIMARY KEY, thread_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
     body TEXT NOT NULL, created TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0)`,
  `CREATE INDEX IF NOT EXISTS posts_thread ON posts (thread_id, id)`,
  `CREATE INDEX IF NOT EXISTS posts_user ON posts (user_id, created)`,
  `CREATE INDEX IF NOT EXISTS threads_last ON threads (last_post)`,
];
let schemaReady = false;

// ------------------------------------------------------------------ helpers

const json = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", ...headers },
  });
const fail = (status, error) => json({ error }, status);
const now = () => new Date().toISOString();
const hoursAgo = (h) => new Date(Date.now() - h * 3600e3).toISOString();

function cookies(request) {
  const out = {};
  for (const part of (request.headers.get("Cookie") || "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0) out[part.slice(0, i).trim()] = decodeURIComponent(part.slice(i + 1).trim());
  }
  return out;
}

function randomToken(bytes = 32) {
  const a = new Uint8Array(bytes);
  crypto.getRandomValues(a);
  return [...a].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function sha256(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

const cookie = (name, value, maxAge, path = "/") =>
  `${name}=${encodeURIComponent(value)}; Path=${path}; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Lax`;

// A safe place to send someone back to after signing in: a path on this site only.
const safeReturn = (r) => (typeof r === "string" && /^\/(?!\/)[^\s\\]*$/.test(r) && r.length < 500 ? r : "/forum/");
const validPage = (p) => typeof p === "string" && p.length < 400 && /^\/[A-Za-z0-9/_.~%()-]+$/.test(p);

// Public display name: first name and last initial, so full names and addresses are never shown.
function displayName(info) {
  const given = (info.given_name || (info.name || "").split(" ")[0] || "Resident").trim().slice(0, 40);
  const family = (info.family_name || "").trim();
  return family ? `${given} ${family[0].toUpperCase()}.` : given;
}

async function currentUser(env, request) {
  const token = cookies(request).elr_session;
  if (!token) return null;
  const row = await env.DB.prepare(
    `SELECT u.id, u.name, u.email, u.banned FROM sessions s JOIN users u ON u.id = s.user_id
     WHERE s.token_hash = ? AND s.expires > ?`,
  ).bind(await sha256(token), now()).first();
  if (!row) return null;
  const admins = (env.ADMIN_EMAILS || "").toLowerCase().split(",").map((s) => s.trim()).filter(Boolean);
  return { ...row, admin: admins.includes(row.email.toLowerCase()) };
}

async function startSession(env, userId, returnTo) {
  const token = randomToken();
  const expires = new Date(Date.now() + SESSION_DAYS * 86400e3).toISOString();
  await env.DB.batch([
    env.DB.prepare("DELETE FROM sessions WHERE expires < ?").bind(now()),
    env.DB.prepare("INSERT INTO sessions (token_hash, user_id, expires) VALUES (?, ?, ?)").bind(await sha256(token), userId, expires),
  ]);
  const h = new Headers({ Location: returnTo, "Cache-Control": "no-store" });
  h.append("Set-Cookie", cookie("elr_session", token, SESSION_DAYS * 86400));
  h.append("Set-Cookie", cookie("elr_oauth", "", 0, "/api/auth"));
  return new Response(null, { status: 302, headers: h });
}

async function upsertUser(env, sub, email, name) {
  await env.DB.prepare(
    `INSERT INTO users (google_sub, email, name, created) VALUES (?, ?, ?, ?)
     ON CONFLICT (google_sub) DO UPDATE SET email = excluded.email`,
  ).bind(sub, email, name, now()).run();
  return env.DB.prepare("SELECT id FROM users WHERE google_sub = ?").bind(sub).first();
}

async function readBody(request) {
  try {
    return await request.json();
  } catch {
    return {};
  }
}

function checkText(value, [min, max], what) {
  const v = typeof value === "string" ? value.replace(/\r\n/g, "\n").trim() : "";
  if (v.length < min) return [null, `${what} is too short.`];
  if (v.length > max) return [null, `${what} is too long (${max.toLocaleString()} characters at most).`];
  return [v, null];
}

async function rateLimited(env, user, newThread) {
  const posts = await env.DB.prepare("SELECT COUNT(*) AS n FROM posts WHERE user_id = ? AND created > ?")
    .bind(user.id, hoursAgo(1)).first();
  if (posts.n >= LIMITS.postsPerHour) return "You've posted a lot in the last hour. Please try again later.";
  if (newThread) {
    const t = await env.DB.prepare("SELECT COUNT(*) AS n FROM threads WHERE user_id = ? AND created > ?")
      .bind(user.id, hoursAgo(24)).first();
    if (t.n >= LIMITS.threadsPerDay) return "You've started several topics today. Please try again tomorrow.";
  }
  return null;
}

// ------------------------------------------------------------------ reading

async function threadView(env, thread, user) {
  if (!thread || (thread.hidden && !user?.admin)) return null;
  const { results } = await env.DB.prepare(
    `SELECT p.id, p.body, p.created, p.hidden, p.user_id, u.name, u.banned FROM posts p JOIN users u ON u.id = p.user_id
     WHERE p.thread_id = ? ORDER BY p.id LIMIT 1000`,
  ).bind(thread.id).all();
  return {
    id: thread.id, title: thread.title, page: thread.page, created: thread.created, locked: !!thread.locked,
    hidden: !!thread.hidden, author: thread.author,
    posts: results.map((p) => ({
      id: p.id, author: p.name, author_id: user?.admin ? p.user_id : undefined, author_banned: user?.admin ? !!p.banned : undefined,
      created: p.created, hidden: !!p.hidden, mine: user ? p.user_id === user.id : false,
      body: p.hidden && !user?.admin ? "" : p.body,
    })),
  };
}

const THREAD_SQL = `SELECT t.*, u.name AS author FROM threads t JOIN users u ON u.id = t.user_id`;

// ------------------------------------------------------------------ writing

async function addPost(env, user, threadId, body) {
  const t = now();
  const r = await env.DB.prepare("INSERT INTO posts (thread_id, user_id, body, created) VALUES (?, ?, ?, ?)")
    .bind(threadId, user.id, body, t).run();
  await env.DB.prepare("UPDATE threads SET post_count = post_count + 1, last_post = ? WHERE id = ?").bind(t, threadId).run();
  return r.meta.last_row_id;
}

// ------------------------------------------------------------------ router

export async function onRequest({ request, env, params }) {
  const url = new URL(request.url);
  const path = (params.path || []).join("/");
  const method = request.method;

  if (!env.DB) return fail(503, "The forum isn't set up yet.");
  if (!schemaReady) {
    await env.DB.batch(SCHEMA.map((s) => env.DB.prepare(s)));
    schemaReady = true;
  }

  // Writes must come from this site's own pages.
  if (method !== "GET" && method !== "HEAD") {
    const origin = request.headers.get("Origin");
    if (origin !== url.origin) return fail(403, "Request not allowed.");
  }

  const user = await currentUser(env, request);
  const devLogin = env.DEV_LOGIN === "1" && ["localhost", "127.0.0.1"].includes(url.hostname);

  // ---- sign in and out
  if (path === "auth/login" && method === "GET") {
    const back = safeReturn(url.searchParams.get("return"));
    if (!env.GOOGLE_CLIENT_ID) return fail(503, "Sign-in isn't set up yet.");
    const state = randomToken(16);
    const q = new URLSearchParams({
      client_id: env.GOOGLE_CLIENT_ID, redirect_uri: `${url.origin}/api/auth/callback`, response_type: "code",
      scope: "openid email profile", state, prompt: "select_account",
    });
    return new Response(null, {
      status: 302,
      headers: {
        Location: `https://accounts.google.com/o/oauth2/v2/auth?${q}`,
        "Set-Cookie": cookie("elr_oauth", `${state}|${back}`, 600, "/api/auth"),
        "Cache-Control": "no-store",
      },
    });
  }

  if (path === "auth/callback" && method === "GET") {
    const [state, back] = (cookies(request).elr_oauth || "").split("|");
    if (!state || state !== url.searchParams.get("state")) return fail(400, "Sign-in expired. Please try again.");
    const code = url.searchParams.get("code");
    if (!code) return fail(400, "Sign-in was cancelled.");
    const tok = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        code, client_id: env.GOOGLE_CLIENT_ID, client_secret: env.GOOGLE_CLIENT_SECRET,
        redirect_uri: `${url.origin}/api/auth/callback`, grant_type: "authorization_code",
      }),
    }).then((r) => r.json());
    if (!tok.access_token) return fail(400, "Google sign-in failed. Please try again.");
    const info = await fetch("https://openidconnect.googleapis.com/v1/userinfo", {
      headers: { Authorization: `Bearer ${tok.access_token}` },
    }).then((r) => r.json());
    if (!info.sub || !info.email || !info.email_verified) return fail(400, "Your Google account needs a verified email address.");
    const u = await upsertUser(env, `google:${info.sub}`, info.email, displayName(info));
    return startSession(env, u.id, safeReturn(back));
  }

  if (path === "auth/dev" && method === "GET" && devLogin) {
    const name = (url.searchParams.get("name") || "Test User").slice(0, 60);
    const email = url.searchParams.get("email") || "test@example.com";
    const [given, family] = name.split(" ");
    const u = await upsertUser(env, `dev:${email}`, email, displayName({ given_name: given, family_name: family }));
    return startSession(env, u.id, safeReturn(url.searchParams.get("return")));
  }

  if (path === "auth/logout" && method === "POST") {
    const token = cookies(request).elr_session;
    if (token) await env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(await sha256(token)).run();
    return json({ ok: true }, 200, { "Set-Cookie": cookie("elr_session", "", 0) });
  }

  if (path === "me" && method === "GET") {
    return json({
      signin: !!env.GOOGLE_CLIENT_ID || devLogin,
      user: user ? { id: user.id, name: user.name, admin: user.admin, banned: !!user.banned } : null,
    });
  }

  // ---- reading
  if (path === "threads" && method === "GET") {
    const page = url.searchParams.get("page");
    if (page !== null) {
      if (!validPage(page)) return fail(400, "Bad page.");
      const t = await env.DB.prepare(`${THREAD_SQL} WHERE t.page = ?`).bind(page).first();
      return json({ thread: await threadView(env, t, user) });
    }
    const offset = Math.max(0, parseInt(url.searchParams.get("offset") || "0", 10) || 0);
    const { results } = await env.DB.prepare(
      `${THREAD_SQL} WHERE t.hidden = 0 OR ? ORDER BY t.last_post DESC LIMIT 50 OFFSET ?`,
    ).bind(user?.admin ? 1 : 0, offset).all();
    return json({
      threads: results.map((t) => ({
        id: t.id, title: t.title, page: t.page, author: t.author, created: t.created, last_post: t.last_post,
        posts: t.post_count, locked: !!t.locked, hidden: !!t.hidden,
      })),
    });
  }

  let m = path.match(/^threads\/(\d+)$/);
  if (m && method === "GET") {
    const t = await env.DB.prepare(`${THREAD_SQL} WHERE t.id = ?`).bind(+m[1]).first();
    const view = await threadView(env, t, user);
    return view ? json({ thread: view }) : fail(404, "Topic not found.");
  }

  // ---- everything below needs a signed-in, non-banned user
  if (!user) return fail(401, "Please sign in first.");

  if (path === "threads" && method === "POST") {
    if (user.banned) return fail(403, "Your account can't post.");
    const data = await readBody(request);
    const [body, bodyErr] = checkText(data.body, LIMITS.body, "Your post");
    if (bodyErr) return fail(400, bodyErr);
    let title, page = null;
    if (data.page !== undefined && data.page !== null) {
      if (!validPage(data.page)) return fail(400, "Bad page.");
      page = data.page;
      const existing = await env.DB.prepare("SELECT id, locked, hidden FROM threads WHERE page = ?").bind(page).first();
      if (existing) {
        if ((existing.locked || existing.hidden) && !user.admin) return fail(403, "This discussion is closed.");
        const limited = await rateLimited(env, user, false);
        if (limited) return fail(429, limited);
        await addPost(env, user, existing.id, body);
        return json({ thread_id: existing.id });
      }
      title = (typeof data.title === "string" ? data.title.trim() : "").slice(0, LIMITS.title[1]) || page;
    } else {
      const [t, titleErr] = checkText(data.title, LIMITS.title, "The title");
      if (titleErr) return fail(400, titleErr);
      title = t;
    }
    const limited = await rateLimited(env, user, true);
    if (limited) return fail(429, limited);
    const t = now();
    const r = await env.DB.prepare(
      "INSERT INTO threads (title, page, user_id, created, last_post) VALUES (?, ?, ?, ?, ?)",
    ).bind(title, page, user.id, t, t).run();
    const id = r.meta.last_row_id;
    await addPost(env, user, id, body);
    return json({ thread_id: id }, 201);
  }

  m = path.match(/^threads\/(\d+)\/posts$/);
  if (m && method === "POST") {
    if (user.banned) return fail(403, "Your account can't post.");
    const t = await env.DB.prepare("SELECT id, locked, hidden FROM threads WHERE id = ?").bind(+m[1]).first();
    if (!t || (t.hidden && !user.admin)) return fail(404, "Topic not found.");
    if (t.locked && !user.admin) return fail(403, "This topic is locked.");
    const [body, bodyErr] = checkText((await readBody(request)).body, LIMITS.body, "Your post");
    if (bodyErr) return fail(400, bodyErr);
    const limited = await rateLimited(env, user, false);
    if (limited) return fail(429, limited);
    return json({ post_id: await addPost(env, user, t.id, body) }, 201);
  }

  // ---- moderation
  m = path.match(/^(posts|threads|users)\/(\d+)\/(hide|lock|ban)$/);
  if (m && method === "POST") {
    if (!user.admin) return fail(403, "Moderators only.");
    const [, kind, id, action] = m;
    const on = (await readBody(request)).on ? 1 : 0;
    const sql = {
      "posts/hide": "UPDATE posts SET hidden = ? WHERE id = ?",
      "threads/hide": "UPDATE threads SET hidden = ? WHERE id = ?",
      "threads/lock": "UPDATE threads SET locked = ? WHERE id = ?",
      "users/ban": "UPDATE users SET banned = ? WHERE id = ?",
    }[`${kind}/${action}`];
    if (!sql) return fail(404, "Not found.");
    await env.DB.prepare(sql).bind(on, +id).run();
    if (kind === "users" && on) await env.DB.prepare("DELETE FROM sessions WHERE user_id = ?").bind(+id).run();
    return json({ ok: true });
  }

  return fail(404, "Not found.");
}

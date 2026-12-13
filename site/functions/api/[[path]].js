// East Lyme Watch discussion forum: the server side.
// Runs as a Cloudflare Pages Function for every /api/* request (site/static/_routes.json keeps it off all other
// pages). Data lives in a D1 database bound as DB. Tables are created on first use.
//
// Sign-in is with passkeys (WebAuthn): no email, no password and no outside sign-in company. An account is a display
// name the person picks plus one or more passkeys. A recovery code (shown once, stored only as a hash) gets someone
// back in after losing their devices. New accounts' first posts wait for a moderator. Cloudflare Turnstile checks
// for bots at sign-up when its keys are set.
//
// Settings (Cloudflare Pages project "eastlyme" > Settings > Variables and secrets / Bindings):
//   DB                    D1 binding to the forum database
//   ADMIN_USERS           comma-separated account numbers of moderators (each account's number shows when signed in)
//   TURNSTILE_SITE_KEY    Cloudflare Turnstile widget site key (public)
//   TURNSTILE_SECRET      its secret key (type: secret)
//   RP_ID                 optional passkey domain; default: the site's host without "www."
//   DEV_LOGIN             "1" only for local testing; also requires a localhost address

const SESSION_DAYS = 30;
const LIMITS = { postsPerHour: 20, threadsPerDay: 5, title: [3, 150], body: [1, 5000], signupsPerHour: 30 };
const HELD_POSTS = 3; // a new account's posts wait for a moderator until this many have been approved
const CHALLENGE_MINUTES = 5;

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT UNIQUE NOT NULL,
     handle TEXT UNIQUE NOT NULL, recovery_hash TEXT, created TEXT NOT NULL, banned INTEGER NOT NULL DEFAULT 0)`,
  `CREATE TABLE IF NOT EXISTS passkeys (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, public_key TEXT NOT NULL,
     alg INTEGER NOT NULL, sign_count INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, last_used TEXT)`,
  `CREATE TABLE IF NOT EXISTS challenges (challenge TEXT PRIMARY KEY, purpose TEXT NOT NULL, data TEXT, expires TEXT NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires TEXT NOT NULL)`,
  `CREATE TABLE IF NOT EXISTS threads (id INTEGER PRIMARY KEY, title TEXT NOT NULL, page TEXT UNIQUE,
     user_id INTEGER NOT NULL, created TEXT NOT NULL, last_post TEXT NOT NULL, post_count INTEGER NOT NULL DEFAULT 0,
     locked INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0, pending INTEGER NOT NULL DEFAULT 0)`,
  `CREATE TABLE IF NOT EXISTS posts (id INTEGER PRIMARY KEY, thread_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
     body TEXT NOT NULL, created TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, pending INTEGER NOT NULL DEFAULT 0)`,
  `CREATE INDEX IF NOT EXISTS passkeys_user ON passkeys (user_id)`,
  `CREATE INDEX IF NOT EXISTS posts_thread ON posts (thread_id, id)`,
  `CREATE INDEX IF NOT EXISTS posts_user ON posts (user_id, created)`,
  `CREATE INDEX IF NOT EXISTS posts_pending ON posts (pending, id)`,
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

// A display name the person chooses. Letters, digits, spaces and . - _ ' only; nothing that looks official.
const RESERVED = /moderator|admin|official|town of|east ?lyme ?watch|selectm|police|eltownhall/i;
function checkName(value) {
  const v = typeof value === "string" ? value.normalize("NFKC").replace(/\s+/g, " ").trim() : "";
  if (v.length < 3 || v.length > 30) return [null, "Pick a name of 3 to 30 characters."];
  if (!/^[\p{L}\p{N}][\p{L}\p{N} ._'-]*$/u.test(v)) return [null, "Use letters, numbers, spaces and . - _ ' only."];
  if (RESERVED.test(v)) return [null, "That name could be mistaken for an official one. Please pick another."];
  return [v, null];
}
// Names that differ only in case, spaces or punctuation count as the same name.
const nameKey = (n) => n.toLowerCase().replace(/[\s._'-]+/g, "");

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

// ------------------------------------------------------------------ passkeys (WebAuthn, no libraries)

const b64u = {
  enc(buf) {
    let s = "";
    for (const b of new Uint8Array(buf)) s += String.fromCharCode(b);
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  },
  dec(str) {
    if (typeof str !== "string" || !/^[A-Za-z0-9_-]*$/.test(str)) throw new Error("bad base64url");
    const s = atob(str.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((str.length + 3) % 4));
    return Uint8Array.from(s, (c) => c.charCodeAt(0));
  },
};
const rpId = (env, url) => env.RP_ID || url.hostname.replace(/^www\./, "");
const sha256Bytes = async (bytes) => new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
const sameBytes = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

async function newChallenge(env, purpose, data = null) {
  const challenge = b64u.enc(crypto.getRandomValues(new Uint8Array(32)));
  const expires = new Date(Date.now() + CHALLENGE_MINUTES * 60e3).toISOString();
  await env.DB.batch([
    env.DB.prepare("DELETE FROM challenges WHERE expires < ?").bind(now()),
    env.DB.prepare("INSERT INTO challenges (challenge, purpose, data, expires) VALUES (?, ?, ?, ?)")
      .bind(challenge, purpose, data === null ? null : JSON.stringify(data), expires),
  ]);
  return challenge;
}

// Each challenge works once, for one purpose, within a few minutes.
async function takeChallenge(env, challenge, purpose) {
  if (typeof challenge !== "string") return null;
  const row = await env.DB.prepare("DELETE FROM challenges WHERE challenge = ? RETURNING purpose, data, expires")
    .bind(challenge).first();
  if (!row || row.purpose !== purpose || row.expires < now()) return null;
  return { data: row.data ? JSON.parse(row.data) : null };
}

// Checks shared by adding a passkey and signing in with one: the browser's client data (type, challenge, origin)
// and the authenticator data (this site, user present).
async function checkCeremony(env, url, cred, type, challenge) {
  const clientJSON = b64u.dec(cred.clientDataJSON);
  const client = JSON.parse(new TextDecoder().decode(clientJSON));
  if (client.type !== type) throw new Error("wrong ceremony");
  if (client.challenge !== challenge) throw new Error("wrong challenge");
  if (client.origin !== url.origin) throw new Error("wrong origin");
  const authData = b64u.dec(cred.authenticatorData);
  if (authData.length < 37) throw new Error("short authenticator data");
  if (!sameBytes(authData.slice(0, 32), await sha256Bytes(new TextEncoder().encode(rpId(env, url)))))
    throw new Error("wrong site");
  if (!(authData[32] & 0x01)) throw new Error("user not present");
  const signCount = ((authData[33] << 24) >>> 0) + (authData[34] << 16) + (authData[35] << 8) + authData[36];
  return { clientJSON, authData, signCount };
}

// WebAuthn ECDSA signatures are DER-encoded; WebCrypto wants r and s side by side.
function derToRaw(der) {
  if (der[0] !== 0x30) throw new Error("bad signature");
  let i = der[1] & 0x80 ? 2 + (der[1] & 0x7f) : 2;
  const part = () => {
    if (der[i] !== 0x02) throw new Error("bad signature");
    const len = der[i + 1];
    let v = der.slice(i + 2, i + 2 + len);
    i += 2 + len;
    while (v.length > 32 && v[0] === 0) v = v.slice(1);
    if (v.length > 32) throw new Error("bad signature");
    const out = new Uint8Array(32);
    out.set(v, 32 - v.length);
    return out;
  };
  const raw = new Uint8Array(64);
  raw.set(part());
  raw.set(part(), 32);
  return raw;
}

const ALGS = {
  [-7]: { imp: { name: "ECDSA", namedCurve: "P-256" }, ver: { name: "ECDSA", hash: "SHA-256" }, der: true },
  [-8]: { imp: { name: "Ed25519" }, ver: { name: "Ed25519" } },
  [-257]: { imp: { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, ver: { name: "RSASSA-PKCS1-v1_5" } },
};

async function verifySignature(alg, spki, signed, sig) {
  const a = ALGS[alg];
  if (!a) return false;
  const key = await crypto.subtle.importKey("spki", spki, a.imp, false, ["verify"]);
  return crypto.subtle.verify(a.ver, key, a.der ? derToRaw(sig) : sig, signed);
}

async function verifyTurnstile(env, request, token) {
  if (!env.TURNSTILE_SECRET) return true;
  if (typeof token !== "string" || !token) return false;
  const r = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", {
    method: "POST",
    body: new URLSearchParams({ secret: env.TURNSTILE_SECRET, response: token,
      remoteip: request.headers.get("CF-Connecting-IP") || "" }),
  }).then((x) => x.json()).catch(() => ({}));
  return r.success === true;
}

// Recovery codes: 80 random bits as five groups of four, e.g. 3F9A-0C2B-77D1-E4A0-5B6C. Stored only as a hash.
const recoveryCode = () => randomToken(10).toUpperCase().match(/.{4}/g).join("-");
const recoveryKey = (code) => (typeof code === "string" ? code.toUpperCase().replace(/[^0-9A-F]/g, "") : "");

async function newRecoveryCode(env, userId) {
  const code = recoveryCode();
  await env.DB.prepare("UPDATE users SET recovery_hash = ? WHERE id = ?").bind(await sha256(recoveryKey(code)), userId).run();
  return code;
}

async function savePasskey(env, url, userId, cred, challenge) {
  const { signCount } = await checkCeremony(env, url, cred, "webauthn.create", challenge);
  const id = cred.id, alg = cred.alg;
  if (typeof id !== "string" || !/^[A-Za-z0-9_-]{16,1400}$/.test(id)) throw new Error("bad credential id");
  if (!ALGS[alg]) throw new Error("unsupported key type");
  const spki = b64u.dec(cred.publicKey);
  await crypto.subtle.importKey("spki", spki, ALGS[alg].imp, false, ["verify"]); // must be a usable key
  await env.DB.prepare("INSERT INTO passkeys (id, user_id, public_key, alg, sign_count, created) VALUES (?, ?, ?, ?, ?, ?)")
    .bind(id, userId, b64u.enc(spki), alg, signCount, now()).run();
}

function registrationOptions(env, url, challenge, user, exclude = []) {
  return {
    challenge, rp: { id: rpId(env, url), name: "East Lyme Watch" },
    user: { id: user.handle, name: user.name, displayName: user.name },
    pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -8 }, { type: "public-key", alg: -257 }],
    authenticatorSelection: { residentKey: "required", requireResidentKey: true, userVerification: "preferred" },
    attestation: "none", timeout: CHALLENGE_MINUTES * 60e3,
    excludeCredentials: exclude.map((id) => ({ type: "public-key", id })),
  };
}

// ------------------------------------------------------------------ accounts and sessions

const adminIds = (env) => (env.ADMIN_USERS || "").split(",").map((s) => parseInt(s.trim(), 10)).filter((n) => n > 0);

async function currentUser(env, request) {
  const token = cookies(request).elr_session;
  if (!token) return null;
  const row = await env.DB.prepare(
    `SELECT u.id, u.name, u.banned FROM sessions s JOIN users u ON u.id = s.user_id
     WHERE s.token_hash = ? AND s.expires > ?`,
  ).bind(await sha256(token), now()).first();
  if (!row) return null;
  return { ...row, admin: adminIds(env).includes(row.id) };
}

// Signs someone in: a JSON answer (or, for the test-only dev login, a redirect) carrying the session cookie.
async function startSession(env, userId, data, redirect = null) {
  const token = randomToken();
  const expires = new Date(Date.now() + SESSION_DAYS * 86400e3).toISOString();
  await env.DB.batch([
    env.DB.prepare("DELETE FROM sessions WHERE expires < ?").bind(now()),
    env.DB.prepare("INSERT INTO sessions (token_hash, user_id, expires) VALUES (?, ?, ?)").bind(await sha256(token), userId, expires),
  ]);
  const set = cookie("elr_session", token, SESSION_DAYS * 86400);
  if (redirect) return new Response(null, { status: 302, headers: { Location: redirect, "Set-Cookie": set, "Cache-Control": "no-store" } });
  return json(data, 200, { "Set-Cookie": set });
}

async function createUser(env, name, handle = null) {
  handle = handle || b64u.enc(crypto.getRandomValues(new Uint8Array(16)));
  const r = await env.DB.prepare("INSERT INTO users (name, name_key, handle, created) VALUES (?, ?, ?, ?)")
    .bind(name, nameKey(name), handle, now()).run();
  return { id: r.meta.last_row_id, handle };
}

const nameTaken = async (env, name) => !!(await env.DB.prepare("SELECT 1 FROM users WHERE name_key = ?").bind(nameKey(name)).first());

// New accounts' posts wait for a moderator until HELD_POSTS of them have been approved.
async function mustHold(env, user) {
  if (user.admin) return false;
  const r = await env.DB.prepare("SELECT COUNT(*) AS n FROM posts WHERE user_id = ? AND pending = 0 AND hidden = 0")
    .bind(user.id).first();
  return r.n < HELD_POSTS;
}
const HELD_NOTE = "Thanks! A new account's first few posts are checked by a moderator before everyone can see them.";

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

// A topic or post waiting for approval is visible only to its author and moderators.
const canSeeThread = (t, user) => !!t && (!!user?.admin || (!t.hidden && (!t.pending || t.user_id === user?.id)));

async function threadView(env, thread, user) {
  if (!canSeeThread(thread, user)) return null;
  const { results } = await env.DB.prepare(
    `SELECT p.id, p.body, p.created, p.hidden, p.pending, p.user_id, u.name, u.banned FROM posts p
     JOIN users u ON u.id = p.user_id WHERE p.thread_id = ? AND (p.pending = 0 OR ? OR p.user_id = ?)
     ORDER BY p.id LIMIT 1000`,
  ).bind(thread.id, user?.admin ? 1 : 0, user?.id ?? 0).all();
  return {
    id: thread.id, title: thread.title, page: thread.page, created: thread.created, locked: !!thread.locked,
    hidden: !!thread.hidden, pending: !!thread.pending, author: thread.author,
    posts: results.map((p) => ({
      id: p.id, author: p.name, author_id: user?.admin ? p.user_id : undefined, author_banned: user?.admin ? !!p.banned : undefined,
      created: p.created, hidden: !!p.hidden, pending: !!p.pending, mine: user ? p.user_id === user.id : false,
      body: p.hidden && !user?.admin ? "" : p.body,
    })),
  };
}

const THREAD_SQL = `SELECT t.*, u.name AS author FROM threads t JOIN users u ON u.id = t.user_id`;

// ------------------------------------------------------------------ writing

async function addPost(env, user, threadId, body, held) {
  const t = now();
  const r = await env.DB.prepare("INSERT INTO posts (thread_id, user_id, body, created, pending) VALUES (?, ?, ?, ?, ?)")
    .bind(threadId, user.id, body, t, held ? 1 : 0).run();
  if (!held) await env.DB.prepare("UPDATE threads SET post_count = post_count + 1, last_post = ? WHERE id = ?").bind(t, threadId).run();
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
  const data = method === "POST" ? await readBody(request) : {};
  // Anything wrong with a passkey answer gets the same plain message; details are never shown.
  const passkeyStep = async (fn) => {
    try {
      return await fn();
    } catch {
      return fail(400, "That passkey couldn't be checked. Please try again.");
    }
  };

  // ---- sign up: pick a name, pass the bot check, make a passkey; get a recovery code
  if (path === "auth/register/options" && method === "POST") {
    const [name, nameErr] = checkName(data.name);
    if (nameErr) return fail(400, nameErr);
    if (!(await verifyTurnstile(env, request, data.turnstile))) return fail(400, "The bot check didn't pass. Please try again.");
    const recent = await env.DB.prepare("SELECT COUNT(*) AS n FROM users WHERE created > ?").bind(hoursAgo(1)).first();
    if (recent.n >= LIMITS.signupsPerHour) return fail(429, "Lots of people are signing up right now. Please try again later.");
    if (await nameTaken(env, name)) return fail(409, "That name is taken. Please pick another.");
    const handle = b64u.enc(crypto.getRandomValues(new Uint8Array(16)));
    const challenge = await newChallenge(env, "register", { name, handle });
    return json({ publicKey: registrationOptions(env, url, challenge, { handle, name }) });
  }

  if (path === "auth/register" && method === "POST") {
    const ch = await takeChallenge(env, data.challenge, "register");
    if (!ch) return fail(400, "Sign-up took too long. Please try again.");
    const { name, handle } = ch.data;
    if (await nameTaken(env, name)) return fail(409, "That name was just taken. Please pick another.");
    return passkeyStep(async () => {
      const cred = data.credential || {};
      await checkCeremony(env, url, cred, "webauthn.create", data.challenge); // before any account is made
      const u = await createUser(env, name, handle);
      try {
        await savePasskey(env, url, u.id, cred, data.challenge);
      } catch (e) {
        await env.DB.prepare("DELETE FROM users WHERE id = ?").bind(u.id).run();
        throw e;
      }
      const code = await newRecoveryCode(env, u.id);
      return startSession(env, u.id, { ok: true, id: u.id, name, recovery_code: code });
    });
  }

  // ---- sign in with a passkey (the browser offers the ones saved for this site)
  if (path === "auth/login/options" && method === "POST") {
    const challenge = await newChallenge(env, "login");
    return json({ publicKey: { challenge, rpId: rpId(env, url), userVerification: "preferred", allowCredentials: [],
      timeout: CHALLENGE_MINUTES * 60e3 } });
  }

  if (path === "auth/login" && method === "POST") {
    const cred = data.credential || {};
    if (!(await takeChallenge(env, data.challenge, "login"))) return fail(400, "Sign-in took too long. Please try again.");
    const key = typeof cred.id === "string" ? await env.DB.prepare(
      "SELECT p.*, u.handle FROM passkeys p JOIN users u ON u.id = p.user_id WHERE p.id = ?").bind(cred.id).first() : null;
    if (!key) return fail(400, "This passkey isn't registered here. If you lost the one you signed up with, use your recovery code.");
    return passkeyStep(async () => {
      const { clientJSON, authData, signCount } = await checkCeremony(env, url, cred, "webauthn.get", data.challenge);
      if (cred.userHandle && cred.userHandle !== key.handle) throw new Error("wrong user");
      const signed = new Uint8Array(authData.length + 32);
      signed.set(authData);
      signed.set(await sha256Bytes(clientJSON), authData.length);
      if (!(await verifySignature(key.alg, b64u.dec(key.public_key), signed, b64u.dec(cred.signature))))
        throw new Error("bad signature");
      // A counter that goes backwards means a copied key. Synced passkeys always report 0.
      if ((signCount || key.sign_count) && signCount <= key.sign_count) throw new Error("counter went backwards");
      await env.DB.prepare("UPDATE passkeys SET sign_count = ?, last_used = ? WHERE id = ?").bind(signCount, now(), key.id).run();
      return startSession(env, key.user_id, { ok: true });
    });
  }

  // ---- lost every device: name + recovery code signs in once and gives a new code
  if (path === "auth/recover" && method === "POST") {
    const [name] = checkName(data.name);
    const k = recoveryKey(data.code);
    const nope = fail(400, "That name and recovery code don't match.");
    if (!name || k.length !== 20) return nope;
    const u = await env.DB.prepare("SELECT id, recovery_hash FROM users WHERE name_key = ?").bind(nameKey(name)).first();
    if (!u || !u.recovery_hash || u.recovery_hash !== (await sha256(k))) return nope;
    const code = await newRecoveryCode(env, u.id);
    return startSession(env, u.id, { ok: true, recovery_code: code });
  }

  // ---- test-only sign-in (DEV_LOGIN=1 on localhost)
  if (path === "auth/dev" && method === "GET" && devLogin) {
    const [name, nameErr] = checkName(url.searchParams.get("name") || "Test User");
    if (nameErr) return fail(400, nameErr);
    let u = await env.DB.prepare("SELECT id FROM users WHERE name_key = ?").bind(nameKey(name)).first();
    if (!u) u = await createUser(env, name);
    return startSession(env, u.id, null, safeReturn(url.searchParams.get("return")));
  }

  if (path === "auth/logout" && method === "POST") {
    const token = cookies(request).elr_session;
    if (token) await env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(await sha256(token)).run();
    return json({ ok: true }, 200, { "Set-Cookie": cookie("elr_session", "", 0) });
  }

  if (path === "me" && method === "GET") {
    let passkeys = 0;
    if (user) passkeys = (await env.DB.prepare("SELECT COUNT(*) AS n FROM passkeys WHERE user_id = ?").bind(user.id).first()).n;
    return json({
      signin: true, turnstile: env.TURNSTILE_SITE_KEY || null,
      user: user ? { id: user.id, name: user.name, admin: user.admin, banned: !!user.banned, passkeys } : null,
    });
  }

  // ---- reading
  if (path === "threads" && method === "GET") {
    const page = url.searchParams.get("page");
    if (page !== null) {
      if (!validPage(page)) return fail(400, "Bad page.");
      const t = await env.DB.prepare(`${THREAD_SQL} WHERE t.page = ?`).bind(page).first();
      const view = await threadView(env, t, user);
      // Someone else's discussion of this page is waiting for approval: say so rather than offer a second one.
      return json({ thread: view, waiting: !!t && !view && !!t.pending && !t.hidden });
    }
    const offset = Math.max(0, parseInt(url.searchParams.get("offset") || "0", 10) || 0);
    const { results } = await env.DB.prepare(
      `${THREAD_SQL} WHERE (t.hidden = 0 AND (t.pending = 0 OR t.user_id = ?)) OR ?
       ORDER BY t.last_post DESC LIMIT 50 OFFSET ?`,
    ).bind(user?.id ?? 0, user?.admin ? 1 : 0, offset).all();
    return json({
      threads: results.map((t) => ({
        id: t.id, title: t.title, page: t.page, author: t.author, created: t.created, last_post: t.last_post,
        posts: t.post_count, locked: !!t.locked, hidden: !!t.hidden, pending: !!t.pending,
      })),
    });
  }

  let m = path.match(/^threads\/(\d+)$/);
  if (m && method === "GET") {
    const t = await env.DB.prepare(`${THREAD_SQL} WHERE t.id = ?`).bind(+m[1]).first();
    const view = await threadView(env, t, user);
    return view ? json({ thread: view }) : fail(404, "Topic not found.");
  }

  // ---- everything below needs a signed-in user
  if (!user) return fail(401, "Please sign in first.");

  // ---- more devices, and a fresh recovery code
  if (path === "auth/passkey/options" && method === "POST") {
    const u = await env.DB.prepare("SELECT handle FROM users WHERE id = ?").bind(user.id).first();
    const { results } = await env.DB.prepare("SELECT id FROM passkeys WHERE user_id = ?").bind(user.id).all();
    const challenge = await newChallenge(env, "add", { user: user.id });
    return json({ publicKey: registrationOptions(env, url, challenge, { handle: u.handle, name: user.name }, results.map((r) => r.id)) });
  }

  if (path === "auth/passkey" && method === "POST") {
    const ch = await takeChallenge(env, data.challenge, "add");
    if (!ch || ch.data.user !== user.id) return fail(400, "That took too long. Please try again.");
    return passkeyStep(async () => {
      await savePasskey(env, url, user.id, data.credential || {}, data.challenge);
      return json({ ok: true });
    });
  }

  if (path === "auth/recovery-code" && method === "POST") {
    return json({ recovery_code: await newRecoveryCode(env, user.id) });
  }

  // ---- posting
  if (path === "threads" && method === "POST") {
    if (user.banned) return fail(403, "Your account can't post.");
    const [body, bodyErr] = checkText(data.body, LIMITS.body, "Your post");
    if (bodyErr) return fail(400, bodyErr);
    const held = await mustHold(env, user);
    let title, page = null;
    if (data.page !== undefined && data.page !== null) {
      if (!validPage(data.page)) return fail(400, "Bad page.");
      page = data.page;
      const existing = await env.DB.prepare("SELECT id, locked, hidden, pending, user_id FROM threads WHERE page = ?").bind(page).first();
      if (existing) {
        if ((existing.locked || existing.hidden) && !user.admin) return fail(403, "This discussion is closed.");
        if (!canSeeThread(existing, user)) return fail(409, "Someone just started this discussion. It appears once a moderator approves it.");
        const limited = await rateLimited(env, user, false);
        if (limited) return fail(429, limited);
        await addPost(env, user, existing.id, body, held);
        return json({ thread_id: existing.id, held, note: held ? HELD_NOTE : undefined });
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
      "INSERT INTO threads (title, page, user_id, created, last_post, pending) VALUES (?, ?, ?, ?, ?, ?)",
    ).bind(title, page, user.id, t, t, held ? 1 : 0).run();
    const id = r.meta.last_row_id;
    await addPost(env, user, id, body, held);
    return json({ thread_id: id, held, note: held ? HELD_NOTE : undefined }, 201);
  }

  m = path.match(/^threads\/(\d+)\/posts$/);
  if (m && method === "POST") {
    if (user.banned) return fail(403, "Your account can't post.");
    const t = await env.DB.prepare("SELECT id, locked, hidden, pending, user_id FROM threads WHERE id = ?").bind(+m[1]).first();
    if (!canSeeThread(t, user)) return fail(404, "Topic not found.");
    if (t.locked && !user.admin) return fail(403, "This topic is locked.");
    const [body, bodyErr] = checkText(data.body, LIMITS.body, "Your post");
    if (bodyErr) return fail(400, bodyErr);
    const limited = await rateLimited(env, user, false);
    if (limited) return fail(429, limited);
    const held = await mustHold(env, user);
    return json({ post_id: await addPost(env, user, t.id, body, held), held, note: held ? HELD_NOTE : undefined }, 201);
  }

  // ---- moderation
  if (path === "pending" && method === "GET") {
    if (!user.admin) return fail(403, "Moderators only.");
    const { results } = await env.DB.prepare(
      `SELECT p.id, p.body, p.created, p.thread_id, t.title, u.name, u.id AS uid, u.banned FROM posts p
       JOIN threads t ON t.id = p.thread_id JOIN users u ON u.id = p.user_id
       WHERE p.pending = 1 AND p.hidden = 0 ORDER BY p.id LIMIT 200`).all();
    return json({ posts: results.map((p) => ({ id: p.id, body: p.body, created: p.created, thread_id: p.thread_id,
      title: p.title, author: p.name, author_id: p.uid, author_banned: !!p.banned })) });
  }

  m = path.match(/^posts\/(\d+)\/approve$/);
  if (m && method === "POST") {
    if (!user.admin) return fail(403, "Moderators only.");
    const p = await env.DB.prepare("SELECT id, thread_id, created FROM posts WHERE id = ? AND pending = 1").bind(+m[1]).first();
    if (p) await env.DB.batch([
      env.DB.prepare("UPDATE posts SET pending = 0 WHERE id = ?").bind(p.id),
      env.DB.prepare("UPDATE threads SET pending = 0, post_count = post_count + 1, last_post = MAX(last_post, ?) WHERE id = ?")
        .bind(p.created, p.thread_id),
    ]);
    return json({ ok: true });
  }

  m = path.match(/^(posts|threads|users)\/(\d+)\/(hide|lock|ban)$/);
  if (m && method === "POST") {
    if (!user.admin) return fail(403, "Moderators only.");
    const [, kind, id, action] = m;
    const on = data.on ? 1 : 0;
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

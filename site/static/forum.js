// East Lyme Watch discussion forum: the browser side. Talks to /api/ (site/functions/api/[[path]].js).
// Three places use it: the forum index (#forum-list), a topic page (#forum-thread) and the discussion box at the
// bottom of document and FOIA pages (#discuss). Everything is built with DOM methods; post text is never HTML.
// Accounts use passkeys: a display name plus a key kept on the person's phone or computer. No email, no password.
(function () {
  "use strict";

  const api = async (path, opts = {}) => {
    const res = await fetch("/api/" + path, {
      credentials: "same-origin",
      headers: opts.body ? { "Content-Type": "application/json" } : {},
      ...opts,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    let data = {};
    try { data = await res.json(); } catch (e) { /* not JSON */ }
    if (!res.ok) throw new Error(data.error || "Something went wrong (" + res.status + ").");
    return data;
  };
  const post = (path, body) => api(path, { method: "POST", body: body || {} });

  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
      e.append(kid instanceof Node ? kid : String(kid));
    return e;
  }

  // replaceChildren() turns a null or false child into the text "null"/"false", so drop them first
  const fill = (root, ...kids) =>
    root.replaceChildren(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function when(iso) {
    const d = new Date(iso), s = (Date.now() - d) / 1000;
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago";
    if (s < 7 * 86400) return Math.floor(s / 86400) + " d ago";
    return MONTHS[d.getMonth()] + " " + d.getDate() + ", " + d.getFullYear();
  }

  // Post text: paragraphs, line breaks and links. Nothing else is interpreted.
  function renderBody(text) {
    const wrap = el("div", { class: "pbody" });
    for (const para of text.split(/\n{2,}/)) {
      const p = el("p");
      para.split("\n").forEach((line, i) => {
        if (i) p.append(el("br"));
        let last = 0;
        const re = /https?:\/\/[^\s<>"]+[^\s<>".,;:!?)\]]/g;
        let m;
        while ((m = re.exec(line))) {
          p.append(line.slice(last, m.index));
          p.append(el("a", { href: m[0], rel: "nofollow ugc noopener", target: "_blank" }, m[0]));
          last = m.index + m[0].length;
        }
        p.append(line.slice(last));
      });
      wrap.append(p);
    }
    return wrap;
  }

  // ------------------------------------------------------------------ passkeys

  const b64u = {
    enc(buf) {
      let s = "";
      for (const b of new Uint8Array(buf)) s += String.fromCharCode(b);
      return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    },
    dec(str) {
      const s = atob(str.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((str.length + 3) % 4));
      return Uint8Array.from(s, (c) => c.charCodeAt(0));
    },
  };
  const passkeysWork = () => !!(window.PublicKeyCredential && navigator.credentials && navigator.credentials.create);

  function plainError(x) {
    if (x && (x.name === "NotAllowedError" || x.name === "AbortError")) return new Error("Cancelled. Please try again when you're ready.");
    if (x && x.name === "InvalidStateError") return new Error("This device already has a passkey for your account.");
    return x instanceof Error ? x : new Error(String(x));
  }

  // Makes a new passkey from the server's options; returns what the server needs to check and keep.
  async function makePasskey(options) {
    const o = options.publicKey;
    const cred = await navigator.credentials.create({ publicKey: {
      ...o, challenge: b64u.dec(o.challenge), user: { ...o.user, id: b64u.dec(o.user.id) },
      excludeCredentials: (o.excludeCredentials || []).map((c) => ({ ...c, id: b64u.dec(c.id) })),
    } }).catch((x) => { throw plainError(x); });
    const r = cred.response;
    if (!r.getPublicKey || !r.getAuthenticatorData) throw new Error("This browser is too old for passkeys. Please update it and try again.");
    const pub = r.getPublicKey();
    if (!pub) throw new Error("This device made a kind of passkey the forum can't use. Please try another device.");
    return { id: cred.id, alg: r.getPublicKeyAlgorithm(), publicKey: b64u.enc(pub),
      clientDataJSON: b64u.enc(r.clientDataJSON), authenticatorData: b64u.enc(r.getAuthenticatorData()) };
  }

  async function usePasskey(options) {
    const o = options.publicKey;
    const cred = await navigator.credentials.get({ publicKey: { ...o, challenge: b64u.dec(o.challenge) } })
      .catch((x) => { throw plainError(x); });
    const r = cred.response;
    return { id: cred.id, clientDataJSON: b64u.enc(r.clientDataJSON), authenticatorData: b64u.enc(r.authenticatorData),
      signature: b64u.enc(r.signature), userHandle: r.userHandle ? b64u.enc(r.userHandle) : null };
  }

  // Cloudflare Turnstile bot check at sign-up, loaded only when someone opens the sign-up form.
  let turnstileLoad = null;
  function turnstileWidget(siteKey) {
    const box = el("div", { class: "turnstile" });
    let token = null;
    if (!siteKey) return { box, token: () => "" };
    turnstileLoad = turnstileLoad || new Promise((ok, bad) => {
      window.__elrTurnstile = ok;
      document.head.append(el("script", { src: "https://challenges.cloudflare.com/turnstile/v0/api.js?onload=__elrTurnstile&render=explicit", async: true, onerror: bad }));
    });
    turnstileLoad.then(() => window.turnstile.render(box, { sitekey: siteKey, callback: (t) => { token = t; },
      "expired-callback": () => { token = null; } })).catch(() => box.append("The bot check couldn't load. Please reload the page."));
    return { box, token: () => token, reset: () => { token = null; if (window.turnstile) window.turnstile.reset(box); } };
  }

  // ------------------------------------------------------------------ account panel

  let me = { signin: false, user: null };

  function errorBox() { return el("p", { class: "ferr", role: "alert", hidden: true }); }
  function showError(box, err) { box.textContent = err.message || String(err); box.hidden = false; }

  // Shows a recovery code once, until the person says they've saved it.
  function recoveryNotice(code, intro) {
    return new Promise((done) => {
      const box = el("div", { class: "recovery", role: "dialog", "aria-label": "Your recovery code" },
        el("p", {}, el("b", {}, intro)),
        el("p", {}, "If you ever lose every device with your passkey, this code and your name get you back in. ",
          "Save it somewhere safe, such as a password manager or on paper. It's shown only now, and works once."),
        el("p", { class: "code" }, code),
        el("button", { type: "button", onclick: () => { box.remove(); done(); } }, "I've saved it"));
      document.body.append(box);
      box.querySelector("button").focus();
    });
  }

  function signUpForm() {
    const name = el("input", { type: "text", minlength: 3, maxlength: 30, required: true, autocomplete: "nickname",
      "aria-label": "Name to show on your posts", placeholder: "Name to show on your posts" });
    const ts = turnstileWidget(me.turnstile);
    const err = errorBox();
    const btn = el("button", { type: "submit" }, "Create account");
    return el("form", { class: "fauth", onsubmit: async (e) => {
      e.preventDefault(); btn.disabled = true; err.hidden = true;
      try {
        if (me.turnstile && !ts.token()) throw new Error("Please finish the bot check first.");
        const opts = await post("auth/register/options", { name: name.value, turnstile: ts.token() });
        const credential = await makePasskey(opts);
        const r = await post("auth/register", { challenge: opts.publicKey.challenge, credential });
        await recoveryNotice(r.recovery_code, "Welcome, " + r.name + "! Your account is ready.");
        location.reload();
      } catch (x) { showError(err, x); btn.disabled = false; if (ts.reset) ts.reset(); }
    } },
      el("p", { class: "small" }, "Pick the name others will see. Your phone or computer then makes a passkey for this site ",
        "(you confirm with your face, fingerprint or device PIN). No email or password, and nothing about you leaves your device."),
      name, ts.box, err, el("div", { class: "frow" }, btn));
  }

  function recoverForm() {
    const name = el("input", { type: "text", maxlength: 30, required: true, "aria-label": "Your name on the forum", placeholder: "Your name on the forum" });
    const code = el("input", { type: "text", maxlength: 40, required: true, autocomplete: "off", spellcheck: "false",
      "aria-label": "Recovery code", placeholder: "Recovery code, e.g. 3F9A-0C2B-77D1-E4A0-5B6C" });
    const err = errorBox();
    const btn = el("button", { type: "submit" }, "Sign in with recovery code");
    return el("form", { class: "fauth", onsubmit: async (e) => {
      e.preventDefault(); btn.disabled = true; err.hidden = true;
      try {
        const r = await post("auth/recover", { name: name.value, code: code.value });
        await recoveryNotice(r.recovery_code, "You're signed in. Your old code no longer works; here is a new one.");
        location.reload();
      } catch (x) { showError(err, x); btn.disabled = false; }
    } }, el("p", { class: "small" }, "Lost the device with your passkey? Use the code you saved when you signed up. ",
      "Then add a passkey on this device so you can sign in normally."), name, code, err, el("div", { class: "frow" }, btn));
  }

  async function signIn(err) {
    err.hidden = true;
    try {
      const opts = await post("auth/login/options");
      const credential = await usePasskey(opts);
      await post("auth/login", { challenge: opts.publicKey.challenge, credential });
      location.reload();
    } catch (x) { showError(err, plainError(x)); }
  }

  function accountBar() {
    if (!me.signin) return el("p", { class: "small" }, "Discussion opens soon.");
    if (!me.user) {
      if (!passkeysWork()) return el("p", { class: "small" },
        "Joining the discussion needs a browser with passkeys (any recent phone, Windows, Mac or Chromebook browser). You can still read everything.");
      const err = errorBox();
      return el("div", { class: "fbar" },
        el("p", {}, el("button", { type: "button", class: "btn", onclick: () => signIn(err) }, "Sign in with a passkey"),
          el("span", { class: "small" }, " to join the discussion. No email or password.")),
        err,
        el("details", {}, el("summary", {}, "New here? Create an account"), signUpForm()),
        el("details", {}, el("summary", {}, "Lost your device? Use your recovery code"), recoverForm()));
    }
    const u = me.user, err = errorBox();
    const addDevice = el("button", { class: "linklike", type: "button", onclick: async () => {
      err.hidden = true;
      try {
        const opts = await post("auth/passkey/options");
        await post("auth/passkey", { challenge: opts.publicKey.challenge, credential: await makePasskey(opts) });
        alert("Passkey added. You can now sign in from that device too.");
        location.reload();
      } catch (x) { showError(err, x); }
    } }, "Add a passkey on another device");
    const newCode = el("button", { class: "linklike", type: "button", onclick: async () => {
      if (!confirm("Make a new recovery code? Your current one will stop working.")) return;
      try { await recoveryNotice((await post("auth/recovery-code")).recovery_code, "Here is your new recovery code."); }
      catch (x) { showError(err, x); }
    } }, "New recovery code");
    return el("div", { class: "fbar small" },
      el("p", {}, "Signed in as ", el("b", {}, u.name), u.admin ? " (moderator)" : "", " · account #" + u.id + " · ",
        el("button", { class: "linklike", type: "button", onclick: async () => { await post("auth/logout"); location.reload(); } }, "Sign out")),
      el("details", {}, el("summary", {}, "Your account"),
        el("p", {}, "Passkeys: " + u.passkeys + ". ", passkeysWork() ? addDevice : null, " · ", newCode),
        el("p", {}, "Your account has only your name and your passkeys' public halves. Nothing else about you is stored.")),
      err);
  }

  // ------------------------------------------------------------------ posting and reading

  // After a post: a new account's post waits for a moderator, so say so before reloading.
  function afterPost(r) {
    if (r && r.held) alert(r.note || "Thanks! A moderator will check your post before everyone can see it.");
  }

  function composer({ withTitle, placeholder, submitLabel, onSubmit }) {
    if (!me.user) return null;
    if (me.user.banned) return el("p", { class: "small" }, "Your account can't post.");
    const title = withTitle ? el("input", { type: "text", maxlength: 150, placeholder: "Title", "aria-label": "Title", required: true }) : null;
    const body = el("textarea", { rows: 5, maxlength: 5000, placeholder, "aria-label": "Your post", required: true });
    const err = errorBox();
    const btn = el("button", { type: "submit" }, submitLabel);
    const form = el("form", { class: "fcompose", onsubmit: async (e) => {
      e.preventDefault();
      btn.disabled = true; err.hidden = true;
      try { await onSubmit(title ? title.value : null, body.value); }
      catch (x) { showError(err, x); btn.disabled = false; }
    } }, title, body, err,
      el("div", { class: "frow" }, btn,
        el("span", { class: "small" }, "Be civil and stick to public business. Links are fine; personal attacks and personal information are not.")));
    return form;
  }

  function modButton(label, path, body) {
    return el("button", { class: "linklike", type: "button", onclick: async () => {
      if (!confirm(label + "?")) return;
      try { await post(path, body); location.reload(); } catch (x) { alert(x.message); }
    } }, label);
  }

  function postList(thread) {
    const admin = me.user && me.user.admin;
    return el("ol", { class: "posts" }, thread.posts.map((p) => el("li", { class: "post" + (p.hidden ? " hidden" : "") + (p.pending ? " pending" : ""), id: "p" + p.id },
      el("div", { class: "pmeta" }, el("b", {}, p.author), " · ",
        el("a", { href: "#p" + p.id, class: "plink" }, when(p.created)),
        p.pending ? el("span", { class: "tag" }, admin ? "waiting for approval" : "only you can see this until a moderator approves it") : null,
        p.hidden ? el("span", { class: "tag" }, "hidden") : null,
        admin ? el("span", { class: "mod" },
          p.pending ? modButton("Approve post", "posts/" + p.id + "/approve") : null,
          modButton(p.hidden ? "Unhide post" : "Hide post", "posts/" + p.id + "/hide", { on: !p.hidden }),
          p.author_id !== undefined ? modButton(p.author_banned ? "Unban " + p.author : "Ban " + p.author,
            "users/" + p.author_id + "/ban", { on: !p.author_banned }) : null) : null),
      p.hidden && !p.body ? el("p", { class: "small" }, "Hidden by a moderator.") : renderBody(p.body))));
  }

  function threadMod(thread) {
    if (!me.user || !me.user.admin) return null;
    return el("p", { class: "mod small" }, "Moderator: ",
      modButton(thread.locked ? "Unlock topic" : "Lock topic", "threads/" + thread.id + "/lock", { on: !thread.locked }), " · ",
      modButton(thread.hidden ? "Unhide topic" : "Hide topic", "threads/" + thread.id + "/hide", { on: !thread.hidden }));
  }

  // Moderators: posts from new accounts waiting for approval.
  async function approvalQueue() {
    if (!me.user || !me.user.admin) return null;
    const { posts } = await api("pending");
    if (!posts.length) return el("p", { class: "small" }, "Nothing is waiting for approval.");
    return el("details", { class: "queue", open: true }, el("summary", {}, posts.length + " post" + (posts.length === 1 ? "" : "s") + " waiting for approval"),
      el("ol", { class: "posts" }, posts.map((p) => el("li", { class: "post pending" },
        el("div", { class: "pmeta" }, el("b", {}, p.author), " in ", el("a", { href: "/forum/t/?id=" + p.thread_id }, p.title), " · " + when(p.created),
          el("span", { class: "mod" }, modButton("Approve post", "posts/" + p.id + "/approve"),
            modButton("Hide post", "posts/" + p.id + "/hide", { on: true }),
            modButton(p.author_banned ? "Unban " + p.author : "Ban " + p.author, "users/" + p.author_id + "/ban", { on: !p.author_banned }))),
        renderBody(p.body)))));
  }

  // ---- forum index
  async function forumIndex(root) {
    const data = await api("threads");
    fill(root, accountBar());
    const q = await approvalQueue();
    if (q) root.append(q);
    const c = composer({ withTitle: true, placeholder: "What would you like to discuss?", submitLabel: "Start topic",
      onSubmit: async (title, body) => {
        const r = await post("threads", { title, body });
        afterPost(r);
        location.href = "/forum/t/?id=" + r.thread_id;
      } });
    if (c) root.append(el("details", { class: "newtopic" }, el("summary", {}, "Start a new topic"), c));
    if (!data.threads.length) { root.append(el("p", {}, "No topics yet. Start the first one.")); return; }
    root.append(el("ul", { class: "tlist" }, data.threads.map((t) => el("li", {},
      el("a", { href: "/forum/t/?id=" + t.id, class: "ttitle" }, t.title),
      el("span", { class: "tmeta" },
        t.page ? el("span", { class: "tag" }, "document") : null,
        t.pending ? el("span", { class: "tag" }, "waiting for approval") : null,
        t.locked ? el("span", { class: "tag" }, "locked") : null,
        t.hidden ? el("span", { class: "tag" }, "hidden") : null,
        t.posts + (t.posts === 1 ? " post" : " posts") + " · started by " + t.author + " · last post " + when(t.last_post))))));
  }

  // ---- one topic
  async function topicPage(root) {
    const id = new URLSearchParams(location.search).get("id");
    if (!/^\d+$/.test(id || "")) { root.textContent = "Topic not found."; return; }
    const { thread } = await api("threads/" + id);
    document.title = thread.title + " · Forum · East Lyme Watch";
    fill(root, 
      el("p", { class: "kicker" }, thread.page ? "Discussion of a document" : "Forum topic"),
      el("h1", {}, thread.title),
      thread.pending ? el("p", { class: "small" }, "This topic appears to everyone once a moderator approves it.") : null,
      thread.page ? el("p", {}, el("a", { href: thread.page }, "Open the document this discussion is about")) : null,
      threadMod(thread), postList(thread), accountBar(),
      thread.locked ? el("p", { class: "small" }, "This topic is locked.") :
        composer({ placeholder: "Write a reply", submitLabel: "Reply", onSubmit: async (_, body) => {
          afterPost(await post("threads/" + thread.id + "/posts", { body })); location.reload();
        } }));
  }

  // ---- discussion box on a document or FOIA page
  async function discussBox(root) {
    const page = root.dataset.page, title = root.dataset.title;
    const { thread, waiting } = await api("threads?page=" + encodeURIComponent(page));
    const head = el("h2", {}, "Discussion");
    if (!thread) {
      fill(root, head,
        el("p", { class: "small" }, waiting ? "A discussion of this document is waiting for a moderator's approval."
          : "No one has commented on this document yet."), accountBar(),
        waiting ? null : composer({ placeholder: "Start the discussion of this document", submitLabel: "Post",
          onSubmit: async (_, body) => { afterPost(await post("threads", { page, title, body })); location.reload(); } }));
      return;
    }
    fill(root, head,
      el("p", { class: "small" }, thread.posts.length + (thread.posts.length === 1 ? " post · " : " posts · "),
        el("a", { href: "/forum/t/?id=" + thread.id }, "open in the forum")),
      threadMod(thread), postList(thread), accountBar(),
      thread.locked ? el("p", { class: "small" }, "This discussion is locked.") :
        composer({ placeholder: "Add to the discussion", submitLabel: "Post", onSubmit: async (_, body) => {
          afterPost(await post("threads/" + thread.id + "/posts", { body })); location.reload();
        } }));
  }

  async function main() {
    const roots = [["forum-list", forumIndex], ["forum-thread", topicPage], ["discuss", discussBox]]
      .map(([id, fn]) => [document.getElementById(id), fn]).filter(([r]) => r);
    if (!roots.length) return;
    try { me = await api("me"); }
    catch (x) {
      const soon = /set up yet/.test(x.message || "");
      for (const [r] of roots) fill(r, 
        r.id === "discuss" ? el("h2", {}, "Discussion") : "",
        el("p", { class: "small" }, soon ? "Discussion opens soon." : "Discussion isn't available right now."));
      return;
    }
    for (const [r, fn] of roots) {
      try { await fn(r); }
      catch (x) { fill(r, el("p", { class: "small" }, x.message || "Discussion isn't available right now.")); }
    }
  }
  main();
})();

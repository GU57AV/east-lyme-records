// East Lyme Records discussion forum: the browser side. Talks to /api/ (site/functions/api/[[path]].js).
// Three places use it: the forum index (#forum-list), a topic page (#forum-thread) and the discussion box at the
// bottom of document and FOIA pages (#discuss). Everything is built with DOM methods; post text is never HTML.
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

  let me = { signin: false, user: null };
  const here = () => location.pathname + location.search;
  const loginUrl = () => "/api/auth/login?return=" + encodeURIComponent(here());

  function accountBar() {
    if (!me.signin) return el("p", { class: "small" }, "Sign-in isn't switched on yet. Discussion opens soon.");
    if (!me.user) return el("p", { class: "fbar" }, el("a", { class: "btn", href: loginUrl() }, "Sign in with Google"),
      el("span", { class: "small" }, " to join the discussion. Your name shows as first name and last initial."));
    return el("p", { class: "fbar small" }, "Signed in as ", el("b", {}, me.user.name),
      me.user.admin ? " (moderator)" : "", " · ",
      el("button", { class: "linklike", type: "button", onclick: async () => {
        await api("auth/logout", { method: "POST" }); location.reload();
      } }, "Sign out"));
  }

  function errorBox() { return el("p", { class: "ferr", role: "alert", hidden: true }); }
  function showError(box, err) { box.textContent = err.message || String(err); box.hidden = false; }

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

  function modButton(label, path, on) {
    return el("button", { class: "linklike", type: "button", onclick: async () => {
      if (!confirm(label + "?")) return;
      try { await api(path, { method: "POST", body: { on } }); location.reload(); } catch (x) { alert(x.message); }
    } }, label);
  }

  function postList(thread) {
    return el("ol", { class: "posts" }, thread.posts.map((p) => el("li", { class: "post" + (p.hidden ? " hidden" : ""), id: "p" + p.id },
      el("div", { class: "pmeta" }, el("b", {}, p.author), " · ",
        el("a", { href: "#p" + p.id, class: "plink" }, when(p.created)),
        p.hidden ? el("span", { class: "tag" }, "hidden") : null,
        me.user && me.user.admin ? el("span", { class: "mod" },
          modButton(p.hidden ? "Unhide post" : "Hide post", "posts/" + p.id + "/hide", !p.hidden),
          p.author_id !== undefined ? modButton(p.author_banned ? "Unban " + p.author : "Ban " + p.author,
            "users/" + p.author_id + "/ban", !p.author_banned) : null) : null),
      p.hidden && !p.body ? el("p", { class: "small" }, "Hidden by a moderator.") : renderBody(p.body))));
  }

  function threadMod(thread) {
    if (!me.user || !me.user.admin) return null;
    return el("p", { class: "mod small" }, "Moderator: ",
      modButton(thread.locked ? "Unlock topic" : "Lock topic", "threads/" + thread.id + "/lock", !thread.locked), " · ",
      modButton(thread.hidden ? "Unhide topic" : "Hide topic", "threads/" + thread.id + "/hide", !thread.hidden));
  }

  // ---- forum index
  async function forumIndex(root) {
    const data = await api("threads");
    root.replaceChildren(accountBar());
    const c = composer({ withTitle: true, placeholder: "What would you like to discuss?", submitLabel: "Start topic",
      onSubmit: async (title, body) => {
        const r = await api("threads", { method: "POST", body: { title, body } });
        location.href = "/forum/t/?id=" + r.thread_id;
      } });
    if (c) root.append(el("details", { class: "newtopic" }, el("summary", {}, "Start a new topic"), c));
    if (!data.threads.length) { root.append(el("p", {}, "No topics yet. Start the first one.")); return; }
    root.append(el("ul", { class: "tlist" }, data.threads.map((t) => el("li", {},
      el("a", { href: "/forum/t/?id=" + t.id, class: "ttitle" }, t.title),
      el("span", { class: "tmeta" },
        t.page ? el("span", { class: "tag" }, "document") : null,
        t.locked ? el("span", { class: "tag" }, "locked") : null,
        t.hidden ? el("span", { class: "tag" }, "hidden") : null,
        t.posts + (t.posts === 1 ? " post" : " posts") + " · started by " + t.author + " · last post " + when(t.last_post))))));
  }

  // ---- one topic
  async function topicPage(root) {
    const id = new URLSearchParams(location.search).get("id");
    if (!/^\d+$/.test(id || "")) { root.textContent = "Topic not found."; return; }
    const { thread } = await api("threads/" + id);
    document.title = thread.title + " · Forum · East Lyme Records";
    root.replaceChildren(
      el("p", { class: "kicker" }, thread.page ? "Discussion of a document" : "Forum topic"),
      el("h1", {}, thread.title),
      thread.page ? el("p", {}, el("a", { href: thread.page }, "Open the document this discussion is about")) : null,
      threadMod(thread), postList(thread), accountBar(),
      thread.locked ? el("p", { class: "small" }, "This topic is locked.") :
        composer({ placeholder: "Write a reply", submitLabel: "Reply", onSubmit: async (_, body) => {
          await api("threads/" + thread.id + "/posts", { method: "POST", body: { body } }); location.reload();
        } }));
  }

  // ---- discussion box on a document or FOIA page
  async function discussBox(root) {
    const page = root.dataset.page, title = root.dataset.title;
    const { thread } = await api("threads?page=" + encodeURIComponent(page));
    const head = el("h2", {}, "Discussion");
    if (!thread) {
      root.replaceChildren(head, el("p", { class: "small" }, "No one has commented on this document yet."), accountBar(),
        composer({ placeholder: "Start the discussion of this document", submitLabel: "Post",
          onSubmit: async (_, body) => { await api("threads", { method: "POST", body: { page, title, body } }); location.reload(); } }));
      return;
    }
    root.replaceChildren(head,
      el("p", { class: "small" }, thread.posts.length + (thread.posts.length === 1 ? " post · " : " posts · "),
        el("a", { href: "/forum/t/?id=" + thread.id }, "open in the forum")),
      threadMod(thread), postList(thread), accountBar(),
      thread.locked ? el("p", { class: "small" }, "This discussion is locked.") :
        composer({ placeholder: "Add to the discussion", submitLabel: "Post", onSubmit: async (_, body) => {
          await api("threads/" + thread.id + "/posts", { method: "POST", body: { body } }); location.reload();
        } }));
  }

  async function main() {
    const roots = [["forum-list", forumIndex], ["forum-thread", topicPage], ["discuss", discussBox]]
      .map(([id, fn]) => [document.getElementById(id), fn]).filter(([r]) => r);
    if (!roots.length) return;
    try { me = await api("me"); }
    catch (x) {
      const soon = /set up yet/.test(x.message || "");
      for (const [r] of roots) r.replaceChildren(
        r.id === "discuss" ? el("h2", {}, "Discussion") : "",
        el("p", { class: "small" }, soon ? "Discussion opens soon." : "Discussion isn't available right now."));
      return;
    }
    for (const [r, fn] of roots) {
      try { await fn(r); }
      catch (x) { r.replaceChildren(el("p", { class: "small" }, x.message || "Discussion isn't available right now.")); }
    }
  }
  main();
})();

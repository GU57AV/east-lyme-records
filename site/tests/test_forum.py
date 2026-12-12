"""End-to-end test of the forum API against `wrangler pages dev` with a throwaway local D1 database.

Run by .github/workflows/site.yml before publishing. Locally:
  cd site && npx wrangler@4 pages dev ../_site --port 8788 --d1 DB --binding DEV_LOGIN=1 \
      --binding ADMIN_EMAILS=mod@example.com
  python site/tests/test_forum.py http://127.0.0.1:8788
"""
import http.client
import json
import sys
import urllib.parse

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8788"
U = urllib.parse.urlsplit(BASE)
FAILS = []


class Client:
    def __init__(self):
        self.cookies = {}

    def req(self, method, path, body=None, origin=True):
        c = http.client.HTTPConnection(U.hostname, U.port, timeout=30)
        h = {}
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if body is not None:
            h["Content-Type"] = "application/json"
        if origin and method != "GET":
            h["Origin"] = BASE
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        for k, v in r.getheaders():
            if k.lower() == "set-cookie":
                name, _, rest = v.partition("=")
                val = rest.split(";")[0]
                if "Max-Age=0" in v:
                    self.cookies.pop(name, None)
                else:
                    self.cookies[name] = val
        raw = r.read()
        try:
            data = json.loads(raw)
        except ValueError:
            data = raw.decode("utf-8", "replace")
        return r.status, data, dict(r.getheaders())

    def login(self, name, email):
        q = urllib.parse.urlencode({"name": name, "email": email, "return": "/forum/"})
        return self.req("GET", f"/api/auth/dev?{q}")


def check(label, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(label)


anon, alice, mod = Client(), Client(), Client()
PAGE = "/records/board-of-selectmen/board/2026/agendas/example.html"

s, d, _ = anon.req("GET", "/api/me")
check("me works signed out", s == 200 and d["user"] is None and d["signin"] is True, d)
s, d, _ = anon.req("GET", "/api/threads")
check("empty topic list", s == 200 and d["threads"] == [], d)
s, d, _ = anon.req("POST", "/api/threads", {"title": "Hello", "body": "x"})
check("posting needs sign-in", s == 401, s)
s, d, _ = anon.req("GET", "/forum/")
check("forum page is static", s == 200 and 'id="forum-list"' in d, s)

s, _, h = alice.login("Alice Smith", "alice@example.com")
check("dev login redirects", s == 302 and h.get("Location") == "/forum/", (s, h.get("Location")))
s, d, _ = alice.req("GET", "/api/me")
check("display name is first name + initial", d.get("user", {}).get("name") == "Alice S.", d)
check("ordinary user is not a moderator", d.get("user", {}).get("admin") is False, d)

s, d, _ = alice.req("POST", "/api/threads", {"title": "Hello", "body": "First post"}, origin=False)
check("cross-site post refused", s == 403, s)
s, d, _ = alice.req("POST", "/api/threads", {"title": "x", "body": "First post"})
check("too-short title refused", s == 400, (s, d))
s, d, _ = alice.req("POST", "/api/threads", {"title": "Speed cameras", "body": "First post <script>alert(1)</script>"})
check("topic created", s == 201 and isinstance(d.get("thread_id"), int), (s, d))
topic = d.get("thread_id")
s, d, _ = alice.req("POST", f"/api/threads/{topic}/posts", {"body": "A reply"})
check("reply added", s == 201, (s, d))
s, d, _ = anon.req("GET", f"/api/threads/{topic}")
check("topic readable signed out", s == 200 and len(d["thread"]["posts"]) == 2, (s, d))
check("post text returned as text", d["thread"]["posts"][0]["body"].endswith("<script>alert(1)</script>"), d)

s, d, _ = alice.req("POST", "/api/threads", {"page": PAGE, "title": "BOS agenda", "body": "On this agenda"})
check("document discussion created", s == 201, (s, d))
page_thread = d.get("thread_id")
s, d, _ = alice.req("POST", "/api/threads", {"page": PAGE, "title": "ignored", "body": "Second comment"})
check("second comment joins the same discussion", s == 200 and d.get("thread_id") == page_thread, (s, d))
s, d, _ = anon.req("GET", "/api/threads?page=" + urllib.parse.quote(PAGE))
check("document discussion found by page", s == 200 and d["thread"] and len(d["thread"]["posts"]) == 2, d)
s, d, _ = anon.req("GET", "/api/threads?page=" + urllib.parse.quote("javascript:alert(1)"))
check("bad page refused", s == 400, s)
s, d, _ = alice.req("POST", "/api/posts/1/hide", {"on": True})
check("non-moderator can't hide", s == 403, s)

mod.login("Mo Derator", "mod@example.com")
s, d, _ = mod.req("GET", "/api/me")
check("moderator recognised", d.get("user", {}).get("admin") is True, d)
s, d, _ = mod.req("GET", f"/api/threads/{topic}")
first = d["thread"]["posts"][0]
alice_id = first.get("author_id")
s, _, _ = mod.req("POST", f"/api/posts/{first['id']}/hide", {"on": True})
check("moderator hides a post", s == 200, s)
s, d, _ = anon.req("GET", f"/api/threads/{topic}")
check("hidden post body withheld", d["thread"]["posts"][0]["hidden"] and d["thread"]["posts"][0]["body"] == "", d)
s, _, _ = mod.req("POST", f"/api/threads/{topic}/lock", {"on": True})
check("moderator locks a topic", s == 200, s)
s, d, _ = alice.req("POST", f"/api/threads/{topic}/posts", {"body": "after lock"})
check("locked topic refuses replies", s == 403, (s, d))
s, _, _ = mod.req("POST", f"/api/users/{alice_id}/ban", {"on": True})
check("moderator bans a user", s == 200, s)
s, d, _ = alice.req("POST", f"/api/threads/{page_thread}/posts", {"body": "after ban"})
check("banned user signed out and can't post", s in (401, 403), (s, d))
alice.login("Alice Smith", "alice@example.com")
s, d, _ = alice.req("POST", f"/api/threads/{page_thread}/posts", {"body": "after ban"})
check("banned user still can't post after signing in again", s == 403, (s, d))

s, d, _ = mod.req("POST", "/api/auth/logout", {})
s, d, _ = mod.req("GET", "/api/me")
check("sign out works", d["user"] is None, d)

print(f"\n{len(FAILS)} failed" if FAILS else "\nall forum tests passed")
sys.exit(1 if FAILS else 0)

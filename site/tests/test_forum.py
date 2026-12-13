"""End-to-end test of the forum API against `wrangler pages dev` with a throwaway local D1 database.

Passkeys are tested for real: this script plays the part of a phone or computer, making keys and signing the
server's challenges with the `cryptography` package, so every check the server does on a passkey runs.

Run by .github/workflows/site.yml before publishing. Locally:
  cd site && npx wrangler@4 pages dev ../_site --port 8788 --d1 DB --binding DEV_LOGIN=1 --binding ADMIN_USERS=1
  pip install cryptography
  python site/tests/test_forum.py http://127.0.0.1:8788
"""
import base64
import hashlib
import http.client
import json
import os
import struct
import sys
import urllib.parse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8788"
U = urllib.parse.urlsplit(BASE)
FAILS = []


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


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

    def post(self, path, body=None):
        return self.req("POST", path, body if body is not None else {})

    def me(self):
        return self.req("GET", "/api/me")[1].get("user")

    def login(self, name):
        q = urllib.parse.urlencode({"name": name, "return": "/forum/"})
        return self.req("GET", f"/api/auth/dev?{q}")

    def logout(self):
        return self.post("/api/auth/logout")


class Authenticator:
    """A pretend phone: holds one passkey and answers the server's challenges the way a browser would."""

    def __init__(self, kind="es256"):
        self.kind = kind
        self.key = ec.generate_private_key(ec.SECP256R1()) if kind == "es256" else ed25519.Ed25519PrivateKey.generate()
        self.alg = -7 if kind == "es256" else -8
        self.id = b64u(os.urandom(32))
        self.count = 0

    def spki(self):
        return self.key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)

    def sign(self, data):
        return self.key.sign(data, ec.ECDSA(hashes.SHA256())) if self.kind == "es256" else self.key.sign(data)

    @staticmethod
    def client_data(kind, challenge, origin):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin, "crossOrigin": False}).encode()

    @staticmethod
    def auth_data(rp_id, flags, count):
        return hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", count)

    def create(self, options, origin=BASE):
        o = options["publicKey"]
        cd = self.client_data("webauthn.create", o["challenge"], origin)
        ad = self.auth_data(o["rp"]["id"], 0x45, 0)
        return {"id": self.id, "alg": self.alg, "publicKey": b64u(self.spki()),
                "clientDataJSON": b64u(cd), "authenticatorData": b64u(ad)}

    def get(self, options, signer=None, origin=BASE):
        o = options["publicKey"]
        cd = self.client_data("webauthn.get", o["challenge"], origin)
        ad = self.auth_data(o["rpId"], 0x05, self.count)
        sig = (signer or self).sign(ad + hashlib.sha256(cd).digest())
        return {"id": self.id, "clientDataJSON": b64u(cd), "authenticatorData": b64u(ad), "signature": b64u(sig)}


def check(label, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + label + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(label)


def sign_up(client, name, device):
    s, opts, _ = client.post("/api/auth/register/options", {"name": name})
    if s != 200:
        return s, opts
    s, d, _ = client.post("/api/auth/register", {"challenge": opts["publicKey"]["challenge"], "credential": device.create(opts)})
    return s, d


def sign_in(client, device, **kw):
    s, opts, _ = client.post("/api/auth/login/options")
    cred = device.get(opts, **kw)
    s, d, _ = client.post("/api/auth/login", {"challenge": opts["publicKey"]["challenge"], "credential": cred})
    return s, d, opts, cred


def pending_ids(client):
    return [p["id"] for p in client.req("GET", "/api/pending")[1]["posts"]]


anon, mod, alice, bob, eve = Client(), Client(), Client(), Client(), Client()
PAGE = "/records/board-of-selectmen/board/2026/agendas/example.html"

# ---- basics
s, d, _ = anon.req("GET", "/api/me")
check("me works signed out", s == 200 and d["user"] is None and d["signin"] is True, d)
s, d, _ = anon.req("GET", "/api/threads")
check("empty topic list", s == 200 and d["threads"] == [], d)
s, d, _ = anon.post("/api/threads", {"title": "Hello", "body": "x"})
check("posting needs sign-in", s == 401, s)
s, d, _ = anon.req("GET", "/forum/")
check("forum page is static", s == 200 and 'id="forum-list"' in d, s)

# ---- the moderator is account #1 (ADMIN_USERS=1)
s, _, h = mod.login("Morgan K")
check("dev login redirects", s == 302 and h.get("Location") == "/forum/", (s, h.get("Location")))
u = mod.me() or {}
check("moderator recognised by account number", u.get("admin") is True and u.get("id") == 1, u)

# ---- passkey sign-up
phone = Authenticator()
s, d = sign_up(alice, "Alice S.", phone)
check("sign-up with a passkey", s == 200 and d.get("name") == "Alice S." and len(d.get("recovery_code", "")) == 24, (s, d))
alice_code = d.get("recovery_code")
u = alice.me() or {}
check("signed in after sign-up, one passkey", u.get("name") == "Alice S." and u.get("passkeys") == 1, u)
check("ordinary user is not a moderator", u.get("admin") is False, u)
s, d, _ = eve.post("/api/auth/register/options", {"name": "alice s"})
check("same name in other case/punctuation refused", s == 409, (s, d))
s, d, _ = eve.post("/api/auth/register/options", {"name": "Town of East Lyme"})
check("official-looking name refused", s == 400, (s, d))
s, d, _ = eve.post("/api/auth/register/options", {"name": "<b>x</b>"})
check("odd characters in name refused", s == 400, (s, d))

s, opts, _ = eve.post("/api/auth/register/options", {"name": "Eve Wrongsite"})
s, d, _ = eve.post("/api/auth/register", {"challenge": opts["publicKey"]["challenge"],
                                          "credential": Authenticator().create(opts, origin="https://evil.example")})
check("passkey made for another website refused", s == 400, (s, d))
s, d, _ = eve.post("/api/auth/register", {"challenge": opts["publicKey"]["challenge"],
                                          "credential": Authenticator().create(opts)})
check("sign-up challenge works only once", s == 400, (s, d))
s, d, _ = eve.post("/api/auth/register/options", {"name": "Eve Wrongsite"})
check("failed sign-up left no account behind", s == 200 and eve.me() is None, (s, d))

# ---- passkey sign-in
alice.logout()
check("sign out works", alice.me() is None)
s, d, opts, cred = sign_in(alice, phone)
check("sign in with the passkey", s == 200 and (alice.me() or {}).get("name") == "Alice S.", (s, d))
s, d, _ = eve.post("/api/auth/login", {"challenge": opts["publicKey"]["challenge"], "credential": cred})
check("a used sign-in can't be replayed", s == 400 and eve.me() is None, (s, d))
s, d, _, _ = sign_in(eve, phone, signer=Authenticator())
check("wrong signature refused", s == 400 and eve.me() is None, (s, d))
s, d, _, _ = sign_in(eve, phone, origin="https://evil.example")
check("sign-in from another website refused", s == 400 and eve.me() is None, (s, d))
s, d, _, _ = sign_in(eve, Authenticator())
check("unknown passkey refused", s == 400 and eve.me() is None, (s, d))
phone.count = 5
s, d, _, _ = sign_in(eve, phone)
check("sign-in with a counter works", s == 200, (s, d))
eve.logout()
phone.count = 3
s, d, _, _ = sign_in(eve, phone)
check("counter going backwards (copied key) refused", s == 400 and eve.me() is None, (s, d))
phone.count = 9

# ---- Ed25519 passkey and a second device
laptop = Authenticator("ed25519")
s, d = sign_up(bob, "Bob R", laptop)
check("sign-up with an Ed25519 passkey", s == 200, (s, d))
bob.logout()
s, d, _, _ = sign_in(bob, laptop)
check("sign in with an Ed25519 passkey", s == 200, (s, d))
tablet = Authenticator()
s, opts, _ = bob.post("/api/auth/passkey/options")
check("add-device options exclude existing passkeys",
      s == 200 and [c["id"] for c in opts["publicKey"]["excludeCredentials"]] == [laptop.id], opts)
s, d, _ = bob.post("/api/auth/passkey", {"challenge": opts["publicKey"]["challenge"], "credential": tablet.create(opts)})
check("second passkey added", s == 200, (s, d))
bob.logout()
s, d, _, _ = sign_in(bob, tablet)
check("sign in with the second passkey", s == 200 and (bob.me() or {}).get("passkeys") == 2, (s, d))
s, d, _ = eve.post("/api/auth/passkey/options")
check("adding a passkey needs sign-in", s == 401, s)

# ---- recovery code
s, d, _ = eve.post("/api/auth/recover", {"name": "Alice S.", "code": "0000-0000-0000-0000-0000"})
check("wrong recovery code refused", s == 400, (s, d))
s, d, _ = eve.post("/api/auth/recover", {"name": "Bob R", "code": alice_code})
check("someone else's recovery code refused", s == 400, (s, d))
lost = Client()
s, d, _ = lost.post("/api/auth/recover", {"name": "alice s", "code": alice_code.lower()})
check("recovery code signs in and gives a new one", s == 200 and d.get("recovery_code") not in (None, alice_code), (s, d))
new_code = d.get("recovery_code")
s, d, _ = Client().post("/api/auth/recover", {"name": "Alice S.", "code": alice_code})
check("old recovery code stops working", s == 400, (s, d))
s, d, _ = lost.post("/api/auth/recovery-code")
check("signed-in user can make a new code", s == 200 and d.get("recovery_code") not in (None, new_code), (s, d))

# ---- posting: a new account's first posts wait for a moderator
s, d, _ = alice.req("POST", "/api/threads", {"title": "Hello", "body": "First post"}, origin=False)
check("cross-site post refused", s == 403, s)
s, d, _ = alice.post("/api/threads", {"title": "x", "body": "First post"})
check("too-short title refused", s == 400, (s, d))
s, d, _ = alice.post("/api/threads", {"title": "Speed cameras", "body": "First post <script>alert(1)</script>"})
check("new account's topic is held", s == 201 and d.get("held") is True and bool(d.get("note")), (s, d))
topic = d.get("thread_id")
s, d, _ = anon.req("GET", f"/api/threads/{topic}")
check("held topic hidden from others", s == 404, (s, d))
s, d, _ = anon.req("GET", "/api/threads")
check("held topic not listed for others", all(t["id"] != topic for t in d["threads"]), d)
s, d, _ = alice.req("GET", f"/api/threads/{topic}")
check("author sees their held topic", s == 200 and d["thread"]["pending"] and d["thread"]["posts"][0]["pending"], (s, d))
s, d, _ = mod.req("GET", "/api/pending")
check("moderator sees the approval queue", s == 200 and len(d["posts"]) == 1 and d["posts"][0]["author"] == "Alice S.", d)
first_post = d["posts"][0]["id"] if s == 200 and d["posts"] else 0
s, d, _ = alice.req("GET", "/api/pending")
check("queue is moderators only", s == 403, s)
s, d, _ = alice.post(f"/api/posts/{first_post}/approve")
check("non-moderator can't approve", s == 403, s)
s, _, _ = mod.post(f"/api/posts/{first_post}/approve")
check("moderator approves", s == 200 and pending_ids(mod) == [], s)
s, d, _ = anon.req("GET", f"/api/threads/{topic}")
check("approved topic visible to all", s == 200 and len(d["thread"]["posts"]) == 1, (s, d))
check("post text returned as text", s == 200 and d["thread"]["posts"][0]["body"].endswith("<script>alert(1)</script>"), d)
s, d, _ = anon.req("GET", "/api/threads")
check("approved topic listed with its post count", any(t["id"] == topic and t["posts"] == 1 for t in d["threads"]), d)

for i in range(2):
    s, d, _ = alice.post(f"/api/threads/{topic}/posts", {"body": f"Reply {i}"})
    mod.post(f"/api/posts/{d.get('post_id')}/approve")
s, d, _ = alice.post(f"/api/threads/{topic}/posts", {"body": "Now trusted"})
check("after three approved posts, posts appear right away", s == 201 and d.get("held") is False, (s, d))
s, d, _ = anon.req("GET", f"/api/threads/{topic}")
check("topic shows all four posts", len(d["thread"]["posts"]) == 4 and d["thread"]["posts"][-1]["body"] == "Now trusted", d)

# ---- document discussions
s, d, _ = bob.post("/api/threads", {"page": PAGE, "title": "BOS agenda", "body": "On this agenda"})
check("document discussion created (held)", s == 201 and d.get("held") is True, (s, d))
page_thread = d.get("thread_id")
s, d, _ = anon.req("GET", "/api/threads?page=" + urllib.parse.quote(PAGE))
check("held document discussion: others are told it's waiting", d.get("thread") is None and d.get("waiting") is True, d)
s, d, _ = alice.post("/api/threads", {"page": PAGE, "title": "ignored", "body": "Me too"})
check("can't join a discussion that's still waiting", s == 409, (s, d))
for pid in pending_ids(mod):
    mod.post(f"/api/posts/{pid}/approve")
s, d, _ = alice.post("/api/threads", {"page": PAGE, "title": "ignored", "body": "Second comment"})
check("second comment joins the same discussion", s == 200 and d.get("thread_id") == page_thread and d.get("held") is False, (s, d))
s, d, _ = anon.req("GET", "/api/threads?page=" + urllib.parse.quote(PAGE))
check("document discussion found by page", s == 200 and d["thread"] and len(d["thread"]["posts"]) == 2, d)
s, d, _ = anon.req("GET", "/api/threads?page=" + urllib.parse.quote("javascript:alert(1)"))
check("bad page refused", s == 400, s)

# ---- moderation
s, d, _ = alice.post("/api/posts/1/hide", {"on": True})
check("non-moderator can't hide", s == 403, s)
s, d, _ = mod.req("GET", f"/api/threads/{topic}")
first = d["thread"]["posts"][0]
alice_id = first.get("author_id")
s, _, _ = mod.post(f"/api/posts/{first['id']}/hide", {"on": True})
check("moderator hides a post", s == 200, s)
s, d, _ = anon.req("GET", f"/api/threads/{topic}")
check("hidden post body withheld", d["thread"]["posts"][0]["hidden"] and d["thread"]["posts"][0]["body"] == "", d)
s, _, _ = mod.post(f"/api/threads/{topic}/lock", {"on": True})
check("moderator locks a topic", s == 200, s)
s, d, _ = alice.post(f"/api/threads/{topic}/posts", {"body": "after lock"})
check("locked topic refuses replies", s == 403, (s, d))
s, _, _ = mod.post(f"/api/users/{alice_id}/ban", {"on": True})
check("moderator bans a user", s == 200, s)
s, d, _ = alice.post(f"/api/threads/{page_thread}/posts", {"body": "after ban"})
check("banned user signed out and can't post", s in (401, 403), (s, d))
s, d, _, _ = sign_in(alice, phone)
s, d, _ = alice.post(f"/api/threads/{page_thread}/posts", {"body": "after ban"})
check("banned user still can't post after signing in again", s == 403, (s, d))

mod.logout()
check("moderator signs out", mod.me() is None)

print(f"\n{len(FAILS)} failed" if FAILS else "\nall forum tests passed")
sys.exit(1 if FAILS else 0)

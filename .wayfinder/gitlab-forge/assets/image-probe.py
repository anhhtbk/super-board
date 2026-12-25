#!/usr/bin/env python3
"""Probe for wayfinder ticket 18: do images show on a merge request of a private project?
Sandbox only. Creates project sandbox/team/t18-images and four throwaway users (deleted at the end)."""
import base64, json, os, re, secrets, struct, subprocess, tempfile, zlib, html
from urllib.parse import quote
HOST = "localhost:8929"; W = f"http://{HOST}"
ENV = {**os.environ, "GITLAB_HOST": HOST}
TMP = tempfile.mkdtemp()

def api(method, path, body=None, form=None, ok=True):
    cmd = ["glab", "api", "-X", method, path]
    if form: cmd += ["--form", form]
    if body is not None: cmd += ["--input", "-", "-H", "Content-Type: application/json"]
    r = subprocess.run(cmd, input=json.dumps(body) if body is not None else None, text=True, capture_output=True, env=ENV)
    if r.returncode and ok: raise SystemExit(f"{method} {path}: {r.stdout} {r.stderr}")
    try: return json.loads(r.stdout)
    except ValueError: return r.stdout + r.stderr

def png(w, h, rgb):
    raw = b"".join(b"\0" + bytes(rgb) * w for _ in range(h))
    c = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + c(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + c(b"IDAT", zlib.compress(raw)) + c(b"IEND", b"")

def curl(url, jar=None, *extra):
    cmd = ["curl", "-s", "-m", "30", "-o", f"{TMP}/body", "-D", f"{TMP}/head", "-w", "%{http_code}"]
    if jar: cmd += ["-b", jar, "-c", jar]
    code = subprocess.run(cmd + list(extra) + [url], capture_output=True, text=True).stdout
    head = open(f"{TMP}/head").read()
    g = lambda k: (re.findall(rf"(?im)^{k}: (.*?)\r?$", head) or ["-"])[-1]
    return code, g("content-type"), g("content-disposition"), g("location"), open(f"{TMP}/body", "rb").read()

def login(user, pw):
    jar = f"{TMP}/{user}.jar"
    page = curl(f"{W}/users/sign_in", jar)[4].decode()
    tok = html.unescape(re.search(r'name="authenticity_token" value="([^"]+)"', page).group(1))
    r = curl(f"{W}/users/sign_in", jar, "--data-urlencode", f"authenticity_token={tok}", "--data-urlencode", f"user[login]={user}", "--data-urlencode", f"user[password]={pw}")
    print("login", user, r[0], r[3]); return jar

ns = api("GET", "groups/" + quote("sandbox/team", safe=""))["id"]
p = api("GET", "projects/" + quote("sandbox/team/t18-images", safe=""), ok=False)
if not (isinstance(p, dict) and p.get("id")):
    p = api("POST", "projects", {"name": "t18-images", "path": "t18-images", "namespace_id": ns, "visibility": "private", "initialize_with_readme": True})
P = p["id"]; full = p["path_with_namespace"]
print("project", P, full, p["visibility"], "enforce_auth_checks_on_uploads =", p.get("enforce_auth_checks_on_uploads"))
br = "loop/issue-" + secrets.token_hex(3)
b64 = lambda b: base64.b64encode(b).decode()
c = api("POST", f"projects/{P}/repository/commits", {"branch": br, "start_branch": "main", "commit_message": "shots", "actions": [
  {"action": "create", "file_path": f"docs/ui-refine/{br[-6:]}/before-desktop-light.png", "encoding": "base64", "content": b64(png(400, 200, (200, 60, 60)))},
  {"action": "create", "file_path": f"docs/ui-refine/{br[-6:]}/after-desktop-light.png", "encoding": "base64", "content": b64(png(400, 200, (60, 160, 60)))}]})
sha = c["id"]; path = f"docs/ui-refine/{br[-6:]}/before-desktop-light.png"
mr = api("POST", f"projects/{P}/merge_requests", {"source_branch": br, "target_branch": "main", "title": "shots", "remove_source_branch": True})
open(f"{TMP}/up.png", "wb").write(png(400, 200, (60, 60, 200)))
up = api("POST", f"projects/{P}/uploads", form=f"file=@{TMP}/up.png")
print("upload:", json.dumps(up))
raw = f"{W}/{full}/-/raw/{sha}/{path}"; old = f"{W}/{full}/raw/{sha}/{path}"; upurl = W + up["full_path"]
body = f'''| Before | After |
|---|---|
| <img src="{raw}" width="320"> | <img src="{up['url']}" width="320"> |

md-raw ![a]({raw})

md-raw-width ![a]({raw}){{width=320}}

md-upload {up['markdown']}

md-relative ![a](/{path})
'''
note = api("POST", f"projects/{P}/merge_requests/{mr['iid']}/notes", {"body": body})
print("--- rendered HTML"); print(api("POST", "markdown", {"text": body, "gfm": True, "project": full})["html"])
pw = secrets.token_urlsafe(18) + "aA1!"
users = []
try:
    for n, role in (("t18-guest", 10), ("t18-planner", 15), ("t18-reporter", 20), ("t18-outsider", None)):
        u = api("POST", "users", {"username": n, "name": n, "email": f"{n}@example.invalid", "password": pw, "skip_confirmation": True})
        users.append(u["id"])
        if role: api("POST", f"projects/{P}/members", {"user_id": u["id"], "access_level": role})
    jars = {**{n: login("t18-" + n, pw) for n in ("guest", "planner", "reporter", "outsider")}, "anonymous": None}
    def show(stage):
        print("---", stage)
        for lab, url in (("raw /-/raw/", raw), ("raw /raw/ (GitHub shape)", old), ("upload", upurl)):
            for who, jar in jars.items():
                code, ct, cd, loc, b = curl(url, jar)
                print(f"{lab:26} {who:18} {code} {ct:26} disp={cd[:30]:30} loc={loc[:60]} png={b[:4] == bytes([137,80,78,71])}")
    show("MR open")
    m = {}
    for _ in range(20):
        m = api("PUT", f"projects/{P}/merge_requests/{mr['iid']}/merge", {"squash": True, "should_remove_source_branch": True, "sha": sha}, ok=False)
        if isinstance(m, dict) and m.get("state") == "merged": break
        import time; time.sleep(2)
    print("merge:", m.get("state") if isinstance(m, dict) else m, "| branch:", api("GET", f"projects/{P}/repository/branches/" + quote(br, safe=""), ok=False))
    show("after squash merge, source branch deleted")
finally:
    for u in users: api("DELETE", f"users/{u}?hard_delete=true", ok=False)
    print("users deleted:", len(users))
print("MR", mr["web_url"])

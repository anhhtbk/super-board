#!/usr/bin/env python3
"""Thử đẩy nhánh lên GitLab sandbox bằng token. Chỉ dùng cho http://localhost:8929.

  python3 .wayfinder/gitlab-forge/assets/push-probe.py            push thật (dev tự chạy)
  python3 .wayfinder/gitlab-forge/assets/push-probe.py --no-push  thay push bằng git ls-remote

Tạo project sandbox/team/t15-push (giữ lại), token tạm (thu hồi khi xong), repo tạm (xóa khi xong).
Không ghi vào git config toàn cục, keychain hay login glab của người dùng. Không in token.
"""
import datetime, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from urllib.parse import quote

NOPUSH = "--no-push" in sys.argv
HOST = "localhost:8929"
BASE = f"http://{HOST}"
PATH = "sandbox/team/t15-push"
PID = quote(PATH, safe="")
URL = f"{BASE}/{PATH}.git"
SSH = f"ssh://git@localhost:2224/{PATH}.git"
RUN = time.strftime("%H%M%S")
EXP = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()
TMP = tempfile.mkdtemp(prefix="t15-")
WORK = os.path.join(TMP, "work")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "push-probe-result%s.txt" % ("-nopush" if NOPUSH else ""))
lines, revoke = [], []

ENV = {k: v for k, v in os.environ.items()
       if k not in ("GITLAB_TOKEN", "GITLAB_ACCESS_TOKEN", "OAUTH_TOKEN", "GIT_ASKPASS", "SSH_ASKPASS")}
ENV.update(GIT_TERMINAL_PROMPT="0", GITLAB_HOST=HOST, NO_COLOR="1")


def say(s=""):
    s = re.sub(r"glpat-[\w.\-]+", "glpat-***", s)
    print(s, flush=True)
    lines.append(s)


def sh(args, cwd=None, env=None, inp=None):
    e = dict(ENV); e.update(env or {})
    p = subprocess.run(args, cwd=cwd, env=e, input=inp, text=True, capture_output=True, timeout=120)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def git(*a, cwd=WORK, env=None):
    return sh(["git", *a], cwd=cwd, env=env)


def root(method, path, /, **f):
    """Gọi API bằng login glab (root) của dev."""
    args = ["glab", "api", "-X", method, path]
    for k, v in f.items():
        args += ["-F", f"{k}={json.dumps(v)}"] if isinstance(v, list) else ["-f", f"{k}={v}"]
    rc, o, e = sh(args)
    if rc:
        raise RuntimeError(f"{method} {path}: {o[:300]} {e[:300]}")
    return json.loads(o) if o else None


def as_token(token, method, path, /, **f):
    args = ["curl", "-s", "-w", "\n%{http_code}", "-X", method, "-H", "@-", f"{BASE}/api/v4/{path}"]
    for k, v in f.items():
        args += ["--data-urlencode", f"{k}={v}"]
    _, o, _ = sh(args, inp=f"PRIVATE-TOKEN: {token}")
    body, code = o.rsplit("\n", 1) if "\n" in o else ("", o)
    try:
        body = json.loads(body)
    except ValueError:
        pass
    return int(code), body


def tokfile(name, token):
    p = os.path.join(TMP, name + ".token")
    with os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
        fh.write(token + "\n")
    return p


def helper(path, user="oauth2"):
    return f"!f() {{ test \"$1\" = get && echo username={user} && echo \"password=$(cat '{path}')\"; }}; f"


def digest():
    p = os.path.expanduser("~/.gitconfig")
    a = hashlib.sha256(open(p, "rb").read()).hexdigest()[:12] if os.path.exists(p) else "absent"
    b = os.path.expanduser("~/.config/git/config")
    b = hashlib.sha256(open(b, "rb").read()).hexdigest()[:12] if os.path.exists(b) else "absent"
    return a + "/" + b


def keychain():
    if sys.platform != "darwin":
        return "n/a"
    rc, _, _ = sh(["security", "find-internet-password", "-s", "localhost", "-P", "8929"])
    return "present" if rc == 0 else "absent"


def push(label, pre=(), cwd=WORK, env=None, remote="origin", target=None, plain=False):
    br = f"t/{RUN}-{label}"
    git("switch", "-q", "-c", br, "base", cwd=cwd)
    git("commit", "-q", "--allow-empty", "-m", label, cwd=cwd)
    if NOPUSH:
        cmd = [*pre, "ls-remote", "--heads", remote]
    elif plain:
        cmd = [*pre, "push", "-u", remote, br]
    else:
        cmd = [*pre, "push", remote, f"HEAD:refs/heads/{target or br}"]
    rc, o, e = git(*cmd, cwd=cwd, env=env)
    who = ""
    if rc == 0 and not NOPUSH:
        for _ in range(10):
            ev = root("GET", f"projects/{PID}/events?action=pushed&per_page=20")
            hit = [x for x in ev if x["push_data"]["ref"] == (target or br)]
            if hit:
                who = " author=" + hit[0]["author_username"]
                break
            time.sleep(1)
    say(f"  {label:<28} {'OK ' if rc == 0 else 'LỖI'} rc={rc}{who}")
    if rc:
        for l in [x for x in e.splitlines() if x.strip(" !*")][-5:]:
            say("      | " + l[:200])


def main():
    say(f"push-probe run={RUN} mode={'no-push' if NOPUSH else 'push'}")
    say("glab=" + sh(["glab", "--version"])[1] + " | " + sh(["git", "--version"])[1])
    g0, k0 = digest(), keychain()

    # --- dựng
    try:
        proj = root("GET", f"projects/{PID}")
    except RuntimeError:
        proj = root("POST", "projects", name="t15-push", path="t15-push", namespace_id=3,
                    visibility="private", initialize_with_readme="true", default_branch="main")
    pid = proj["id"]
    found = [u for u in root("GET", f"projects/{pid}/service_accounts") if u["username"] == "t15-push-bot"]
    sa = found[0] if found else root("POST", f"projects/{pid}/service_accounts", name="t15 push bot", username="t15-push-bot")
    for uid in (sa["id"], 14):
        try:
            root("POST", f"projects/{pid}/members", user_id=uid, access_level=30)
        except RuntimeError as ex:
            if "already exists" not in str(ex):
                raise

    def sa_token(name, scopes):
        t = root("POST", f"projects/{pid}/service_accounts/{sa['id']}/personal_access_tokens", name=name, scopes=scopes, expires_at=EXP)
        revoke.append(("DELETE", f"personal_access_tokens/{t['id']}"))
        return t["token"]

    def user_token(name, scopes):
        t = root("POST", "users/14/personal_access_tokens", name=name, scopes=scopes, expires_at=EXP)
        revoke.append(("DELETE", f"personal_access_tokens/{t['id']}"))
        return t["token"]

    def proj_token(name, scopes):
        t = root("POST", f"projects/{pid}/access_tokens", name=name, scopes=scopes, access_level=30, expires_at=EXP)
        revoke.append(("DELETE", f"projects/{pid}/access_tokens/{t['id']}"))
        return t["token"]

    S = {"api": ["api"], "wr": ["write_repository"], "api+wr": ["api", "write_repository"], "read": ["read_api", "read_repository"]}
    toks = {("sa", s): sa_token(f"sa-{s}", v) for s, v in S.items()}
    toks.update({("pat", s): user_token(f"pat-{s}", S[s]) for s in ("api", "wr")})
    toks.update({("prj", s): proj_token(f"prj-{s}", S[s]) for s in ("api", "wr")})
    files = {k: tokfile("-".join(k), v) for k, v in toks.items()}
    main_file = files[("sa", "api")]

    os.mkdir(WORK)
    git("init", "-q")
    git("config", "user.name", "t15"); git("config", "user.email", "t15@example.invalid")
    git("remote", "add", "origin", URL)
    pre = lambda f, **k: ("-c", "credential.helper=", "-c", "credential.helper=" + helper(f, **k))
    rc, _, e = git(*pre(main_file), "fetch", "-q", "origin", "main:base")
    if rc:
        raise RuntimeError("fetch: " + e)

    say("\n[1] Loại token x scope (role Developer, helper đọc file)")
    for k, f in files.items():
        push("-".join(k).replace("+", "_"), pre(f))
    push("username-tuy-y", pre(main_file, user="super-board"))

    say("\n[2] API bằng từng scope: GET /user, POST issue")
    for s in S:
        a, _ = as_token(toks[("sa", s)], "GET", "user")
        b, _ = as_token(toks[("sa", s)], "POST", f"projects/{pid}/issues", title=f"scope {s} {RUN}")
        say(f"  {s:<8} user={a} issue={b}")

    say("\n[3] Cơ chế xác thực")
    gh = ("-c", "credential.helper=", "-c", "credential.helper=!glab auth git-credential")
    push("glab-helper-env-token", gh, env={"GITLAB_TOKEN": toks[("sa", "api")]})
    push("glab-helper-khong-env", gh)
    push("khong-helper", ("-c", "credential.helper="))
    push("token-trong-url", ("-c", "credential.helper="), remote=URL.replace("http://", f"http://oauth2:{toks[('sa', 'api')]}@"))
    push("token-sai", pre(tokfile("bad", "glpat-khong-ton-tai")))
    push("vao-main-developer", pre(main_file), target="main")

    say("\n[4] Cấu hình trong phạm vi repo, lệnh push y hệt lane")
    key = f"credential.{BASE}.helper"
    git("config", "--local", key, "")
    git("config", "--local", "--add", key, helper(main_file))
    push("repo-local", plain=True)
    wt = os.path.join(TMP, "wt")
    say("  worktree add rc=%d" % git("worktree", "add", "-q", "--detach", wt, "base")[0])
    push("worktree", cwd=wt, plain=True)
    say("  token có trong .git/config: %s" % ("glpat-" in open(os.path.join(WORK, ".git/config")).read()))

    say("\n[5] SSH cổng 2224")
    keyf = os.path.join(TMP, "id")
    sh(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "t15", "-f", keyf])
    code, body = as_token(toks[("sa", "api")], "POST", "user/keys", title=f"t15-{RUN}", key=open(keyf + ".pub").read().strip())
    say(f"  bot tự thêm SSH key: {code}")
    if code == 201:
        revoke.append(("DELETE", f"users/{sa['id']}/keys/{body['id']}"))
    git("remote", "add", "sshr", SSH)
    sshenv = {"GIT_SSH_COMMAND": f"ssh -i {keyf} -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile={TMP}/kh"}
    push("ssh-key-cua-bot", env=sshenv, remote="sshr")
    git("config", "--local", f"url.{BASE}/.insteadOf", "ssh://git@localhost:2224/")
    push("ssh-insteadOf-http", remote="sshr", env={"GIT_SSH_COMMAND": "false"})
    say("  remote get-url sshr -> " + git("remote", "get-url", "sshr")[1])
    say("  git config remote.sshr.url -> " + git("config", "remote.sshr.url")[1])

    say("\n[6] glab với token từ file, login của dev vẫn là root")
    rc, o, e = sh(["glab", "api", "user"], env={"GITLAB_TOKEN": open(main_file).read().strip()})
    say("  GITLAB_TOKEN từ file -> " + (json.loads(o)["username"] if rc == 0 else e[:200]))
    say("  không GITLAB_TOKEN   -> " + root("GET", "user")["username"])

    say("\n[7] glab auth login --setup-git-credential-helper ghi vào đâu")
    gc = os.path.join(TMP, "gitconfig-global"); open(gc, "w").close()
    e7 = {"GIT_CONFIG_GLOBAL": gc, "GLAB_CONFIG_DIR": os.path.join(TMP, "glabcfg"), "GITLAB_HOST": ""}
    rc, o, e = sh(["glab", "auth", "login", "--hostname", "127.0.0.1:8929", "--stdin", "--api-protocol", "http",
                   "--git-protocol", "http", "--insecure-storage", "--setup-git-credential-helper"],
                  cwd=WORK, env=e7, inp=toks[("sa", "api")])
    say(f"  rc={rc} " + (e.splitlines()[-1] if e else ""))
    say("  git config toàn cục (bản tạm) sau lệnh:")
    for l in open(gc).read().splitlines():
        say("      | " + l)

    say("\n[8] Hai token cùng sống của một service account")
    a, b = sa_token("rot-a", ["api"]), sa_token("rot-b", ["api"])
    live = lambda t: as_token(t, "GET", "user")[0]
    code, r = as_token(a, "POST", "personal_access_tokens/self/rotate", expires_at=EXP)
    a2 = r["token"]; revoke.append(("DELETE", f"personal_access_tokens/{r['id']}"))
    say(f"  gia hạn A: {code}; A cũ={live(a)} A mới={live(a2)} B={live(b)}")
    code, _ = as_token(a, "POST", "personal_access_tokens/self/rotate", expires_at=EXP)
    say(f"  gia hạn lại bằng A cũ: {code}; A mới={live(a2)} B={live(b)}")

    say("\n[9] Dấu vết trên máy dev")
    say(f"  git config toàn cục không đổi: {digest() == g0}")
    say(f"  keychain localhost:8929 trước/sau: {k0}/{keychain()}")


rc = 0
try:
    main()
except Exception as ex:  # vẫn dọn dẹp và lưu kết quả
    say(f"DỪNG GIỮA CHỪNG: {type(ex).__name__}: {ex}")
    rc = 1
finally:
    bad = 0
    for m, p in revoke:
        try:
            root(m, p)
        except RuntimeError as ex:
            if not re.search(r"40[04]", str(ex)):
                bad += 1
                say(f"  chưa thu hồi {p}: {ex}")
    shutil.rmtree(TMP, ignore_errors=True)
    say(f"\nDọn: thu hồi {len(revoke) - bad}/{len(revoke)} token và key, xóa repo tạm.")
    with open(OUT, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("Kết quả:", OUT)
sys.exit(rc)

#!/usr/bin/env python3
"""Thử glab và git với GitLab qua HTTPS (CA nội bộ) và dưới đường dẫn con. Chỉ dùng cho http://localhost:8929.

  python3 .wayfinder/gitlab-forge/assets/tls-probe.py          không push, git chỉ chạy ls-remote
  python3 .wayfinder/gitlab-forge/assets/tls-probe.py --push   chỉ phần push thật (dev tự chạy)

Dựng proxy TLS tạm trên 127.0.0.1 trước instance thử, bằng chứng chỉ của một CA tạm:
  https://localhost:9443          gốc của host
  https://localhost:9444/gitlab   đường dẫn con; proxy cắt tiền tố và sửa URL trong JSON và header Link/Location.
Đường dẫn con vì vậy là MÔ PHỎNG, không phải GitLab cài với relative_url_root.

Tạo project private sandbox/team/t20-tls và bot t20-tls-bot (giữ lại), token tạm (thu hồi khi xong).
Không ghi vào git config toàn cục, keychain, login glab hay cấu hình instance. Không in token.
"""
import datetime, http.client, json, os, re, shutil, ssl, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

PUSH = "--push" in sys.argv
UP = "localhost:8929"
PATH = "sandbox/team/t20-tls"
PID = quote(PATH, safe="")
RUN = time.strftime("%H%M%S")
EXP = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
TMP = tempfile.mkdtemp(prefix="t20-")
WORK = os.path.join(TMP, "work")
CA = os.path.join(TMP, "ca.pem")
ROOT, SUB = "https://localhost:9443", "https://localhost:9444/gitlab"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tls-probe-result%s.txt" % ("-push" if PUSH else ""))
lines, revoke, seen = [], [], []

DROP = ("GITLAB_", "GLAB_", "GL_HOST", "OAUTH_TOKEN", "SSL_CERT", "GIT_SSL", "GIT_ASKPASS", "SSH_ASKPASS", "CA_CERT")
ENV = {k: v for k, v in os.environ.items() if not k.startswith(DROP)}
ENV.update(GIT_TERMINAL_PROMPT="0", NO_COLOR="1", GLAB_CHECK_UPDATE="false", GLAB_SEND_TELEMETRY="false")
ISO = {"GLAB_CONFIG_DIR": os.path.join(TMP, "glab")}  # không thấy login của dev


def say(s=""):
    s = re.sub(r"glpat-[\w.\-]+", "glpat-***", s).replace(TMP, "<tmp>")
    print(s, flush=True)
    lines.append(s)


def sh(args, cwd=None, env=None):
    p = subprocess.run(args, cwd=cwd or TMP, env={**ENV, **(env or {})}, text=True, capture_output=True, timeout=120,
                       stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def root(method, path, /, **f):
    args = ["glab", "api", "-X", method, path]
    for k, v in f.items():
        args += ["-F", f"{k}={json.dumps(v)}"] if isinstance(v, list) else ["-f", f"{k}={v}"]
    rc, o, e = sh(args, env={"GITLAB_HOST": UP})
    if rc:
        raise RuntimeError(f"{method} {path}: {o[:300]} {e[:300]}")
    return json.loads(o) if o else None


class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def handle(self):
        try:
            super().handle()
        except (ssl.SSLError, ConnectionError):
            seen.append("(bắt tay TLS hỏng)")

    def go(self):
        srv, path = self.server, self.path
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if "chunked" in self.headers.get("Transfer-Encoding", ""):
            while n := int(self.rfile.readline().split(b";")[0], 16):
                body += self.rfile.read(n); self.rfile.readline()
            self.rfile.readline()
        seen.append(f"{self.command} {path}")
        if srv.prefix and not path.startswith(srv.prefix + "/"):
            code, hdr, data = 404, [("Content-Type", "text/plain")], b"proxy: ngoai duong dan con"
        else:
            h = {k: v for k, v in self.headers.items()
                 if k.lower() not in ("host", "transfer-encoding", "content-length", "accept-encoding", "connection")}
            c = http.client.HTTPConnection("127.0.0.1", 8929, timeout=110)
            c.request(self.command, path[len(srv.prefix):], body or None, {**h, "Host": UP})
            r = c.getresponse()
            data, code, hdr = r.read(), r.status, r.getheaders()
            fix = lambda s: s.replace(f"http://{UP}", srv.base)
            hdr = [(k, fix(v)) for k, v in hdr if k.lower() not in ("transfer-encoding", "content-length", "connection")]
            if "json" in (r.getheader("Content-Type") or ""):
                data = fix(data.decode()).encode()
        self.send_response(code)
        for k, v in hdr:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)
        self.close_connection = True

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = go


def serve(base):
    port, prefix = re.match(r"https://localhost:(\d+)(.*)", base).groups()
    s = ThreadingHTTPServer(("127.0.0.1", int(port)), Proxy)
    s.daemon_threads, s.base, s.prefix = True, base, prefix
    s.handle_error = lambda *a: None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(os.path.join(TMP, "srv.pem"), os.path.join(TMP, "srv.key"))
    s.socket = ctx.wrap_socket(s.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=s.serve_forever, daemon=True).start()


def certs():
    def ossl(*a):
        rc, _, e = sh(["openssl", *a])
        if rc:
            raise RuntimeError("openssl: " + e)
    for ca, cn in (("ca", "t20 internal CA"), ("other", "t20 other CA")):
        ossl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30", "-subj", f"/CN={cn}", "-keyout", f"{ca}.key",
             "-out", f"{ca}.pem", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    ossl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost", "-keyout", "srv.key", "-out", "srv.csr")
    with open(os.path.join(TMP, "ext"), "w") as fh:
        fh.write("subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n")
    ossl("x509", "-req", "-in", "srv.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "30",
         "-extfile", "ext", "-out", "srv.pem")


def short(o, e):
    t = [x.strip() for x in (e or o).splitlines() if x.strip() and x.strip() != "ERROR"]
    return " / ".join(t)[:230]


def glab(name, *args, env=None, show=None, cwd=None):
    seen.clear()
    rc, o, e = sh(["glab", *args], env={**ISO, "GITLAB_TOKEN": TOKEN, **(env or {})}, cwd=cwd)
    try:
        res = show(o) if rc == 0 and show else (short(o, e) if rc else o.splitlines()[-1][:150] if o else "")
    except Exception as ex:
        res = f"không đọc được kết quả ({type(ex).__name__}): {o[:120]}"
    say(f"  {name:<44} rc={rc} {res}")
    say(f"  {'':<44}   -> {'; '.join(dict.fromkeys(seen)) or '(không có request tới proxy)'}"[:420])
    return rc, o


def combo(base, *extra, ca=True):
    """Tổ hợp git -c của change push."""
    helper = f"!f() {{ test \"$1\" = get && echo username=super-board && echo \"password=$(cat '{TOKFILE}')\"; }}; f"
    a = ["-c", "credential.helper=", "-c", f"credential.{base}.helper=", "-c", f"credential.{base}.helper={helper}",
         "-c", "http.proactiveAuth=basic", "-c", "http.extraHeader="]
    if ca:
        a += ["-c", f"http.{base}.sslCAInfo={CA}"]
    return [*a, *extra]


def git(name, pre, *args, env=None):
    seen.clear()
    rc, o, e = sh(["git", *pre, *args], cwd=WORK, env=env)
    say(f"  {name:<44} rc={rc} {'' if rc == 0 else short(o, e)}")
    say(f"  {'':<44}   -> {'; '.join(dict.fromkeys(seen)) or '(không có request tới proxy)'}"[:420])
    return rc


def reads():
    user = lambda o: json.loads(o)["username"]
    H, S = {"GITLAB_HOST": "localhost:9443"}, {"GITLAB_HOST": "localhost:9444"}
    C, F = {"GLAB_CA_CERT": CA}, {"GITLAB_SUBFOLDER": "gitlab"}
    say("\n[1] glab và CA nội bộ, ở gốc của host (GITLAB_HOST=localhost:9443, không có login lưu sẵn)")
    glab("không khai CA", "api", "user", env=H, show=user)
    glab("GLAB_CA_CERT", "api", "user", env={**H, **C}, show=user)
    glab("GLAB_CA_CERT, GLAB_API_PROTOCOL=https", "api", "user", env={**H, **C, "GLAB_API_PROTOCOL": "https"}, show=user)
    glab("GLAB_CA_CERT, GITLAB_HOST=https://...", "api", "user", env={**C, "GITLAB_HOST": ROOT}, show=user)
    glab("SSL_CERT_FILE", "api", "user", env={**H, "SSL_CERT_FILE": CA}, show=user)
    glab("GLAB_SKIP_TLS_VERIFY=true", "api", "user", env={**H, "GLAB_SKIP_TLS_VERIFY": "true"}, show=user)
    glab("GLAB_CA_CERT trỏ file không có", "api", "user", env={**H, "GLAB_CA_CERT": os.path.join(TMP, "none.pem")}, show=user)
    glab("GLAB_CA_CERT là CA khác", "api", "user", env={**H, "GLAB_CA_CERT": os.path.join(TMP, "other.pem")}, show=user)
    cfg = {"GLAB_CONFIG_DIR": os.path.join(TMP, "glab-saved")}
    sh(["glab", "config", "set", "ca_cert", CA, "--host", "localhost:9443"], env=cfg)
    glab("ca_cert lưu theo host trong config glab", "api", "user", env={**H, **cfg}, show=user)

    say("\n[2] glab và đường dẫn con (https://localhost:9444/gitlab), luôn có GLAB_CA_CERT")
    glab("không khai đường dẫn con", "api", "user", env={**S, **C}, show=user)
    glab("GITLAB_SUBFOLDER=gitlab", "api", "user", env={**S, **C, **F}, show=user)
    glab("GITLAB_HOST=localhost:9444/gitlab", "api", "user", env={**C, "GITLAB_HOST": "localhost:9444/gitlab"}, show=user)
    glab("GITLAB_HOST=https://localhost:9444/gitlab", "api", "user", env={**C, "GITLAB_HOST": SUB}, show=user)
    glab("GITLAB_API_HOST=localhost:9444/gitlab", "api", "user", env={**S, **C, "GITLAB_API_HOST": "localhost:9444/gitlab"}, show=user)

    for label, base, env in (("gốc", ROOT, {**H, **C}), ("đường dẫn con", SUB, {**S, **C, **F})):
        say(f"\n[3] Các dạng lệnh adapter sẽ dùng: {label}")
        glab("api projects/<đường dẫn mã hóa>", "api", f"projects/{PID}", env=env, show=lambda o: json.loads(o)["http_url_to_repo"])
        glab("api --paginate, 2 mỗi trang", "api", "--paginate", f"projects/{PID}/labels?per_page=2", env=env,
             show=lambda o: f"{o.count(chr(34) + 'color' + chr(34))} label")
        glab("api graphql", "api", "graphql", "-f", 'query={project(fullPath:"%s"){fullPath}}' % PATH, env=env)
        glab("issue create -R <đường dẫn>", "issue", "create", "-R", PATH, "-t", f"t20 {RUN}", "-d", "x", "-y", env=env)
        glab("issue list -R <đường dẫn>", "issue", "list", "-R", PATH, "-O", "json", env=env, show=lambda o: f"{len(json.loads(o))} issue")
        for kind, url in (("SSH", f"ssh://git@localhost:2224/{PATH}.git"), ("HTTPS", f"{base}/{PATH}.git")):
            sh(["git", "remote", "set-url", "origin", url], cwd=WORK)
            glab(f"mr create -R, origin là {kind}", "mr", "create", "-R", PATH, "-s", BRANCH, "-b", "main", "-t", f"t20 {label} {RUN}",
                 "-d", "x", "-y", env=env, cwd=WORK)
            for mr in root("GET", f"projects/{PID}/merge_requests?state=opened"):
                root("PUT", f"projects/{PID}/merge_requests/{mr['iid']}", state_event="close")
        glab("issue list trong repo, không -R", "issue", "list", "-O", "json", env=env, cwd=WORK, show=lambda o: f"{len(json.loads(o))} issue")

    say("\n[3b] origin là SSH, đứng trong repo, -R <đường dẫn>, đường dẫn con: cách nào chạy được")
    sh(["git", "remote", "set-url", "origin", f"ssh://git@localhost:2224/{PATH}.git"], cwd=WORK)
    env = {**S, **C, **F}
    mk = ("mr", "create", "-R", PATH, "-s", BRANCH, "-b", "main", "-t", f"t20 ssh {RUN}", "-d", "x", "-y")
    glab("issue list -R", "issue", "list", "-R", PATH, "-O", "json", env=env, cwd=WORK, show=lambda o: f"{len(json.loads(o))} issue")
    glab("api", "api", f"projects/{PID}", env=env, cwd=WORK, show=lambda o: json.loads(o)["path_with_namespace"])
    for name, extra, cwd, args in (("mr create, chạy từ thư mục ngoài repo", {}, TMP, mk),
                                   ("mr create, GITLAB_SSH_HOST=localhost", {"GITLAB_SSH_HOST": "localhost"}, WORK, mk),
                                   ("api POST merge_requests", {}, WORK, ("api", "-X", "POST", f"projects/{PID}/merge_requests", "-f",
                                    f"source_branch={BRANCH}", "-f", "target_branch=main", "-f", f"title=t20 api {RUN}"))):
        glab(name, *args, env={**env, **extra}, cwd=cwd, show=lambda o: re.findall(r'https://[^"\s]+/merge_requests/\d+', o)[-1])
        for mr in root("GET", f"projects/{PID}/merge_requests?state=opened"):
            root("PUT", f"projects/{PID}/merge_requests/{mr['iid']}", state_event="close")

    say("\n[4] git ls-remote với tổ hợp git -c của change push")
    for label, base in (("gốc", ROOT), ("đường dẫn con", SUB)):
        u = f"{base}/{PATH}.git"
        git(f"{label}: không khai CA", combo(base, ca=False), "ls-remote", u, "main")
        git(f"{label}: http.<url>.sslCAInfo", combo(base), "ls-remote", u, "main")
        git(f"{label}: http.sslCAInfo", combo(base, "-c", f"http.sslCAInfo={CA}", ca=False), "ls-remote", u, "main")
        git(f"{label}: GIT_SSL_CAINFO", combo(base, ca=False), "ls-remote", u, "main", env={"GIT_SSL_CAINFO": CA})
        git(f"{label}: remote SSH, insteadOf", combo(base, "-c", f"url.{base}/.insteadOf=ssh://git@localhost:2224/"),
            "ls-remote", f"ssh://git@localhost:2224/{PATH}.git", "main", env={"GIT_SSH_COMMAND": "false"})
    git("CA khác", [*combo(ROOT, ca=False), "-c", f"http.{ROOT}.sslCAInfo={TMP}/other.pem"], "ls-remote", f"{ROOT}/{PATH}.git", "main")
    git("file CA không có", [*combo(ROOT, ca=False), "-c", f"http.{ROOT}.sslCAInfo={TMP}/none.pem"], "ls-remote", f"{ROOT}/{PATH}.git", "main")

    say("\n[5] URL raw theo SHA (project private, không đăng nhập: GitLab chuyển tới trang đăng nhập)")
    sha = root("GET", f"projects/{PID}/repository/branches/main")["commit"]["id"]
    for base in (ROOT, SUB):
        _, o, _ = sh(["curl", "-s", "-o", os.devnull, "-w", "%{http_code} %{redirect_url}", "--cacert", CA, f"{base}/{PATH}/-/raw/{sha}/README.md"])
        say(f"  {base}/{PATH}/-/raw/<sha>/README.md -> {o}")


def pushes():
    say("\n[6] Push thật bằng tổ hợp git -c của change push")
    http8929 = f"http://{UP}"
    rc, _, e = sh(["git", *combo(http8929, ca=False), "fetch", "-q", f"{http8929}/{PATH}.git", "main:base"], cwd=WORK)
    if rc:
        raise RuntimeError("fetch: " + e)
    ssh_url = f"ssh://git@localhost:2224/{PATH}.git"
    for name, base, ca, ssh in (("http-goc", http8929, False, False), ("https-goc", ROOT, True, False), ("https-duong-dan-con", SUB, True, False),
                                ("https-goc-tu-remote-ssh", ROOT, True, True), ("https-con-tu-remote-ssh", SUB, True, True)):
        br = f"t20/{name}-{RUN}"
        sh(["git", "checkout", "-q", "-B", br, "base"], cwd=WORK)
        sh(["git", "commit", "-q", "--allow-empty", "-m", name], cwd=WORK)
        sh(["git", "remote", "set-url", "origin", ssh_url if ssh else f"{base}/{PATH}.git"], cwd=WORK)
        pre = combo(base, *(["-c", f"url.{base}/.insteadOf=ssh://git@localhost:2224/"] if ssh else []), ca=ca)
        rc = git(name, pre, "push", "-u", "origin", br, env={"GIT_SSH_COMMAND": "false"})
        who = None
        for _ in range(10 if rc == 0 else 0):
            ev = root("GET", f"projects/{PID}/events?action=pushed&per_page=20")
            who = next((x["author_username"] for x in ev if x["push_data"]["ref"] == br), None)
            if who:
                break
            time.sleep(1)
        say(f"  {'':<44}   người đẩy theo sự kiện: {who}")
    conf = open(os.path.join(WORK, ".git/config")).read()
    say(f"  .git/config có token: {'glpat-' in conf}; có sslCAInfo: {'sslCAInfo' in conf}; có helper: {'helper' in conf}")


def main():
    global TOKEN, TOKFILE, BRANCH
    say(f"tls-probe {'--push ' if PUSH else ''}{datetime.date.today()} | {sh(['glab', '--version'])[1]} | {sh(['git', '--version'])[1]}")
    say("GitLab " + root("GET", "version")["version"])
    certs()
    serve(ROOT); serve(SUB)
    try:
        pid = root("GET", f"projects/{PID}")["id"]
    except RuntimeError:
        ns = root("GET", f"namespaces/{quote('sandbox/team', safe='')}")["id"]
        pid = root("POST", "projects", name="t20-tls", path="t20-tls", namespace_id=ns, visibility="private", initialize_with_readme="true")["id"]
        for i in range(5):
            root("POST", f"projects/{pid}/labels", name=f"t20-{i}", color="#428BCA")
    sa = next((s for s in root("GET", f"projects/{pid}/service_accounts") if s["username"] == "t20-tls-bot"), None) or \
        root("POST", f"projects/{pid}/service_accounts", name="t20 tls bot", username="t20-tls-bot")
    try:
        root("POST", f"projects/{pid}/members", user_id=sa["id"], access_level=30)
    except RuntimeError as ex:
        if "already exists" not in str(ex):
            raise
    t = root("POST", f"projects/{pid}/service_accounts/{sa['id']}/personal_access_tokens", name=f"t20-{RUN}", scopes=["api"], expires_at=EXP)
    revoke.append(f"personal_access_tokens/{t['id']}")
    TOKEN, TOKFILE = t["token"], os.path.join(TMP, "bot.token")
    with os.fdopen(os.open(TOKFILE, os.O_WRONLY | os.O_CREAT, 0o600), "w") as fh:
        fh.write(TOKEN)
    os.mkdir(WORK)
    for a in (["init", "-q"], ["config", "user.name", "t20"], ["config", "user.email", "t20@example.invalid"],
              ["remote", "add", "origin", f"{ROOT}/{PATH}.git"]):
        sh(["git", *a], cwd=WORK)
    if PUSH:
        return pushes()
    BRANCH = f"t20/api-{RUN}"
    root("POST", f"projects/{pid}/repository/commits", branch=BRANCH, start_branch="main", commit_message="t20",
         actions=[{"action": "create", "file_path": f"t20-{RUN}.txt", "content": "x"}])
    reads()


rc = 0
try:
    main()
except Exception as ex:
    say(f"DỪNG GIỮA CHỪNG: {type(ex).__name__}: {ex}")
    rc = 1
finally:
    for p in revoke:
        try:
            root("DELETE", p)
            say("\nDọn: đã thu hồi token tạm.")
        except RuntimeError as ex:
            say(f"\nCHƯA thu hồi {p}: {ex}")
    shutil.rmtree(TMP, ignore_errors=True)
    with open(OUT, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("Kết quả:", OUT)
sys.exit(rc)

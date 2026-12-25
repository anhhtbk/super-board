#!/usr/bin/env bash
# Git gửi danh tính nào khi truyền credential theo từng lệnh? Chỉ ls-remote tới server HTTP giả
# ở 127.0.0.1:18929, HOME tạm; không push, không đụng cấu hình của người dùng.
T=$(mktemp -d); cd "$T" || exit 1
cat > srv.py <<'PY'
import http.server,base64,sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s):
        a=s.headers.get('Authorization'); 
        print('REQ', base64.b64decode(a.split()[1]).decode() if a else 'no-auth', flush=True)
        ok = a is not None
        s.send_response(200 if ok else 401)
        if ok: s.send_header('Content-Type','application/x-git-upload-pack-advertisement')
        else: s.send_header('WWW-Authenticate','Basic realm="x"')
        body=b'001e# service=git-upload-pack\n0000'+b'0000' if ok else b''
        s.send_header('Content-Length',str(len(body))); s.end_headers(); s.wfile.write(body)
    def log_message(s,*a): pass
http.server.HTTPServer(('127.0.0.1',18929),H).serve_forever()
PY
export HOME=$T/home GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0
unset GIT_ASKPASS SSH_ASKPASS
mkdir -p home; rm -rf r w; echo BOTTOKEN > tok; chmod 600 tok
git config --global user.email u@x; git config --global user.name U
U=http://127.0.0.1:18929
git init -q r; cd r; git commit -q --allow-empty -m a; git remote add origin $U/g/t/p.git
git remote add sshr ssh://git@127.0.0.1:2224/g/t/p.git
python3 ../srv.py > ../log & P=$!; sleep 1
HLP='!f(){ test "$1" = get && { echo username=bot; echo "password=$(cat '"$T"'/tok)"; }; }; f'
C=(-c credential.helper= -c "credential.$U.helper=" -c "credential.$U.helper=$HLP")
t(){ echo "## $1"; shift; : > ../log; "$@" 2>&1 | head -3; cat ../log; }
t "1 per-invocation helper" git "${C[@]}" ls-remote origin
git config --global credential.helper '!f(){ test "$1" = get && { echo username=me; echo password=USER; }; }; f'
t "2 user has global helper" git "${C[@]}" ls-remote origin
t "2b raw git" git ls-remote origin
t "3 ssh remote + insteadOf" git "${C[@]}" -c "url.$U/g/t/p.git.insteadOf=ssh://git@127.0.0.1:2224/g/t/p.git" ls-remote sshr
git "${C[@]}" -c "url.$U/g/t/p.git.insteadOf=ssh://git@127.0.0.1:2224/g/t/p.git" remote get-url --push sshr
printf 'machine 127.0.0.1 login netrcuser password NETRC\n' > ../home/.netrc; chmod 600 ../home/.netrc
t "4 user has .netrc" git "${C[@]}" ls-remote origin
t "5 .netrc + proactiveAuth" git "${C[@]}" -c http.proactiveAuth=basic ls-remote origin
git config "http.$U.extraHeader" "Authorization: Basic $(printf 'hdr:HDR'|base64)"
t "5b extraHeader" git "${C[@]}" -c http.proactiveAuth=basic ls-remote origin
t "5c extraHeader reset" git "${C[@]}" -c http.proactiveAuth=basic -c "http.$U.extraHeader=" ls-remote origin
git config --unset "http.$U.extraHeader"; rm ../home/.netrc
echo "## 6 worktree config"; git config extensions.worktreeConfig true; git worktree add -q ../w -b x
git -C ../w config --worktree --add "credential.$U.helper" ""; git -C ../w config --worktree --add "credential.$U.helper" "$HLP"
t "6a in worktree" git -C ../w ls-remote origin
t "6b main checkout" git ls-remote origin
kill $P; cat .git/config; git --version
cd /; rm -rf "$T"

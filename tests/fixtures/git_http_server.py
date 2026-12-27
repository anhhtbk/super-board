"""Real git over HTTP on this machine, as GitLab serves it: a login in the header, a bare repo
behind it, and a push that can lose its answer. Needs git http-backend, which comes with git."""
from base64 import b64decode
from http.server import BaseHTTPRequestHandler
import os
import subprocess
from threading import Thread

from runtime_http_server import LoopbackHTTPServer


class GitServer:
    """root: the folder of the repos. token: the login that may push, and more: {token: name} of others that
    may as well. pushed: who sent each push. lose: how many pushes lose their answer; arrives: whether those still do their work."""

    def __init__(self, root, token):
        self.token, self.more, self.pushed, self.lose, self.arrives = token, {}, [], 0, False
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.answer(b'')

            def do_POST(self):
                body = b''
                if self.headers.get('Transfer-Encoding') == 'chunked':
                    while size := int(self.rfile.readline(), 16):
                        body += self.rfile.read(size)
                        self.rfile.readline()
                    self.rfile.readline()
                else:
                    body = self.rfile.read(int(self.headers['Content-Length']))
                self.answer(body)

            def answer(self, body):
                login = b64decode((self.headers.get('Authorization') or 'Basic ').partition(' ')[2]).decode()
                name, _, password = login.partition(':')
                if password != server.token and password not in server.more:
                    if login:
                        server.pushed.append(f'{name} was turned away')
                    self.send_response(401)
                    self.send_header('WWW-Authenticate', 'Basic realm="GitLab"')
                    self.end_headers()
                    self.wfile.write(b'HTTP Basic: Access denied')
                    return
                path, _, query = self.path.partition('?')
                push = self.command == 'POST' and path.endswith('/git-receive-pack')
                lost = push and server.lose > 0
                if push:
                    server.pushed.append(server.more.get(password, name))
                    server.lose -= lost
                if not lost or server.arrives:
                    env = {**os.environ, 'GIT_PROJECT_ROOT': str(root), 'GIT_HTTP_EXPORT_ALL': '1', 'PATH_INFO': path, 'QUERY_STRING': query,
                           'REQUEST_METHOD': self.command, 'CONTENT_TYPE': self.headers.get('Content-Type') or '', 'REMOTE_USER': name,
                           'HTTP_CONTENT_ENCODING': self.headers.get('Content-Encoding') or '', 'CONTENT_LENGTH': str(len(body))}
                    said = subprocess.run(['git', 'http-backend'], input=body, capture_output=True, env=env).stdout
                if lost:
                    self.close_connection = True
                    return
                head, _, rest = said.partition(b'\r\n\r\n')
                headers = dict(line.split(': ', 1) for line in head.decode().splitlines())
                self.send_response(int(headers.pop('Status', '200').split()[0]))
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(rest)

        self.http = LoopbackHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.http.server_port}'
        Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()

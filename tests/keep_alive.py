import io
from http import HTTPStatus

from werkzeug.serving import WSGIRequestHandler


class KeepAliveRequestHandler(WSGIRequestHandler):
    "Leaves connections open like the web server of a real Moodle. The one of werkzeug closes each after its answer."

    protocol_version = 'HTTP/1.1'
    # Otherwise the content waits 40 ms for the client to confirm the headers.
    disable_nagle_algorithm = True

    def handle_one_request(self) -> None:
        # Like a real web server: who begins with https at a port for http must not wait for the end of a line.
        if self.rfile.peek(1)[:1] == b'\x16':
            self.close_connection = True
            return
        super().handle_one_request()

    def run_wsgi(self) -> None:
        environ = self.make_environ()
        # What the app does not read must not become the next request.
        environ['wsgi.input'] = io.BytesIO(self.rfile.read(int(environ.get('CONTENT_LENGTH') or 0)))
        try:
            self._answer(environ)
        except OSError:
            self.close_connection = True

    def _answer(self, environ: dict) -> None:
        start = []
        try:
            chunks = self.server.app(environ, lambda status, headers, exc_info=None: start.append((status, headers)))
        except Exception as error:
            self.log_error('%r', error)
            self.close_connection = True
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        status, headers = start[-1]
        length = next((int(value) for name, value in headers if name.lower() == 'content-length'), None)
        code, _, reason = status.partition(' ')
        self.send_response(int(code), reason)
        for name, value in headers:
            self.send_header(name, value)
        has_content = environ['REQUEST_METHOD'] != 'HEAD' and code not in ('204', '304')
        if length is None and has_content:
            self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.flush()

        sent = 0
        try:
            for chunk in chunks if has_content else ():
                self.wfile.write(chunk)
                self.wfile.flush()
                sent += len(chunk)
        except Exception as error:
            # The client must see that the answer is not complete.
            self.log_error('%r', error)
            self.close_connection = True
        finally:
            if hasattr(chunks, 'close'):
                chunks.close()
        if has_content and sent != length:
            self.close_connection = True

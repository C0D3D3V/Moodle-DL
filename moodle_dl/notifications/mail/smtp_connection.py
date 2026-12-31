import io
import smtplib
import socket
import time

_START_OF_CONTENT = 354


class SmtpConnection(smtplib.SMTP):
    # For the connection and for each answer
    MAX_SECONDS_FOR_ANSWER = 60
    # The server already has the whole mail and may check it. Whoever gives up earlier sends it twice, see RFC 5321
    # section 4.5.3.2.6.
    MAX_SECONDS_FOR_ANSWER_TO_CONTENT = 600

    def __init__(self, host: str, port: int):
        # The constructor already reads the first answer.
        self._has_sent_content = False
        super().__init__(host, port, timeout=self.MAX_SECONDS_FOR_ANSWER)

    def getreply(self) -> tuple[int, bytes]:
        # smtplib forgets the file when the connection gets a new socket.
        if self.file is None:
            self.file = io.BufferedReader(_LimitedReader(self.sock))
        seconds = self.MAX_SECONDS_FOR_ANSWER_TO_CONTENT if self._has_sent_content else self.timeout
        self.file.raw.end_of_answer = time.monotonic() + seconds
        try:
            code, text = super().getreply()
            self._has_sent_content = code == _START_OF_CONTENT
            return code, text
        finally:
            if self.sock is not None:
                self.sock.settimeout(self.timeout)


class _LimitedReader(io.RawIOBase):
    "The timeout of a socket starts anew with every byte, so an answer in small pieces would need its own end."

    end_of_answer = 0.0

    def __init__(self, sock: socket.socket):
        super().__init__()
        self._sock = sock

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        seconds_left = self.end_of_answer - time.monotonic()
        if seconds_left <= 0:
            raise TimeoutError('timed out')
        self._sock.settimeout(seconds_left)
        return self._sock.recv_into(buffer)

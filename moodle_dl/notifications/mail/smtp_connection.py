import io
import smtplib
import socket
import time


class SmtpConnection(smtplib.SMTP):
    # For the connection and for each answer
    MAX_SECONDS_FOR_ANSWER = 60

    def __init__(self, host: str, port: int):
        super().__init__(host, port, timeout=self.MAX_SECONDS_FOR_ANSWER)

    def getreply(self) -> tuple[int, bytes]:
        # smtplib forgets the file when the connection gets a new socket.
        if self.file is None:
            self.file = io.BufferedReader(_LimitedReader(self.sock))
        self.file.raw.end_of_answer = time.monotonic() + self.timeout
        try:
            return super().getreply()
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

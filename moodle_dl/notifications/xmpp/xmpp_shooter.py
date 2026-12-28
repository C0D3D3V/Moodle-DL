import xmpp

from moodle_dl.notifications.login_secrets import errors_without_password


class XmppShooter:
    def __init__(self, jid, password, recipient):
        self.jid = xmpp.protocol.JID(jid)
        # The debug output of the library contains the password.
        self.connection = xmpp.Client(server=self.jid.getDomain(), debug=False)
        self.is_connected = False
        self.password = password
        self.recipient = xmpp.protocol.JID(recipient)

    def send(self, message):
        if not self.is_connected:
            if not self.connection.connect():
                raise ConnectionError('XMPP server is not reachable')
            with errors_without_password(self.jid.getNode(), self.password):
                self.connection.auth(user=self.jid.getNode(), password=self.password, resource=self.jid.getResource())
            if not hasattr(self.connection, 'Bind') or self.connection.Bind.session != 1:
                raise ConnectionError('XMPP Session could not be opend')
            self.is_connected = True

        self.connection.send(xmpp.protocol.Message(to=self.recipient, body=message))

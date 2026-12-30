import xmpp

from moodle_dl.notifications.login_errors import LoginError, describe_failed_login, no_known_login, refused_login
from moodle_dl.notifications.xmpp.xmpp_client import Client

# Of the library, see SASL.FeaturesHandler
_KNOWN_MECHANISMS = {'DIGEST-MD5', 'PLAIN'}


class XmppShooter:
    def __init__(self, jid, password, recipient):
        self.jid = xmpp.protocol.JID(jid)
        # The debug output of the library contains the password.
        self.connection = Client(server=self.jid.getDomain(), debug=False)
        self.is_connected = False
        self.password = password
        self.recipient = xmpp.protocol.JID(recipient)

    def send(self, message):
        if not self.is_connected:
            if not self.connection.connect():
                raise ConnectionError('XMPP server is not reachable')
            with describe_failed_login('XMPP server'):
                way = self.connection.auth(
                    user=self.jid.getNode(), password=self.password, resource=self.jid.getResource()
                )
                # The library raises no error for a failed login, it only never gets to the step after it.
                if not way and not hasattr(self.connection, 'Bind'):
                    if not self.connection.isConnected():
                        raise ConnectionError
                    describe = refused_login if self._offers_known_login() else no_known_login
                    raise LoginError(describe('XMPP server'))
            # The old way to log in has no such step.
            if way != 'old_auth' and self.connection.Bind.session != 1:
                raise ConnectionError('XMPP Session could not be opend')
            self.is_connected = True

        self.connection.send(xmpp.protocol.Message(to=self.recipient, body=message))

    def _offers_known_login(self) -> bool:
        features = self.connection.Dispatcher.Stream.features
        mechanisms = features and features.getTag('mechanisms', namespace=xmpp.protocol.NS_SASL)
        if not mechanisms:
            # The library has tried the old way.
            return True
        offered = {mechanism.getData() for mechanism in mechanisms.getTags('mechanism')}
        return not offered.isdisjoint(_KNOWN_MECHANISMS)

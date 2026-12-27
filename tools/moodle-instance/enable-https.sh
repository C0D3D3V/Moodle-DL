#!/usr/bin/env bash
# Serves the site on port 443 with a self signed certificate when the site URL is https.
set -euo pipefail

if [[ "${MOODLE_INSTANCE_WWWROOT}" == https://* ]]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj /CN=localhost \
    -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1' \
    -keyout /etc/ssl/private/instance.key -out /etc/ssl/certs/instance.pem 2>/dev/null
  cat > /etc/apache2/sites-available/instance-https.conf <<'APACHE'
<VirtualHost *:443>
  DocumentRoot ${APACHE_DOCUMENT_ROOT}
  SSLEngine on
  SSLCertificateFile /etc/ssl/certs/instance.pem
  SSLCertificateKeyFile /etc/ssl/private/instance.key
</VirtualHost>
APACHE
  a2enmod -q ssl
  a2ensite -q instance-https
fi

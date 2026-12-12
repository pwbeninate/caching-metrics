#!/bin/sh
# Create a private CA and a server certificate for the metrics service.
#
#   scripts/make-certs.sh <hostname> [ip-address ...]
#
# Output (in ./certs, which is gitignored):
#   ca.pem / ca.key        the CA. Install ca.pem on each caching server (see README).
#   server.pem / server.key  the server cert (signed by the CA) and its key.
# The hostname and every IP are put in subjectAltName; macOS ignores the common name.
set -eu

if [ $# -lt 1 ]; then
  echo "usage: $0 <hostname> [ip-address ...]" >&2
  exit 2
fi

HOST=$1
shift
OUT=${CERT_DIR:-certs}
mkdir -p "$OUT"
umask 077

if [ -e "$OUT/ca.pem" ] || [ -e "$OUT/server.pem" ]; then
  echo "error: $OUT already contains certificates; remove them first to regenerate." >&2
  exit 1
fi

SAN="DNS:$HOST"
for ip in "$@"; do SAN="$SAN,IP:$ip"; done

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

cat > "$TMP/ca.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
x509_extensions = ext
[dn]
CN = Caching Metrics Private CA
[ext]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
EOF

cat > "$TMP/server.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
[dn]
CN = $HOST
EOF

cat > "$TMP/server.ext" <<EOF
basicConstraints = CA:FALSE
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid,issuer
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = $SAN
EOF

# CA: 10 years. Server cert: 397 days, the longest macOS/Safari trust for a TLS cert.
openssl req -x509 -newkey rsa:3072 -nodes -days 3650 -config "$TMP/ca.cnf" \
  -keyout "$OUT/ca.key" -out "$OUT/ca.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -config "$TMP/server.cnf" \
  -keyout "$OUT/server.key" -out "$TMP/server.csr" 2>/dev/null
openssl x509 -req -in "$TMP/server.csr" -CA "$OUT/ca.pem" -CAkey "$OUT/ca.key" \
  -CAcreateserial -CAserial "$TMP/ca.srl" -days 397 -extfile "$TMP/server.ext" \
  -out "$OUT/server.pem" 2>/dev/null

chmod 600 "$OUT"/*.key
chmod 644 "$OUT"/*.pem

echo "Created in $OUT/: ca.pem ca.key server.pem server.key (SAN: $SAN)"
echo
echo "Start the service:"
echo "  CACHING_TLS_CERT=$OUT/server.pem CACHING_TLS_KEY=$OUT/server.key .venv/bin/python serve.py"
echo
echo "Trust the CA on each caching server:"
echo "  sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain $OUT/ca.pem"

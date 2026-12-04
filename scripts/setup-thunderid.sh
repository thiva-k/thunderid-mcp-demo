#!/bin/bash
# Fresh ThunderID: unzip the release, move it to the demo ports, run the quickstart setup.
# Wipes any previous demo ThunderID (users, apps, tokens). Safe to rerun. --download-only just fetches the zip.
set -euo pipefail
source "$(dirname "$0")/env.sh"

ZIP="$DEMO_ROOT/thunderid/thunderid-$TID_VERSION-$TID_PLATFORM.zip"
if [ ! -f "$ZIP" ]; then
  echo "⬇️  Downloading ThunderID $TID_VERSION ($TID_PLATFORM)"
  curl -fL --retry 3 --progress-bar -o "$ZIP.part" \
    "https://github.com/thunder-id/thunderid/releases/download/v$TID_VERSION/thunderid-$TID_VERSION-$TID_PLATFORM.zip"
  mv "$ZIP.part" "$ZIP"
fi
[ "${1:-}" = "--download-only" ] && { echo "✅ ThunderID $TID_VERSION downloaded"; exit 0; }

"$DEMO_ROOT/scripts/stop-thunderid.sh" >/dev/null 2>&1 || true
rm -rf "$TID_HOME"
unzip -q -o "$ZIP" -d "$DEMO_ROOT/thunderid"

if [ "$DEMO_PORT_PREFIX" != "80" ]; then
  echo "🔀 Moving ThunderID to ports $DP_PORT (DP), $AUTH_DP_PORT (auth-dp), $CP_PORT (CP)"
  find "$TID_HOME" -type f \( -name '*.sh' -o -name '*.yaml' -o -name '*.json' -o -path '*/apps/console/config.js' \) \
    -not -path '*/database/*' -print0 |
    xargs -0 sed -i '' -E "s/(^|[^0-9])8090([^0-9]|$)/\1$DP_PORT\2/g; s/(^|[^0-9])8091([^0-9]|$)/\1$AUTH_DP_PORT\2/g; s/(^|[^0-9])8095([^0-9]|$)/\1$CP_PORT\2/g"
fi


# The setup client: ./demo prepare uses it to import Harbor Bank's config into the Control Plane. It lives in
# auth-dp, the identity provider for Control Plane operators, holds the Control Plane's system permission, and
# gets a new random secret on every setup. Local demo only.
SETUP_SECRET="$(openssl rand -hex 24)"
cat > "$TID_HOME/auth-dp/bootstrap/90-harbor-demo-setup.yaml" <<YAML
resource_type: application
id: 019e7d00-0000-7000-8000-0000000000a1
name: Harbor Demo Setup
description: Imports the demo's ThunderID config into the Control Plane (./demo prepare)
type: custom
ouId: 01900000-0000-7000-8000-000000000001
inboundAuthConfig:
  - type: oauth2
    config:
      clientId: harbor-demo-setup
      clientSecret: "$SETUP_SECRET"
      grantTypes:
        - client_credentials
      tokenEndpointAuthMethod: client_secret_basic
      publicClient: false
---
resource_type: role
id: 019e7d00-0000-7000-8000-0000000000a2
name: Harbor Demo Setup
description: Lets the demo's setup client manage the Control Plane
ouHandle: default
permissions:
  - resourceServerId: 01900000-0000-7000-8000-000000000021
    permissions:
      - system
assignments:
  - id: 019e7d00-0000-7000-8000-0000000000a1
    type: app
YAML
printf 'SETUP_CLIENT_ID=harbor-demo-setup\nSETUP_CLIENT_SECRET=%s\n' "$SETUP_SECRET" > "$DEMO_ROOT/thunderid/automation.env"
chmod 600 "$DEMO_ROOT/thunderid/automation.env"

# Passkey sign-in for Harbor Bank's transfer approvals. An app may only name an ACR the deployment knows,
# so register "phr" (phishing-resistant, from the OpenID EAP ACR values) on the Data Plane, which issues the
# tokens, and on the Control Plane, which validates the apps it imports.
for plane in dp cp; do
  cat >> "$TID_HOME/$plane/deployment.yaml" <<'YAML'

oauth:
  auth_class:
    amrs:
      - hwk
      - user
    acr_amr:
      phr:
        - hwk
        - user
YAML
done

# One TLS certificate for all three planes, kept across setups so the presenter's Mac trusts it once (passkeys
# need a page without certificate errors). It is made here rather than by setup.sh because macOS only accepts a
# certificate for TLS when it names that use (extendedKeyUsage serverAuth). setup.sh reuses files that exist.
TLS_KEEP="$DEMO_ROOT/thunderid/tls"
if ! { [ -f "$TLS_KEEP/server.cert" ] && [ -f "$TLS_KEEP/server.key" ] &&
       openssl x509 -checkend 604800 -noout -in "$TLS_KEEP/server.cert" > /dev/null &&
       openssl x509 -noout -text -in "$TLS_KEEP/server.cert" | grep -q "TLS Web Server Authentication"; }; then
  echo "🔐 Creating the demo's TLS certificate (thunderid/tls)"
  rm -rf "$TLS_KEEP" && mkdir -p "$TLS_KEEP" && chmod 700 "$TLS_KEEP"
  openssl req -x509 -newkey rsa:2048 -nodes -keyout "$TLS_KEEP/server.key" -out "$TLS_KEEP/server.cert" -days 825 \
    -subj "/O=ThunderID/OU=ThunderID/CN=localhost" \
    -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign" \
    -addext "extendedKeyUsage=serverAuth" 2> /dev/null
  chmod 600 "$TLS_KEEP/server.key"
fi
mkdir -p "$TID_HOME/auth-dp/config/certs"
cp "$TLS_KEEP/server.cert" "$TLS_KEEP/server.key" "$TID_HOME/auth-dp/config/certs/"

echo "⚙️  Running the quickstart setup (takes ~30s)"
(cd "$TID_HOME" && ./setup.sh > "$DEMO_ROOT/thunderid/setup.log" 2>&1) || {
  tail -30 "$DEMO_ROOT/thunderid/setup.log"; exit 1; }
cmp -s "$TLS_KEEP/server.cert" "$TID_HOME/dp/config/certs/server.cert" || {
  echo "❌ setup.sh replaced the demo's TLS certificate"; exit 1; }
cp "$TLS_KEEP/server.cert" "$TID_CERT"
echo "✅ ThunderID $TID_VERSION is set up. Start it with scripts/start-thunderid.sh"

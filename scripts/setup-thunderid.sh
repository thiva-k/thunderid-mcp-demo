#!/bin/bash
# Fresh ThunderID: unzip the release, move it to the demo ports, run the quickstart setup.
# Wipes any previous demo ThunderID (users, apps, tokens). Safe to rerun.
set -euo pipefail
source "$(dirname "$0")/env.sh"

ZIP="$DEMO_ROOT/thunderid/thunderid-$TID_VERSION-$TID_PLATFORM.zip"
if [ ! -f "$ZIP" ]; then
  echo "⬇️  Downloading ThunderID $TID_VERSION ($TID_PLATFORM)"
  curl -fL --retry 3 --progress-bar -o "$ZIP.part" \
    "https://github.com/thunder-id/thunderid/releases/download/v$TID_VERSION/thunderid-$TID_VERSION-$TID_PLATFORM.zip"
  mv "$ZIP.part" "$ZIP"
fi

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

echo "⚙️  Running the quickstart setup (takes ~30s)"
(cd "$TID_HOME" && ./setup.sh > "$DEMO_ROOT/thunderid/setup.log" 2>&1) || {
  tail -30 "$DEMO_ROOT/thunderid/setup.log"; exit 1; }
cp "$TID_HOME/dp/config/certs/server.cert" "$TID_CERT"
echo "✅ ThunderID $TID_VERSION is set up. Start it with scripts/start-thunderid.sh"

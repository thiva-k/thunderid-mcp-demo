# Shared settings for every demo script. Source it, don't run it.
#
# Ports: DEMO_PORT_PREFIX=80 keeps the ThunderID defaults (8090/8091/8095). The default 81
# moves the three planes to 8190/8191/8195 so the demo never fights a dev server or test run.

DEMO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export DEMO_ROOT

export TID_VERSION="${TID_VERSION:-2.0.0-m2}"
export DEMO_PORT_PREFIX="${DEMO_PORT_PREFIX:-81}"
export DP_PORT="${DEMO_PORT_PREFIX}90"
export AUTH_DP_PORT="${DEMO_PORT_PREFIX}91"
export CP_PORT="${DEMO_PORT_PREFIX}95"

export TID_PLATFORM="macos-$([ "$(uname -m)" = x86_64 ] && echo x64 || echo arm64)"
export TID_HOME="$DEMO_ROOT/thunderid/thunderid-$TID_VERSION-$TID_PLATFORM"
export TID_DP="https://localhost:$DP_PORT"
export TID_CP="https://localhost:$CP_PORT"
export TID_CERT="$DEMO_ROOT/thunderid/thunderid.cert"

# Console and seeded account credentials (demo only).
export ADMIN_USERNAME="${ADMIN_USERNAME:-admin}"
export ADMIN_PASSWORD="${ADMIN_PASSWORD:-admin}"
export SERVICE_DESK_USERNAME="${SERVICE_DESK_USERNAME:-admin}"
export SERVICE_DESK_PASSWORD="${SERVICE_DESK_PASSWORD:-admin}"

# The MCP server.
export MCP_PORT="${MCP_PORT:-8000}"
export MCP_URL="http://localhost:$MCP_PORT/mcp"

#!/usr/bin/env bash
# Verify fresh-volume Docker deploy and business-planning model install.
#
# Usage: ./scripts/verify-docker-fresh.sh
#
# This script:
#   1. Creates throwaway volumes for a throwaway compose project
#      (sempkm-fresh). The real dev volumes are never touched.
#   2. Builds and starts the stack
#   3. Waits for all services to be healthy
#   4. Creates an owner account and obtains a session cookie
#   5. Installs the business-planning model
#   6. Verifies 33 NodeShapes are loaded in the triplestore
#
# Prerequisites: Docker Compose, curl, jq (optional, for pretty output)
#
# The throwaway stack binds the same host ports as the dev stack (4000/8001),
# so stop the dev stack first with `docker compose stop` (NOT `down -v`).
# Everything this script creates is removed on exit.

set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

PROJECT=sempkm-fresh
export SEMPKM_RDF4J_VOLUME=sempkm-fresh_rdf4j_data
export SEMPKM_DATA_VOLUME=sempkm-fresh_sempkm_data
dc() { docker compose -p "$PROJECT" "$@"; }

if [ -n "$(docker compose -p sempkm ps -q 2>/dev/null)" ]; then
    echo "ERROR: the dev stack is running and holds ports 4000/8001."
    echo "Stop it first with: docker compose stop"
    exit 1
fi

COOKIE_JAR=$(mktemp)
cleanup() {
    rm -f "$COOKIE_JAR"
    echo ""
    echo "=== Cleanup: removing throwaway project and volumes ==="
    dc down -v 2>&1 | tail -3
    docker volume rm "$SEMPKM_RDF4J_VOLUME" "$SEMPKM_DATA_VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "=== Step 1: Create throwaway volumes ==="
docker volume create "$SEMPKM_RDF4J_VOLUME" >/dev/null
docker volume create "$SEMPKM_DATA_VOLUME" >/dev/null
echo "Created $SEMPKM_RDF4J_VOLUME and $SEMPKM_DATA_VOLUME"

echo ""
echo "=== Step 2: Build and start fresh ==="
dc up --build -d 2>&1 | tail -10

echo ""
echo "=== Step 3: Wait for services to be healthy ==="
MAX_WAIT=120
ELAPSED=0
while [ $ELAPSED -lt $MAX_WAIT ]; do
    API_STATUS=$(dc ps --format json api 2>/dev/null | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('Health',''))" 2>/dev/null || echo "")
    if [ "$API_STATUS" = "healthy" ]; then
        echo "API is healthy after ${ELAPSED}s"
        break
    fi
    sleep 5
    ELAPSED=$((ELAPSED + 5))
    echo "  Waiting... (${ELAPSED}s)"
done

if [ "$API_STATUS" != "healthy" ]; then
    echo "ERROR: API did not become healthy within ${MAX_WAIT}s"
    dc logs api | tail -30
    exit 1
fi

dc ps
echo ""

echo "=== Step 4: Verify entrypoint created data directories ==="
dc exec -T api ls -d /app/data/apps /app/data/imports
echo "Directories exist ✓"
echo ""

echo "=== Step 5: Create owner account ==="
SETUP_TOKEN=$(dc exec -T api cat /app/data/.setup-token)
curl -sf -X POST http://localhost:8001/api/auth/setup \
    -H "Content-Type: application/json" \
    -d "{\"token\": \"$SETUP_TOKEN\", \"email\": \"admin@example.com\", \"display_name\": \"Admin\"}" \
    > /dev/null
echo "Owner account created ✓"

echo ""
echo "=== Step 6: Obtain session cookie ==="
MAGIC_TOKEN=$(curl -sf -X POST http://localhost:8001/api/auth/magic-link \
    -H "Content-Type: application/json" \
    -d '{"email": "admin@example.com"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])")

curl -sf -c "$COOKIE_JAR" -X POST http://localhost:8001/api/auth/verify \
    -H "Content-Type: application/json" \
    -d "{\"token\": \"$MAGIC_TOKEN\"}" > /dev/null
echo "Session obtained ✓"

echo ""
echo "=== Step 7: Install business-planning model ==="
INSTALL_RESULT=$(curl -sf -b "$COOKIE_JAR" -X POST http://localhost:8001/api/models/install \
    -H "Content-Type: application/json" \
    -d '{"path": "/app/models/business-planning"}')
echo "$INSTALL_RESULT"
echo "Model installed ✓"

echo ""
echo "=== Step 8: Verify 33 NodeShapes loaded ==="
# Query the triplestore directly (the /api/sparql endpoint scopes to
# urn:sempkm:current, so model graphs are not visible through it)
SHAPE_COUNT=$(dc exec -T api curl -sf -X POST \
    http://triplestore:8080/rdf4j-server/repositories/sempkm \
    -H 'Content-Type: application/sparql-query' \
    -H 'Accept: application/sparql-results+json' \
    -d 'SELECT (COUNT(?s) AS ?count) WHERE { GRAPH <urn:sempkm:model:business-planning:shapes> { ?s a <http://www.w3.org/ns/shacl#NodeShape> } }' \
    | python3 -c "import sys,json; print(json.load(sys.stdin)['results']['bindings'][0]['count']['value'])")

echo "NodeShape count: $SHAPE_COUNT"
if [ "$SHAPE_COUNT" = "33" ]; then
    echo "✅ PASS: All 33 NodeShapes loaded"
else
    echo "❌ FAIL: Expected 33 NodeShapes, got $SHAPE_COUNT"
    exit 1
fi

echo ""
echo "=== All checks passed ==="

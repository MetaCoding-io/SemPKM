#!/bin/sh
# Populate the shared volume from the build output on every container start.
# /build-assets/ holds the pristine build output baked into the Docker image.
# /srv/built-assets/ is the shared named volume:
#   - nginx serves /assets/* from this path (via alias directive)
#   - API container reads manifest.json from here (mounted at /app/frontend_assets/)
#
# This runs on every start, so `docker compose build frontend && docker compose up -d`
# automatically updates assets without needing `docker compose down -v`.
#
# Ordering guarantees race-free updates even when `api` starts before `frontend`:
#   1. Copy all non-manifest assets first so every hash referenced by the new
#      manifest is already present on disk before manifest.json swaps.
#   2. Atomically replace manifest.json via temp file + mv -f (fresh mtime + new
#      inode) so the API hot-reloads cleanly and never observes partial JSON.
#   3. Prune stale hashed files from previous builds after the new manifest is live.

if [ -d /build-assets ] && [ -f /build-assets/manifest.json ]; then
    mkdir -p /srv/built-assets

    # 1. Copy all assets except manifest.json (and its .gz) first
    for f in /build-assets/*; do
        [ -e "$f" ] || continue
        base=$(basename "$f")
        case "$base" in
            manifest.json|manifest.json.gz) continue ;;
        esac
        cp -rp "$f" "/srv/built-assets/$base" 2>/dev/null || cp -r "$f" "/srv/built-assets/$base" 2>/dev/null || true
    done

    # 2. Atomically install manifest.json (and manifest.json.gz if present)
    if [ -f /build-assets/manifest.json.gz ]; then
        cp /build-assets/manifest.json.gz /srv/built-assets/.manifest.json.gz.tmp \
            && mv -f /srv/built-assets/.manifest.json.gz.tmp /srv/built-assets/manifest.json.gz
    fi
    cp /build-assets/manifest.json /srv/built-assets/.manifest.json.tmp \
        && mv -f /srv/built-assets/.manifest.json.tmp /srv/built-assets/manifest.json

    # 3. Prune stale files from previous builds no longer in /build-assets/
    for existing in /srv/built-assets/*; do
        [ -e "$existing" ] || continue
        base=$(basename "$existing")
        if [ ! -e "/build-assets/$base" ]; then
            rm -rf "$existing" 2>/dev/null || true
        fi
    done
fi

exec "$@"

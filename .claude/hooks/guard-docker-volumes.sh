#!/usr/bin/env bash
# PreToolUse guard: block commands that delete SemPKM Docker volumes.
# See KNOWLEDGE.md R09. The dev triplestore was wiped twice by `down -v`.
#
# Allowed: `docker compose -p <throwaway-name> ... down -v` where the project
# name is not one of the real stacks below. Use that for fresh-volume tests.

PROTECTED_PROJECTS="sempkm sempkm-demo sempkm-test sempkm-test-ollama sempkm-federation-test"

cmd=$(jq -r '.tool_input.command // empty')
[ -z "$cmd" ] && exit 0

block() {
  echo "BLOCKED by .claude/hooks/guard-docker-volumes.sh: $1" >&2
  echo "Volume deletion destroys SemPKM data (KNOWLEDGE.md R09). To test on fresh volumes, use a throwaway project: docker compose -p sempkm-fresh up -d / docker compose -p sempkm-fresh down -v. If the user explicitly asked to wipe a real stack, ask them to run the command themselves." >&2
  exit 2
}

# docker compose / docker-compose ... down ... -v | --volumes
if echo "$cmd" | grep -Eq '(docker[[:space:]]+compose|docker-compose)[^;&|]*[[:space:]]down([[:space:]]|$)' \
   && echo "$cmd" | grep -Eq '[[:space:]](-v|--volumes)([[:space:]=]|$)'; then
  project=$(echo "$cmd" | grep -Eo '(-p|--project-name)[[:space:]=]+[^[:space:]]+' | head -1 | sed -E 's/^(-p|--project-name)[[:space:]=]+//')
  if [ -z "$project" ]; then
    block "'compose down -v' without an explicit throwaway -p project name"
  fi
  for p in $PROTECTED_PROJECTS; do
    [ "$project" = "$p" ] && block "'compose down -v' on protected project '$project'"
  done
fi

# docker volume rm/prune touching sempkm volumes, or blanket prunes
if echo "$cmd" | grep -Eq 'docker[[:space:]]+volume[[:space:]]+(rm|remove|prune)' \
   && echo "$cmd" | grep -Eq 'sempkm|prune'; then
  block "'docker volume rm/prune' on SemPKM volumes"
fi
if echo "$cmd" | grep -Eq 'docker[[:space:]]+system[[:space:]]+prune[^;&|]*--volumes'; then
  block "'docker system prune --volumes'"
fi

exit 0

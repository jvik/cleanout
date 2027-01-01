# The containers must own the seeded files, or Transmission can't write its state
export CLEANOUT_UID := `id -u`
export CLEANOUT_GID := `id -g`

[private]
default:
    @just --list

# Build the app, and start it with the fake data. The page is http://127.0.0.1:8484
up:
    test -e dev/data/expected.json || just seed
    docker compose up -d --build --wait --remove-orphans

# Make new fake data while the stack is stopped, e.g. `just seed --scale 3000`
seed *args:
    python3 -I dev/seed.py {{ args }}

# Stop, make new fake data and start again. Transmission writes to its folder when it stops, so the order matters
reset *args:
    docker compose stop
    just seed {{ args }}
    docker compose up -d --wait

# Stop and remove the containers. The fake data stays
down:
    docker compose down

# Follow the logs, of everything or e.g. `just logs app`
logs *services:
    docker compose logs -f --tail 100 {{ services }}

# Run the tests of the backend and the frontend, in containers
[parallel]
test: lint test-backend test-frontend

# Run the backend's tests. They see the whole repo, since one compares the answers with the page's types.ts
test-backend: (backend "pytest")

# Check the backend's types and style
lint: (backend "mypy") (backend "ruff check") (backend "ruff format --check")

[private]
backend command:
    docker run --rm -v "{{ justfile_directory() }}:/src:ro" -v cleanout-uv:/root/.cache/uv -w /src/backend \
        -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_LINK_MODE=copy -e PYTHONDONTWRITEBYTECODE=1 \
        ghcr.io/astral-sh/uv:python3.14-alpine uv run --frozen {{ command }}

# Run the frontend's tests, check its types and build it
test-frontend:
    docker run --rm -v "{{ justfile_directory() }}/frontend:/src:ro" -v cleanout-npm:/root/.npm -w /work node:24-alpine \
        sh -c "tar -C /src -c --exclude ./node_modules . | tar -x && npm ci --no-fund --no-audit && npm run typecheck && npm test && npm run build"

# Take the pictures in docs/screenshots again, with made-up data. The package and the image must be the same version
screenshots:
    mkdir -p docs/screenshots
    docker run --rm --init -u "$CLEANOUT_UID:$CLEANOUT_GID" -e HOME=/tmp -v "{{ justfile_directory() }}/frontend:/src:ro" \
        -v "{{ justfile_directory() }}/docs/screenshots:/screenshots" mcr.microsoft.com/playwright:v1.66.1-noble \
        sh -c "mkdir /tmp/work && cd /tmp/work && tar -C /src -c --exclude ./node_modules . | tar -x && npm ci --no-fund --no-audit && npm install --no-save --no-fund --no-audit playwright@1.66.1 && node screenshots.mjs /screenshots"

# Compare what the app shows with what was seeded
verify:
    python3 -I dev/verify.py

# Resets the data first, and leaves it changed. The groups are `films`, `series` and `refusals`, and all of them by default
[doc("Delete things in many ways and check that nothing else is touched. Or only some, e.g. `just verify-delete films`")]
verify-delete *groups: reset
    python3 -I dev/verify.py --delete {{ groups }}

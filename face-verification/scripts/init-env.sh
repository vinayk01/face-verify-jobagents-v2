#!/usr/bin/env bash
# Creates .env with fresh random secrets. Never overwrites an existing .env.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then echo ".env already exists - leaving it alone."; exit 0; fi
rand() { python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom($1)).decode().rstrip('='))"; }
cp .env.example .env
JWT=$(rand 48)
# a Fernet key is exactly 32 random bytes, url-safe base64 (44 chars, with '=' padding)
KEY=$(python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())")
DBP=$(rand 18)
sed -i "s|^JWT_SECRET=.*|JWT_SECRET=${JWT}|; s|^TEMPLATE_KEY=.*|TEMPLATE_KEY=${KEY}|; s|^DB_PASSWORD=.*|DB_PASSWORD=${DBP}|" .env
chmod 600 .env
echo "Created .env with new secrets."

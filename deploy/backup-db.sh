#!/usr/bin/env bash
# Saves the database tables from the live server: backup-db.sh <file.json.gz>
# Holds people's e-mail addresses and password hashes: private places only.
# PikPak's own sign-in (pikpak_tokens) is left out; the server signs in again by itself.
# To put a table back: restore the schema (supabase_schema.sql, tordroid_plus_setup.sql), then insert each
# row with SupabaseService().client.table(<name>).upsert(rows).execute().
set -euo pipefail
ssh -i ~/.ssh/tordroid_oracle ubuntu@130.210.22.212 'docker exec -i tordroid-plus-server-1 python -' > "$1" <<'PY'
import gzip, json, sys
from supabase import create_client
from app.core.config import AppConfig
db = create_client(AppConfig.SUPABASE_URL, AppConfig.SUPABASE_KEY)
out = {}
for table, key in (("users", "id"), ("invite_codes", "id"), ("public_actions", "id"), ("watch_progress", "user_email"), ("daily_statistics", "id")):
    rows, page = [], 0
    while True:
        part = db.table(table).select("*").order(key).range(page * 1000, page * 1000 + 999).execute().data
        rows += part; page += 1
        if len(part) < 1000: break
    out[table] = rows
sys.stdout.buffer.write(gzip.compress(json.dumps(out).encode()))
PY

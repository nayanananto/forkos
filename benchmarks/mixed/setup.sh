#!/usr/bin/env bash
set -euo pipefail
mkdir results
test "$(nproc)" = 4
printf '%s\n' "$GITHUB_SHA" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT" >results/revision.txt
lscpu | grep -E '^(Architecture|CPU\(s\)|Model name|Thread\(s\) per core):' >results/hardware.txt
python -m pip install -q 'aiohttp>=3.12,<4' 'asyncpg>=0.30,<1' 'psutil>=6,<8'
python -m pip install -q --no-deps imageio-ffmpeg==0.6.0
bin="$(mktemp -d)"
ln -s "$(python -c 'import imageio_ffmpeg as ff; print(ff.get_ffmpeg_exe())')" "$bin/ffmpeg"
pgbin="$(pg_config --bindir)"
test -x "$pgbin/initdb"
echo "$bin" >>"$GITHUB_PATH"
db="$(mktemp -d)"
"$pgbin/initdb" -D "$db/db" -A trust --locale=C -E UTF8
"$pgbin/pg_ctl" -D "$db/db" -o "-h '' -k $db -p 55433 -c jit=off -c max_parallel_workers_per_gather=0 -c autovacuum=off" -l "$db/log" start
printf 'PGHOST=%s\nPGPORT=55433\nPGDATABASE=postgres\nPGUSER=%s\n' "$db" "$(id -un)" >>"$GITHUB_ENV"
"$bin/ffmpeg" -version | head -n1
"$pgbin/postgres" --version | tee -a results/hardware.txt
pip freeze >results/versions.txt

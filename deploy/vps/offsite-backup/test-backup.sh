#!/usr/bin/env bash
# Disposable CI only: real PostgreSQL, real pg_dump/restore, real age.
# The AWS client alone is replaced by a local capture; no network upload.
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")"
TMP="$(mktemp -d)"
DB=ithute-pay-postgres-1
CID=""
trap 'if [[ -n "$CID" ]]; then docker stop "$CID" >/dev/null 2>&1 || true; fi; rm -rf "$TMP"' EXIT
export BACKUP_WORK_DIR="$TMP/work" BACKUP_LOCK="$TMP/deploy.lock"
export BACKUP_MODE=s3 BACKUP_MAX_MIB=64 BACKUP_MIN_FREE_MIB=64
export BACKUP_BUCKET=ci-test-bucket BACKUP_BUCKET_OWNER=123456789012 AWS_REGION=us-east-1
export CAPTURE="$TMP/capture"
mkdir -m 700 "$BACKUP_WORK_DIR" "$TMP/bin" "$CAPTURE"
age-keygen -o "$TMP/identity"
export BACKUP_RECIPIENT="$(age-keygen -y "$TMP/identity")"
cat > "$TMP/bin/aws" <<'MOCK'
#!/usr/bin/env python3
import base64, hashlib, os, pathlib, sys

args = sys.argv[1:]
assert args[:4] == ["--region", "us-east-1", "s3api", "put-object"]
opts = dict(zip(args[4::2], args[5::2]))
assert opts["--bucket"] == "ci-test-bucket"
assert opts["--expected-bucket-owner"] == "123456789012"
assert opts["--if-none-match"] == "*"
assert opts["--key"].startswith("ithutepay/postgres/ithutepay-")
assert opts["--key"].endswith(".dump.age")
assert opts["--checksum-algorithm"] == "SHA256"
assert opts["--query"] == "ChecksumSHA256"
data = pathlib.Path(opts["--body"]).read_bytes()
assert data.startswith(b"age-encryption.org/v1\n")
assert b"fixture-marker-not-for-plaintext-upload" not in data
checksum = base64.b64encode(hashlib.sha256(data).digest()).decode()
assert checksum == opts["--checksum-sha256"]
capture = pathlib.Path(os.environ["CAPTURE"])
(capture / "backup.age").write_bytes(data)
(capture / "checksum").write_text(checksum)
print("wrong-checksum" if os.environ.get("BAD_CHECKSUM") else checksum)
MOCK
chmod 700 "$TMP/bin/aws"
export PATH="$TMP/bin:$PATH"
docker pull postgres:17-alpine
CID="$(docker run -d --rm --name "$DB" --network none \
  --label com.docker.compose.project=ithute-pay --label com.docker.compose.service=postgres \
  -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=disposable-test-only -e POSTGRES_DB=fixture \
  postgres:17-alpine)"
READY=no
for i in $(seq 1 60); do
  if [[ "$(docker exec "$CID" cat /proc/1/comm)" == postgres ]] &&
     docker exec "$CID" pg_isready -U postgres -d fixture >/dev/null 2>&1; then
    READY=yes; break
  fi
  sleep 2
done
[[ "$READY" == yes ]]
docker exec -i "$CID" psql -X -v ON_ERROR_STOP=1 -U postgres -d fixture <<'SQL'
CREATE TABLE alembic_version (version_num text NOT NULL);
INSERT INTO alembic_version VALUES ('0058_synthetic_invoices');
CREATE TABLE sample (value text NOT NULL);
INSERT INTO sample VALUES ('fixture-marker-not-for-plaintext-upload');
SQL
# The local mode must not require AWS credentials or invoke the AWS client.
export BACKUP_LOCAL_DIR="$TMP/local"
mkdir -m 700 "$BACKUP_LOCAL_DIR"
env -u BACKUP_BUCKET -u BACKUP_BUCKET_OWNER -u AWS_REGION BACKUP_MODE=local bash backup-offsite
[[ ! -e "$CAPTURE/backup.age" ]]
mapfile -t LOCAL < <(find "$BACKUP_LOCAL_DIR" -mindepth 1 -maxdepth 1 -type d -name 'ithutepay-*')
[[ "${#LOCAL[@]}" == 1 ]]
[[ "$(stat -c %a "${LOCAL[0]}")" == 700 && "$(stat -c %a "${LOCAL[0]}/backup.dump.age")" == 600 ]]
bash verify-restore "${LOCAL[0]}/backup.dump.age" "$TMP/identity" "$(cat "${LOCAL[0]}/checksum.sha256.base64")" \
  0058_synthetic_invoices postgres:17-alpine
# Invalid/impossible resource limits never create a new archive.
if BACKUP_MODE=local BACKUP_MIN_FREE_MIB=999999 bash backup-offsite; then
  echo "Disk reserve incorrectly bypassed" >&2; exit 1
fi
[[ "$(find "$BACKUP_LOCAL_DIR" -mindepth 1 -maxdepth 1 | wc -l)" == 1 ]]
bash backup-offsite
[[ -z "$(ls -A "$BACKUP_WORK_DIR")" ]]
bash verify-restore "$CAPTURE/backup.age" "$TMP/identity" "$(cat "$CAPTURE/checksum")" \
  0058_synthetic_invoices postgres:17-alpine
# Verify actual fixture row in decrypted archive (SQL output never contains production data).
age -d -i "$TMP/identity" "$CAPTURE/backup.age" |
  docker exec -i "$CID" pg_restore --data-only --table=sample -f - |
  grep -F 'fixture-marker-not-for-plaintext-upload'
if bash verify-restore "$CAPTURE/backup.age" "$TMP/identity" wrong-checksum 0058_synthetic_invoices postgres:17-alpine; then
  echo "Corrupt checksum incorrectly passed" >&2; exit 1
fi
age-keygen -o "$TMP/wrong-identity"
if bash verify-restore "$CAPTURE/backup.age" "$TMP/wrong-identity" "$(cat "$CAPTURE/checksum")" 0058_synthetic_invoices postgres:17-alpine; then
  echo "Wrong identity incorrectly passed" >&2; exit 1
fi
if BAD_CHECKSUM=1 bash backup-offsite; then
  echo "Wrong server checksum incorrectly passed" >&2; exit 1
fi
[[ -z "$(ls -A "$BACKUP_WORK_DIR")" ]]
rm -f "$CAPTURE/backup.age"
# Lock coordination and failed pg_dump must never upload.
(
  flock 8
  if bash backup-offsite; then echo "Lock incorrectly bypassed" >&2; exit 1; fi
) 8>"$BACKUP_LOCK"
[[ ! -e "$CAPTURE/backup.age" ]]
docker exec "$CID" psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres -c 'DROP DATABASE fixture'
if bash backup-offsite; then echo "Failed dump incorrectly passed" >&2; exit 1; fi
[[ ! -e "$CAPTURE/backup.age" && -z "$(ls -A "$BACKUP_WORK_DIR")" ]]
if BACKUP_MODE=local bash backup-offsite; then echo "Failed local dump incorrectly passed" >&2; exit 1; fi
[[ "$(find "$BACKUP_LOCAL_DIR" -mindepth 1 -maxdepth 1 | wc -l)" == 1 ]]
echo "PASS: encrypted backup, real isolated restore, checksum, key, lock and failure checks"

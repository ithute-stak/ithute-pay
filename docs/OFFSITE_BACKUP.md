# IthutePay encrypted off-site PostgreSQL backup

**Not activated by a code merge.** The production VPS remains image-only. No repository checkout, application build, migration, service restart, volume deletion, or production data transmission is part of installing these operator-managed files. This is a proposed AWS S3 transport; do not use it until the owner approves the bucket, account, region, data-residency requirements and retention. The daily schedule is 00:30 UTC (02:30 Maseru), plus up to ten minutes of jitter.

## Security and scope

- The backup streams PostgreSQL's custom-format logical dump directly into age public-key encryption. Only ciphertext touches the backup staging directory or S3. A checksum-validated conditional upload must succeed before reporting success.
- The VPS has only a native age public recipient and a narrowly scoped AWS writer identity. Keep the recovery private key off the VPS and out of GitHub, logs, chat and object storage. Create two securely stored offline recovery-key copies; test both and record the recipient separately.
- Use an independently controlled AWS account/bucket with S3 Block Public Access, TLS-only policy, versioning, and a reviewed Object Lock default retention period. The writer must have only s3:PutObject on the dedicated ithutepay/postgres/* prefix: no deletion, listing, read, retention change, or governance bypass. Enforce conditional writes in the bucket policy. Use separate recovery credentials for downloading and verification. Do not grant the VPS administrative access.
- No automatic local backup or remote object deletion is implemented. Review retention, cost and storage growth before setting a retention policy; preserve existing validated local recovery files.
- Only PostgreSQL's logical database is backed up, not roles, Redis, deployment secrets, environment, provider credential-encryption keys or auth/push databases. Separately protect and rehearse recovery of the required IthutePay configuration/key material under operator custody. Redis persistence needs its own assessment. This is not a complete disaster-recovery plan and is not point-in-time recovery.
- Single-object upload is bounded at 5 GiB. If the encrypted database grows beyond this, redesign before enabling multipart. Monitor job failures, disk usage, last successful offsite object and age key custody. A local success does not prove future recoverability; restore rehearsal is required.

## Operator setup (after destination approval)

1. On a trusted recovery workstation, install age and create a key with a restrictive umask: `umask 077; age-keygen -o ithutepay-recovery.agekey`. Use `age-keygen -y ithutepay-recovery.agekey` for the public recipient only. Never copy the private key to production.
2. Provision the approved S3 bucket, writer profile and separate reader identity. Use AWS CLI v2 with checksum and conditional-write support, age, Docker and OpenSSL on the VPS. Provision root-only writer credentials through secure operator channels (prefer short-lived credentials where supported). Do not paste credentials into shell history.
3. Transfer only the reviewed files in deploy/vps/offsite-backup from the exact approved Git commit via a trusted administrative workstation, verify their integrity, and install with sudo:

       sudo install -m 0750 backup-offsite /opt/ithutepay-deploy/backup-offsite
       sudo install -m 0600 backup.conf.example /etc/ithutepay-backup.conf
       sudoedit /etc/ithutepay-backup.conf
       sudo install -m 0644 ithutepay-backup.service ithutepay-backup.timer /etc/systemd/system/
       sudo systemctl daemon-reload

   Fill every placeholder; the dedicated root AWS credential profile must exist. Confirm the current deployment lock path is /var/lock/ithutepay-deploy.lock; if customized, configure BACKUP_LOCK to exactly the same path. Ensure the database container's project/service labels agree. Do not enable the timer yet.
4. After explicit production transfer approval, run `sudo systemctl start ithutepay-backup.service` and inspect `sudo journalctl -u ithutepay-backup.service -n 30 --no-pager`. Record the successful object key and ciphertext SHA-256 (base64) through a secure operator channel.
5. Complete the offsite restore below, then enable `sudo systemctl enable --now ithutepay-backup.timer` and confirm `systemctl list-timers ithutepay-backup.timer`. Configure independent stale-backup and service-failure alerting before relying on the schedule. A missed or failed attempt requires operator action; Persistent=true catches a missed calendar event, not a failed job.

## Verify recovery away from production

Use the approved recovery reader credential on the trusted workstation (not the VPS). Download the **exact** recorded object from the approved bucket with AWS CLI v2, e.g. `aws s3api get-object --bucket APPROVED_BUCKET --expected-bucket-owner APPROVED_ACCOUNT --key RECORDED_OBJECT --checksum-mode ENABLED backup.dump.age`. Keep the expected checksum from a separately retained successful job record; never use only the hash calculated on the downloaded file as the expected value.

Use the matching, independently trusted, locally available PostgreSQL image and the expected database revision at the time of backup. For example, for the 0058 baseline:

    bash verify-restore backup.dump.age /secure/ithutepay-recovery.agekey RECORDED_BASE64_SHA256 0058_synthetic_invoices postgres:17-alpine

The temporary PostgreSQL instance has no network, host mount, published port or persistent volume; the decrypted dump streams into it. The script verifies checksum, authenticated decryption, transactional restore, expected Alembic revision and public table count. The rehearsal currently has a 2 GiB tmpfs limit; review recovery capacity before using larger archives. Perform additional application-specific balance and reconciliation checks against a separately retained expected snapshot as appropriate. Do not start production workers against the restored database. Record evidence and repeat regularly (at least monthly recommended, and after schema/key changes). A failed restore must be investigated and must not trigger any changes to production.

CI rehearses with disposable PostgreSQL and real age; the S3 client is a local test double. CI never accesses a production database, bucket, or private recovery identity. Actual S3 policy, delivery, and downloaded production archive recovery must be validated by operators.

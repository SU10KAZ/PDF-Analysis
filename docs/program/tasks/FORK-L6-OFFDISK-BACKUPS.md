# Task FORK-L6-OFFDISK-BACKUPS — encrypted copies off the server's disk

**Status (2026-11-28):** built and rehearsed (`51804eb88`); **not enabled**. The owner ruled that no off-disk copies are taken (`R-159r`); the facts it diverges from are recorded with that ruling. Enabling it later is runbook section 22, steps 1–7.

## Outcome
Copies of the database and objects leave the server's disk, encrypted on the client side, with a monthly restore drill.
Until this lands, losing the disk means losing the database. While it holds only the norms corpus, re-installing is the recovery path (`R-156i`).

## Owner and paths
The fork's operations lane: `infra/deploy/backup.sh` (new), its systemd timer, the `ALPHA_BACKUP_*` env names and `DEPLOYMENT_RUNBOOK.md`.

## Depends on
- **The off-disk target: answered by `R-159q` (2026-11-28), which revises `R-159p`.** It is the prefix `backups/` of the one Cloud.ru bucket `auditmanager` (`R-159m`), with the key already in the server's env file. The owner creates nothing. It is due before the first client data, the `FORK-L9` loads.
- **Known limit (`R-159q`).** After `FORK-LS3-OBJECT-STORAGE` the working objects and their copies share one bucket and one key. LS3 reopens the target before it goes live.

## Shape (built 2026-11-28; the build record below)
- `backup.sh` takes the `reset.sh` format (`database.dump`, `objects.attrs`, `objects/`) without the destructive step, and passes it to restic with client-side encryption, sending it to the off-disk target.
- It runs nightly. A migrating deploy keeps its own attested copy (`R-146t`, `R-93`, runbook section 13), so `deploy.sh` is not changed.
- A monthly restore drill runs in a throwaway compose project.
- Env: `ALPHA_BACKUP_REPOSITORY`, `_ACCESS_KEY_ID`, `_SECRET_ACCESS_KEY`, `_REGION`, `_PASSWORD`, `_KEEP_{DAILY,WEEKLY,MONTHLY}`, `_SCHEDULE`, `_DRILL_SCHEDULE`, `_DIR`, `_MIN_FREE_GIB`. The restic password and the target's keys live only in the env file on the server, and the password also off it with the owner.
- `ADR-0022` section 7: an erased project lives on in copies until their retention ends. This is accepted together with the decision.

## Checks
- A backup followed by a restore into a throwaway project.
- The restore drill's record.

## Integration and rollback
The timer can be disabled; the copies are kept by their retention.

## Enumerator ownership
- enumerated_set_changed: no

## Captured premise evidence
- premise: none

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: origin/dev
- origin_main_authority: none; the fork's delegated release integrator publishes main

## Build record (2026-11-28)
- **Paths:**
  - `infra/deploy/backup.sh` (`init`, `run`, `drill`, `status`, `install`);
  - `infra/deploy/systemd/auditmanager-backup{,-drill}.{service,timer}`;
  - the `ALPHA_BACKUP_*` block of `env/alpha.env.example`;
  - `readiness.sh` `off-host-backup`, which now reads `backup.sh`'s record;
  - runbook section 22 and `infra/deploy/README.md`;
  - the `ADR-0021` section 11 amendment;
  - `.gitignore` `infra/deploy/backups/`.
- **A copy:**
  - The database is dumped first (`--compress=0`) and read back.
  - The bucket is then mirrored incrementally into a staging copy that is kept between nights, and the five attributes are recorded (`object_attrs.py`).
  - Count and shape are verified before anything is sent; the manifest gets the checkout and the migration head.
  - restic sends it with `--host`/`--tag` set to the instance, then `forget --prune` thins out old copies.
- **A drill:**
  - `restic check --read-data-subset=5%`;
  - restore of the latest copy into a throwaway directory;
  - every object checked against its sha256;
  - `pg_restore --exit-on-error` into a throwaway container of the stack's PostgreSQL image with `--network none`, and its migration head compared with the manifest;
  - the container is removed by its id and the directory deleted, on success and on failure.
- **Deviations from the plan:**
  - `deploy.sh` is not hooked (above).
  - The env files are not in the copy, as for `reset.sh` (`ADR-0022` section 7). The owner is asked.
  - The default retention is 7 daily, 4 weekly and 3 monthly copies: at most about three months of erased data in copies. The owner is asked.
  - `readiness.sh`'s `off-host-backup` passes only on a recorded copy at most 36 hours old (`ADR-0021` commitment 14 kept).
- **Checks:**
  - `tests/integration/composition/test_backup_script.py`: 25 passed. Each guard refuses before any `docker`/restic call and is shown able to fail by deleting its block. The tests also cover the order of a copy, secrets only in restic's environment, an incomplete copy never sent, the drill's cleanup by id on each failure, and the units installed.
  - `test_readiness_command.py`: passed, except two cases that fail on this host without the change as well (`docker` and `bash` share `/usr/bin`, so a PATH without docker has no bash).
  - `tests/contract/test_compose_flag_forwarding.py::test_every_switch_the_api_reads_reaches_the_api_container`: fails without the change too (`AUDITMANAGER_V2_FLOW_REPAIR` is not forwarded); not this task's.
- **Rehearsal on a throwaway stack (`l6drill`):**
  - The stack was `postgres` and `s3` from the production images retagged, migrated to the image's head `0071_run_restart`, plus a second MinIO on 127.0.0.1 standing in for Cloud.ru, and restic 0.16.4, the Ubuntu 24.04 version, from the release with its checksum verified. The production containers were not touched.
  - `init`, then `run`: 3 objects, one key with a space and Cyrillic, were sent.
  - A repeat; one object was added and `run` sent 4.
  - With a 63 MB table added, a repeat sent 2.7 MB.
  - `drill`: the copy restored at `0071_run_restart` with 172 tables, all 4 objects matched their sha256, and no container or directory was left behind.
  - Found by the rehearsal and fixed: the drill's container left its anonymous data volume, a full copy of the database, behind. The script now removes it with `docker rm -f -v`, shown on a container of the same image (volumes 10, then 11, then 10).
  - Not rehearsed: an object removed from the bucket (`mc mirror --remove`), and `reset.sh --restore` from a restored copy (same format; its own restore path is `reset.sh`'s).
- **Not yet done on the server:** `apt install restic`, the `ALPHA_BACKUP_*` values, `init`, the first `run` and `drill` against Cloud.ru, `install`.

# Task FORK-LS3-OBJECT-STORAGE — move the fork's objects from MinIO to Cloud.ru Object Storage

## Outcome
The stack runs with an external S3 bucket (`ALPHA_S3_MODE=external`). The MinIO service and its volume are removed after a verified move.
**The premise of 2026-11 no longer holds:** «there are no client data yet, so no window, retention period or rehearsal is needed» (`R-156f`). Since 2026-12-06 the store holds the eight objects of PDF-proverka (section «The state on 2026-12-06»): the move needs a stop of the site, a rehearsal and a kept MinIO volume.

## Owner and paths
The fork's storage lane: `src/auditmanager/storage/**`, `infra/deploy/**`, `infra/deploy/compose.server.yml`, the S3 tests and this card. By `R-160k` (2026-12-07) also the bucket steps of `scripts/recovery/product_purge.py`, `project_erase.py`, `memory_forget.py` and their tests under `tests/integration/recovery/`.

## Depends on
- `FORK-L0-MEASURE`.

## Work
1. **Code.**
   - Add `ALPHA_S3_MODE=local|external` through `COMPOSE_PROFILES`; external drops the `s3` and `s3-init` services.
   - In external mode the application key is its own, not the MinIO root pair: remove the guard `S3_ACCESS_KEY_ID == MINIO_ROOT_USER`.
   - TLS to the bucket; checksum `when_required`.
   - Copy objects with a tool that keeps their five attributes, replacing `mc`.
   - `deploy.sh` and `verify-deployed.sh` work without the `s3` service.
2. **Provider checks before the switch:** TLS; a 25 MiB upload; a range read; latency, since every document view goes through the bucket;
   a lifecycle rule for abandoned multipart uploads.
3. **The move.** Copy the 28,920 norm objects with their attributes, then verify `blob_id` (sha256 and size) and the move fingerprint.
   Switch the env, run `verify-deployed.sh`, do a practice read, and only then remove the MinIO volume.
   - Alternative: when this lane lands before an import, import the norms bundle straight into the bucket.

## Owner decisions at the start
**Answered by `R-159m` (2026-11-27):** Cloud.ru, endpoint `https://s3.cloud.ru`, bucket `auditmanager`, region `ru-central-1`, access key written as `<tenant>:<key>`. The values are commented out in `infra/deploy/env/alpha.env`. What remains open and what the switch breaks today is listed in `.local/handoff/fork-ls3-s3-access.md`: the MinIO-root guard of `deploy.sh`, `s3-init` and `depends_on: s3` in compose, and the `mc` operator scripts.
The bucket is private. Its key is the one the owner's IT department issued, which lists 23 buckets (`R-160l`, 2026-12-07: used as issued; the recommendation of a key bound to this bucket alone is recorded as a divergence). Versioning is `Suspended`, and the erasure tools delete by version id (`R-160k`).
**Open before go-live (`R-159q`, 2026-11-28):** the same bucket holds `FORK-L6`'s encrypted copies under `backups/`. The working objects take their own prefix, and no purge or erasure path may touch `backups/`. With the objects in the bucket, the objects and their copies share one bucket and one key; the owner decides again whether that stays.

## Checks
- The storage tests.
- `docker compose config` in both modes.
- The provider checks.
- The move fingerprint compared before and after.

## Integration and rollback
`ALPHA_S3_MODE=local` together with the MinIO volume kept until the verified move.

## The state on 2026-12-06 (measured, read-only)
- **What moves:** the volume `newauditmanager-s3-data` is 23.85 GB (the norm objects and 1 265 loaded versions with their companions). The database (2.1 GB) stays local.
- **What the move frees:** those 24 GB. The disk has 105 GB free of 513 (79 % used); the old system's data is 106 GB (`/srv/auditmanager/data/projects_v2`), freed at stage 6 of `FORK-L9` by the owner's word.
- **The one-off copy of `R-88` holds no objects:** it is the database dump and an inventory of keys, sizes and ETags (`copy-serve.sh inventory-s3`). The copy before the switch therefore protects the database only; the rollback for the objects is the MinIO volume, kept until the owner releases it.
- **The provider is not yet proved against the product's calls.** The check of 2026-11-27 covered HeadBucket, List, Put, Get and Delete. The product also needs CopyObject with replaced metadata (every publication), ranged reads with an exact `Content-Range`, multipart uploads with ListMultipartUploads and ListParts, GetBucketVersioning, and uploads under botocore 1.43.90's default request checksums (a known refusal outside AWS). `.local/handoff/ls3-provider-check.sh` (the owner runs it with `sudo`; it reads only the commented `# S3_*` lines of the server's env file and prints no key) makes each call through a plain client and through the product's own `S3BlobStore`, with the default checksums and with `when_required`, and measures the latency. Proved on a throwaway MinIO on 2026-12-06 (all checks pass; a wrong key is reported as refusals, and the output holds no credential). **It comes first:** what it finds decides the client settings and whether the move is possible at all.

## The survey of 2026-12-06 (where the stack assumes the in-stack MinIO)
- **The client** (`storage/s3.py` `_build_client`): s3v4 and path addressing are already what Cloud.ru needs; nothing sets the request checksums; `max_attempts=1`, 5 s to connect and 30 s to read were chosen for a store on the same host. Seven other places build a client of their own (`scripts/recovery/product_purge.py`, `storage/check.py`, the loaders); the five `S3_*` names are frozen (`FF-01`), so a new setting is a constant, not a variable.
- **Compose:** `s3` and `s3-init` are ordinary services, and `api` and `worker` depend on both. Every profile of the file is opt-in today, and `tests/contract/test_compose_flag_forwarding.py` pins that only the embedder services have one.
- **`deploy.sh`:** the guard `derived-secrets-coherent` (the S3 key is the MinIO root pair) and the list of long-running services both name `s3`; `infra/deploy/lib/first_install_env.py` holds a second copy of the guard.
- **Operator scripts that talk to MinIO with `mc`:** `copy-serve.sh` (`capacity`, `inventory-s3`), `reset.sh` (it mirrors the **whole** bucket into its dump and **empties the whole bucket** before a restore) and `backup.sh`. `purge-product-data.sh`, `erase-project.sh` and `memory-forget.sh` use the product's client and delete exact keys only. The earlier handoff named `purge-product-data.sh` as an `mc` user and missed `reset.sh` and `backup.sh`.
- **The copy tool:** an object carries five attributes (the content type and four metadata keys: `blob-id`, `blob-role`, `content-sha256`, `content-size`); `mc mirror` drops them (`infra/deploy/object_attrs.py`). `product_purge.py` `snapshot_objects` already reads them without `mc` and is the model for the copier. An ETag changes when a multipart object is copied, so the comparison before and after is by key, size and sha256, never by ETag.
- **Tests that pin the above:** `test_compose_flag_forwarding.py`, `test_compose_log_and_memory_limits.py`, `test_minio_image_contract.py`, `test_deploy_script_refusals.py` (the guard count), `test_deploy_image_identity.py`, `test_first_install_env.py`, `test_stand_copy_refusals.py`, `test_reset_script_refusals.py`, `test_acme_overlay.py`. The storage integration tests create a bucket for each test, so they run against a local MinIO only; the provider is proved by the check script.
- **Not defined anywhere:** the «move fingerprint» of the work list. It is defined here: the sorted list of key, size and `content-sha256` of every object, taken from MinIO before the copy and from the bucket after it, and equal.

## The provider check of 2026-12-06 (the owner's run, 13:53 UTC)
Output: `.local/handoff/ls3-provider-check-20261206T135325Z.txt` (39 lines `OK`, none failed; nothing left in the bucket).
- **Every call the product makes is answered:** CopyObject with replaced metadata keeps the four keys and the content type; a ranged read returns the exact `Content-Range`; the adapter's multipart upload (5, 5 and 1 MiB), its abort, `put_blob`, a 25 MiB stream and the windowed read pass through `S3BlobStore` itself.
- **Request checksums need no setting:** the plain calls and the adapter pass both with botocore's default (`when_supported`) and with `when_required`. The client stays as it is.
- **Speed from this host, one stream, one sample each:** 25 MiB up at 12.0 and 3.9 MiB/s, down at 10.4 and 9.5 MiB/s; HeadObject median 65 ms (p95 75), a 64 KiB range median 76 ms (p95 120). The 5 s and 30 s timeouts hold; one attempt (`max_attempts=1`) against a store across the network is decided at step 2. At 4 to 12 MiB/s one stream moves 24 GB in 35 to 100 minutes; the copier's parallelism is measured at the rehearsal.
- **The key is not scoped:** ListBuckets answers 23 buckets, 22 other than the working one. The product would hold a key that reaches them. The owner's decision: the key stays as issued (`R-160l`).
- **No lifecycle rule** aborts abandoned multipart uploads; the product aborts its own, and none was open.
- **A finding the check printed as `OK` and should not have: `GetBucketVersioning` answers `Suspended`.** The check refused only `Enabled`. `scripts/recovery/product_purge.py`, `project_erase.py` and `memory_forget.py` call `require_unversioned_bucket`, which refuses `Enabled` and `Suspended` alike: on this bucket as it is, the purge, the erasure of a project and the forgetting of memory refuse. The check's step now refuses both answers. What `Suspended` means at this provider is not yet known: a bucket whose versioning was once enabled (then old versions may lie in it, and each delete leaves a delete marker), or the provider's answer for every bucket. `.local/handoff/ls3-versions-check.sh` answers it: it counts the objects, versions and delete markers of the bucket, writes one 1 KiB probe twice, deletes it as the product does, and reports what is left; it removes every version and marker of its probe and changes no setting. Proved on a throwaway MinIO in four states (never versioned; enabled with history; suspended; suspended with versions written while enabled), each told apart; a wrong key gives refusals and no credential in the output. **The owner's run of it comes before the choice** between a bucket that was never versioned and a change of the three tools' guard.

## The versions check of 2026-12-06 (the owner's run, 22:05 UTC)
Output: `.local/handoff/ls3-versions-check-20261206T220527Z.txt`. Every step ran.
- **The bucket is empty:** 0 objects, 0 versions, no version with a real version id. Versioning never wrote data that is still there. **No `backups/` lies in it:** `FORK-L6`'s copies are not in this bucket yet (`R-159q` stays a decision for the future, not a constraint on the move).
- **`GetBucketVersioning` answers `Suspended`, `MFADelete` absent.** An overwrite replaces the bytes (two writes of a key: one version, no version id answered). **A plain delete, which is what the product sends, removes the bytes and leaves a delete marker** (`DeleteMarker=True`, `VersionId=null`; 0 versions, 0 bytes, 1 marker). A delete that names the version id removes the marker.
- **17 delete markers lie in the bucket,** all empty: `ls3-check/` 6, `temporary/` 6, `blobs/` 4, `_access-check/` 1. The first sixteen are under the prefixes the provider check wrote to. **The provider check's last line («nothing of the check is left») was incomplete:** it listed objects and multipart uploads, not markers. The versions check removed its own probe by version id and left nothing.
- **What it means for the product as it stands:** the bytes of a deleted object do not stay, so the text of `require_unversioned_bucket`'s refusal («leave every byte in place») does not describe this bucket. The guard still refuses it, and for a reason that holds: `Suspended` is also the state of a bucket whose versioning was enabled and wrote versions, and there a plain delete does leave bytes. And each delete leaves a marker that keeps the key's name: one per staged upload (`temporary/` is deleted after every publication) and one per erased blob (`blobs/<sha256>`, the content's hash). Markers are not listed by ListObjectsV2 and no lifecycle rule removes them here (the provider check found none).
- **Not known:** whether this provider answers `Suspended` for a bucket that was never versioned, or this bucket's versioning was once switched on and then suspended. The provider's documentation was not found by a search. A new bucket whose versioning nobody touched answers it.
- **The choice (the owner's):** a new bucket, never versioned, with a key bound to it (it also closes the unscoped key; no code change; both checks run again on it), or this bucket with the three tools changed to delete by version id (a change of the erasure tools and of the `ADR-0006` fork note).
- **Replaced the same day by `R-160k`: the bucket `auditmanager` stays; the three tools delete by version id** (the next section). What `R-160j` said: a new bucket, never versioned, with a key bound to it. The owner creates both and writes them into the commented block; both checks run again on it. The provider check's last step now reads `ListObjectVersions` and fails on any delete marker or numbered version (proved on a throwaway MinIO: a never-versioned bucket passes; a suspended one fails with 16 markers, as Cloud.ru's run left). If the new bucket answers `Suspended` too, the choice returns to the owner.

## The erasure tools in a suspended bucket (`R-160k`, 2026-12-07)
- **`require_unversioned_bucket`** (`product_purge.py`, `project_erase.py`) now returns the versioning answer and refuses only what is neither absent nor `Suspended`; `Enabled` is still refused (the product's own deletes and overwrites would keep bytes there).
- **In a suspended bucket** each of the three tools lists every version and delete marker of exactly the key it deletes (`versions_of`), deletes each by its version id (`erase_key`; no marker is added), then checks that the key is not readable and that nothing of it is listed. A key that was absent but had a marker or an old version left is cleaned and counted as absent. The new check is the guard `versions-gone` in `project_erase.py` and `memory_forget.py` (forget: 34 guards), and a plain check in `product_purge.py`, whose own after-delete check is unmarked too.
- **In a bucket that was never versioned,** the in-stack MinIO today, the calls are what they were: one plain delete per key, no version listing.
- **Not covered:** the 17 empty markers the checks left, and the markers the product itself leaves under `temporary/` keys after each publication, are not removed by any tool: they hold no bytes, and their names are random upload tokens. The key stays as issued (`R-160l`).

### Checks run for `R-160k` (throwaway PostgreSQL and MinIO, one process, four cores, low priority)
- The new and touched cases: purge 6, erase 8 (with `versions-gone` and its mutant), forget 5: all pass.
- The tools' suites in full (`test_project_erase_pure`, `test_product_purge`, `test_project_erase`, `test_memory_forget`, the four comparison erase files, `test_memory_forget_precedent_tables`, `test_product_purge_executor_events`, `test_product_purge_script`, `test_project_erase_shapes`): 381 pass, 3 fail, 7 errors. The 3 failures (an unclassified `comment` event type; two dry runs' exact event counts) and the script suite's errors (`.env` absent in this worktree) are the same on the commit before the change (`e687862eb`, run in a throwaway worktree): not caused by it.
- Not run: `ruff` (not installed in this environment; the files parse); the shell wrappers' suites (they call the modules and are unchanged); a run against Cloud.ru itself (step 4).

## Step 2 as built (2026-12-06): the mode in `deploy.sh`, inert while `ALPHA_S3_MODE=local`
- **An overlay, not `COMPOSE_PROFILES`** (the Work list above named profiles). A profile on `s3` in the base file would have to be switched on by every script that builds a compose call of its own (`verify-deployed.sh`, `readiness.sh`, `reset.sh`, `copy-serve.sh`, `backup.sh`, the listeners library), or the running site would lose its store. `infra/deploy/compose.s3-external.yml` is read only when the mode is `external`; the base file is untouched, so `local` is the stack it was. The overlay puts `s3` and `s3-init` behind a profile nothing activates and marks the two dependencies of `api` and `worker` `required: false`. Measured with `docker compose config` (2.40.3): the two services leave the project and every other service is identical but for those two dependency terms.
- **`deploy.sh`:** reads `ALPHA_S3_MODE` (unset, empty or `local`: the default; `external`; any other word is refused before the build). In `external` the overlay is the second file of every compose call the script makes, `s3` is not asked for a container, `s3-init` is not asked after a failed `up`, and `derived-secrets-coherent` judges the database lines only. Two guards (39 in all): `external-store-configured` before the build (an `https://` endpoint, a region, a key that is set and is not the MinIO root pair, the overlay present) and `external-store-answers` after the build and before the migration (`S3BlobStore.check_access` in the built image, a signed HeadBucket; it writes nothing). The second exists because the health of `api` is its liveness port and says nothing about the store: without it a deploy would replace the containers against a store that does not answer.
- **Not touched by a deploy in `external`:** a still running `s3` container (no `--remove-orphans`; a service behind a profile is no orphan) and the volume `s3-data`. Stopping the old store is a step of the move.
- **`infra/deploy/lib/first_install_env.py` `check`:** the same rule by mode. **`alpha.env.example`:** `ALPHA_S3_MODE=local` with its description.
- **No client setting changed:** the provider check passed with botocore's default request checksums, so the `when_required` of the Work list is not needed.
- **Not in this step:** `apply-grants.sh` builds its own call from the base file (it talks to `postgres` only, which is right in both modes); the operator scripts that use `mc` or start the stack (`copy-serve.sh`, `reset.sh`, `backup.sh`), the copier, and `max_attempts` are step 3; a deploy in `external` mode against real containers is the rehearsal of step 4.

### Checks run for step 2 (one process at a time, four cores, low priority)
| Check | Result |
| --- | --- |
| `tests/integration/composition/test_deploy_s3_mode.py` (new: the default, an unknown word, the external run and its order, both guards with their deleted-guard mutants, the overlay's text, `docker compose config` of both lists) | 29 pass |
| `tests/unit/deploy/test_first_install_env.py` (one new test of the mode) and `test_every_guard_in_the_script_has_a_case_here` (39 guards) | 31 pass |
| Seven mutations of `deploy.sh`, each run against the new file and restored (the overlay in `local` too; `s3` still asked for a container; the MinIO equality in every mode; `s3-init` still asked; an unknown word read as `local`; the store asked after the migration; an `http://` endpoint accepted) | each fails 1 to 18 tests; the file compared equal after |
| The deploy and compose suites together: `test_deploy_script_refusals`, `test_db_roles_deploy_guards`, `test_acme_deploy_guards`, `test_default_credential_gate`, `test_stand_copy_fresh`, `test_reset_script_refusals`, `test_stand_copy_refusals`, `test_minio_image_contract`, `test_exposure_text_is_current`, `test_comparison_module_env_wiring`, `test_proxy_config_follows_checkout`, `test_worker_slots_setting`, `test_surface_counts_in_prose` and the four files of the next row | 957 pass, 33 fail, 3 skipped |
| The 33 failures (`test_deploy_image_identity` 20: this host's `/srv/auditmanager-copy` is not searchable by the account; `test_compose_flag_forwarding` 8 and `test_compose_log_and_memory_limits` 4: variables and the `norm-embed` service the tests do not know; `test_acme_overlay` 1: an image build) run on the commit before the change in a throwaway worktree | the same 33 names fail there |
| `tests/unit/deploy` whole | 230 pass, 1 skipped, 1 fail: `test_a_partial_download_is_resumed…` refuses a directory of mode 775; it passes under `umask 022` (this session's is 0002) |
| `bash -n infra/deploy/deploy.sh`, `git diff --check` | clean |

**Not run, and why:** `test_settings_defaults` and `test_api_token_channel` need the lane's `.env` and a database (36 tests refuse with that sentence); `test_deploy_image_identity` cannot say anything on this host (the row above), so the image-identity path of a deploy is not re-proved for this change; a deploy in `external` mode against real containers (step 4); `make gate`.

### Step 2 published and deployed (2026-12-06)
The owner's «Да, отправляй (Рекомендую)» for `774af2e4f`; pushed to `main` at 21:51 MSK as a fast-forward of `f90cd0d85`. The timer's run of 21:55 MSK ended with `Result=success` in 50 seconds; the host checkout is at `774af2e4f`; the image ids are unchanged and no container was recreated; `s3-init`, `migrate` and `release-notes` exited 0 (the `local` path, the in-stack store); `/login` answers 200. The timer's log and `verify-deployed.sh` are root-only and were not read. The server's `alpha.env` names no `ALPHA_S3_MODE`.

## Step 3 as built (2026-12-07): the copier, and the operator scripts in external mode
- **`infra/deploy/object_move.py`** (run by **`infra/deploy/move-objects.sh fingerprint|copy|verify`**). The source is the store the `api` service is configured for, which must still be the in-stack MinIO (`ALPHA_S3_MODE` local and `S3_ENDPOINT_URL=http://s3:9000`); the target is the commented `# S3_*` block of the env file (the tenant joined to the key). The values reach a one-off `api` container as environment only; nothing prints them. The report of each run is written to `infra/deploy/dumps/move-<UTC>/`.
- **What proves a copy:** the source bytes are hashed as they are read and must equal the object's `content-sha256` and `content-size`; every request carrying bytes to the target sends `Content-MD5`, and before the first copy the tool sends a probe with a wrong one that the target must refuse (`target-checks-md5`; a refused probe stores nothing, so it leaves no marker either); the target object's size, content type and four metadata keys must equal the source's (`HEAD`). Objects over 16 MiB go in 16 MiB parts, each with its own `Content-MD5`; a failed one aborts its upload.
- **The move fingerprint** is the sorted lines `key, size, content-sha256, content-type, blob-id, blob-role, content-size` and their SHA-256 (all five attributes, not only the three the survey named). `verify` takes it from both sides, writes the differences, and with `--read-back N|all` also reads target objects in full and hashes them. `verify` refuses while `api` or `worker` runs (`site-stopped`); `--while-running` is for a rehearsal and marks the report `NOT-FINAL`.
- **`copy` can be repeated:** only objects absent from the target or different there are copied; four at a time by default (`--jobs`, at most 16).
- **It never deletes an object** (a test pins that the module sends no `delete_*` call): the key reaches 22 other buckets (`R-160l`). A target object the source lacks is reported (`target-only.txt`) and fails `verify`.
- **Refused:** the same bucket as source and target; a target whose versioning is `Enabled` (`Suspended` is accepted, `R-160k`); a target that stores a body with a wrong `Content-MD5`; an `http://` target; a missing target line; a source that is not the in-stack store.
- **`reset.sh`, `backup.sh` and `copy-serve.sh inventory-s3` refuse when `ALPHA_S3_MODE` is not `local`.** They read and write objects through `mc` at `http://s3:9000`; after the switch that MinIO is not the site's store (its container is not removed by a deploy), so they would dump, empty or list the wrong store without saying so. `reset.sh` and `backup.sh` have a new guard `store-is-in-stack`; `copy-serve.sh`'s listing fails and `inventory-s3` refuses through its `inventory-read` guard (`capacity` prints `bucket_objects: unknown`). **Wiping or backing up the external bucket is not built.** `backup.sh` has no timer on this host; the end-of-pilot wipe (`R-4`) and `FORK-L6`'s copies need it later.
- **Not in this step:** `max_attempts` stays 1 in the product's client (`S3StorageSettings`); the rehearsal measures how often a request to Cloud.ru fails before it is changed. The copier's own client retries five times (standard mode); its bodies are bytes, so a retry resends the same bytes.

### Checks run for step 3 (one process, four cores, low priority)
| Check | Result |
| --- | --- |
| `tests/integration/storage_move/test_object_move.py` against a throwaway MinIO (two buckets per test; a multipart object of 11 MiB with 5 MiB parts; a suspended target; a target that drops `Content-MD5` or the metadata; a mutant for each of the six guards) | 13 pass |
| `tests/integration/composition/test_move_objects_script.py` (a stub `docker`; the four guards with their mutants; no value on a command line or in the output) | 11 pass |
| `test_reset_script_refusals`, `test_backup_script`, `test_stand_copy_refusals` (new cases for the external mode, with the mutants), `test_stand_copy_fresh`, `test_exposure_text_is_current`, `test_surface_counts_in_prose` | 367 pass, 2 skipped |
| `object_move.py` in a throwaway container of the deployed `api` image, no network | starts; refuses an empty source configuration |
| `bash -n` of the four scripts, `git diff --check` | clean |

**Not run:** `test_reset_rehearsal_counts_base_tables` (needs a PostgreSQL; the counting statement is unchanged); `move-objects.sh` against a real compose stack and Cloud.ru (step 4, the rehearsal); `ruff` (not installed).

## The order of work (revised 2026-12-06)
1. **The provider check** (the owner's run of the script; no change to the site). Run 2026-12-06: the calls pass and no checksum setting is needed; the versioning answer was open. The versions check ran the same day: the bucket is empty, a plain delete removes the bytes and leaves a marker; the owner chose a new bucket that was never versioned, with a key bound to it (`R-160j`); both checks run again on it (the sections above).
2. **The mode in code** (done: `774af2e4f`, deployed 2026-12-06), inert while `ALPHA_S3_MODE=local`: compose, `deploy.sh`, the second guard, the client settings, the env example, the tests. A release of its own; the running site does not change.
3. **The copier and the operator scripts** in external mode (`copy-serve.sh`, `reset.sh`, `backup.sh`), with the move fingerprint. Done 2026-12-07 (section «Step 3 as built»): the copier and its proof; the three scripts refuse in external mode.
4. **A rehearsal** on a throwaway stack: a copy of real objects to a throwaway target, the switch, a read of a sample, the way back.
5. **The move,** at a time the owner names: the copy of `R-88`, the site stopped, the copy, the fingerprints compared, the env switched, `verify-deployed.sh`, a read of a sample of documents; the MinIO volume is kept until the owner releases it.

## Enumerator ownership
- enumerated_set_changed: no

## Captured premise evidence
- premise: the store to be moved holds client data, and the one-off copy holds no objects

### P-01 — the size of the store and of the disk on 2026-12-06
- captured_at: 2026-12-06
- command: `docker system df -v`
- captured_output:
  ```text
  newauditmanager-postgres-data                                      1         2.112GB
  newauditmanager-s3-data                                            1         23.85GB
  ```
- interpretation: the two lines are the volumes of the database and of the object store; `df -h /` on the same day gave 513G in all, 382G used, 105G free

## Historical evidence
- correction_mode: none

## Publication authority
- development_target: origin/dev
- origin_main_authority: none; the fork's delegated release integrator publishes main

### `R-160k` published and deployed (2026-12-07)
- The owner's «Да, отправляй (Рекомендую)» for `0b1fe68e4`. Remote `main` was `774af2e4f`, a fast-forward; pushed 20:14 MSK.
- The timer's run of 20:15:01 to 20:15:52 MSK: `Result=success`, exit 0; the host checkout's `HEAD` is `0b1fe68e4`; the image ids of `api` and `web` are unchanged and no container was recreated; `/login` answers 200. The timer's log and `verify-deployed.sh` are root-only and were not read.
- `.local/handoff/ls3-provider-check.py` follows `R-160k`: `Suspended` passes, `Enabled` fails; empty delete markers are reported, a version with a real id fails.

### Step 3 published and deployed (2026-12-07)
- The owner's «Да, отправляй (Рекомендую)» for `3eb2033f7`; pushed to `main` at 22:31 MSK as a fast-forward of `0b1fe68e4`.
- The timer's run of 22:35:03 to 22:35:52 MSK: `Result=success`, exit 0; the host checkout's `HEAD` is `3eb2033f7`; the image ids of `api` and `web` are unchanged and no container was recreated; `/login` answers 200; `move-objects.sh` is on the host. The timer's log and `verify-deployed.sh` are root-only and were not read.

### The first copy run failed on TLS (2026-12-07 22:40 MSK), and the fix
- **What happened:** the owner started `move-objects.sh copy` as `systemd-run --unit=ls3-copy`. The tool's first call to the target (`GetBucketVersioning`) failed with `SSLError: CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain`. Nothing was copied or written. The report's `output.txt` was empty because the wrapper put only the tool's stdout there; the traceback was read from the unit's journal by the owner.
- **Cause, measured:** `s3.cloud.ru` presents the chain `GlobalSign GCC R46 OV TLS CA 2025` → `GlobalSign Root R46`. botocore 1.43.90 checks TLS against `certifi` when it is installed and otherwise against its own bundle. That bundle lacks Root R46: on the host and in the image, a connection checked against it fails and one checked against the system store succeeds. The host's `.venv` has `certifi` 2026.07.22, which is why the provider check of 2026-12-06, run from the host, passed. **The `api` image has no `certifi`, so the product itself would have failed every call to Cloud.ru after the switch;** the deploy guard `external-store-answers` would have refused that deploy. The provider check proved the calls from the host, not from the image: a gap in that check.
- **Fix:** `Dockerfile.api` sets `AWS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt`, the image's system store. Measured in a throwaway container of the deployed image: with it, a call to `s3.cloud.ru` passes TLS and is answered (with a dummy key: `InvalidAccessKeyId`). No dependency is added. The in-stack MinIO is plain `http` and does not consult the bundle. **The release rebuilds the `api` image, so a deploy recreates `api` and `worker`.**
- **Also:** the wrapper now sends the tool's stderr into the report too (`2>&1 | tee`); a test pins it and fails against the old line.
- **Checks:** `test_move_objects_script` 11 pass; `test_worker_composition`, `test_surface_counts_in_prose`, `test_agent_package`: 99 pass, 1 fails (`test_the_worker_has_the_apis_environment_except_the_secret`: `AUDITMANAGER_NORM_EMBED_URL`), and that test fails the same way without the change.
- **Published and deployed:** the owner's «Да, отправляй (Рекомендую)» for `df726f6e7`, pushed 22:50 MSK (fast-forward of `3eb2033f7`). The timer's run of 22:55:00 to 22:56:10 MSK: `Result=success`, exit 0; host `HEAD` `df726f6e7`; the `api` image was rebuilt (`sha256:f81b7dffe14e`), `api` and `worker` recreated and healthy, `web` unchanged; the running `api` has `AWS_CA_BUNDLE`; `/login` answers 200.

### The first full copy (2026-12-07 22:56 to 2026-12-08 00:41 MSK) and the second fix
- **The run:** `move-objects.sh copy` as `ls3-copy`, report `infra/deploy/dumps/move-20261207T195642Z/`. Target versioning `Suspended`; the target refused the wrong `Content-MD5` probe. Source: 32 706 objects, 23 823 501 797 bytes, all with `content-sha256`; the target held none. In 6 303 s: **31 194 copied (4.5 GB), 1 512 failed (about 19.3 GB)**, i.e. nearly every object over a few MB. Failures: `InvalidDigest` («The Content-MD5 you specified was invalid») on `PutObject` 934 and on `UploadPart` 30; `SSL ... EOF occurred in violation of protocol` 546; connect timeout 2. No failed object was stored: each was refused whole.
- **Cause (the evidence and its limit):** botocore 1.43.90's default `request_checksum_calculation=when_supported` sends every `PutObject`/`UploadPart` over https as `Content-Encoding: aws-chunked` with an `x-amz-checksum-crc32` trailer; with `when_required` the body goes plain (`Content-Length` = the bytes, `UNSIGNED-PAYLOAD`). Measured offline on the request headers. The copier sends a `Content-MD5` beside the chunked body; the product does not send one, and its multipart, `put_blob` and 25 MiB uploads passed the provider check with the default. That Cloud.ru mishandles `Content-MD5` with a multi-chunk `aws-chunked` body is the explanation that fits (small objects pass, large ones fail, the connection is cut mid-body) but was not tested against Cloud.ru directly; the second run decides it.
- **Fix:** the copier's client sets `request_checksum_calculation="when_required"`; the progress line also counts failures. A test captures the headers of a `PutObject` and an `UploadPart` and fails against the old setting. `test_object_move` 14 pass and `test_move_objects_script` 11 pass (throwaway MinIO). `infra/deploy/` is not in an image: the release recreates nothing.
- **Published and deployed:** the owner's «Да, отправляй (Рекомендую)» for `9c604bfd3`, pushed 09:18 MSK on 2026-12-08 (fast-forward of `df726f6e7`). The timer's run of 09:20:01 to 09:20:49 MSK: `Result=success`, exit 0; images unchanged, no container recreated; `/login` answers 200; the host's `object_move.py` carries `when_required`.

### The copy after the second fix (2026-12-08 11:30 to 12:10 MSK): complete
- **The run:** the owner's `move-objects.sh copy` as `ls3-copy` (exit 0), report `infra/deploy/dumps/move-20261208T083051Z/`. Target versioning `Suspended`; the wrong-`Content-MD5` probe refused. Source 32 706 objects; already equal in the target 31 194; to copy 1 512 (19 262 119 832 bytes); target-only 0; without `content-sha256` 0. **Copied 1 512, failed 0**, in 2 371 s: about 9.5 min for the two censuses, then about 10.7 MB/s with four jobs. `copy-failed.txt`, `target-only.txt` and `unrecorded.txt` are empty.
- **What it settles:** with a plain body (`when_required`) every large object passes; with `aws-chunked` and a `Content-MD5` nearly every one failed. It does not separate «`aws-chunked` fails on large bodies at Cloud.ru» from «`aws-chunked` together with `Content-MD5` fails»: the product sends `aws-chunked` without `Content-MD5`, and its 25 MiB and multipart uploads passed the provider check once each. The product's writes from the image, at volume, are a measurement of the rehearsal.
- **The copy part of the rehearsal is done by this pre-copy** on the real target: it found the two faults above, and the move's final copy (site stopped) only adds what changed since.

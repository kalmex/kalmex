# Recovering a self-hosted installation

After a restore is interrupted, run `kalmex up`. It checks the volumes, starts
the existing PostgreSQL cluster so recovery can check the switch, and starts
the application services after recovery succeeds. Backup, restore and the
backup before an upgrade also run recovery before doing their own work.

Where this page says `kalmex`, type `.\kalmex.cmd` on Windows and `sh ./kalmex` on
macOS and Linux, in the Kalmex folder.

## Recovery results

| What Kalmex reports | What to do |
| --- | --- |
| <a id="finished"></a>Finished the interrupted restore after the database switched. Open Kalmex after startup. | Open Kalmex at the address printed by `kalmex up` and check the restored data. |
| <a id="undone"></a>Cleared the interrupted restore staging data. Open the original installation after startup. | If services are stopped, run `kalmex up`. Check the original data. |
| <a id="not-started"></a>The interrupted restore left no staged data. Open the original installation after startup. | If services are stopped, run `kalmex up`. Check the original data. |
| <a id="committed-cleanup"></a>Cleared the restore journal after a completed switch. Open the restored installation after startup. | Open Kalmex at the address printed by `kalmex up` and check the restored data. |
| <a id="orphans-cleared"></a>Cleared leftover staging data from an earlier restore. Open Kalmex after startup. | If services are stopped, run `kalmex up`. Check the data in the installation that opens. |

## Recovery and maintenance refusals

| What Kalmex reports | What to do |
| --- | --- |
| <a id="journal-invalid"></a>Restore recovery stopped because the journal is unreadable or has unexpected fields. See docs/self-host/RECOVERY.md#journal-invalid. | If you have a saved journal from this exact restore, restore the .restore-journal.json file in the secrets volume and retry `kalmex up`. If the saved copy is unavailable, use the verified backup on a separate installation. |
| <a id="journal-foreign"></a>Restore recovery stopped because the journal does not match this installation. See docs/self-host/RECOVERY.md#journal-foreign. | Check that the Compose project and volumes belong to the restore. If you have a saved journal from this exact restore, restore the .restore-journal.json file in the secrets volume and retry `kalmex up`. If the saved copy is unavailable, use the verified backup on a separate installation. |
| <a id="journal-exists"></a>A restore journal already exists. See docs/self-host/RECOVERY.md#journal-exists. | Wait for running maintenance to exit, then run `kalmex up` before retrying. |
| <a id="decision"></a>Restore recovery stopped because the database switch could not be confirmed. See docs/self-host/RECOVERY.md#decision. | Check that Compose is using the database volume from this restore. Retry `kalmex up` with that volume. If the switch still cannot be confirmed, use the verified backup on a separate installation. |
| <a id="staged-missing"></a>Restore recovery stopped because the staged copies are missing or the restore folders are inconsistent. See docs/self-host/RECOVERY.md#staged-missing. | If you have the original copies from this restore, return them to their original locations and retry `kalmex up`. If the saved copy is unavailable, use the verified backup on a separate installation. |
| <a id="state-missing"></a>Restore recovery stopped because the staged installation state is missing. See docs/self-host/RECOVERY.md#state-missing. | If you have the original staged installation state from this restore, return it to its original location under the hidden staging directory in the secrets volume and retry `kalmex up`. If the saved copy is unavailable, use the verified backup on a separate installation. |
| <a id="files-incomplete"></a>Restore recovery stopped because a staged file or its inventory is missing, changed or unreadable. See docs/self-host/RECOVERY.md#files-incomplete. | If you have the original staged files from this restore, return them to their original locations and retry `kalmex up`. If the saved copy is unavailable, use the verified backup on a separate installation. |
| <a id="orphan-committed"></a>The database switch already committed, but its restore journal is missing. See docs/self-host/RECOVERY.md#orphan-committed. | If you have a saved journal from this exact restore and no other restore journal is present, restore the .restore-journal.json file in the secrets volume and retry `kalmex up`. If those conditions are unmet, use the verified backup on a separate installation. |
| <a id="orphan-uncertain"></a>The restore journal is missing and leftover staging may belong to a committed database switch. See docs/self-host/RECOVERY.md#orphan-uncertain. | If you have a saved journal from this exact restore and no other restore journal is present, restore the .restore-journal.json file in the secrets volume and retry `kalmex up`. If those conditions are unmet, use the verified backup on a separate installation. |
| <a id="db-unavailable"></a>PostgreSQL is unavailable to maintenance. See docs/self-host/RECOVERY.md#db-unavailable. | Run `docker compose ps db`. If PostgreSQL is stopped, run `docker compose up -d db`. Check `docker compose logs db` locally if it fails to become healthy. Retry `kalmex up` when the database is ready. |
| <a id="db-access"></a>Maintenance could not sign in to PostgreSQL with the installation credentials. See docs/self-host/RECOVERY.md#db-access. | Check that the PostgreSQL and secrets volumes belong to the same Compose project. Retry `kalmex up` with the matching volumes. If the matching volumes are unavailable, use the verified backup on a separate installation. |
| <a id="lock-held"></a>Another maintenance command holds the lock. See docs/self-host/RECOVERY.md#lock-held. | Wait for the command to exit, then retry your command. |
| <a id="switch-undone"></a>The database switch failed and its staging data was cleared. See docs/self-host/RECOVERY.md#switch-undone. | Run `kalmex up` to use the original installation. Close external PostgreSQL connections before retrying the restore. |
| <a id="staging-undone"></a>A PostgreSQL error stopped restore staging. Its staging data was cleared. See docs/self-host/RECOVERY.md#staging-undone. | Run `kalmex up` to resume the installation. Check the local PostgreSQL logs before retrying the restore. |
| <a id="db-operation-failed"></a>A PostgreSQL operation failed during maintenance. See docs/self-host/RECOVERY.md#db-operation-failed. | Check `docker compose logs db` locally for the database error, then retry `kalmex up`. If maintenance still fails, use the verified backup on a separate installation. |
| <a id="committed-pending"></a>The database switch committed, but maintenance could not finish. See docs/self-host/RECOVERY.md#committed-pending. | Check that the install volumes are writable and have free space, then run `kalmex up` to finish recovery. If it still stops, use the verified backup on a separate installation. |
| <a id="storage-failed"></a>Maintenance could not read or write an installation or backup path. See docs/self-host/RECOVERY.md#storage-failed. | Check that the installation volumes and backup directory are accessible and have free space, then retry `kalmex up`. |
| <a id="maintenance-failed"></a>Maintenance stopped before it could complete the requested operation. See docs/self-host/RECOVERY.md#maintenance-failed. | Check Docker, the installation volumes, the backup directory and free disk space, then retry `kalmex up`. Follow any recovery message that appears. |
| <a id="invalid-backup-name"></a>The backup name is invalid. See docs/self-host/RECOVERY.md#invalid-backup-name. | Use 1-80 letters, digits, hyphens or underscores, starting with a letter or digit. Use a verified backup directory name when restoring. |
| <a id="invalid-maintenance"></a>The maintenance command is invalid. See docs/self-host/RECOVERY.md#invalid-maintenance. | Use `kalmex up`, `kalmex backup`, `kalmex restore <backup-name>` or `kalmex upgrade --source <folder>`. |

## Installer and service startup

| What Kalmex reports | What to do |
| --- | --- |
| <a id="other-running"></a>Kalmex already runs at {origin}, but it is {running} and not {own}, the version of this folder. To change over, run docker compose stop and then kalmex up here. See docs/self-host/RECOVERY.md#other-running. | Stop it with `docker compose stop` in either folder, then run `kalmex up` in the folder of the version you want. If that is the newer version, run `kalmex backup` in the folder of the version that runs before you stop it: the newer one upgrades the data when it starts, and makes no backup of its own. An older version does not fit data that a newer one has upgraded: see [Going back to the version before](#going-back). |
| <a id="no-backup"></a>There is no backup named {name}, and nothing was changed. There is: {names}. See docs/self-host/RECOVERY.md#no-backup. | Run `kalmex restore` again with one of the names. Backups are in the folder `backups`, or where `KALMEX_BACKUP_DIR` in `.env` says. |
| <a id="backup-there"></a>There is a backup named {name} already, and nothing was changed. Choose another name. See docs/self-host/RECOVERY.md#backup-there. | Run `kalmex backup --name <another name>`, or `kalmex backup` alone: the name is then made from the time. |
| <a id="docker-failed"></a>Docker operation failed. Check that Docker runs and, for a first start or an upgrade, that this computer reaches the internet. See docs/self-host/RECOVERY.md#docker-failed. | Run `docker info` to check Docker. If you have a `compose.override.yaml`, `docker compose config --quiet` names a mistake in it. If both are fine, run `docker compose ps -a` and check local logs for the failing service. Retry `kalmex up` once Docker and the service are ready. |
| <a id="docker-unavailable"></a>Docker could not be started by Kalmex. See docs/self-host/RECOVERY.md#docker-unavailable. | Install and start Docker, then run `docker info`. Retry your command after it succeeds. |
| <a id="db-start-failed"></a>Docker could not start PostgreSQL and wait for it to become healthy. See docs/self-host/RECOVERY.md#db-start-failed. | Run `docker compose ps db`. If PostgreSQL is stopped, run `docker compose up -d db`. Check `docker compose logs db` locally if it fails to become healthy. Retry `kalmex up` when the database is ready. |
| <a id="port-busy"></a>Web port {port} is busy. See docs/self-host/RECOVERY.md#port-busy. | Another program, or another installation, holds the port. Stop it, or set `KALMEX_PORT` in `.env` to an unused port, then retry `kalmex up`. |
| <a id="port-invalid"></a>The web port is invalid. See docs/self-host/RECOVERY.md#port-invalid. | Set `KALMEX_PORT` in `.env` to an unused port from 1 to 65535. Retry `kalmex up`. |
| <a id="upgrade-source"></a>The upgrade source is missing compose.yaml. See docs/self-host/RECOVERY.md#upgrade-source. | Pass the folder of the next release with `kalmex upgrade --source <folder>`. |
| <a id="upgrade-name"></a>The next release's folder belongs to another installation. Nothing was changed. See docs/self-host/RECOVERY.md#upgrade-name. | Its `.env` names another `COMPOSE_PROJECT_NAME`. Unpack the release into a new folder, or write this installation's name there, then retry. |
| <a id="folder-foreign"></a>This name belongs to the installation of another folder. Its data was not touched. See docs/self-host/RECOVERY.md#folder-foreign. | For a second installation, write its own `COMPOSE_PROJECT_NAME` and a free `KALMEX_PORT` into the `.env` of this folder. If the first one stopped, run `docker compose up -d` in its folder. If this folder replaces the old one, copy the hidden `.self-host` folder and `.env` from there. If the old folder is gone, run `docker compose run --rm --no-deps init python deploy/self-host/bootstrap.py adopt` here, then start again. |
| <a id="service-recovery"></a>Restore recovery must finish before services start. Run kalmex up. | Run `kalmex up` and follow the recovery message before trying to start services again. |
| <a id="installation-missing"></a>The active installation state is missing. See docs/self-host/RECOVERY.md#installation-missing. | Check that Compose is using the original secrets and database volumes. Retry `kalmex up` with those volumes. If the original volumes are unavailable, use the verified backup on a separate installation. |
| <a id="provision-failed"></a>Database preparation failed. See docs/self-host/RECOVERY.md#provision-failed. | Check `docker compose ps -a` and the local PostgreSQL, Auth and Storage logs. Retry `kalmex up` after those services are ready. |
| <a id="rows-kept"></a>The update did not start, and nothing was changed: {table} holds data that the new version has no place for (rows: {rows}). To go on with the version you had, run kalmex up in its folder. To update:<br>1. Look at the rows: docker compose exec db psql -h localhost -U postgres -c "select * from {table}"<br>2. Save them: docker compose exec db psql -h localhost -U postgres -c "\copy {table} to /tmp/rows.csv csv header"<br>3. Fetch the file: docker compose cp db:/tmp/rows.csv rows.csv<br>4. Empty the table: docker compose exec db psql -h localhost -U postgres -c "delete from {table}"<br>5. Run kalmex up in the new folder. If you went on with the version you had, start the upgrade again. See docs/self-host/RECOVERY.md#rows-kept. | Everything is there, and the backup taken before the update is kept too. Run the steps in the folder you are in, one after the other: they name the table, and the rows are saved in `rows.csv` in that folder. If another table holds rows as well, the next start names it: give `rows.csv` another name first. |
| <a id="work-kept"></a>The update did not start, and nothing was changed: {why} To go on with the version you had, run kalmex up in its folder. See docs/self-host/RECOVERY.md#work-kept. | Run `kalmex up` in the folder of the version you had and go on using that folder: everything is there. To update, run the commands for the sentence you got [below](#what-to-change), in the folder you are in, then `kalmex up` in the new folder. If you went on with the version you had, start the upgrade again instead. |
| <a id="database-newer"></a>This Kalmex is older than its data, which a newer version has upgraded, and it was not started. Nothing was changed. Run kalmex up in the folder of the newer version. See docs/self-host/RECOVERY.md#database-newer. | You are in the folder of the version before, or the upgrade stopped half way. Run `kalmex up` in the newer folder. To stay with the older version, see [Going back to the version before](#going-back). If you added migration files of your own, copy them into `supabase/migrations` of this folder. |
| <a id="ready"></a>Kalmex is ready at {origin} | Open the printed address. After a restore, check the data that should be present. |
| <a id="already-running"></a>Kalmex is already running at {origin} | Open the printed address. After a change in `.env`, run `docker compose up -d`. |
| <a id="backup-complete"></a>Completed. Verified backup: backups/{snapshot} | Keep the backup at the printed location. For a restore or upgrade, this is the backup taken before the operation. |
| <a id="password-changed"></a>The password is changed and every device is signed out. Log in with the new one. | Log in with the new password. If the account has two-step sign-in, its code is still asked for. |
| <a id="passwords-differ"></a>The two passwords are not the same. Nothing was changed. | Run `kalmex reset-password` again and type the same password twice. |
| <a id="password-no-account"></a>No account of this installation has that email. Nothing was changed. | Check the address and run `kalmex reset-password` again. An installation has one account unless its operator opened sign-up. |
| <a id="password-refused"></a>The new password is too short or too simple. Nothing was changed. | Choose a longer password and run `kalmex reset-password` again. |
| <a id="password-failed"></a>The password was not changed. See docs/self-host/RECOVERY.md#password-failed. | Kalmex must be running for this. Run `kalmex up`, then `kalmex reset-password` again. |
| <a id="maintenance-result"></a>{result} | A successful direct maintenance command prints its result as JSON. Run `kalmex up` when you are ready to start the application. |

### <a id="what-to-change"></a>What to change when the update did not start

"A switch is set for some businesses only": the first command takes away a share of the businesses, the second single businesses, the third groups.
Run all three; one that finds nothing does no harm.

```text
docker compose exec db psql -h localhost -U postgres -c "update public.kalmex_feature_flags set percent = 0"
docker compose exec db psql -h localhost -U postgres -c "delete from public.kalmex_flag_workspaces"
docker compose exec db psql -h localhost -U postgres -c "delete from public.kalmex_flag_group_members"
```

A switch that was on for some of them only is off for all after that. [Settings](SETTINGS.md#switches) has the command that switches it on.

"The column ... of the table ... still holds values": write the two names from the sentence in place of `<column>` and `<table>`. The first command saves the
whole table as `rows.csv` inside the database container, the second fetches the file into your folder, the third empties the column.
If a second column or table stops the update too, give `rows.csv` another name first: each save writes the same one.

```text
docker compose exec db psql -h localhost -U postgres -c "\copy <table> to /tmp/rows.csv csv header"
docker compose cp db:/tmp/rows.csv rows.csv
docker compose exec db psql -h localhost -U postgres -c "update <table> set <column> = default"
```

"A job still waits for an answer or a yes": this command ends such jobs.

```text
docker compose exec db psql -h localhost -U postgres -c "update public.kalmex_jobs set status = 'cancelled' where status in ('waiting_for_information', 'waiting_for_approval')"
```

Another sentence says itself what to change. `docker compose exec db psql -h localhost -U postgres -c "select * from public.<table>"` shows what a table holds.

## Backup refusals

After one of these Kalmex is stopped, and its data is as it was. `kalmex up` belongs in the folder of the version that ran last: after an upgrade
that is the new folder, also when you ran the restore in the folder before. Started there, v0.1.0 and v0.1.1 run on data that is too new for them, and nobody can sign in.

| What Kalmex reports | What to do |
| --- | --- |
| <a id="integrity"></a>Backup refused: a file is missing or its checksum does not match. See docs/self-host/RECOVERY.md#integrity. | Run `kalmex up` to resume the installation. Use another verified backup or create a fresh one from the source installation. |
| <a id="manifest"></a>Backup refused: its database inventory is missing or invalid. See docs/self-host/RECOVERY.md#manifest. | Run `kalmex up` to resume the installation. Use another verified backup or create a fresh one from the source installation. |
| <a id="schema"></a>Backup refused: a database schema is missing. See docs/self-host/RECOVERY.md#schema. | Run `kalmex up` to resume the installation. Use another verified backup or create a fresh one from the source installation. |
| <a id="table"></a>Backup refused: a database table is missing. See docs/self-host/RECOVERY.md#table. | Run `kalmex up` to resume the installation. Use another verified backup or create a fresh one from the source installation. |
| <a id="rows"></a>Backup refused: a database table has a different row count. See docs/self-host/RECOVERY.md#rows. | Did you go back to v0.1.0, and a background job ran when you upgraded? Then only v0.1.0 refuses this backup: see [Going back from v0.1.0](#back-to-first). Otherwise run `kalmex up` to resume the installation. Use another verified backup or create a fresh one from the source installation. |
| <a id="version"></a>Backup refused: its database does not match the installed Kalmex version. See docs/self-host/RECOVERY.md#version. | Run `kalmex up` to resume the installation. A backup from before the first public release has to be upgraded with the version it came from. Use another verified backup or create a fresh one from the source installation. |
| <a id="archive"></a>Backup refused: the database archive could not be restored. See docs/self-host/RECOVERY.md#archive. | Run `kalmex up` to resume the installation. Use another verified backup or create a fresh one from the source installation. |
| <a id="contents"></a>Backup refused: the restored database differs from the inventory. See docs/self-host/RECOVERY.md#contents. | Run `kalmex up` to resume the installation. Use another verified backup or create a fresh one from the source installation. |
| <a id="installation"></a>Backup refused: its installation state is missing or invalid. See docs/self-host/RECOVERY.md#installation. | Run `kalmex up` to resume the installation. Use another verified backup or create a fresh one from the source installation. |
| <a id="backup-rows"></a>Backup refused: it holds data this version has no place for, and nothing was changed. Restore it with the version it came from. See docs/self-host/RECOVERY.md#backup-rows. | Run `kalmex up` to resume the installation. Unpack the version the backup came from into a new folder, as for a separate installation below, and restore the backup there. |
| <a id="newer"></a>This backup is from a newer Kalmex. Install that version first. See docs/self-host/RECOVERY.md#newer. | Run `kalmex up` to resume the installation. Upgrade Kalmex to the backup's version before retrying. |

## After an upgrade

The new folder and the folder before it are one installation with one set of data. Once the
upgrade is through, that data fits the new version only. Nothing in this section loses data.

After an upgrade from v0.1.0 or v0.1.1 press F5 once on each Kalmex address you open in the browser, in a new tab too: it may still hold the page of the version before.

### The upgrade was switched off or stopped half way

Look into the backups folder of the folder before. If it holds `before-upgrade-<time>-copy`, the
backup is whole: run `kalmex up` in the new folder, and the upgrade goes on where it stopped. If
it does not, nothing was upgraded yet: run `kalmex up` in the folder before, then start the
upgrade again.

### Kalmex says that it is ready, but nobody can sign in

The folder before was started on upgraded data. Up to v0.1.1 Kalmex does not notice that. It
reports "Kalmex is ready", the sign-in page says "Kalmex could not reach the sign-in service.
Check your connection and try again.", and in a chat that is still open every message fails.
Later versions do not start and say why ([database-newer](#database-newer)).

Stop Kalmex, then start it in the new folder. The stop comes first: while Kalmex runs,
`kalmex up` changes nothing and only says which version runs.

Windows PowerShell, in the folder before:

```text
docker compose stop
cd ..\kalmex-next-release
.\kalmex.cmd up
```

macOS and Linux, in the folder before:

```text
docker compose stop
cd ../kalmex-next-release
sh ./kalmex up
```

### <a id="going-back"></a>Going back to the version before

The upgrade took a backup first and printed its name, `before-upgrade-<time>`. It stands in the
backups folder of the folder before. Restore it there, with the version it came from:

```text
.\kalmex.cmd restore before-upgrade-<time>
```

On macOS and Linux the command is `sh ./kalmex restore before-upgrade-<time>`. If it reports that
PostgreSQL is unavailable, run `docker compose up -d db` in that folder and repeat it.

If v0.1.0 answers "Backup refused: a database table has a different row count.", a background job ran during the upgrade. Do not run
`kalmex up` there, whatever the guide of v0.1.0 says: go on with [this section](#back-to-first).

To go back from v0.1.1 to v0.1.0, run `docker compose build` in the folder of v0.1.0 first. These two
share one image name, and without the build v0.1.1 would start on the older data and upgrade it
again. From v0.1.2 on every version has images of its own.

Everything is then as it was before the upgrade. What was written after it is not there: the
restore keeps that as `before-restore-<time>`, and only the newer version can restore that one.

To change to the newer version once more later, run `kalmex backup` in this folder first, then `docker compose stop`, then
`kalmex up` in the newer folder. That start upgrades the data and makes no backup of its own.

### The upgrade ends with "Docker operation failed"

An upgrade is run by the version in the folder before. Up to v0.1.1 it says only "Docker
operation failed", also when Docker is fine and the new version stopped for a reason of its own.
Run `kalmex up` in the new folder: it names the reason. If that is data the new version has no
place for ([rows-kept](#rows-kept)), nothing was changed, and `kalmex up` in the folder before
starts the version you had.

### <a id="back-to-first"></a>A background job ran during the upgrade from v0.1.0

v0.1.0 can not restore a backup that it made while a background job ran. So let every job finish, or stop it, before you upgrade from v0.1.0.
This command, in the folder of v0.1.0 while it runs, lists the jobs that run; `(0 rows)` means none:

```text
docker compose exec db psql -h localhost -U postgres -c "select j.title from kalmex_private.mind_job_keys k join public.kalmex_mind_jobs j on j.id = k.job_id"
```

If the restore in the folder of v0.1.0 ended with "Backup refused: a database table has a different row count.", nothing is lost, but v0.1.0 can not go back.
Do not run `kalmex up` in its folder. Run `docker compose stop` there, then `kalmex up` in the folder of v0.1.2: everything is as it was before you tried.
v0.1.2 reads the same backup: `kalmex restore before-upgrade-<time>` in its folder brings back the data of that time, upgraded to v0.1.2.

### Settings that no longer count

From v0.1.2 on a switch is on or off for the whole installation ([settings](SETTINGS.md)), and these do nothing any more:

- `KALMEX_RATE_PLAN`: there are no plans. `KALMEX_RATE_BUSINESS_RPM` and `KALMEX_RATE_PERSON_RPM` set the limits.
- The switch `rate_limits_off`: set `KALMEX_RATE_LIMITS=0` instead.
- The switch `new_device_alerts_off`: set `KALMEX_SIGN_IN_ALERTS=0` instead.

## Restoring on a separate installation

To restore a verified backup on a separate installation, follow the
[self-host setup](../../README.md#run-kalmex-on-your-own-computer) using a fresh
`COMPOSE_PROJECT_NAME` and a free `KALMEX_PORT` in the `.env` of its own folder. Once the new installation is running, make the
verified backup available in its backups directory and run
`kalmex restore <backup-name>` there. Keep the original volumes and the
backup until you have verified the recovered data.

Keep the journal and staged copies private. The backup and restore folders
can contain credentials and customer data.

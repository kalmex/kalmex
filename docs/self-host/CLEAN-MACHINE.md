# Clean-machine checklist

Run once each on Windows, macOS and Linux. Start with Docker and Compose v2 already running in Linux-container mode and Python 3.12 or newer on the host. Use the [unpacked source archive](SOURCE-RELEASE.md) and unpack the next release separately for the upgrade. Use a dedicated test machine or Docker context. Set aside 2 CPUs, 8 GB of build memory and 15 GB of disk. Record the screen with a timer visible. The target is a first reply in under 15 minutes, including source build and dependency downloads.

## With a real key, on Windows, macOS and Linux

1. Follow the [README installation steps](../../README.md#run-kalmex-on-your-own-computer) with your own Anthropic key and a disposable workspace. Start the timer just before the README's Compose command and stop it when the first reply appears. Keep the key field out of the recording. Refresh and confirm the reply remains.
2. Stop the stack with `docker compose stop`, start it with `docker compose up -d --wait --wait-timeout 600`, then sign in and check the same chat.
3. Run `docker compose ps` and confirm only web is published on loopback. Check the logs with `docker compose logs --no-color | docker compose exec -T backend python -m tools.self_host.check_logs`. Expect **Generated secrets in first-run logs: none**.
4. Follow the README's [backup, restore and upgrade steps](../../README.md#backup-restore-and-upgrade). Use `.\kalmex.cmd` on Windows or `sh ./kalmex` on macOS and Linux. Take a backup named `baseline`, upgrade to the next unpacked release, and confirm the verified safety backup and saved chat. Stop that project, start a fresh project from another unpacked folder whose `.env` has a different `COMPOSE_PROJECT_NAME` and the same absolute `KALMEX_BACKUP_DIR`, and restore `baseline`. Confirm the verified restore safety backup, then sign in to check the chat and send a reply with the restored key.

## With a fake key

This run uses the test overlay and a stand-in for the AI company, so it costs nothing. Use a separate Compose project for it.

### Start on macOS or Linux

Open Terminal on macOS with Docker Desktop running, or a shell on Linux with Docker Engine running. In the unpacked archive, run:

```sh
export COMPOSE_PROJECT_NAME=kalmex-acceptance
export KALMEX_OFFLINE_ACCEPTANCE=1
export KALMEX_BACKUP_DIR="$PWD/backups"
docker compose -f compose.yaml -f deploy/self-host/acceptance.yaml up -d --build --wait --wait-timeout 600
```

Use `sh ./kalmex` for the maintenance commands below. Start the timer before running commands that build or start the stack.

### First reply, privacy and recovery

1. Open `http://localhost:8080/signup`. Fill in your name, a business name, an address ending in example.test and a disposable password of at least 12 characters, then press **Create workspace**. Expect the screen **Add an AI key** at once, with Anthropic chosen.
2. Enter `wrong-fake-key` and press **Save key**. Within 10 seconds expect **Anthropic rejected the key. Check it and try again. Nothing was saved.** Replace it with `fake-offline-key` and press **Save key**. Expect **The key works and is saved, encrypted.** Press **Open Kalmex**. Send **Hello from a new installation**. Expect **Here is the quick answer.** Stop the timer at the first reply. Refresh and confirm the reply is still in the chat. On the minimum test machine, send nine more messages and record whether each fake reply starts in under 10 seconds.
3. Run `docker compose -f compose.yaml -f deploy/self-host/acceptance.yaml ps`. Expect only the web port to be published on loopback. Pipe the logs into the checker below on any of the systems. Expect **Generated secrets in first-run logs: none** and exit code 0.

   ```sh
   docker compose -f compose.yaml -f deploy/self-host/acceptance.yaml logs --no-color | docker compose -f compose.yaml -f deploy/self-host/acceptance.yaml exec -T backend python -m tools.self_host.check_logs
   ```

4. Run `kalmex backup --name baseline`, then `kalmex upgrade --source ../kalmex-next-release` using the host command above. Expect a verified `before-upgrade-*` snapshot before any build or startup and the saved chat after upgrade. From the next source folder, run `docker compose -f compose.yaml -f deploy/self-host/acceptance.yaml down` to stop the test installation while keeping its volumes. Back in the original source folder, set `COMPOSE_PROJECT_NAME` to `kalmex-restore` using the syntax from the start section and repeat the same Compose startup command. Keep the absolute backup directory setting. Before restoring, run the log check again and confirm this fresh project offers sign-up. Run `kalmex restore baseline`. Expect a `before-restore-*` safety backup, followed by the restored owner and saved chat. Log in using a fresh browser profile and send another message. Expect the same fake answer with the restored key. Keep the unedited timings, statuses and recording. Never use `down -v` on a stack you want to keep.

# Kalmex Core 0

**Free, source available, yours to self-host.**

Core 0 is the foundation of Kalmex, an AI system for solopreneurs and small businesses. The hosted versions, Lite and Pro, are being built on this code. If you are technical, you can take it now, run it on your own computer, change it and build on it.

Ruben spent seven months learning AI by building Apex, a private assistant. Core 0 is based on that.

## Where most of the work went

- **Reliability.** Kalmex asks before it sends, changes or deletes something. Three exceptions: longer work you ask for yourself starts at once when it may cost up to 1 USD; a fact you tell it is saved at once, with Undo; and tasks, calendar entries and saved facts go without a question once you press **Always do this without asking**. More than 7,000 automated tests are included.
- **Interface.** Mail, calendar, tasks, customers and files all work from one chat. When Kalmex writes an email, the draft opens in the chat and you can edit it there before you send it. While Kalmex works, each step appears beside the chat: what the AI was given, the tools it used, the web pages it read, the model, the time and the cost. Click a step to see its details. You learn how an AI system works, and you can check where an answer came from before you trust it.
- **Setup.** After the installation there is one setup page, where you choose the AI: Anthropic, OpenAI, Google or a model on your own computer. You can change it later. You type normal sentences, no commands.

## What it does today

- **Mail:** finds, reads and summarizes emails from your Gmail accounts, writes drafts and replies, and sends them after you approve.
- **Calendar, tasks and customers:** shows your calendar and adds entries, keeps a weekly task list and a customer list.
- **Files:** answers questions about PDFs, pictures, text files and CSV tables.
- **Documents and pictures:** writes offers, letters and plans and saves them as PDF. Makes and changes pictures.
- **Web:** searches the web, lists the pages it used, and writes longer reports in the background.
- **Memory:** saves facts you tell it about your business. You can delete them.

## What you can build on it

- **Your own tool:** one Python file. After a restart Kalmex can use it in the chat. [How to add one](docs/EXTENDING.md#add-your-own-tool).
- **Your own screens:** the buttons, windows and cards are in the interface kit, [packages/kalmex-ui](packages/kalmex-ui/README.md).
- **With a coding assistant** such as Claude Code, Codex or Cursor: give it this folder. Its instructions are in [AGENTS.md](AGENTS.md).

To change Kalmex itself, start with [how it is built](docs/ARCHITECTURE.md) and the [developer guide](docs/DEVELOP.md). Everything else is in the [documentation](docs/README.md).

## Before you install

Core 0 is not a finished hosted product. You install it with Docker. There is no voice in it.

**Answers need an AI.** Either an API key of Anthropic, OpenAI or Google, which that company bills for what you use (a chat subscription is not an API key), or a model server on this computer. Without one of them Kalmex starts, but it can not answer.

- Searching the web and reports from the web need a key of Anthropic or OpenAI. With a Google key alone everything else works.
- Making pictures needs a key of OpenAI or Google.
- Mail and calendar need your own Google app, a one-time setup. Kalmex shows every step.
- The small models that run on your own computer work, but they are not as capable as the large ones.
- The Command deck shows three empty charts marked Lite. They are for the hosted version and do nothing here. The link beside them opens kalmex.ai.

[Install Kalmex](#run-kalmex-on-your-own-computer).

## What you can do with the code

The [Functional Source License](LICENSE) (FSL-1.1-ALv2) lets you run and change Kalmex for internal use, including use by your company's own staff.
You cannot sell Kalmex as a hosted service or offer a competing commercial product or service under this license.

You can give a modified copy to a friend. Keep all copyright notices and include the license text or a link to it. The same terms apply to the copy. If you publish a modified version, use a distinct name and follow the [trademark rules](TRADEMARKS.md).

Each version becomes available under Apache 2.0 two years after its release. See the [notice](NOTICE) and [third-party licenses](THIRD-PARTY-LICENSES) for bundled components.

## Reporting problems and proposing changes

- [Report security problems privately](SECURITY.md). Never put them in a public issue.
- [Report a fault or propose a change](CONTRIBUTING.md) by opening an issue first. Outside pull requests wait until the [contributor agreement](CONTRIBUTOR-AGREEMENT.md) is in force and signed.

# Run Kalmex on your own computer

### First time on Windows

Docker runs Kalmex in separate programs called containers. Keep Docker Desktop running while you use Kalmex.

Windows Subsystem for Linux (WSL) runs Linux software inside Windows. Docker Desktop can use WSL 2 to run Kalmex's containers.

1. Open Start, search for PowerShell, choose **Run as administrator** and accept the Windows prompt.
2. Run `wsl --install` and restart Windows. If Linux opens, choose a Linux username and password when asked. No characters appear as you type the password.
3. Open PowerShell again. Run `wsl --update`, then `wsl --status`. If the default version is 1, run `wsl --set-default-version 2`. See [Microsoft's WSL instructions](https://learn.microsoft.com/en-us/windows/wsl/install) if Windows asks you to enable virtualization.
4. Download [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/) for your processor. Open the installer, choose WSL 2 if prompted, finish installation and restart if asked.
5. Open Docker Desktop from Start. Review its terms and wait for the engine to start. Open a new PowerShell and run `docker version` and `docker compose version`. Look for both Client and Server and a Compose version before continuing.
6. Install [Python 3.12 or newer](https://www.python.org/downloads/windows/) and tick **Add python.exe to PATH**. Kalmex itself runs without it. The `kalmex` commands for a forgotten password, backup, restore and upgrade need it.
7. In File Explorer open the unpacked Kalmex folder containing `compose.yaml`, click the address bar, type `powershell` and press Enter. Run the start command below. The first build downloads dependencies and can take several minutes.

### First time on macOS

Every image Kalmex uses exists for Apple silicon and for Intel. Docker's page lists the macOS versions it supports.

1. Download [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/). Choose the one for your chip: Apple menu, About This Mac shows it.
2. Open the file, drag Docker to Applications and open it from there. Review its terms and wait until it says that the engine is running.
3. Open Terminal. Run `docker version` and `docker compose version`. Look for both Client and Server and a Compose version.
4. For the `kalmex` commands (forgotten password, backup, restore and upgrade) install [Python 3.12 or newer](https://www.python.org/downloads/macos/). Kalmex itself runs without it.
5. In Terminal type `cd `, drag the unpacked Kalmex folder into the window and press Enter. Run the start command below.

### First time on Linux

1. Install [Docker Engine](https://docs.docker.com/engine/install/) for your distribution from Docker's own package source. It brings the Compose plugin.
2. Run `sudo systemctl enable --now docker`. To use Docker without `sudo`, follow [Docker's steps after the installation](https://docs.docker.com/engine/install/linux-postinstall/) and log out and in again.
3. Run `docker version` and `docker compose version`. Look for both Client and Server and a Compose version.
4. For the `kalmex` commands install Python 3.12 or newer from your distribution.
5. Go to the unpacked Kalmex folder with `cd` and run the start command below.

Linux was tested in a fresh container with its own Docker Engine. Installing Docker on a clean desktop and the macOS steps remain unverified.

### Start Kalmex

Prerequisites: Docker with Compose v2, running Linux containers. Use Docker Desktop on Windows and macOS, or Docker Engine plus Compose on Linux. Reserve 2 CPUs, 4 GB memory at runtime (8 GB for the source build) and 15 GB free disk. The under-15-minute install target starts after Docker is installed; download speed and the resources available to Docker affect the time.

1. Download the `kalmex-<tag>` source archive from the [release page](https://github.com/kalmex/kalmex/releases), unpack it into a new folder, and open a terminal there. See the [source release guide](docs/self-host/SOURCE-RELEASE.md).
2. Check `docker compose ls -a` and follow [stage 2](AGENTS.md#stage-2-name-and-port) before starting. Use your selected port throughout. Run `docker compose up -d --build --wait --wait-timeout 600`.
3. Open `http://localhost:8080/signup`. Enter your name, business, email and a password meeting the length shown. This local install confirms the email automatically and creates your owner workspace. After this first account sign-up is closed (see below).
4. The next screen asks for an AI key. Add one, or choose a model on your own computer. You can also do it later under AI models. A key is encrypted in the vault. System check lists models without requesting a paid reply. Testing or using a model can cost money on your provider account. Kalmex stops at a monthly spending cap, 150 USD at first. Set your own in the business button, Activity and costs, Usage and spending.

Kalmex publishes no ready-made image. Every version is built on your own computer from this source.

**A model on your own computer (optional).** Start a model server such as Ollama on the same computer, then open **AI models** from the business button and its row **On this computer**. Kalmex looks for the server by itself; **Detect** looks again. It looks at `http://127.0.0.1:11434/v1` and then at `http://host.docker.internal:11434/v1`, Docker's name for your computer. Docker Desktop on Windows and macOS passes that name to the server's usual local address, so nothing needs changing. On Linux the server must listen on the Docker bridge address, which `ip -4 addr show docker0` prints (usually `172.17.0.1`); for Ollama set `OLLAMA_HOST=172.17.0.1:11434`. Other devices on your network normally cannot reach that address. Listening on every network address also works, but then other devices on your network can use the model server too. Addresses of Kalmex's own services (database, sign-in, files) never show up as a model.

The database, auth, file storage, backend, background worker and web app start together. Only the web port is published, on this computer's loopback interface. Keep this default for a local installation. No secret is committed, displayed or needed in a shell command: unique secrets are generated into a private Docker volume on first start. Preserve that volume together with the database and files.

### Settings, another port, a second installation

Settings live in a file named `.env` in the Kalmex folder. Docker Compose and the `kalmex` commands read it by themselves, in every terminal window. Copy [.env.example](.env.example) to `.env`, change the lines you need and run `docker compose up -d`. Git ignores `.env`. It can hold passwords, so keep it private. Every setting on this page and in `.env.example` works this way. The [settings reference](docs/self-host/SETTINGS.md) lists more and says how to pass those on.

An installation has a name, and its containers and data belong to that name. The name comes from the folder's name, so a second unpacked copy is an installation of its own. It needs its own port. The data is also tied to its folder: if two folders have the same name, the second one refuses to start and says so. For example, in the `.env` of the second copy:

```text
COMPOSE_PROJECT_NAME=kalmex-second
KALMEX_PORT=8081
```

Then open `http://localhost:8081`. Before you rename or move the folder of an installation, write its present name into `.env` (`docker compose ls -a` shows it). Without that, the renamed folder starts a new, empty installation. The data of the old one stays under its old name. The optional `kalmex up` command reports an occupied port by number before starting anything.

### Who can make an account

The first account is the owner's. After it, sign-up closes: a second one is refused by the sign-in service itself, not only hidden on the screen. To let more people in, set `KALMEX_ALLOW_SIGNUP=true` in `.env` and run `docker compose up -d` again. Remove it and run the command again to close sign-up; existing accounts stay.

### Forgotten password

With a mail server set (next section), "Forgot password" sends a link. Without one no mail can reach you. The page then shows one command to copy, like `docker exec -it 0a1b2c3d4e5f kalmex-password`. Paste it into PowerShell or Terminal on the computer that runs Kalmex, in any folder, while Kalmex is running.

It shows your account (with several it lets you choose one), asks for a new password and signs out every device. Two-step sign-in stays on. From the Kalmex folder `.\kalmex.cmd reset-password` (Windows) or `sh ./kalmex reset-password` (macOS and Linux) does the same; those ask for the email and need Python 3.12 or newer.

### Optional: security e-mails (sender settings)

Kalmex can tell a person by mail when their sign-in changes: a sign-in from a new device, a changed password or e-mail address, two-step verification added or removed. The mails about a new device and a changed address carry a "This was not me" button: it signs out every device, puts the old address back and mails a link for a new password. **An e-mail goes out only if you give the installation a sender.** With none set, everything else works as before and no notice is sent.

Write these into `.env`, then run `docker compose up -d` again. Put a password in single quotes:

| Setting | Meaning |
|---|---|
| `KALMEX_SMTP_HOST` | Your mail server. Empty (the default) means no e-mail is sent. |
| `KALMEX_SMTP_PORT` | Its port. Default 587. |
| `KALMEX_SMTP_USER`, `KALMEX_SMTP_PASSWORD` | The account the server asks for. Leave empty if it asks for none. |
| `KALMEX_SMTP_FROM` | The sender address shown to the recipient. |
| `KALMEX_SMTP_PLAIN_HOSTS` | Empty by default. Only for a mail catcher of your own that offers no TLS: its exact host name. Mail without TLS goes only to this host or to loopback, and never with a login. |
| `KALMEX_MAIL_API_URL`, `KALMEX_MAIL_API_KEY` | Only where the host blocks mail ports: the address and key of a mail service that takes mail over the web in Resend's format, for example `https://api.resend.com/emails`. Kalmex's own mails then go that way. |

Take the values from your mail provider's SMTP page.

Two programs send. The sign-in service sends sign-up, password-reset and the notices of a changed password and of a two-step method added or removed, through the mail server only; their texts are in `deploy/self-host/mail` (English). Kalmex's background worker sends the new-sign-in alerts, the changed-address notice and the notice of a two-step method removed by a recovery code or the "This was not me" button. It tries a mail up to five times over about three hours, and no page waits for it. The worker uses STARTTLS on port 587 (or implicit TLS on 465) and sends its login only over an encrypted connection.

### Optional: your own proxy in front

Kalmex answers only on this computer. If you put your own web server or tunnel in front, for HTTPS or other devices, every visitor reaches Kalmex from that proxy's address, so limits per visitor and the place in a sign-in alert would be the proxy's. To use the visitor's own address, set `KALMEX_TRUSTED_PROXY` to the network the proxy comes from. For a proxy on the same computer that is Docker's network, usually `172.16.0.0/12`.

Do this only if the proxy itself writes the visitor's address at the end of `X-Forwarded-For` (Caddy does; nginx needs `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`). A proxy that passes on what the visitor wrote would let anyone claim any address. Without this setting the header is ignored.

### Optional: limit how much memory a service may use

Kalmex sets no memory or CPU limits: a fixed number would be wrong for most computers. If you want limits (a small server, or other programs sharing the machine), create a file named compose.override.yaml next to `compose.yaml`. `docker compose` reads it automatically. Example:

```yaml
services:
  backend:
    mem_limit: 1536m
  worker:
    mem_limit: 1g
  db:
    mem_limit: 2g
```

(The deploy, resources, limits, memory form works too.) Start with `docker compose up -d` as before. Be generous: a limit that is too low does not slow a service down, it kills it the moment a busy moment (a large upload, an index build, a long chat) crosses the line, and Docker then reports exit code 137. Check `docker stats` under real use first and leave at least 30 percent room above the highest value you saw. The web service only serves finished files and needs very little; it is rarely worth limiting. The `kalmex` commands read the file too. Up to v0.1.1 they left it out: after an upgrade from there, run `docker compose up -d` once in the new folder so that it counts.

### Where your information goes

| Activity | On this computer | Outside this computer |
|---|---|---|
| Install | Containers, settings, generated keys and storage | Docker and package registries receive download requests. |
| Local sign-in | Accounts, passwords handled by the local sign-in service, business records and saved chats | No confirmation email on the default installation. Security notices are sent only through a mail server or mail service you set (see above). |
| AI | Encrypted provider keys and usage records | Key checks contact the provider. With each message the AI you chose gets the message, this chat, your business's name and settings, your saved facts, the names of the customers this chat names, what waits for your yes, and what Kalmex looks up to answer. The step **What Kalmex was given** beside each answer shows which facts and names went along. A local model runs here, but a cloud fallback or search can still contact an outside service. |
| Connections | Encrypted account access and connection state. For the Command deck: who wrote, the subject and the first words of the unanswered mails of the last 14 days, and the calendar entries of today and tomorrow. They go when the account is disconnected or its access ends, and after 14 days. For a task put in a calendar: which account holds its entry, and the name, day and hour Kalmex wrote in it | Google receives authorization and selected service requests. Search providers receive search terms. A configured mail provider receives outgoing mail. |
| Web pages | What was read stays with the answer that used it | When you ask about a page, Kalmex fetches it from this computer, without cookies or an account. That site sees your internet address, as with any visit. The text then goes to the AI you chose. |
| Weather | Your city setting and the forecast shown in chat | When you ask for weather or search for a city, Open-Meteo (api.open-meteo.com and geocoding-api.open-meteo.com) receives the city name, then the coordinates it returned and the temperature unit. No account or message text is sent. |
| Backups | Local backup folder | Only copies you choose to send elsewhere. |

### Optional Gmail and Google Calendar

Google lets only registered apps read mail, so an installation of your own needs an app of your own. Open **Connections** and press **Gmail** or **Google Calendar**: the page **Connect Google** has one link to Google and then says every press, step by step.

It uses Google's [quick setup for personal use](https://support.google.com/cloud/answer/15544987): the project, the services, the client ID and the client secret on one page, with nothing to publish and no warning. Such an app lets in only the Google account that made it, so **Add Google account** leads through the same steps for the next account. Each account keeps its own app.

If you have an app with the audience **External** already, paste its values, for every account the same ones. While such an app stays in Testing, Google ends the sign-in after 7 days (see below).

Paste the client ID and the client secret into the page and press **Connect Google**. They belong to this business alone and are kept encrypted, like an AI key; each account's app is kept together with its access.

For one app shared by every business of the installation, write both into `.env` instead and run `docker compose up -d`. The page is then not shown. Anyone who can read that file or administer Docker on this computer can see them.

```text
GOOGLE_OAUTH_CLIENT_ID=
GOOGLE_OAUTH_CLIENT_SECRET=
```

If **Connections** says later that a service is switched off in your Google project, search in Google Cloud for Gmail API and Google Calendar API, press **Enable** on each, then **Check now** in Kalmex.

If it says that Google refused the app of an account, look at your client in Google Cloud: its secret may have been renewed, or the client deleted. Values in `.env` you correct there; then run `docker compose up -d` and press **Check now**. Values you pasted into the page stay with the account they were used for, so **Check now** asks with the old ones again: press **Add Google account** instead, paste the client ID and the new secret, and choose the same Google account. It stays one account in Kalmex. With a new client, add the account once more in both cases.

#### Make the Google sign-in last

This part is only for an app with the audience External. The quick setup for personal use has no such limit.

Google ends the sign-in of an app whose publishing status is **Testing** after 7 days: its refresh token (the lasting key Kalmex uses to read mail and calendar) stops working and you have to reconnect. This applies to any app that asks for more than your name, address and profile, so it applies to Gmail and Calendar ([Google's OAuth 2.0 page](https://developers.google.com/identity/protocols/oauth2)).

To make it last, for your own use:

1. In Google Auth Platform open **Audience** and press **Publish app**, so the publishing status becomes **In production** ([Google's page on publishing status](https://support.google.com/cloud/answer/15549945)).
2. In Kalmex, disconnect Google and connect it again, so the new sign-in is made under the new status.
3. Google then shows an "unverified app" warning when you sign in, because Kalmex asks for mail and calendar and your app was not reviewed by Google. It is your own app: continue past the warning (in our understanding through **Advanced**, then the link that names your app).

Limits from Google's pages: without verification an app can have at most 100 users, counted over the life of the project ([publishing status](https://support.google.com/cloud/answer/15549945)), and an app for a limited audience under 100 users does not need verification ([when verification is not needed](https://support.google.com/cloud/answer/13464323)). A sign-in can still end for other reasons: you remove the access, you change your Google password (Gmail permissions), it goes unused for six months, or a Google Workspace administrator blocks the app.

What we have not tried ourselves: publishing an app this way and signing in from a self-hosted install, how long the sign-in then lasts, and the exact words of the warning screen. Google changes these pages and screens; theirs win over this text.

See the [settings reference](docs/self-host/SETTINGS.md) for optional features and which program needs each setting.

## Backup, restore and upgrade

These commands need Python 3.12 or newer on the host; the host installs no Python packages. Where the text says `kalmex`, type `.\kalmex.cmd` on Windows and `sh ./kalmex` on macOS and Linux.

Windows PowerShell:

```text
.\kalmex.cmd backup --name before-changes
.\kalmex.cmd restore before-changes
.\kalmex.cmd reset-password
.\kalmex.cmd upgrade --source ..\kalmex-next-release
```

macOS and Linux:

```text
sh ./kalmex backup --name before-changes
sh ./kalmex restore before-changes
sh ./kalmex reset-password
sh ./kalmex upgrade --source ../kalmex-next-release
```

Backup stops every writer, snapshots the database and file storage, includes the keys needed to decrypt the vault, verifies hashes, creates a second verified local copy, and restarts services. Files are saved under `backups/`, excluded from Git. Keep this folder on a private encrypted disk and copy verified snapshots off the machine, each whole folder with everything in it. The files of your chats stand there under numbers. `manifest.json` holds the names under which Kalmex keeps them; the names you gave them are in the database. To choose another location, set `KALMEX_BACKUP_DIR` in `.env` to an absolute path. Each command works on the installation of the folder it is run in.

Restore first backs up the current installation. It checks file checksums, then compares the schemas, tables, row counts and migration versions against the backup's inventory in a staging database. It applies missing installed migrations to an older backup before the switch. If the backup has a later migration head, install that release first. Backups made without a database inventory require a fresh backup from the original installation. The inventory and checksums detect accidental corruption. A person who can change the backup folder can rewrite both, so restore only backups you control.

If a restore is interrupted, run `kalmex up`. Kalmex finishes the switch or clears the staged data before starting services. If recovery stops, keep the journal and restore folders in place and follow the [self-host recovery guide](docs/self-host/RECOVERY.md). The previous database, storage files and installation state stay on their private volumes. Later backups capture only the active installation.

To restore into a separate installation, follow [the second-folder steps](AGENTS.md#stop-restart-or-recover). The backup contains the account and keys. Keep both copies private.

Kalmex does not look for new versions by itself. New releases appear on the release page you downloaded this one from, with notes on what changed.

From v0.1.0, let background jobs finish before you upgrade ([why, and how to see them](docs/self-host/RECOVERY.md#back-to-first)). Upgrade first takes a verified backup, then builds and pulls the next release and applies its migrations. Put the next release in a separate folder and pass that folder to `--source`. The command copies `.env` into the new folder and writes the installation's name and backup folder there, so the new folder goes on as the same installation. From then on use the new folder. After an upgrade from v0.1.0 or v0.1.1 press F5 once on each Kalmex address you open in the browser: it may still hold the old page. If the upgrade stops, or you want the version before back, see [After an upgrade](docs/self-host/RECOVERY.md#after-an-upgrade). The images of the version before stay on the disk, about 0.6 GB, so that you can go back. `docker images` lists them; when you no longer need them, remove them by name with `docker image rm`. The command does not copy files you added: before the upgrade, copy your own tools with their `.env` from `backend/custom_tools/`, and a `compose.override.yaml` if you have one, into the new folder. A failed backup blocks the upgrade. A failed maintenance operation leaves services stopped. Keep the data volumes. Use `docker compose stop` to stop the installation.

For install timing, privacy and recovery checks, see [the clean-machine checklist](docs/self-host/CLEAN-MACHINE.md).

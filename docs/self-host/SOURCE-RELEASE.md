# Core 0 source release

Core 0 is free, source available, yours to self-host. Each release is available as a tar.gz and a ZIP with the same source files. Kalmex builds its services on your computer and downloads the pinned third-party dependencies.

## License files

The source archive includes [LICENSE](../../LICENSE), [NOTICE](../../NOTICE) and
[THIRD-PARTY-LICENSES](../../THIRD-PARTY-LICENSES) at its root. Every version is available under the
Functional Source License (FSL-1.1-ALv2), with Apache 2.0 terms available two years after release.

After installation, the same three files are served by the web app at
`/LICENSE`, `/NOTICE` and `/THIRD-PARTY-LICENSES` (for example, `http://localhost:8080/LICENSE`).
The backend image carries the files under `/app`.

The archive also includes the [trademark rules](../../TRADEMARKS.md), [contribution guide](../../CONTRIBUTING.md),
[draft contributor agreement](../../CONTRIBUTOR-AGREEMENT.md) and [private security reporting instructions](../../SECURITY.md).
The [documentation index](../README.md) links to these and the installation guides.

## Make the archives

Both archives hold every file of the release commit; `git archive` writes the tag and the commit into [VERSION](../../VERSION).

Before the release commit, write its tag into the image names of [compose.yaml](../../compose.yaml) (`${KALMEX_RELEASE:-<tag>}`, the same in every one). Two versions with one image name would run each other's program on a computer that holds both. A test compares the names with the tag of the commit.

From a checkout of the release, substitute its tag and its commit. Run these commands in PowerShell or a POSIX shell with Git installed.

```text
git archive --format=tar.gz --prefix=kalmex-<tag>/ --output=kalmex-<tag>.tar.gz <commit>
git archive --format=zip --prefix=kalmex-<tag>/ --output=kalmex-<tag>.zip <commit>
```

Review both files before handing them out. List their contents with `tar -tf <archive>`. The paths should start with `kalmex-<tag>/`. Generate each archive's SHA-256 and include both hashes on the release page.

## Check and unpack a download

Download the tar.gz or ZIP and its SHA-256 from the same release page. Compare the download's hash with the published one before unpacking.

- Windows PowerShell uses `Get-FileHash -Algorithm SHA256 -LiteralPath kalmex-<tag>.zip`.
- macOS uses `shasum -a 256 kalmex-<tag>.tar.gz`.
- Linux uses `sha256sum kalmex-<tag>.tar.gz`.

Substitute the actual tag in each command. On Windows, use **Extract All** on the ZIP. On macOS or Linux, unpack with `tar -xzf kalmex-<tag>.tar.gz`. Open a terminal in the extracted `kalmex-<tag>` folder and follow the [installation steps](../../README.md#run-kalmex-on-your-own-computer). Git is only needed to make the archive. The [clean-machine checklist](CLEAN-MACHINE.md) covers first start, backup, upgrade and restore.

# Web Copy Lite

**Take the web with you.** A Python website archiver with an installable desktop browser interface and an optional PHP + HTML/CSS/JavaScript interface. Copy an authorized public website into a ZIP of locally linked pages and assets for offline browsing.

Web Copy Lite creates a static snapshot of public content. It does not reproduce a website's backend, accounts, payments, or database. Archive sites you own or have permission to copy and comply with their terms and content licenses.

## Product preview

![Web Copy Lite creating an offline archive with a progress bar, download statistics, and a live list of pages being copied](docs/screenshots/web-copy-lite-progress.png)

Archive creation with live progress and active downloads.

## Install on Windows or macOS

Download installers from [GitHub Releases](https://github.com/DOVEPCDIABLE/wc-light/releases/latest). The desktop interface includes its own Python runtime and local server; **no separate Python or PHP installation is needed**.

| Platform | Download | Install / launch |
| --- | --- | --- |
| Windows 10/11, x64 | `web-copy-lite-<version>-windows-x86_64-setup.exe` | Run the per-user installer, then launch from Start. No administrator access required. |
| Windows portable | `web-copy-lite-<version>-windows-x86_64-portable.zip` | Extract; run `WebCopyLite.exe` for the interface or `webcopy.exe` in a terminal. |
| macOS 15+, Apple Silicon | `web-copy-lite-<version>-macos-arm64.dmg` | Open the DMG, drag **Web Copy Lite** into Applications, then launch it. |
| macOS 15+, Intel | `web-copy-lite-<version>-macos-x86_64.dmg` | Same installation steps, using the Intel download. |
| macOS terminal | `web-copy-lite-<version>-macos-<architecture>.tar.gz` | Extract `webcopy` into a directory on PATH, or use the script below. |

The app opens in your default browser and shows the same live progress and resource view as the PHP interface. Use **Quit app** to stop its local server; closing the tab alone leaves it running. An idle server exits after 30 minutes. Completed archives remain in `~/Library/Application Support/Web Copy Lite/archives` on macOS or `%LOCALAPPDATA%\Web Copy Lite\archives` on Windows. Download the ZIP before quitting; reopening the app starts a new session. Delete retained archive folders when no longer needed.

These initial builds are unsigned and are not Apple-notarized, so the operating system may block or warn about them. Trusted distribution requires a Windows code-signing certificate and Apple Developer ID/notarization credentials. There is no automatic updater. Native installers include the core archiver; optional Playwright capture is available through a Python installation.

### Install through a terminal

macOS, without Python or PHP (installs the CLI in `~/.local/bin` after checking its release checksum):

```sh
curl -fsSLO --proto '=https' https://raw.githubusercontent.com/DOVEPCDIABLE/wc-light/main/scripts/install.sh
bash install.sh
export PATH="$HOME/.local/bin:$PATH"
webcopy --serve
```

Windows PowerShell, with Python 3.9+ and Git (isolated installation through pipx):

```powershell
py -m pip install --user pipx
py -m pipx ensurepath
py -m pipx install "git+https://github.com/DOVEPCDIABLE/wc-light.git"
# Open a new terminal after ensurepath, then:
webcopy --serve
```

macOS with Python 3.9+ and Git also supports `python3 -m pip install --user pipx`, followed by `python3 -m pipx ensurepath` and `pipx install "git+https://github.com/DOVEPCDIABLE/wc-light.git"`. No PyPI publication is required. A pure Python wheel is also included in each release.

For a Windows terminal installation without Python, download and run `scripts/install.ps1` from this repository. It verifies SHA-256, installs the portable executables into the user's Programs directory, adds a Start shortcut, and updates the user PATH. If your PowerShell policy blocks scripts, use the `.exe` installer instead. With the `.exe` installer, run `webcopy.exe` by its full installation path or use the PowerShell script to add PATH.

```sh
webcopy                              # Open the desktop browser interface
webcopy --serve --no-browser --port 8080
webcopy https://example.com --output output/example
webcopy --version
```

## Run from source

Requires Python 3.9+; the optional PHP-hosted UI requires PHP 8.1+ and macOS/Linux with PHP `exec` enabled. The Python CLI and built-in browser interface also work on Windows.

```sh
git clone https://github.com/DOVEPCDIABLE/wc-light.git
cd wc-light
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -e .
.venv/bin/python -m webcopy https://example.com --output output/example
```

On Windows, use `py -m venv .venv`, `.venv\Scripts\pip install -e .` and `.venv\Scripts\python -m webcopy ...`.

Extract `archive.zip`, then open `index.html`. Some browser features need HTTP rather than `file://`; serve a **trusted** extracted archive locally with `python3 -m http.server 8001 --bind 127.0.0.1 --directory output/example/site`. Archived JavaScript is third-party code and can still contact online services. Copying is not a sandbox or an offline execution guarantee.

## Optional PHP browser interface

From the repository root, after installing the Python dependencies:

```sh
php -S 127.0.0.1:8080 -t web
```

Open **http://127.0.0.1:8080**. Enter a public URL, choose depth and resource limits, confirm authorization, and start an archive. The interface shows an estimated progress bar, the URLs and types of files currently being fetched, queued and completed counts, and a filterable activity log. It tracks copying, link rewriting, and ZIP creation separately; 100% appears only once the ZIP is ready to download. The estimate can change as the crawler discovers more links. Reloading the same browser tab reconnects to an active job.

### XAMPP

Use PHP 8.1 or newer. This checkout is compatible with an XAMPP `htdocs/wc-light` directory: open `http://localhost/wc-light/` (which redirects to `web/`) after installing `.venv`. Only `web/` should be exposed for a dedicated deployment. PHP must have execute permission on the Python interpreter and write permission on the job directory. If XAMPP runs as another user, configure a dedicated virtual environment and storage directory accessible to that user.

Configuration through environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `WCL_PYTHON` | `<repository>/.venv/bin/python` | Absolute path to the installed interpreter |
| `WCL_STORAGE` | App-specific directory in the OS temporary directory | Job files, logs and archives; must be outside the HTTP document root |
| `WCL_ALLOW_REMOTE` | Disabled | Set to `1` only behind your own authenticated access layer |

The UI is local-only by default and has session-owned job access, CSRF checks, safe subprocess arguments and a three-active-job cap. **It does not include user accounts.** Do not expose it as an anonymous public service. For remote use, add HTTPS, authentication, storage quotas, process supervision, and an outbound firewall blocking internal networks. Delete completed job directories from `WCL_STORAGE` periodically; V1 does not automatically expire them. Session ownership expires with the PHP session.

## V1 features

- Recursive page crawling with depth and starting-hostname restriction; public CDN assets allowed.
- HTML, CSS, scripts, images, fonts, media sources, common lazy-image attributes and `srcset`.
- CSS `url(...)` and `@import` discovery, including nested stylesheet dependencies.
- Two-pass local URL rewriting, base URL handling, fragment preservation and relative links.
- Duplicate URL suppression, binary asset content deduplication, redirect aliases, safe hashed filenames and separate query-string variants.
- Concurrent downloads, configurable per-origin pacing, retries, timeouts and resource/byte limits.
- Redirect validation on every hop; HTTP/HTTPS on ports 80/443 only.
- `robots.txt` checks for pages and assets, crawl-delay and request-rate awareness.
- CLI progress, PHP live activity, ZIP export and a complete `crawl-report.json`.
- Optional Playwright rendered DOM capture through the CLI.
- SSRF defense: reject credentials, non-HTTP schemes, localhost, private/reserved/multicast IPs, cloud metadata addresses and IPv6 transition addresses. Validate all DNS records and pin connections to checked IPs; HTTPS keeps hostname verification. Proxy environment variables are not used.

A hostname restriction treats `www.example.com` and `example.com` as different hosts. Start with the site's canonical URL. Cross-host page redirects are blocked; asset redirects may go to another public host.

## CLI options

```sh
webcopy https://example.com \
  --output output/example \
  --depth 2 --workers 4 --delay 0.5 --max-resources 500 \
  --user-agent 'WebCopyLite/1.0 (authorized offline archiver)'
```

Use `.venv/bin/webcopy` if the virtual environment is not activated. Output destinations must be fresh: the engine refuses to overwrite an existing `site/` directory. Defaults: 15 MiB per resource, 250 MiB total downloaded archive resources, two retries after the initial attempt, and a 20-second socket timeout. Size totals describe fetched bytes before rewriting/ZIP compression.

If a server closes the Python TLS connection or times out, Web Copy Lite can retry the HTTPS request through `curl` when it is installed and on PATH. This optional fallback keeps certificate verification enabled, pins each connection to a checked public IP, disables proxies and curl configuration files, and returns redirects to the normal validation loop. HTTP/2 is negotiated when supported by curl and the server. Certificate verification failures are never bypassed. See the [curl documentation](https://curl.se/docs/manpage.html) for installation and supported TLS backends.

For sites you own or have explicit permission to copy, enable **Advanced settings → Ignore robots.txt for this archive**. It is off by default, requires the authorization checkbox, and resets when you edit the URL. The active archive shows when this override is in use. The CLI equivalent is `--ignore-robots`. Rate limits, public-IP restrictions, redirect validation, and certificate checks continue to apply. Missing robots files (404/410) permit crawling; inaccessible or failing robots files fail closed. The browser UI respects robots rules by default. If the starting page is disallowed, it shows **Blocked by website rules** at 0%, counts the resource as skipped, and does not enter rewriting or ZIP creation. A robots-file connection failure is reported separately as an inability to verify the rules; it is not presented as an explicit prohibition.

### Optional rendered capture

```sh
.venv/bin/pip install -e '.[render]'
.venv/bin/playwright install chromium
.venv/bin/webcopy https://your-public-site.example --render --output output/rendered
```

Rendered capture waits for DOM readiness and then 1.5 seconds for updates. Service workers are disabled; browser HTTP requests are fulfilled through the same public-only transport instead of giving Chromium unrestricted URL fetching. WebSockets and common alternate transports are disabled. Rendering executes untrusted page code: use an isolated process/container and outbound firewall for untrusted sites. This mode is deliberately CLI-only. See [Playwright's network guidance](https://playwright.dev/python/docs/network) for service-worker routing behavior.

### HTTP 403 and browser verification

A 403 is an access refusal from the destination website. Web Copy Lite identifies Cloudflare challenge responses using the [`cf-mitigated: challenge` header](https://developers.cloudflare.com/cloudflare-challenges/challenge-types/challenge-pages/detect-response/) and reports browser verification separately from TLS failures. Challenge pages are rejected even if returned with HTTP 200, and are never exported as the requested website.

For an authorized archive, ask the site owner to permit the crawler from your archiving machine's public IP or provide a static export. The application does not automatically pass browser challenges or copy login-only pages. Retrying or disabling certificate checks will not resolve a site access restriction.

## Fidelity and limitations

Most static sites work well. Visual fidelity depends on what a site exposes publicly. Dynamic sites may need rendering and can still depend on APIs or state that cannot be exported. JavaScript is saved as-is: dynamically constructed URLs, module dependency graphs, runtime API calls, shadow DOM, user interactions, lazy content revealed by scrolling, and service-worker caches are not fully mirrored. Authentication, cookie sessions and POST requests are not supported. Mixed `data:` srcsets remain inline. Failed or excluded references retain online fallbacks; check the report for gaps. Offline archives are not guaranteed to make zero network requests.

Depth limits page traversal, while assets and CSS dependencies are followed independently within the resource limit. A resource discovered through both a page link and an asset reference is fetched once. Robots and rate limiting are per origin. IP checks protect server fetching; keep infrastructure egress controls as an additional boundary when hosting.

## Development

```sh
.venv/bin/python -m unittest discover -s tests -v
find web -name '*.php' -exec php -l {} \;
node --check web/assets/app.js
```

The fixture suite checks offline links, CSS imports, queries, redirects, depth, robots exclusions, limits, DNS rebinding defenses, and blocked network targets without connecting to private services. GitHub Actions runs it on Python 3.9, 3.12 and 3.13.

```text
webcopy/       Independent Python engine, transport, CLI and rendering adapter
web/           PHP endpoints and responsive browser interface
tests/         Deterministic crawler and security tests
```

MIT licensed. Contributions welcome: resume support, module-aware rewriting, snapshot comparisons and supervised worker queues are useful next steps.

## Build installers

Build on the target OS; PyInstaller does not cross-compile Windows and macOS binaries. The release workflow builds Windows x64, macOS Apple Silicon and macOS Intel independently, tests the bundled server, then publishes a versioned GitHub Release with checksums. Existing versions are not overwritten; bump `pyproject.toml` and `webcopy/__init__.py` for a new release.

```sh
python -m pip install '.[build]'
python -m unittest discover -s tests -v
python -m build
python scripts/build_desktop.py
```

Windows additionally needs Inno Setup 6 (`--skip-installer` builds only the portable ZIP). macOS uses the built-in `hdiutil` for DMG creation. Outputs are in `release/`. Build Python wheels with `python -m build`; the shared browser assets are included automatically. The optional PHP server remains available from a source checkout.

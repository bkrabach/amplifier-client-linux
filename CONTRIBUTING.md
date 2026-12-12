# Build and check

The app uses Ubuntu 24.04's Python, GTK4 and WebKit6; there are no pip dependencies.

```sh
# At build time only, reuse the exact client dist or build with Node 22.
git clone https://github.com/microsoft/amplifier-client-web output/web-client
(cd output/web-client && git checkout ce2cbe54b2c0b25f6686e4f63697e75e648fef82 && npm ci && npm run prepare:inputs && npm run build)
sudo apt install python3-gi python3-cryptography gir1.2-gtk-4.0 gir1.2-webkit-6.0
python3 -m amplifier_desktop
```

For tests and packaging:

```sh
sudo apt install xvfb xauth dbus-x11 xdotool openssl desktop-file-utils
/usr/bin/python3 -m unittest discover -s tests -p 'test_*.py' -v
xvfb-run -a dbus-run-session -- /usr/bin/python3 -m unittest discover -s tests -p native_workspace.py -v
xvfb-run -a dbus-run-session -- /usr/bin/python3 -m unittest discover -s tests -p native_setup.py -v
desktop-file-validate packaging/io.github.bkrabach.Amplifier.desktop
/usr/bin/python3 scripts/package.py
/usr/bin/python3 scripts/check_package.py dist
```

Use the system Python for native checks so its GI packages are available. The
setup and workspace suites run in separate processes: GTK application and WebKit
state outlive individual fixture objects. The
native suite starts only temporary loopback servers and isolated Xvfb/D-Bus
sessions. It never uses an installed Amplifier service, changes trust, or calls a
model. File/clipboard chooser answers are controlled fixture inputs. A real
desktop acceptance remains separate.

Certificate unit and package checks use only temporary files and mocked system
trust commands. They never invoke `pkexec` or alter trust. Actual consent needs a
disposable Ubuntu desktop with a normal authenticated active login, its polkit
authentication agent, and a known test administrator account. Keep the trial
account a standard user. A root-started Xorg/Openbox process is not proof of that
login. Qualify approve and cancel, default WebKit entry after relaunch, refusal
of another hostname, and exact approved removal; preserve other anchors. Supply
the declared Ubuntu packages offline when necessary, never through PyPI. Do not
run the privileged helper on a kept workstation as a test.

To pair the actual production web header with GTK, start
`node tests/native-window-browser.mjs --serve` in the selected canonical web
checkout. It prints its loopback URL and source record; no native receiver is
simulated. Supply that URL as `AMPLIFIER_NATIVE_HEADER_URL` and its separately
recorded source file as `AMPLIFIER_WEB_SOURCE_RECORD`, then use the Xvfb/D-Bus
command above with `-p native_web_header.py`. The check covers actual window
clearance, 200% WebKit zoom, keyboard menu entry and retained computer views.
Stop the owned fixture server afterward. `AMPLIFIER_TEST_ARTIFACTS` optionally
saves finite geometry and screenshots using an already installed Pillow. For
Xvfb screenshots, `GSK_RENDERER=cairo` selects the fixture's software renderer;
actual desktop compositor acceptance remains separate.

On a clean Ubuntu 24.04 machine, build/install the preview package so its
application-specific AppArmor profile permits WebKit to create its sandbox. For
source tests after that installation, run the native command through
`aa-exec -p amplifier-desktop --`. Do not disable the global restriction or the
WebKit sandbox. The hosted workflow installs and removes only its owned package;
`scripts/installed_smoke.py` must never run on a kept machine.

Package construction uses temporary staging and removes it afterward. It refuses
to overwrite an existing package; use a different output directory for changed
source. `dist/package.json` records the package hash and included source hashes.
The package also includes a root-owned native identity/inventory. Package inputs
must match the chosen committed revision (`--source`, default `HEAD`); commit
source before package checks instead of stamping dirty bytes as a prior revision.
Building or inspecting a package does not install it. The restart unit checks use
fixed local pipe and view-protocol fixtures. Native setup checks separately cover
all-view refusal, app-only exit, exact local-maintenance presentation and saved
opaque identities; actual installed package approval and two-process restoration
remain a separate qualification.

Keep changes in the owners described by [the architecture](docs/architecture.md).
Explain the observable change, affected checks and remaining limitations in PRs.
Do not solicit a review unless specifically asked. Follow [AGENTS.md](AGENTS.md).

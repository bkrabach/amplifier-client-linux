# Amplifier for Ubuntu

Native windows for your local and remote Amplifier computers. The app displays
the existing Amplifier web client using Ubuntu's WebKit engine.

**Source preview, not a released installer.** The workspace and small Debian
package are implemented. Real desktop installation, combined installer delivery,
notifications, Tempo and screen capture remain to be
qualified. See [what has been checked](docs/validation.md).

## Use the preview

On Ubuntu 24.04, build the package using [the contributor instructions](CONTRIBUTING.md),
then install the resulting file:

```sh
sudo apt install ./dist/amplifier-desktop_0.1.2_all.deb
```

Open **Amplifier** from Applications. Choose **Open this computer** for an existing
supported local installation, or **Add computer** and enter its HTTPS address.
Sign in normally. When the complete online setup package is installed, **Install
Amplifier** sets up this computer and opens its workspace. The standalone viewer
package alone does not contain that service installer.

- **New window** opens another workspace without moving your existing chat.
- **Open in default browser** keeps the same computer and page. Your browser has
  its own sign-in.
- Closing a window keeps work running. Open Amplifier again to return.
- **Settings** (Ctrl+,) is available from the app menu and tray even when the
  service is stopped. Its six groups cover the app, saved computers and the
  selected computer's settings, without replacing an unfinished chat or edit.
- The tray offers Open, Settings and local service controls. The same controls
  remain available in Settings when the desktop does not provide a tray.
- **Keep Amplifier available at sign-in** starts the native app quietly.
  Existing startup choices stay unchanged.
- **Quit Amplifier** stops the local service this app explicitly manages, after
  confirmation. Remote computers keep running.
- **Updates & repair** shows the installed service's observed status and offers
  one **Check for updates** and **Update Amplifier** for this computer. Update
  prepares the service and desktop together; Ubuntu asks for administrator
  approval before replacing its package. Unfinished editors keep the app open.
  **Reopen to finish update** continues that prepared selection when ready.
  A requested update may still be running; use **Refresh status** to follow it.
  Ubuntu manages WebKit and system dependencies separately. Actual package-update
  and app-reopen qualification remains separate from source and fixture checks.

The Debian package requires Ubuntu's Python, GTK4, WebKit6, AppArmor, certificate
tools and polkit packages.
It does not bundle the operating system dependencies. For offline or managed
installation, supply those through your normal Ubuntu package process first;
the app does not download Python packages from PyPI.

The app keeps one private computer list and separate web sign-ins per registration.
It does not copy browser cookies, API keys or chat history. Certificate errors
require the computer's normal certificate setup; there is no bypass switch.
For this computer, **Certificate setup** offers Ubuntu's administrator approval
and keeps manual instructions available inside the app. An administrator is
needed for that one-time trust change. Reopen Amplifier after approval to finish
signing in. Remote computers keep their normal certificate requirements.

The shell/headless service installation remains independent. On WSL, use the
Windows app to view the Linux service rather than installing a second desktop.

[Product direction](VISION.md) · [Contributing](CONTRIBUTING.md) ·
[Support](SUPPORT.md) · [Security](SECURITY.md) · [MIT license](LICENSE)

<!-- ecosystem-map:start -->
## Where this fits

An Ubuntu 24.04 preview uses the system GTK4/WebKit engine to display the existing web workspace. A small Debian app package exists; combined service installation and real desktop chat qualification remain pending.

![Ecosystem roles and component relationships](docs/ecosystem-map.svg)

[Ecosystem map](https://microsoft.github.io/amplifier-constellation/projects/amplifier-client-linux/) · [Open the map](docs/ecosystem-map.svg) · [Map guide](https://github.com/microsoft/amplifier-constellation/blob/main/docs/ecosystem-maps.md)

<details>
<summary>The five shared building blocks</summary>

[![Experience, Conversation, Agent Instance, Connection and Tool](https://raw.githubusercontent.com/microsoft/amplifier-constellation/main/site/assets/art/building-blocks.png)](https://microsoft.github.io/amplifier-constellation/)

</details>
<!-- ecosystem-map:end -->

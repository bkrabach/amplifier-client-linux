# Amplifier for Ubuntu

Native windows for your local and remote Amplifier computers. The app displays
the existing Amplifier web client using Ubuntu's WebKit engine.

**Source preview, not a released installer.** The workspace and small Debian
package are implemented. Real desktop installation, the combined local-service
installer, tray status, notifications, Tempo and screen capture remain to be
qualified. See [what has been checked](docs/validation.md).

## Use the preview

On Ubuntu 24.04, build the package using [the contributor instructions](CONTRIBUTING.md),
then install the resulting file:

```sh
sudo apt install ./dist/amplifier-desktop_0.1.0_all.deb
```

Open **Amplifier** from Applications. Choose **Open this computer** for an existing
supported local installation, or **Add computer** and enter its HTTPS address.
Sign in normally. The desktop app doesn't install the local service yet.

- **New window** opens another workspace without moving your existing chat.
- **Open in default browser** keeps the same computer and page. Your browser has
  its own sign-in.
- Closing a window keeps work running. Open Amplifier again to return.
- **Quit Amplifier** stops the local service this app explicitly manages, after
  confirmation. Remote computers keep running.

The app keeps one private computer list and separate web sign-ins per registration.
It does not copy browser cookies, API keys or chat history. Certificate errors
require the computer's normal certificate setup; there is no bypass switch.

The shell/headless service installation remains independent. On WSL, use the
Windows app to view the Linux service rather than installing a second desktop.

[Product direction](VISION.md) · [Contributing](CONTRIBUTING.md) ·
[Support](SUPPORT.md) · [Security](SECURITY.md) · [MIT license](LICENSE)

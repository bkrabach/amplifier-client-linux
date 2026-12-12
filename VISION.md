# Amplifier Ubuntu client

Make Amplifier an ordinary app: open it from Applications, work in native windows,
and return without reconstructing a browser setup. Keep the host-served web client
as the workspace owner and the installed service as the execution owner.

This platform extends the common
[Amplifier product direction](https://github.com/microsoft/amplifier/tree/main/docs/product)
and its lifecycle, connections and delivery contracts. Their promises govern this
repo; [implementation status](docs/validation.md) does not redefine them.

## Ubuntu commitments

1. Target Ubuntu 24.04 LTS on x86-64 and ARM64, with actual acceptance reported
   separately. Use supported system GTK4/WebKit6 packages and an ordinary desktop entry.
2. Keep one per-user saved-computer registry. Each window and web session remains
   bound to its registration. Remote-only use requires no local service.
3. Show the existing web workspace. Add no copied chat UI, execution runtime,
   arbitrary native JavaScript bridge or credential transfer between browsers.
   The web header shares one row with native window controls and a compact computer
   menu; managing connections and choosing a default remain separate actions.
4. Start, Stop and Restart use the installation's canonical launcher and observed
   results. Closing windows doesn't stop work. Explicit Quit confirms before
   stopping the local installation this app manages. Never control remote or
   separately selected services through those commands.
5. New local installations enable service startup at sign-in; existing choices
   remain unchanged. Tempo starts hidden. Unsupported preferences must not
   pretend to configure another owner.
6. Keep normal TLS and sign-in. Native file/clipboard permissions apply to the
   requesting window. Offer the default browser for unsupported engine features.
   Finish a local installation's certificate setup through Ubuntu's ordinary
   administrator approval. Keep its instructions usable inside Amplifier when
   no browser or approval agent is available; do not call that unfinished entry ready.
7. APT owns the desktop package and system engine. The service's updater owns
   service files. One Update selects both parts of an integrated installation;
   Ubuntu's package manager replaces the selected desktop package after normal
   administrator approval. An app-only maintenance reopen keeps unchanged service
   work running, preserving windows and unfinished work. Neither owner replaces
   the other's files. Headless and WSL service installations require no Linux desktop shell.
8. Settings stays in the current app window and remains usable when no service is available. Its
   six groups are General, AI & tools, Computers, Appearance & notifications,
   Updates & repair, and Privacy & data. The same Settings forms render Ubuntu preferences and host controls; host
   editors keep their existing document, computer, sign-in and unfinished work.
   No second panel or window is created. Without a service the app shows
   bundled Settings, keeping the original workspace and drafts alive. Unknown
   service or update status is not described as stopped, complete or current.

The source implements the workspace, verified local setup, registry, lifecycle,
tray and native startup adapters. Integrated installer delivery, native certificate
setup, notification routing, Tempo and protected capture still require qualification;
they are not silently waived promises.

# Owners and boundaries

| Owner | Responsibility |
| --- | --- |
| `connections.py` | One private registry, stable registration IDs, origin validation, names and preferences |
| `local_service.py` | Existing default local installation's launcher, authenticated observation and lifecycle outcomes |
| `ui.py` | GTK windows, per-registration WebKit session, native dialogs and browser handoff |
| Host's web client | Sign-in, chat, settings, streaming, navigation and accepted work |
| Ubuntu/APT | Desktop package, Python, GTK, WebKit and security updates |

The viewer embeds the origin's existing web client. It has no script message
handler or execution API. Each window captures its registration; changing the
preferred computer never retargets an existing window. Two registrations at the
same origin can have separate accounts and cookie stores. A friendly name is
not identity, and a saved address does not prove a host or account identity before
normal TLS and sign-in. The preview does not offer address editing that could
silently repoint a saved sign-in.

Only the built-in **Open this computer** path uses the managed installation at
`~/.local/share/amplifier-unified`. `--consumer-setup-observe` verifies its binding
and authenticated service health. Its `service start`, `service stop`, and
`service restart` commands own lifecycle. The adapter never reads control tokens,
stops a process by PID, registers a service, or interprets remote availability as
local authority. Existing valid loopback HTTP is accepted only when this owner
reports `retained-loopback-http`; manually added computers require HTTPS.

The current observation has no active-work count. Stop, Restart and managed Quit
therefore always ask about possible interruption. A command timeout retains the
original child and blocks another command while it runs. The adapter observes
the outcome afterward; it does not kill the command or retry an uncertain effect.
The UI retains management responsibility even when an attempted Start is uncertain.

Config lives in `$XDG_CONFIG_HOME/amplifier-desktop` and website data in
`$XDG_DATA_HOME/amplifier-desktop/<registration-id>`. Defaults use the normal
per-user `.config` and `.local/share` folders. Both application folders must be
private. Saving uses atomic replacement. Forgetting first closes that computer's
windows and clears its WebKit website data, then removes the registration. It
never deletes or stops remote work.

The Debian package has no service/trust/account postinstall effects. It installs
the application launcher, source and official icon. The application menu can
reopen a window after all windows close. The common tray/status and integrated
service-installer journey are pending; this package must not be advertised as the
completed combined installer.

Ubuntu 24.04 restricts unprivileged user namespaces. The package includes the
[documented per-application AppArmor allowance](https://documentation.ubuntu.com/release-notes/24.04/)
for `/usr/bin/amplifier-desktop` to create WebKit's sandbox. Package configuration
loads this one profile and removal unloads it. It does not install a global
bubblewrap exception, disable the system restriction, or disable WebKit sandboxing.
The hosted installed-entry check verifies that the script entry and its WebKit
children actually inherit the named profile; running Python directly from source
does not have that installed-entry attachment.

WebKit is serviced by Ubuntu. [Clipboard permissions](https://webkitgtk.org/reference/webkitgtk/stable/class.ClipboardPermissionRequest.html)
use its native request signal; no unconditional JavaScript clipboard-access
setting is enabled. File selection and download save/cancel use GTK dialogs.
Untrusted TLS is a load error, never an allowance. Cross-origin user links go to
the default browser; automatic cross-origin navigation stays blocked. A web-based
sign-in requiring cross-origin interaction can use that browser's separate session.

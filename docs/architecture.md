# Owners and boundaries

| Owner | Responsibility |
| --- | --- |
| `connections.py` | One private registry, stable registration IDs, origin validation, names and preferences |
| `local_service.py` | Existing default local installation's launcher, authenticated observation and lifecycle outcomes |
| `setup.py` | Invoke the installed online setup owner and present its durable result |
| `startup.py` | Native app's per-user XDG background entry; preserve an existing choice |
| `tray.py` | Same-process Gio StatusNotifierItem and menu; no separate service manager |
| `ui.py` | GTK windows, per-registration WebKit session, native dialogs and browser handoff |
| Host's web client | Sign-in, chat, settings, streaming, navigation and accepted work |
| Ubuntu/APT | Desktop package, Python, GTK, WebKit and security updates |

The viewer embeds the origin's existing web client. Its bounded
[window-presentation adapter](https://github.com/microsoft/amplifier-client-web/blob/main/docs/native-window.md)
shares the web header with GTK window controls. It has no execution API. Each page captures its registration. Switching computers retains the original
WebView and drafts in that window; changing the preferred computer never retargets
an existing window. Opening or managing a connection does not change the default;
Make Default is explicit. Two registrations at the
same origin can have separate accounts and cookie stores. A friendly name is
not identity, and a saved address does not prove a host or account identity before
normal TLS and sign-in. The preview does not offer address editing that could
silently repoint a saved sign-in.

**Install Amplifier** invokes the fixed `/usr/bin/amplifier-setup` entry with
`--yes --json --no-open --native-client`. It retains any additional folder-privacy confirmation;
unknown results reopen the canonical setup operation instead of replaying effects.
Setup's existing phase limits and journal own recovery; closing a window keeps
setup running, and Quit waits for its result.

**Open this computer** uses the saved installation returned by setup. Without a
saved binding it inspects the recognized per-user folders `amplifier`,
`amplifier-unified` and `amplifier-host`; multiple existing folders are a refusal,
not a selection. The private completed installation record selects the exact
`bin/amplifier` or legacy `bin/amplifier-unified` command. Its owner, direct path
and recorded bytes are checked before execution. No PATH search, command fallback
or folder renaming changes an existing installation.
`--consumer-setup-observe` independently verifies its binding
and authenticated service health. Its `service start`, `service stop`, and
`service restart` commands own lifecycle. The adapter never reads control tokens,
stops a process by PID, registers a service, or interprets remote availability as
local authority. Existing valid loopback HTTP is accepted only when this owner
reports `retained-loopback-http`; manually added computers require HTTPS.
The saved registration binds root, launcher, data home, origin and CA fingerprint.
A changed binding stops lifecycle effects and keeps the old sign-in and windows.
The native registry never accepts a remote server's filesystem path as authority.

The current observation has no active-work count. Stop, Restart and managed Quit
therefore always ask about possible interruption. Issued Start, Stop, Restart,
update checks and updates wait for the installed owner's result, keeping native
controls busy; there is no outer effect timeout. Read-only observation and status
commands keep their 120-second limit. A timed-out read retains its original child
and blocks another command until it can be drained. The adapter observes the
outcome afterward; it does not kill a command or retry an uncertain effect.
The UI retains management responsibility even when an attempted Start is uncertain.

Config lives in `$XDG_CONFIG_HOME/amplifier-desktop` and website data in
`$XDG_DATA_HOME/amplifier-desktop/<registration-id>`. Defaults use the normal
per-user `.config` and `.local/share` folders. Both application folders must be
private. Saving uses atomic replacement. Forgetting requires that computer's
windows to be closed, then clears its WebKit website data and removes the registration. It
never deletes or stops remote work.

The Debian package has no service/trust/account postinstall effects. It installs
the application launcher, source and official icon. Integrated packaging composes
this exact package with the existing online bootstrap; the standalone viewer still
works with remote computers or an existing local installation.

The application menu and native tray reopen the workspace after all windows close.
The tray uses Gio's existing D-Bus connection; desktops without a tray retain the
same controls in Settings. A bound local service is passively observed every
30 seconds, never started by a background launch. Unchanged status does not
rebuild controls. A passive status read never takes the lifecycle action's busy
state: an explicit Open is admitted once and the existing service lock serializes
it behind the read. Its outcome supersedes that read, including a late callback.
Local setup enables the native XDG background entry for a fresh
installation only; an existing disabled or externally managed entry is preserved.
The visible startup choice controls this native entry, not the service owner's
separate sign-in preference. Remote-only use creates no local startup entry.

## Settings and maintenance

The app menu, Ctrl+, and tray open Settings in the current workspace window.
With no window, the existing workspace owner creates one. All six groups
remain accessible without a running service or saved computer. General owns the existing native
startup preference and state-aware service controls; Computers owns the existing
registry. Appearance and Privacy explain native boundaries and use the host's
existing editors for host settings. Unsupported notification or Tempo controls
are not simulated.

Host settings use the fixed `?settings` or `?settings=<page>` URL-only LaunchQueue
entry in the current retained document. The shared client owns guarded navigation,
dirty editors and the latest intent. The adapter preserves any engine launch
consumer, binds a document token and monotonic revision, and drops accepted or
retired deliveries rather than replaying them on reconnect. No reload, second
Settings document or computer change is used to open Settings.

The version-3 layout reports the visible Settings group without commands.
The separate amplifierSettings v1 adapter supplies bounded values to the shared
forms. A top-frame isolated WebKit script binds each committed document.
Only the active saved workspace at its root and the bundled offline page can
read. Mutations require a trusted interaction, a current revision and exact
registration. Only the verified local installation or bundled page may manage
this computer. No URLs, credentials or general commands cross this interface.
The package includes the three native-settings files from the pinned shared client build.
When the host is unavailable the original document stays alive behind this local
entry. Back restores that document without reloading it. The offline action
says **Start Amplifier** only for an observed stopped local service; all other
connections retain **Reconnect** and the same identity and busy guards.

Updates & repair uses the recorded installed launcher for `service status
--json`, `update --check --json`, and `update --json`. The existing owner
authenticates the service and decides update policy.
An accepted request is not completion; its original result and message stay
visible until the person refreshes status. Accepted or unknown requests require
a confirmed status read before another maintenance action. Native Repair uses
the existing fixed `/usr/bin/amplifier-setup` entry with `--native-client` and
`--no-open`, retaining the saved data-folder target and the owner's unknown-result
recovery. A confirmed stopped service keeps `--no-start`, including when explicitly
checking an uncertain repair. This also works when the old launcher is damaged;
there is no try-another-command fallback. Unknown or unavailable status never
enables Start/Stop on an assumption. Repair is always an explicit action.

The version-3 `localMaintenance` presentation flag is true only for the exact
managed local registration and its currently observed root, launcher, data,
origin and certificate binding. That page suppresses its duplicate service-only
Check/Update controls; channel, automatic policy, details and restart decisions
retain their existing web owners. Remote or unverified registrations report
false. The presentation adapter carries no maintenance command.

Native Update submits one generated request ID to the existing installed owner.
Its original `nativeUpdate` receipt selects the desktop stage after the matching
host settles. Only that same explicit foreground request can automatically
prepare an app-only reopen while its originating window and local registration
remain unchanged; switching focus does not withdraw the request. Readiness first
found without that explicit Update, including a background app or a later launch,
offers **Reopen to finish update**; it never silently requests elevation.
The installed owner's fixed `update --finish-native` command accepts only the
original operation and native parent PID/start ticks. Its ready/commit pipe
handshake, normal Ubuntu package approval and actual installed-file checks own
replacement and completion. The GTK client receives no arbitrary package path,
executes no package manager itself and never repurposes the certificate helper.
Cancelled or uncertain package operations retain the original result; observation
does not replay installation or claim completion from a child exit alone.

Each retained page receives the existing shared client's opaque `amplifierView`
identity before loading. All pages must confirm their fixed
`amplifierViewLifecycle.prepareRestart` receipt while native input is held.
Navigation, a refused/late receipt or changed registration keeps the app open and
releases every participant. The client owns draft/editor/reading-position
recovery; native never copies content, URLs, cookies or credentials. Its existing
private connection registry retains only the view IDs, registration-binding
hashes and window layout for a maintenance reopen. Reopen uses those same views
without service Start or normal Quit/Stop. No-window maintenance stays in the
background. Actual two-process recovery and package replacement need installed
qualification; source checks do not establish either outcome.

APT owns the desktop package and WebKit updates. The combined release selects
the exact desktop `.deb`; its installed root-owned `identity.json` records native
source/version and the shipped file inventory. The package producer refuses a
source stamp whose committed inputs differ from the files being packaged.
Only explicit native Setup binds that app to a per-user installation. A global
desktop package does not give an unrelated headless host native-update authority.
The `.deb` declares Python, GI, GTK4, WebKit6 and AppArmor dependencies;
it does not contain those operating-system packages. Offline use needs a
qualified Ubuntu dependency baseline or separately supplied OS packages. Managed
devices use their normal Ubuntu package policy, not a PyPI fallback.

Fresh HTTPS uses Ubuntu's normal trust setup. After an engine TLS refusal the
local workspace offers **Allow secure connection**. `certificate_setup` reads
only public certificates as the ordinary user and asks the verified installed
launcher for its existing `local-browser-trust` proof. The host owner checks its
exact installation, constrained CA/server identity and authenticated ready service;
no control token or private key enters the desktop client. A refused proof cannot
request administrator approval. The same material is observed again after
approval; a changed or unavailable installation keeps the exact successful OS
trust result but cannot be described as a ready connection. It triggers no
second approval or automatic removal.

The package supplies one root-owned `amplifier-certificate-setup` helper, run
with isolated system Python by `pkexec`. Its exact-path polkit action requires
administrator authentication in an active local session; inactive sessions are
not authorized and approval is not retained. The desktop supplies its normal
authentication agent. Amplifier never reads the administrator's password, adds
an authorization rule, starts a hidden terminal agent, or runs user-owned code
as root. The helper accepts bounded public material only. It independently checks
the exact CA self-signature, critical local-name constraints, chain and validity,
and serverAuth-only leaf. Existing constrained CAs have no EKU; Ubuntu's import
is ordinary CA trust, not an SSL-purpose-only trust API. A present CA EKU must
contain only serverAuth. Existing certificate identities are not replaced.

The helper adds or removes only the exact SHA-256-derived file under Ubuntu's
existing `/usr/local/share/ca-certificates`, preserves conflicting or foreign
files, and invokes `/usr/sbin/update-ca-certificates`. It verifies the requested
trust result using the resulting system bundle. No second trust database, daemon
or trust ledger is created. A failed update is not success; the same exact file
supports explicit reconciliation. Removal may retire an expired exact anchor,
and never searches certificates by display name. Debian installation/removal
does not change certificate trust; the removal operation also requires explicit
administrator approval.

Cancelled or unavailable approval leaves a readable in-app version of the
canonical guide, without requiring an external browser. After approval, the
person quits and reopens Amplifier so WebKit reloads the system trust store;
store approval alone never claims a successful workspace connection. Actual
ordinary-user consent, a working native connection and foreign-hostname refusal
remain installed-desktop qualification. **Try again** reloads only that workspace,
without another setup or service effect. WebKit6 has no per-session CA database
setter; its certificate-allowance API suppresses later errors for that host and
certificate. It is not used as a substitute for ordinary handshake validation.
The explicit native mode leaves launching to the app and retires only the shared
setup owner's unchanged browser shortcut. Customized entries stay intact.
Older setup backends reject the explicit native option before installation,
rather than silently ignore it. Combined package delivery and the real certificate,
login and model journey remain separate qualification work.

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
The host's inline `about:srcdoc` Appearance previews keep WebKit's iframe sandbox
and CSP. That internal document address grants no external-navigation, popup or
native-bridge permission.

## Integrated window header

`window_presentation.py` validates only finite, bounded geometry and the current
revision of the shared presentation protocol. `window_header.py` owns GTK
controls, native computer menus and actual pointer-driven window movement. The
web client owns layout, theme and control exclusion from draggable regions.
Native controls respect the desktop's decoration placement. Fullscreen hides
window controls; keyboard commands remain available.

WebKitGTK omits frame identity from script-message callbacks. The native handler
therefore exists only in a named isolated content world. Its injected relay runs
in the bound top frame only; page code receives a presentation facade, never
the handler, registry, credentials or service authority. Navigation and switching
clear the old revision and drag regions. Messages from inactive pages, old
revisions or unbound origins have no effect. Invalid current geometry restores
the native titlebar. Older hosts and failed pages keep that usable fallback.

WebKitGTK parents a hidden `GtkTextView` inside each web view to translate editing
keys. GTK's Tab chain enters it after the page's last element and cannot leave, so
each view makes that helper unfocusable; editing keys are still forwarded to it.
WebKitGTK also clears page focus to `BODY` when Tab or Shift+Tab leaves the
document, and GTK wrapping back to the same view does not select an element. After
a native Tab move ends on the shown, loaded web view, including the offline
Settings view, the window runs one fixed script in that isolated world. It focuses
the first (Tab) or last (Shift+Tab) Tab stop only when no page element has focus,
so retained focus is never moved. It returns nothing to the app. This lives in the
native window because a normal browser must still let Tab leave the page for
browser controls.

The supported web header replaces the titlebar row after a valid layout. GTK's
window controls overlay the reserved area; only validated empty header regions
can begin native movement or maximize. Page and native controls never share an
action target. The native computer menu keeps New Window and Open in Default
Browser available without another toolbar. Ctrl+Shift+K opens computer selection;
Ctrl+Shift+B opens the current destination in the default browser.

# Current acceptance

This is a source preview. No production installer or device update has been
released by this repo.

| Surface | Evidence / remaining work |
| --- | --- |
| Ubuntu ARM64 | Actual GTK4.14/WebKit6 engine 2.52.6 on Ubuntu 24.04.5, under Xvfb |
| Unit owners | Origin/identity/privacy/registry preservation and lifecycle binding/uncertain-outcome checks |
| Workspace | Real HTML form sign-in, streamed response chunks, separate sign-ins, two-process cookie persistence, independent windows and draft-preserving reopen |
| Input/files | Actual file-input upload and clipboard read from native input; download/save/cancel, native keyboard zoom to 200% and reset; fixture-controlled chooser decisions |
| TLS/navigation | Real self-signed endpoint refused; automatic external navigation blocked, exact default-browser URL retained |
| Package | `.deb` composition, root-owned file inventory, system dependencies, desktop entry and source-hash receipt; kept-host installation unqualified |
| Ubuntu x86-64 | CI uses the same Ubuntu stack; its result is separate from local ARM evidence |
| Real Amplifier | Installed local/remote login, real model/chat, auth refresh, reconnect and long-lived service work still need actual desktop acceptance |
| Desktop accessibility | Native GTK controls and host web semantics exist; screen-reader journey not yet qualified |
| Capture/notifications | Camera/mic prompt adapter exists; actual media, screen capture/portal and native notification routing unqualified |
| Setup/registration | Real native UI invokes a synthetic installed bootstrap, independently observes its synthetic launcher, saves exact identity and opens the actual WebKit workspace. Stopped/unknown/changed outcomes and Quit protection checked; this is not actual full-service installation |
| Tray/startup | Actual session D-Bus menu/status/action routing and native fallback controls; XDG entry creation, disabled/foreign choice preservation, remote-only and passive background behavior checked. Real desktop panel/autostart login remains pending |
| Tempo/preferences | Tempo hidden; service startup remains owned by its installer |
| WSL | No duplicate Linux desktop promised; use the Windows viewer for the WSL service |

The fixture's loopback HTTP server is test data, not a remote-HTTP product option.
Test-controlled picker/clipboard consent proves the engine/adapter path, not an
actual person's consent or full portal integration. Current HTTPS evidence proves
refusal of untrusted certificates, not a real certificate-import journey.

The integrated first-run suite exposed a fixture issue: multiple native test
applications reused one exported D-Bus object path. Each fixture now uses its own
application ID; the product retains one single-instance ID. Original failure and
corrected run are preserved. Local integration has 35 unit and 20 GTK/WebKit/D-Bus
checks. The combined Ubuntu package and actual first-run certificate/login/model
journey remain separate acceptance work.

The first hosted integration run passed 19 native cases, then the existing
clipboard case was denied before the consent callback. It remains a failed
original. The new setup cases now run in a separate GTK process so their additional
application instances cannot share process-global WebKit/application state with
the workspace suite. No clipboard setting, consent behavior or retry was changed;
a corrected run must be assessed separately, not relabel the original as passed.

Initial native test development exposed a gesture assumption: WebKit evaluator
calls can count as gestures, so the navigation case now uses a page's own timed
redirect. A clipboard run also returned a denial before a later diagnostic pass;
the fixture now waits for actual clipboard ownership and document focus before
its native click. Original results remain retained; this is not a general
screen-capture or browser-feature parity claim.

The first clean Ubuntu x86-64 run passed unit checks then failed before rendering:
AppArmor denied bubblewrap's namespace. The ARM development host already had a
separate allowance, so its engine pass did not prove clean installation. The
package now provides only Amplifier's own profile. Clean hosted installation,
normal entry/profile inheritance, the unchanged native suite and package removal
are checked explicitly; their CI result remains distinct from real desktop use.
The next hosted run timed out downloading Ubuntu dependencies from its EC2 mirror,
before package or application effects. CI now selects Ubuntu's official HTTPS
archive for that mirror while retaining normal repository signature checks.

## Integrated header

Local ARM qualification passes 39 unit cases, 14 actual GTK/WebKit workspace
cases and seven setup/tray cases. The header case checks the isolated main-frame
adapter, native fallback, per-computer drafts and cookies when switching, explicit
default selection, stale requests and 200% zoom. Follow-up checks cover invalid
geometry returning both owners to the native fallback and preserving the default
when adding another computer. The composed Debian package's 17 files and source
import pass inspection; this is not a kept-host installation.

The first workspace run had two fixture call sites left behind by the retained
page refactor; those were corrected. Its clipboard case also failed before native
consent. An unchanged baseline reproduced that clipboard failure, and the later
complete run passed: the clipboard fixture remains intermittent, not repaired by
this change. Hosted Ubuntu and the paired production web-header results remain
separate from these local adapter checks. No installed service, trust, account or
model was changed.

The actual production web-header pairing exposed two additional defects: GTK
reserved 46 pixels for a hidden titlebar container, and a retained page could
send its old viewport before its resize event. The container now hides with its
child; a well-formed stale layout clears dragging and waits for fresh geometry
without losing the document binding. Invalid input still restores the native
fallback. The paired check covers normal and 200% layout, keyboard menu opening,
retained drafts/cookies and older-page fallback.

Under Xvfb, the default graphics renderer did not paint the overlaid buttons
after WebKit repainted at 200%. The explicit software-renderer fixture paints
them correctly. That is scoped test evidence, not a product graphics override;
the ordinary physical-desktop compositor path remains to be qualified before
calling the Ubuntu visual behavior released.

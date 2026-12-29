# Contributor guidance

Read [VISION.md](VISION.md), the linked common product contracts, and
[docs/architecture.md](docs/architecture.md) before changing behavior. Follow
[Converge](https://github.com/microsoft/amplifier-converge): observable promises,
design decisions, and test evidence have different homes. Update promises
explicitly when direction changes; passing a fixture is not product acceptance.

Keep it scrappy, simple and DRY. Prefer one existing owner and fewer decisions
over an additional abstraction. Use Ubuntu's maintained WebKit/GTK stack. Do not
copy Unified's web client, build an agent runtime, read host control tokens, add
a general JavaScript command bridge, copy browser cookies, weaken TLS, or replace canonical service
operations with process or systemctl commands.

The narrow shared window-presentation adapter is allowed: header geometry,
opening the native computer menu, and version-3 visible Settings-group/local-maintenance reports.
Its isolated main-frame boundary must not expose credentials, service operations
or the saved connection list. Its world also runs one fixed focus script after a
native Tab move lands on a web view: it focuses the first or last Tab stop only
when no page element has focus, and reports nothing. Native Settings uses the separate fixed URL-only
LaunchQueue path into the current retained document. Only the separate, top-frame amplifierSettings v1 adapter supplies the shared
forms with bounded presentation values and specific actions. Keep their native
owners, active document and installation checks.
App-only maintenance uses the existing fixed `amplifierViewLifecycle` restart
handshake and opaque per-view identities. Keep draft/editor recovery in the web
client and package replacement in the installed host's original Update owner.

Keep computer/account/session identity attached to each window, permission,
download and callback. Reopening must preserve drafts. Uncertain service results
must be observed before another effect; do not kill a lifecycle command and call
that cancellation. Unknown active-work state requires informed Stop/Quit consent.

New-user defaults: Tempo hidden; local service startup at sign-in enabled by its
installer. Preserve existing choices. Remote viewing alone grants no lifecycle
or Amplifier Reach authority. WSL normally uses the Windows viewer.

Run the affected unit and actual native checks from CONTRIBUTING.md. Report
source, package, fixture, real installed use and release independently. Preserve
failures and skips. Add no broad test campaign or new environment by default.
Keep logs free of credentials and real user content.

No kept-host installation, service/trust changes or account effects without task
authorization. No review requests to people, agents or chats unless the user
specifically requests review. A request to implement or publish isn't a request
to solicit review.

Clean up owned temporary processes, servers, package staging and checkouts after
their consumers finish. Preserve active/unpushed work and finite evidence; record
justified retention. Never remove another project's resources.

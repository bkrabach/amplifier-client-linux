"""Shared Settings form. No host credentials, arbitrary URLs or command strings."""
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from gi.repository import WebKit

from . import __version__


OFFLINE = Path(__file__).resolve().parents[1] / 'native-settings.html'
if not OFFLINE.exists() and (OFFLINE.parent / 'pyproject.toml').is_file():
    OFFLINE = OFFLINE.parent / 'output/web-client/dist/native-settings.html'
WORLD = 'amplifier.settings.v1'

# Only an isolated top-frame listener holds the committed document token.
RELAY = """
let bind;
const ready = new Promise(resolve => bind = resolve);
globalThis.bindSettings = bind;
let activation = false;
addEventListener('click', event => {
    if (!event.isTrusted) return;
    activation = true;
    setTimeout(() => activation = false, 0);
}, true);
addEventListener('amp-settings-call', async event => {
    const {id,action,args} = JSON.parse(event.detail);
    let result = null;
    if (action === 'read' || activation) {
        if (action !== 'read') activation = false;
        try {
            result = await webkit.messageHandlers.settings.postMessage(
                JSON.stringify([await ready,action,args]));
        } catch {}
    }
    dispatchEvent(new CustomEvent('amp-settings-response',{detail:JSON.stringify([id,result])}));
});
"""
FACADE = """
let next = 0;
const call = (action,args) => new Promise((resolve,reject) => {
    const id = ++next;
    function receive(e) {
        const [reply,value] = JSON.parse(e.detail);
        if (reply !== id) return;
        removeEventListener('amp-settings-response',receive);
        if (value === null) reject(Error('Settings changed'));
        else resolve(JSON.parse(value));
    }
    addEventListener('amp-settings-response',receive);
    dispatchEvent(new CustomEvent('amp-settings-call',{detail:JSON.stringify({id,action,args})}));
});
window.amplifierSettings = Object.freeze({version:1,read:()=>call('read',{}),perform:call});
"""


class Settings:
    def __init__(self, window, view, page=None):
        self.window, self.view, self.page = window, view, page
        self.document = self.previous = None
        self.revision = 0
        manager = view.get_user_content_manager()
        if not manager.register_script_message_handler_with_reply('settings', WORLD):
            raise RuntimeError('Could not register Settings')
        manager.connect('script-message-with-reply-received::settings', self.message)
        view.connect('load-changed', self.navigation)
        address = page.connection.origin + '/' if page else OFFLINE.as_uri()
        guard = 'if (location.origin + location.pathname === ' + json.dumps(address) + ')'
        if not page:
            guard = 'if (location.href.split("?")[0] === ' + json.dumps(address) + ')'
        manager.add_script(WebKit.UserScript.new_for_world(
            '(()=>{' + guard + '{' + RELAY + '}})()', WebKit.UserContentInjectedFrames.TOP_FRAME,
            WebKit.UserScriptInjectionTime.START, WORLD, None, None))
        manager.add_script(WebKit.UserScript.new(
            '(()=>{' + guard + '{' + FACADE + '}})()', WebKit.UserContentInjectedFrames.TOP_FRAME,
            WebKit.UserScriptInjectionTime.START, None, None))

    def navigation(self, view, event):
        if event == WebKit.LoadEvent.STARTED:
            self.document = self.previous = None
        if event == WebKit.LoadEvent.COMMITTED:
            self.document = uuid4().hex
            view.evaluate_javascript('globalThis.bindSettings?.(' + json.dumps(self.document) + ')',
                                     -1, WORLD, None, None, None)

    def current(self):
        w, uri = self.window, self.view.get_uri() or ''
        if not self.document or w not in w.owner.workspaces:
            return False
        if not self.page:
            return w.offline_settings and uri.split('?')[0] == OFFLINE.as_uri()
        c = self.page.connection
        return (not w.offline_settings and w.active is self.page and not self.page.unavailable
                and c.owns(uri) and urlsplit(uri).path == '/' and c.id not in w.owner.forgetting
                and w.owner.registry.items.get(c.id) == c)

    def message(self, manager, value, reply):
        try:
            raw = value.to_string()
            if not self.current() or len(raw) > 2048:
                raise ValueError
            token, action, args = json.loads(raw)
            if token != self.document or not isinstance(args, dict) or not isinstance(action, str):
                raise ValueError
            if action != 'read':
                self.perform(action, args)
            from gi.repository import JavaScriptCore
            reply.return_value(JavaScriptCore.Value.new_string(value.get_context(), json.dumps(self.snapshot())))
        except (TypeError, ValueError, OSError, RecursionError):
            reply.return_error_message('Settings unavailable')
        return True

    def changed(self):
        if self.current() and self.previous is not None:
            self.view.evaluate_javascript("dispatchEvent(new Event('amplifier-settings-changed'))",
                                          -1, None, None, None, None)

    def snapshot(self):
        w, a = self.window, self.window.owner
        c = w.connection
        local = bool(c and a.local_maintenance(c))
        allowed = self.page is None or local
        available = allowed and a.local.available()
        idle = allowed and not (a.local_busy or a.setup_busy or a.certificate_busy)
        managed = idle and a.local_managed
        refresh = managed and available and (a.maintenance_needs_status or not a.local_ready)
        finish = idle and a.native_request is not None
        ready = managed and available and not refresh and not finish
        saved = next((row for row in a.registry.items.values() if row.local), None)
        preferences = {}
        notice = (a.setup_message or ('Check your local installation.' if a.local.issue else '')) if allowed else ''
        if allowed and saved:
            try:
                preferences['openAtLogin'] = a.startup.enabled() is True
            except (ValueError, OSError):
                notice = 'Startup is managed in Ubuntu’s Startup Applications.'
        observed = (a.maintenance_result or {}).get('maintenance', {})
        parts = [f"{p.get('name') or p.get('id')}: {p.get('version') or p.get('current') or 'Not observed'}"
                 for p in observed.get('parts', []) if isinstance(p, dict)]
        status = ' · '.join(filter(None, [a.maintenance_message, *parts])) or a.local_status
        connected = bool(self.page and (not c.local or a.local_ready))
        data = dict(version=1, platform='linux', deviceName='this Ubuntu computer', appVersion=__version__,
                    preferences=preferences, notice=notice[:500], canManageDevices=False,
                    currentConnectionId=c.id if c else None,
                    connectedHost=dict(id=c.id, name=c.name, isLocal=local, available=connected) if c else None,
                    connections=[dict(id=row.id, name=row.name, isDefault=row.id == a.registry.preferred,
                                      status='ready' if connected and row == c else 'saved',
                                      canTempo=False, canDisconnect=False) for row in a.registry.items.values()],
                    localService=dict(state=('busy' if not idle else a.local_state) if allowed else 'unknown',
                                      summary=a.local_status[:500] if allowed else 'Open this computer to manage it.',
                                      setupLabel='Check setup' if allowed and (a.setup_needs_attention or a.local.issue) else
                                      'Install Amplifier' if allowed and not available else 'Use this computer',
                                      canSetupCertificate=bool(idle and available and saved and saved.origin.startswith('https://')),
                                      canStart=managed and a.local_state == 'stopped',
                                      canStop=managed and a.local_state == 'running',
                                      canRestart=managed and a.local_state == 'running',
                                      canRepair=idle and not a.maintenance_needs_status and
                                      bool(available or a.local.issue or a.local_managed) and a.setup.available()),
                    updates=dict(summary=status[:500] if allowed else 'Open this computer to manage updates.',
                                 canCheck=ready, canRefresh=refresh, canFinish=finish, canUpdate=ready))
        witness = (data, tuple(a.registry.items.values()), a.native_request, a._local_binding)
        if witness != self.previous:
            self.revision += 1
            self.previous = witness
        return dict(data, revision=self.revision)

    def perform(self, action, args):
        a, w = self.window.owner, self.window
        state = self.snapshot()
        if type(args.get('revision')) is not int or args['revision'] != state['revision']:
            raise ValueError
        service, updates = state['localService'], state['updates']
        links = {'connection-edit': a.rename_computer, 'connection-default': a.make_default,
                 'connection-open': w.open_computer, 'connection-forget': a.forget_computer}
        if action in links and set(args) == {'id', 'revision'} and args['id'] in a.registry.items:
            row = a.registry.items[args['id']]
            if self.page and row.local and not a.local_maintenance(self.page.connection):
                if action == 'connection-open' and a.local_ready:
                    return w.select_connection(row.id)
                return w.show_offline_settings('computers')
            return links[action](args['id'])
        if action == 'connection-add' and set(args) == {'revision'}:
            return a.add_computer()
        if self.page and not a.local_maintenance(self.page.connection):
            if action == 'connection-local' and set(args) == {'revision'}:
                return w.show_offline_settings('computers')
            raise ValueError
        if action == 'preference' and set(args) == {'key','value','revision'} and args['key'] == 'openAtLogin':
            if 'openAtLogin' not in state['preferences'] or type(args['value']) is not bool:
                raise ValueError
            a.startup.set(args['value'])
            return a.rebuild_computers()
        if set(args) != {'revision'}:
            raise ValueError
        if action == 'connection-local' and not (a.local_busy or a.setup_busy or a.certificate_busy):
            return a.install_local(repair=a.setup_repair) if a.setup_needs_attention else a.open_local()
        if action == 'certificate-setup' and service['canSetupCertificate']:
            return a.open_certificate_setup()
        if action == 'service-start' and service['canStart']:
            return a.open_local(present=False)
        if action in ('service-stop','service-restart') and service['can' + action[8:].title()]:
            return a.confirm_service(action[8:])
        if action == 'update-install' and updates['canFinish']:
            return a.reopen_native_update()
        if action == 'update-check' and (updates['canRefresh'] or updates['canCheck']):
            return a.run_maintenance('status' if updates['canRefresh'] else 'check', window=w)
        if action == 'update-install' and updates['canUpdate']:
            return a.run_maintenance('update', window=w)
        if action == 'repair' and service['canRepair']:
            return a.run_maintenance('repair', window=w)
        raise ValueError

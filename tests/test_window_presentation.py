import copy
import json
import shutil
import subprocess
import unittest
from amplifier_desktop.window_presentation import (
    SETTINGS_GROUPS, focus_wrap_script, launch_cancel, launch_delivery, launch_document,
    launch_script, scripts, settings_url, validate,
)


class WindowPresentationTest(unittest.TestCase):
    def test_version_three_local_maintenance_is_presentation_only(self):
        state = {"version": 3, "revision": 7, "rect": None, "localMaintenance": True}
        layout = {"version": 3, "type": "layout", "revision": 7,
                  "viewport": {"width": 1000, "height": 700}, "dragRegions": [],
                  "background": None, "settings": {"group": "updates"}}
        for local in (True, False):
            self.assertTrue(validate(layout, {**state, "localMaintenance": local}, 1000, 700))
        for local in (None, 1, "true"):
            self.assertFalse(validate(layout, {**state, "localMaintenance": local}, 1000, 700))
        self.assertFalse(validate({**layout, "action": "update"}, state, 1000, 700))

    def setUp(self):
        self.state = {"version": 1, "revision": 7, "rect": {"x": 80, "y": 0, "width": 820, "height": 48}}
        self.layout = {"version": 1, "type": "layout", "revision": 7,
                       "viewport": {"width": 1000, "height": 700},
                       "dragRegions": [{"x": 200, "y": 0, "width": 600, "height": 48}],
                       "background": "#142536"}

    def test_only_bounded_current_presentation(self):
        self.assertTrue(validate(self.layout, self.state, 1000, 700))
        for field, value in [("revision", 6), ("revision", True), ("version", True),
                             ("type", "execute"), ("background", "url(file:///private)"),
                             ("dragRegions", self.layout["dragRegions"] * 65)]:
            with self.subTest(field=field, value=value):
                altered = self.layout | {field: value}
                self.assertFalse(validate(altered, self.state, 1000, 700))
        self.assertFalse(validate(self.layout | {"command": "anything"}, self.state, 1000, 700))

    def test_buttons_and_body_cannot_be_declared_draggable(self):
        for rectangle in [{"x": 0, "y": 0, "width": 100, "height": 48},
                          {"x": 100, "y": 30, "width": 100, "height": 80},
                          {"x": float('nan'), "y": 0, "width": 100, "height": 48}]:
            self.assertFalse(validate(self.layout | {"dragRegions": [rectangle]}, self.state, 1000, 700))
        self.assertFalse(validate(self.layout, self.state | {"rect": None}, 1000, 700))
        self.assertTrue(validate(self.layout | {"dragRegions": []}, self.state | {"rect": None}, 1000, 700))

    def test_menu_anchor_and_actual_viewport(self):
        menu = {"version": 1, "type": "computers", "revision": 7,
                "anchor": {"x": 120, "y": 4, "width": 140, "height": 32}}
        self.assertTrue(validate(menu, self.state, 1000, 700))
        self.assertFalse(validate(menu | {"anchor": {"x": 999, "y": 0, "width": 100, "height": 20}}, self.state, 1000, 700))
        self.assertFalse(validate(self.layout, self.state, 500, 350))
        self.assertFalse(validate(None, self.state, 1000, 700))
        self.assertFalse(validate(menu, None, 1000, 700))

    def test_version_two_reports_only_actual_settings_group(self):
        state = self.state | {"version": 2}
        layout = self.layout | {"version": 2, "settings": None}
        for settings in [None, {"group": None}, *({"group": group} for group in SETTINGS_GROUPS)]:
            with self.subTest(settings=settings):
                self.assertTrue(validate(layout | {"settings": settings}, state, 1000, 700))
        for settings in [True, [], {}, {"group": True}, {"group": []}, {"group": "reset"},
                         {"group": "updates", "action": "update"}, {"group": "general", "value": "private"}]:
            with self.subTest(settings=settings):
                self.assertFalse(validate(layout | {"settings": settings}, state, 1000, 700))
        self.assertFalse(validate(self.layout | {"version": 2}, state, 1000, 700))
        self.assertFalse(validate(layout, self.state, 1000, 700))
        self.assertFalse(validate(self.layout, state, 1000, 700))
        self.assertFalse(validate(layout, state | {"version": True}, 1000, 700))
        self.assertFalse(validate(layout, {"revision": 7, "rect": state["rect"]}, 1000, 700))
        self.assertFalse(validate(layout, state, float("nan"), 700))

    def test_version_two_computers_has_no_settings_or_command_field(self):
        state = self.state | {"version": 2}
        menu = {"version": 2, "type": "computers", "revision": 7,
                "anchor": {"x": 120, "y": 4, "width": 140, "height": 32}}
        self.assertTrue(validate(menu, state, 1000, 700))
        self.assertFalse(validate(menu | {"settings": None}, state, 1000, 700))
        self.assertFalse(validate(menu | {"command": "start"}, state, 1000, 700))
        self.assertFalse(validate(menu | {"revision": 2**53}, state | {"revision": 2**53}, 1000, 700))

    def test_settings_destinations_are_fixed_and_bound_to_a_root_origin(self):
        origin = "https://computer.example:8941"
        self.assertEqual(settings_url(origin), origin + "/?settings")
        for group, page in [("general", "chat-input"), ("ai", "ai-connections"),
                            ("computers", "computers"), ("appearance", "appearance"),
                            ("updates", "updates"), ("privacy", "privacy")]:
            self.assertEqual(settings_url(origin, group), origin + "/?settings=" + page)
        for group in ["", "reset", "updates&command=stop", True, []]:
            with self.subTest(group=group), self.assertRaises(ValueError):
                settings_url(origin, group)
        for origin in ["file:///private", "https://name:secret@computer.example", "https://computer.example/login",
                       "https://computer.example?other=1", "https://computer.example/#private", "https://computer.example\n"]:
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                settings_url(origin)

    def test_delivery_refuses_mixed_or_unknown_destinations_and_invalid_tokens(self):
        origin = "https://computer.example:8941"
        self.assertIn(".offer(", launch_delivery("document", 1, settings_url(origin)))
        self.assertIn(".cancel(", launch_cancel("document", 2))
        self.assertIn("location.origin", launch_document(origin))
        for suffix in ["/?settings=reset", "/?settings&chat=one", "/?settings&settings=updates",
                       "/?settings=updates&action=start", "/?chat=", "/?chat=%00", "/login?settings", "/?settings#anchor"]:
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                launch_delivery("document", 1, origin + suffix)
        for document, revision in [("", 1), ("x" * 101, 1), ("doc\n", 1), ("doc", True),
                                   ("doc", -1), ("doc", 0), ("doc", 2**53)]:
            with self.subTest(document=document, revision=revision), self.assertRaises(ValueError):
                launch_delivery(document, revision, settings_url(origin))

    def test_facade_enables_v3_without_command_receiver(self):
        page, isolated = scripts("https://computer.example")
        self.assertIn("version: 3", page)
        self.assertNotIn("messageHandlers", page)
        self.assertIn("window !== top", isolated)
        self.assertIn("message?.revision !== state.revision", isolated)

    @unittest.skipUnless(shutil.which("node"), "Node is needed for the actual injected LaunchQueue checks")
    def test_actual_launch_queue_preserves_engine_delivery_and_document_boundaries(self):
        program = r'''
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {webcrypto} from 'node:crypto';
const source = SOURCE;
const origin = 'https://computer.example:8941';
function realm({queue, address=origin+'/', frame=false}={}) {
  const events = new Map();
  const context = {URL, crypto:webcrypto, location:new URL(address),
    addEventListener:(name, callback)=>events.set(name, callback)};
  context.window = context;
  context.top = frame ? {} : context;
  if (queue !== undefined) context.launchQueue = queue;
  vm.createContext(context); vm.runInContext(source, context);
  return {context, events, launch:context.__amplifierWorkspaceLaunch};
}
// Queued native requests use only the latest intent; the consumer owns navigation.
{
 const {context, launch} = realm(), calls = [], document = launch.document;
 assert.equal(launch.offer(document, 1, origin+'/?settings=general'), false);
 assert.equal(launch.offer(document, 1, origin+'/?chat=one'), true);
 assert.equal(launch.offer(document, 2, origin+'/?settings=updates'), true);
 context.launchQueue.setConsumer(value=>calls.push(value.targetURL));
 assert.deepEqual(calls, [origin+'/', origin+'/?settings=updates']);
 assert.equal(launch.offer(document, 2, origin+'/?chat=stale'), false);
 assert.equal(launch.offer(document, 3, origin+'/?settings'), true);
 assert.deepEqual(calls, [origin+'/', origin+'/?settings=updates', origin+'/?settings']);
}
// Keep the existing engine's queue, this value, result and later deliveries.
{
 let engineConsumer; const calls = [];
 const queue = {marker:'engine', setConsumer(callback) { assert.equal(this, queue); engineConsumer=callback; return 'engine-result'; }};
 const {context, launch} = realm({queue});
 assert.equal(context.launchQueue, queue);
 assert.equal(context.launchQueue.setConsumer(value=>calls.push(value.targetURL)), 'engine-result');
 assert.deepEqual(calls, [origin+'/']);
 assert.equal(launch.offer(launch.document, 1, origin+'/?settings=privacy'), true);
 engineConsumer({targetURL:origin+'/'}); // delayed duplicate cold launch
 engineConsumer({targetURL:origin+'/?chat=next'});
 assert.deepEqual(calls, [origin+'/', origin+'/?settings=privacy', origin+'/?chat=next']);
 assert.equal(queue.marker, 'engine');
}
// A synchronous engine startup is one cold receipt, not a second synthetic one.
{
 const calls=[]; const queue={setConsumer(callback){callback({targetURL:origin+'/'});}};
 const {context}=realm({queue});context.launchQueue.setConsumer(value=>calls.push(value.targetURL));
 assert.deepEqual(calls,[origin+'/']);
}
// Do not replace an unadaptable engine queue with another authority.
{
 const queue=Object.freeze({setConsumer() {}}), value=realm({queue});
 assert.equal(value.context.launchQueue,queue);assert.equal(value.launch,undefined);
 const unknown={other:'platform'};assert.equal(realm({queue:unknown}).launch,undefined);
}
// Same-origin subframes, foreign origins and non-workspace paths get no adapter.
assert.equal(realm({frame:true}).launch, undefined);
assert.equal(realm({address:'https://other.example/'}).launch, undefined);
assert.equal(realm({address:origin+'/login'}).launch, undefined);
// Closed URL shape prevents script/credential/arbitrary-target transport.
{
 const {launch}=realm(), id=launch.document;
 for (const target of ['javascript:alert(1)',origin+'/?settings=reset',origin+'/?settings&chat=a',
 origin+'/?settings&settings=updates',origin+'/?chat=',origin+'/?chat=%00',origin+'/?settings#x',
 'https://name:secret@computer.example:8941/?settings','https://other.example/?settings',origin+'/other?settings'])
  assert.equal(launch.offer(id,1,target),false,target);
 assert.equal(launch.offer(id,1,origin+'/?settings=ai-connections'),true);
 assert.equal(launch.offer('old-document',2,origin+'/?settings'),false);
 assert.equal(launch.offer(id,Number.MAX_SAFE_INTEGER+1,origin+'/?settings'),false);
}
// Invalidation/cancel discard queued work. An uncertain callback never replays.
{
 const {context,events,launch}=realm(), old=launch.document, calls=[];
 assert.equal(launch.offer(old,1,origin+'/?settings=updates'),true);
 events.get('pagehide')();assert.notEqual(launch.document,old);
 assert.equal(launch.offer(old,2,origin+'/?settings=privacy'),false);
 context.launchQueue.setConsumer(value=>calls.push(value.targetURL));assert.deepEqual(calls,[origin+'/']);
 assert.equal(launch.offer(launch.document,2,origin+'/?settings'),true);
 const changed=realm();changed.launch.offer(changed.launch.document,1,origin+'/?settings');
 changed.launch.cancel(changed.launch.document,2);
 const drained=[];changed.context.launchQueue.setConsumer(value=>drained.push(value.targetURL));assert.deepEqual(drained,[origin+'/']);
 let deliveries=0;context.launchQueue.setConsumer(()=>{deliveries++;throw Error('uncertain');});
 assert.throws(()=>launch.offer(launch.document,3,origin+'/?settings=appearance'));
 context.launchQueue.setConsumer(()=>deliveries++);assert.equal(deliveries,1);
}
'''.replace("SOURCE", json.dumps(launch_script("https://computer.example:8941")))
        result = subprocess.run([shutil.which("node"), "--input-type=module"], input=program,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node is needed for the actual focus-wrap checks")
    def test_actual_focus_wrap_enters_at_the_edge_without_moving_page_focus(self):
        program = r'''
import assert from 'node:assert/strict';
import vm from 'node:vm';
const [forward, backward] = SOURCES;
function element(name, {tabindex, editable=false, refuses=false, tab=0}={}) {
  return {name, isContentEditable: editable,
    tabIndex: tabindex ?? (editable ? -1 : tab),
    hasAttribute: key => key === 'tabindex' && tabindex !== undefined};
}
function run(source, elements, focused='body') {
  const body = element('body'), documentElement = element('html'), moves = [];
  const document = {body, documentElement, querySelectorAll: () => elements};
  const roots = {body, html: documentElement, none: null};
  document.activeElement = focused in roots ? roots[focused] : focused;
  for (const item of elements) item.focus = options => {
    moves.push([item.name, options.focusVisible]);
    // The engine refuses hidden, disabled, inert and modal-blocked elements.
    if (!item.refuses) document.activeElement = item;
  };
  const moved = vm.runInContext(source, vm.createContext({document}));
  return {moved, active: document.activeElement?.name, moves};
}
const page = () => {
  const items = [element('hidden'), element('first'), element('skipped', {tabindex:-1}),
    element('composer', {editable:true}), element('disabled')];
  items[0].refuses = items[4].refuses = true;
  return items;
};
for (const focused of ['body', 'html', 'none']) {
  assert.equal(run(forward, page(), focused).active, 'first', focused);
  assert.equal(run(backward, page(), focused).active, 'composer', focused);
}
assert.deepEqual(run(forward, page()).moves, [['hidden', true], ['first', true]]);
// A retained page element keeps focus in both directions.
for (const source of [forward, backward]) {
  const kept = run(source, page(), element('kept'));
  assert.deepEqual([kept.moved, kept.active, kept.moves], [false, 'kept', []]);
}
// Positive tabindex precedes document order, as in sequential navigation.
const ordered = () => [element('plain'), element('second', {tabindex:2}), element('one', {tabindex:1})];
assert.equal(run(forward, ordered()).active, 'one');
assert.equal(run(backward, ordered()).active, 'plain');
assert.equal(run(forward, [element('editor', {editable:true, tabindex:-1})]).moved, false);
assert.equal(run(backward, []).moved, false);
'''.replace("SOURCES", json.dumps([focus_wrap_script(False), focus_wrap_script(True)]))
        result = subprocess.run([shutil.which("node"), "--input-type=module"], input=program,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

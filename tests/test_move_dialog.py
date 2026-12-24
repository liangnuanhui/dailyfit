"""The swap/insert chooser must behave as a keyboard-accessible modal."""

import subprocess
from pathlib import Path


def test_move_chooser_tab_escape_and_focus_restore_without_browser_packages():
    js_path = Path(__file__).resolve().parents[1] / "app/static/app.js"
    script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const src = fs.readFileSync(process.argv[1], 'utf8');
const chooser = 'function askMove(' + src.split('function askMove(')[1].split('\n  function ')[0];
const document = {activeElement: null};
const trigger = {isConnected: true, focus() {document.activeElement = this}};
trigger.focus();
const root = {inert: false};
const body = {children: [root], appendChild(el) {this.children.push(el); el.isConnected = true}};
document.body = body;
document.createElement = () => {
  const el = {
    listeners: {}, isConnected: false,
    addEventListener(type, fn) {this.listeners[type] = fn},
    remove() {body.children.splice(body.children.indexOf(this), 1); this.isConnected = false},
    contains(node) {return this.buttons.includes(node)},
    querySelector(sel) {return this.buttons.find(b => sel.includes(b.move))},
    querySelectorAll(sel) {return sel === '[data-move]' || sel === 'button:not([disabled])' ? this.buttons : []},
    set innerHTML(html) {
      this.html = html;
      this.buttons = ['swap', 'insert', 'cancel'].map(move => ({
        dataset: {move}, move, focus() {document.activeElement = this}
      }));
    }
  };
  return el;
};
const context = {
  document, Promise,
  $: () => null,
  $$: (sel, el) => el.querySelectorAll(sel),
  shortDateCn: x => x,
  escapeHtml: x => x,
  t: key => key,
  actionRow: x => x,
  insertHint: () => 'hint'
};
const askMove = vm.runInNewContext('(' + chooser + ')', context);
function press(el, key, shiftKey = false) {
  let prevented = false;
  el.listeners.keydown({key, shiftKey, preventDefault() {prevented = true}});
  return prevented;
}
(async () => {
  const result = askMove('2026-11-03', '2026-11-13');
  const dialog = body.children.at(-1);
  assert.equal(root.inert, true);
  assert.equal(document.activeElement, dialog.buttons[0]);
  assert.equal(press(dialog, 'Tab', true), true);
  assert.equal(document.activeElement, dialog.buttons[2]);
  assert.equal(press(dialog, 'Tab'), true);
  assert.equal(document.activeElement, dialog.buttons[0]);
  assert.equal(press(dialog, 'Escape'), true);
  assert.equal(await result, null);
  assert.equal(root.inert, false);
  assert.equal(document.activeElement, trigger);
  root.inert = true;
  const second = askMove('2026-11-03', '2026-11-13');
  const dialog2 = body.children.at(-1);
  dialog2.buttons[1].onclick();
  assert.equal(await second, 'insert');
  assert.equal(root.inert, true);
  assert.equal(document.activeElement, trigger);
})().catch(e => {console.error(e); process.exitCode = 1});
"""
    result = subprocess.run(["node", "-e", script, str(js_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr or result.stdout


def test_expired_session_releases_drawer_before_login():
    js_path = Path(__file__).resolve().parents[1] / "app/static/app.js"
    script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const src = fs.readFileSync(process.argv[1], 'utf8');
const showLogin = 'function showLogin(' + src.split('function showLogin(')[1].split('\n  function ')[0];
const closeDrawer = 'function closeDrawer(' + src.split('function closeDrawer(')[1].split('\n  async function ')[0];
const cls = (initial) => ({
  values: new Set(initial),
  contains(name) {return this.values.has(name)},
  add(name) {this.values.add(name)},
  remove(name) {this.values.delete(name)},
  toggle(name, enabled) {enabled ? this.add(name) : this.remove(name)}
});
const focus = {isConnected: true, focus() {document.activeElement = this}};
const loginTitle = {focus() {document.activeElement = this}};
const drawer = {classList: cls(['open']), setAttribute(name, value) {this[name] = value}};
const overlay = {classList: cls(['open'])};
const gate = {classList: cls([]), inert: true};
const app = {style: {visibility: 'visible'}, inert: true};
const elements = {'#drawer': drawer, '#overlay': overlay, '#login-gate': gate,
  '#app': app, '#login-title': loginTitle, '#confirm-gate': null,
  '#view-library': {replaceChildren() {this.cleared = true}}};
const document = {activeElement: focus};
const $ = (selector) => elements[selector] || null;
const context = {document, $, drawerReturnFocus: focus,
  resetLibraryDraft() {this.draftCleared = true},
  drawerBackgrounds: [{el: gate, wasInert: false}, {el: app, wasInert: false}],
  state: {drawerDate: '2026-11-11'}};
vm.runInNewContext(closeDrawer + '\n' + showLogin + '\nshowLogin(true)', context);
assert.equal(drawer.classList.contains('open'), false);
assert.equal(overlay.classList.contains('open'), false);
assert.equal(gate.inert, false);
assert.equal(gate.classList.contains('show'), true);
assert.equal(elements['#view-library'].cleared, true);
assert.equal(app.inert, false);
assert.equal(document.activeElement, loginTitle);
"""
    result = subprocess.run(["node", "-e", script, str(js_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr or result.stdout

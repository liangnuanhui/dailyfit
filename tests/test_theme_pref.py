"""Theme preference: auto/light/dark, system following and persistence."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_theme_pref_follows_system_until_the_user_picks_one():
    script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = {dataset: {}};
const meta = {content: ''};
const callbacks = {};
const media = {
  matches: false,
  addEventListener(name, fn) {callbacks['media-' + name] = fn}
};
const storage = {value: 'invalid'};
const buttons = [
  {dataset: {themeChoice: 'auto'}, pressed: '', setAttribute(name, value) {this.pressed = value}},
  {dataset: {themeChoice: 'light'}, pressed: '', setAttribute(name, value) {this.pressed = value}},
  {dataset: {themeChoice: 'dark'}, pressed: '', setAttribute(name, value) {this.pressed = value}},
];
buttons.forEach((button) => {
  button.addEventListener = (name, fn) => {callbacks['button-' + button.dataset.themeChoice] = fn};
});
const context = {
  document: {
    documentElement: root,
    querySelector: () => meta,
    querySelectorAll: () => buttons,
    addEventListener: (name, fn) => {callbacks[name] = fn},
  },
  matchMedia: () => media,
  localStorage: {
    getItem: () => storage.value,
    setItem: (key, value) => {storage.value = value},
  },
  window: {addEventListener: (name, fn) => {callbacks[name] = fn}},
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), context);
// No stored choice: the page follows the OS before and after DOMContentLoaded.
assert.equal(root.dataset.themePref, 'auto');
assert.equal(root.dataset.theme, 'light');
assert.equal(meta.content, '#f4f7f2');
callbacks.DOMContentLoaded();
assert.deepEqual(buttons.map((button) => button.pressed), ['true', 'false', 'false']);
media.matches = true;
callbacks['media-change']();
assert.equal(root.dataset.theme, 'dark');
assert.equal(meta.content, '#0e0f0c');
// A manual choice is stored and wins over the OS from then on.
callbacks['button-light']();
assert.equal(storage.value, 'light');
callbacks['media-change']();
assert.equal(root.dataset.theme, 'light');
// Another tab changing the choice updates this one; unreadable storage still applies.
storage.value = 'dark';
callbacks.storage({key: 'dailyfit-theme'});
assert.equal(root.dataset.theme, 'dark');
assert.equal(buttons[2].pressed, 'true');
context.localStorage.setItem = () => {throw new Error('blocked')};
callbacks['button-auto']();
assert.equal(root.dataset.theme, 'dark');
assert.equal(buttons[0].pressed, 'true');
"""
    result = subprocess.run(
        ["node", "-e", script, str(ROOT / "app/static/theme.js")],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_every_public_page_wires_the_three_theme_choices():
    for page in ("index.html", "about.html"):
        html = (ROOT / "app/static" / page).read_text(encoding="utf-8")
        assert 'href="/static/theme.css"' in html
        assert 'src="/static/theme.js"' in html
        if "/static/styles.css" in html:
            assert html.index("/static/theme.js") < html.index("/static/styles.css")
        for choice in ("auto", "light", "dark"):
            assert f'data-theme-choice="{choice}"' in html


def test_light_palette_keeps_the_brand_green_readable():
    css = (ROOT / "app/static" / "theme.css").read_text(encoding="utf-8")
    light = css.split(':root[data-theme="light"]', 1)[1].split("}", 1)[0]
    assert "--accent-rgb: 31 112 66" in light
    assert "--bg: #f4f7f2" in light
    assert "color-scheme: light" in light

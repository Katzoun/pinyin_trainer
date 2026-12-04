#!/usr/bin/env python3
"""
Listening drill on top of https://studycli.org/pinyin-chart/

Opens the chart in a browser and clicks random syllables with random tones.

Keys (in the browser window):
    space   play the first syllable, then replay it
    enter   next random syllable
    s       hide / show the chart

Settings are in config.yaml.
"""

import queue
import random
from pathlib import Path

import yaml
from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

URL = "https://studycli.org/pinyin-chart/"
CONFIG = Path(__file__).with_name("config.yaml")
TONES = (1, 2, 3, 4)

INIT_JS = r"""
(() => {
  if (window.top !== window) return;
  addEventListener('DOMContentLoaded', () => {
    const st = document.createElement('style');
    st.textContent = `
      #pt-veil { position: fixed; inset: 0; z-index: 2147483647; background: #f3efe8; pointer-events: none;
        display: none; align-items: center; justify-content: center; font: 22px system-ui, sans-serif; color: #8a857c; }
      #pt-veil.on { display: flex; }
      .pt-hit { outline: 3px solid #e8590c !important; outline-offset: 2px; }`;
    document.head.appendChild(st);
    const veil = document.createElement('div');
    veil.id = 'pt-veil';
    veil.className = 'on';
    veil.textContent = 'Chart hidden · s = show · space = play · enter = next';
    document.body.appendChild(veil);
  });

  const KEYS = { ' ': 'space', 'Enter': 'enter', 's': 's', 'S': 's' };
  const ours = e => {
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return null;
    if (e.ctrlKey || e.metaKey || e.altKey) return null;
    return KEYS[e.key] || null;
  };
  addEventListener('keydown', e => {
    const key = ours(e);
    if (!key) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (e.repeat) return;
    if (key === 's') {
      const hidden = document.getElementById('pt-veil').classList.toggle('on');
      const hit = document.querySelector('.pt-hit');
      if (!hidden && hit) hit.scrollIntoView({ block: 'center', behavior: 'instant' });
    } else {
      window.ptKey(key);
    }
  }, true);
  addEventListener('keyup', e => { if (ours(e)) { e.preventDefault(); e.stopImmediatePropagation(); } }, true);
})();
"""

# {"b": ["ba", "bai", ...], ..., "-": ["a", "ai", ...]}
ROWS_JS = """() => {
  const rows = {};
  for (const b of document.querySelectorAll('button.s[data-s]')) {
    const ini = b.closest('tr').firstElementChild.textContent.trim().replace('–', '-');
    (rows[ini] = rows[ini] || []).push(b.dataset.s);
  }
  return rows;
}"""

MARK_JS = """s => {
  document.querySelectorAll('.pt-hit').forEach(e => e.classList.remove('pt-hit'));
  document.querySelector(`button.s[data-s="${s}"]`).classList.add('pt-hit');
  if (document.activeElement) document.activeElement.blur();
}"""


def load_config():
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    return cfg.get("rows", "all"), bool(cfg.get("repeat", True))


class Trainer:
    def __init__(self, page, syllables, repeat):
        self.page = page
        self.combos = [(s, t) for s in syllables for t in TONES]
        self.repeat = repeat
        self.pool = []
        self.cur = None  # (syllable, tone)

    def pick(self):
        prev = self.cur[0] if self.cur else None
        if self.repeat:
            return random.choice([c for c in self.combos if c[0] != prev] or self.combos)
        if not self.pool:
            if self.cur:
                print(f"All {len(self.combos)} combinations done, starting over.")
            self.pool = random.sample(self.combos, len(self.combos))
        i = next((i for i, c in enumerate(self.pool) if c[0] != prev), 0)
        return self.pool.pop(i)

    def play(self):
        syl, tone = self.cur
        self.page.click(f'button.tsel[data-t="{tone}"]')
        self.page.click(f'button.s[data-s="{syl}"]')
        self.page.evaluate(MARK_JS, syl)

    def handle(self, key):
        if key == "enter" or not self.cur:
            self.cur = self.pick()
        self.play()


def launch(p):
    args = ["--autoplay-policy=no-user-gesture-required", "--start-maximized"]
    for channel in ("chrome", "msedge", None):
        try:
            return p.chromium.launch(headless=False, channel=channel, args=args)
        except PWError:
            continue
    raise SystemExit("No Chrome or Edge found. Run: python -m playwright install chromium")


def main():
    rows_cfg, repeat = load_config()
    with sync_playwright() as p:
        browser = launch(p)
        page = browser.new_context(no_viewport=True).new_page()
        keys = queue.Queue()
        page.expose_function("ptKey", lambda key: keys.put(key))
        page.add_init_script(INIT_JS)
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("button.s[data-s]")

        rows = page.evaluate(ROWS_JS)
        if rows_cfg == "all":
            syllables = [s for row in rows.values() for s in row]
        else:
            syllables = [s for r in rows_cfg for s in rows[str(r)]]
        tr = Trainer(page, syllables, repeat)

        print(f"{len(syllables)} syllables x 4 tones, repeat {'on' if repeat else 'off'}.")
        print("space = play, enter = next, s = hide/show chart. Close the window to quit.")
        try:
            while True:
                page.wait_for_timeout(50)
                while not keys.empty():
                    tr.handle(keys.get())
        except (PWError, KeyboardInterrupt):
            pass
        try:
            browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()

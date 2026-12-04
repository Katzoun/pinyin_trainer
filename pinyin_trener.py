#!/usr/bin/env python3
"""
Pinyin trenažér pro https://studycli.org/pinyin-chart/

Otevře stránku ve viditelném okně prohlížeče a sám kliká do jejich tabulky:
nahoře vybere náhodný tón (ā á ǎ à), pak klikne na náhodnou slabiku a stránka
ji přehraje. Oranžový kurzor a rámeček ukazují, kam kliknul.

Ovládání (v okně prohlížeče):
    Enter nebo →   další slabika (v testovacím režimu nejdřív odhalí odpověď)
    mezerník       přehrát znovu
V terminálu funguje totéž: prázdný Enter = další, "r" = znovu, "q" = konec,
cokoli jiného (např. sou2) = tvůj tip.

Testovací režim (--test nebo zaškrtávátko v panelu) zakryje stránku, dokud
nedáš Enter. Do pole v panelu můžeš napsat tip: "sou2" (slabika i tón),
jen "2" (jen tón), nebo nic (jen odhalit).

Instalace (jednou):
    pip install playwright
Skript použije nainstalovaný Chrome nebo Edge. Když nemáš ani jeden:
    python -m playwright install chromium

Spuštění:
    python pinyin_trener.py
    python pinyin_trener.py --test
    python pinyin_trener.py --tones 3 4
"""

import argparse
import html
import json
import queue
import random
import re
import sys
import threading
import time
import unicodedata

try:
    from playwright.sync_api import Error as PWError
    from playwright.sync_api import TimeoutError as PWTimeout
    from playwright.sync_api import sync_playwright
except ImportError:
    sys.exit("Chybí knihovna Playwright. Nainstaluj ji příkazem:  pip install playwright")

URL = "https://studycli.org/pinyin-chart/"

# Všech 405 slabik podle tabulky na studycli.org, seřazené podle počáteční hlásky.
ROWS = [
    ("b", "ba bai bao ban bang bo bei ben beng bi biao bie bian bin bing bu"),
    ("p", "pa pai pao pan pang po pou pei pen peng pi piao pie pian pin ping pu"),
    ("m", "ma mai mao man mang mo mou mei men meng mi miao mie miu mian min ming mu"),
    ("f", "fa fan fang fo fou fei fen feng fu"),
    ("d", "da dai dao dan dang dong dou de dei deng di diao die diu dian ding du duo dui duan dun"),
    ("t", "ta tai tao tan tang tong tou te teng ti tiao tie tian ting tu tuo tui tuan tun"),
    ("n", "na nai nao nan nang nong nou ne nei nen neng ni niao nie niu nian niang nin ning nu nuo nuan nü nüe"),
    ("l", "la lai lao lan lang long lou le lei leng li lia liao lie liu lian liang lin ling lu luo luan lun lü lüe"),
    ("z", "za zai zao zan zang zong zou ze zei zen zeng zi zu zuo zui zuan zun"),
    ("c", "ca cai cao can cang cong cou ce cen ceng ci cu cuo cui cuan cun"),
    ("s", "sa sai sao san sang song sou se sen seng si su suo sui suan sun"),
    ("zh", "zha zhai zhao zhan zhang zhong zhou zhe zhei zhen zheng zhi zhu zhua zhuo zhui zhuai zhuan zhun zhuang"),
    ("ch", "cha chai chao chan chang chong chou che chen cheng chi chu chua chuo chui chuai chuan chun chuang"),
    ("sh", "sha shai shao shan shang shou she shei shen sheng shi shu shua shuo shui shuai shuan shun shuang"),
    ("r", "rao ran rang rong rou re ren reng ri ru rua ruo rui ruan run"),
    ("g", "ga gai gao gan gang gong gou ge gei gen geng gu gua guo gui guai guan gun guang"),
    ("k", "ka kai kao kan kang kong kou ke kei ken keng ku kua kuo kui kuai kuan kun kuang"),
    ("h", "ha hai hao han hang hong hou he hei hen heng hu hua huo hui huai huan hun huang"),
    ("j", "ji jia jiao jie jiu jian jiang jin jing jiong ju jue juan jun"),
    ("q", "qi qia qiao qie qiu qian qiang qin qing qiong qu que quan qun"),
    ("x", "xi xia xiao xie xiu xian xiang xin xing xiong xu xue xuan xun"),
    ("w", "wa wai wan wang wo wei wen weng wu"),
    ("y", "ya yao yan yang yong you ye yi yin ying yu yue yuan yun"),
    ("", "a ai ao an ang o ou e ei en eng er"),
]
SYL2INI = {s: ini for ini, row in ROWS for s in row.split()}
SYLLABLES = list(SYL2INI)

MARKS = {"a": "āáǎà", "e": "ēéěè", "i": "īíǐì", "o": "ōóǒò", "u": "ūúǔù", "ü": "ǖǘǚǜ"}
UNMARK = {c: (base, i + 1) for base, s in MARKS.items() for i, c in enumerate(s)}
TONE_NAMES = {1: "rovný", 2: "stoupavý", 3: "klesavě stoupavý", 4: "klesavý"}


def with_tone(syl, tone):
    """sou + 2 -> sóu (značka na a/e, u 'ou' na o, jinak na poslední samohlásku)."""
    if not tone:
        return syl
    if "a" in syl:
        i = syl.index("a")
    elif "e" in syl:
        i = syl.index("e")
    elif "ou" in syl:
        i = syl.index("o")
    else:
        i = max(j for j, ch in enumerate(syl) if ch in "iouü")
    return syl[:i] + MARKS[syl[i]][tone - 1] + syl[i + 1:]


def parse_guess(raw):
    """'sou2', 'sóu', '2', 'lv4', 'lu:4' -> (slabika nebo None, tón nebo None)."""
    s = unicodedata.normalize("NFC", (raw or "").strip().lower())
    s = "".join(s.split()).replace("u:", "ü").replace("v", "ü")
    tone, out = None, []
    for ch in s:
        if ch in UNMARK:
            base, tone = UNMARK[ch]
            out.append(base)
        else:
            out.append(ch)
    syl = "".join(out)
    m = re.fullmatch(r"(.*?)([0-5])", syl)
    if m:
        syl, digit = m.group(1), int(m.group(2))
        if 1 <= digit <= 4:
            tone = digit
    syl = re.sub(r"^([jqxy])ü", r"\1u", syl)
    return (syl or None), tone


def parts(syl):
    ini = SYL2INI.get(syl, "")
    if not ini:
        return "bez počáteční souhlásky"
    rest = syl[len(ini):]
    note = " (u = ü)" if ini in ("j", "q", "x", "y") and rest.startswith("u") else ""
    return f"{ini} + {rest}{note}"


# ---------------------------------------------------------------------------
# JavaScript, který se vloží do stránky: najde přepínač tónů a buňky tabulky
# podle jejich textu, kreslí ovládací panel, kurzor a rozmazání.
# ---------------------------------------------------------------------------
INIT_JS = r"""
(() => {
  if (window.top !== window || window.__pt) return;
  if (!/^\/pinyin-chart/.test(location.pathname)) return;

  const VALID = new Set(__SYLLABLES__);
  const MARKS = {a:'āáǎà', e:'ēéěè', i:'īíǐì', o:'ōóǒò', u:'ūúǔù', 'ü':'ǖǘǚǜ'};
  const UNMARK = {};
  for (const [b, s] of Object.entries(MARKS)) [...s].forEach((c, i) => { UNMARK[c] = [b, i + 1]; });
  const LETTERS = new RegExp('^[a-zü' + Object.values(MARKS).join('') + ']+$');
  const TAB = ['ā', 'á', 'ǎ', 'à'];
  const norm = s => (s || '').normalize('NFC').replace(/\s+/g, ' ').trim().toLowerCase();

  // Zaznamená, že stránka spustila zvuk (pro kontrolu, že klik zafungoval).
  window.__ptLastPlay = 0;
  try {
    const play = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function () { window.__ptLastPlay = performance.now(); return play.apply(this, arguments); };
  } catch (e) {}
  try {
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function () { window.__ptLastPlay = performance.now(); return start.apply(this, arguments); };
  } catch (e) {}

  function parse(t) {
    if (!t || t.length > 8 || !LETTERS.test(t)) return null;
    let tone = 0, out = '';
    for (const ch of t) {
      const u = UNMARK[ch];
      if (u) { if (tone) return null; tone = u[1]; out += u[0]; } else out += ch;
    }
    return VALID.has(out) ? { syl: out, tone } : null;
  }
  const visible = el => el.getClientRects().length > 0;
  const innermost = (el, t) => { for (const c of el.children) if (norm(c.textContent) === t) return false; return true; };
  function textEl(re) {
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) if (re.test(n.nodeValue)) return n.parentElement;
    return null;
  }

  // Přepínač „A tap plays: all four ā á ǎ à“
  function collectTabs(scope) {
    const res = [null, null, null, null];
    for (const el of scope.querySelectorAll('*')) {
      if (el.childElementCount > 3 || el.closest('td,th,table')) continue;
      const t = norm(el.textContent);
      const i = TAB.indexOf(t);
      if (i < 0 || res[i] || !innermost(el, t) || !visible(el)) continue;
      res[i] = el;
    }
    return res;
  }
  function tabs() {
    const label = textEl(/tap plays/i);
    for (let a = label, i = 0; a && i < 6; a = a.parentElement, i++) {
      const r = collectTabs(a);
      if (r.every(Boolean)) return r;
    }
    return collectTabs(document.body);
  }

  // Detail pod tabulkou (sóu, Hear all four, ...) – tam neklikat.
  function detailRoot() {
    const el = textEl(/hear all four/i);
    if (!el) return null;
    let a = el;
    for (let i = 0; i < 8 && a.parentElement && a.parentElement !== document.body; i++) {
      a = a.parentElement;
      if (/try saying it|easy to mix up/i.test(a.textContent)) break;
    }
    return a.querySelectorAll('td').length > 40 ? el.parentElement : a;
  }

  // Buňky tabulky: syllable -> element. tone 0 = bez ohledu na tón.
  function cellMap(tone) {
    const tb = new Set(tabs().filter(Boolean));
    const panel = detailRoot();
    const all = new Map(), inTd = new Map();
    for (const el of document.body.querySelectorAll('*')) {
      if (el.childElementCount > 4 || /^(script|style|svg|input|textarea|select|option)$/i.test(el.tagName)) continue;
      const t = norm(el.textContent);
      const p = parse(t);
      if (!p || (tone && p.tone !== tone)) continue;
      if (tb.has(el) || (panel && panel.contains(el)) || el.closest('th,thead')) continue;
      if (!innermost(el, t) || !visible(el)) continue;
      if (!all.has(p.syl)) all.set(p.syl, el);
      if (el.closest('td') && !inTd.has(p.syl)) inTd.set(p.syl, el);
    }
    return inTd.size >= 100 ? inTd : all;
  }

  function tag(el, attr) {
    document.querySelectorAll('[' + attr + ']').forEach(e => e.removeAttribute(attr));
    if (el) el.setAttribute(attr, '1');
    return !!el;
  }
  const box = el => el.closest('td') || el;
  function overlapsPanel(r) {
    if (!ui) return false;
    const p = ui.box.getBoundingClientRect();
    return !(r.right < p.left || r.left > p.right || r.bottom < p.top || r.top > p.bottom);
  }
  function covered(el, r) {   // leží přes prvek něco jiného (cookie lišta, plovoucí hlavička…)?
    const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return !top || !(top === el || el.contains(top) || top.contains(el));
  }
  function ensureVisible(el) {
    const r = el.getBoundingClientRect();
    if (r.top < 70 || r.bottom > innerHeight - 20 || r.left < 0 || r.right > innerWidth || overlapsPanel(r) || covered(el, r))
      el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
  }
  // Počká, až stránka přestane měnit obsah (např. po přepnutí tónu překreslí tabulku).
  function settle(quiet, max) {
    return new Promise(res => {
      let timer;
      const done = () => { mo.disconnect(); clearTimeout(timer); clearTimeout(cap); res(true); };
      const mo = new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(done, quiet); });
      mo.observe(document.body, { subtree: true, childList: true, characterData: true });
      timer = setTimeout(done, quiet);
      const cap = setTimeout(done, max);
    });
  }

  // ---------- vzhled: panel, kurzor, rozmazání ----------
  let ui = null, cursor = null;
  const send = m => { m.t = Date.now(); if (window.ptSend) window.ptSend(m); };

  const PAGE_CSS = `
    #pt-veil { position: fixed; inset: 0; z-index: 2147483645; background: #f3efe8; pointer-events: none; display: none;
      align-items: center; justify-content: center; flex-direction: column; gap: 6px;
      font: 22px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #8a857c; }
    #pt-veil b { font-size: 64px; color: #1f5d6b; font-weight: 600; }
    html.pt-hidden #pt-veil { display: flex; }
    .pt-hit { outline: 3px solid #e8590c !important; outline-offset: 2px !important; border-radius: 4px; animation: pt-pulse .9s ease-out 2; }
    @keyframes pt-pulse { 0% { box-shadow: 0 0 0 0 rgba(232,89,12,.55); } 100% { box-shadow: 0 0 0 14px rgba(232,89,12,0); } }
    #pt-cursor { position: fixed; left: 50vw; top: 50vh; width: 26px; height: 32px; pointer-events: none; z-index: 2147483646;
      opacity: 0; transform-origin: 3px 2px; filter: drop-shadow(0 2px 3px rgba(0,0,0,.35));
      transition: left .22s ease, top .22s ease, opacity .2s; }
    #pt-cursor.on { opacity: 1; }
    #pt-cursor.tap { animation: pt-tap .35s ease-out; }
    @keyframes pt-tap { 0% { transform: scale(1); } 40% { transform: scale(.7); } 100% { transform: scale(1); } }
  `;
  const PANEL_CSS = `
    :host { all: initial; }
    .box { position: fixed; right: 16px; bottom: 16px; z-index: 2147483647; width: 300px; background: #fffdf9; color: #26292b;
      border: 1px solid #cfc6b6; border-radius: 12px; box-shadow: 0 10px 30px rgba(0,0,0,.18);
      font: 14px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; overflow: hidden; }
    .top { display: flex; align-items: center; gap: 4px; padding: 6px 8px 6px 14px; background: #e7e1d6; cursor: move; user-select: none; }
    .title { flex: 1; font-weight: 650; font-size: 13px; }
    .icon { border: 0; background: transparent; font: inherit; font-size: 17px; width: 28px; height: 26px; border-radius: 6px; cursor: pointer; color: #555; }
    .icon:hover { background: rgba(0,0,0,.08); }
    .body { padding: 12px 14px 12px; }
    .min .body { display: none; }
    .big { font-size: 42px; font-weight: 600; line-height: 1.1; color: #1f5d6b; }
    .big.q { color: #b9b2a5; }
    .sub { color: #6d6a64; font-size: 13px; min-height: 19px; }
    .verdict { font-size: 13px; margin-top: 6px; }
    .verdict:empty { display: none; }
    .ok { color: #2d7a4b; } .bad { color: #b0412b; } .muted { color: #8a857c; }
    input.guess { display: block; width: 100%; box-sizing: border-box; margin-top: 10px; padding: 8px 10px; border: 1px solid #cfc6b6;
      border-radius: 8px; font: inherit; font-size: 15px; background: #fff; color: inherit; outline: none; }
    input.guess:focus { border-color: #1f5d6b; box-shadow: 0 0 0 3px rgba(31,93,107,.15); }
    input.guess[readonly] { background: #f4f1eb; color: #6d6a64; }
    .btns { display: flex; gap: 8px; margin-top: 10px; }
    button.main { flex: 1; background: #1f5d6b; color: #fff; border: 0; border-radius: 8px; padding: 8px 12px; font: inherit; font-weight: 600; cursor: pointer; }
    button.main:hover { background: #184b57; }
    button.sec { background: #fff; border: 1px solid #cfc6b6; border-radius: 8px; padding: 8px 12px; font: inherit; cursor: pointer; color: inherit; }
    .hint { color: #8a857c; font-size: 12px; margin-top: 6px; }
    .opts { border-top: 1px solid #ebe5da; margin-top: 12px; padding-top: 10px; display: grid; gap: 8px; font-size: 13px; }
    label.chk { display: flex; gap: 7px; align-items: flex-start; cursor: pointer; }
    label.chk input { margin: 3px 0 0; accent-color: #1f5d6b; }
    .row { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
    .chip { border: 1px solid #cfc6b6; background: #fff; border-radius: 999px; padding: 1px 10px; font: inherit; cursor: pointer; color: #6d6a64; }
    .chip[aria-pressed="true"] { background: #1f5d6b; border-color: #1f5d6b; color: #fff; }
    .scorerow { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; color: #6d6a64; font-size: 12.5px; }
    .link { background: none; border: 0; padding: 0; color: #1f5d6b; text-decoration: underline; cursor: pointer; font: inherit; font-size: 12.5px; }
    .link[hidden] { display: none; }
    .cmp { margin-top: 4px; }
    .status { font-size: 12.5px; margin-top: 8px; color: #6d6a64; }
    .status:empty { display: none; }
    .status.err { color: #b0412b; }
  `;

  function setup() {
    if (ui || !document.body) return;
    const st = document.createElement('style');
    st.textContent = PAGE_CSS;
    (document.head || document.documentElement).appendChild(st);

    const veil = document.createElement('div');   // zakryje stránku v testovacím režimu (kliky propouští)
    veil.id = 'pt-veil';
    veil.innerHTML = '<b>?</b><span>Poslouchej… Enter = odhalit, mezerník = znovu</span>';
    document.documentElement.appendChild(veil);

    cursor = document.createElement('div');
    cursor.id = 'pt-cursor';
    cursor.innerHTML = '<svg width="26" height="32" viewBox="0 0 26 32"><path d="M3 2 L3 26 L9.5 20 L14 30 L18.5 28 L14 18.5 L23 18.5 Z" ' +
      'fill="#e8590c" stroke="#fff" stroke-width="2" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(cursor);

    const host = document.createElement('div');
    host.id = 'pt-host';
    document.documentElement.appendChild(host);
    const root = host.attachShadow({ mode: 'open' });
    root.innerHTML = `<style>${PANEL_CSS}</style>
      <div class="box">
        <div class="top"><span class="title">Pinyin trenažér</span>
          <button class="icon min" title="Sbalit / rozbalit">–</button>
          <button class="icon x" title="Ukončit trenažér">×</button></div>
        <div class="body">
          <div class="big q">–</div>
          <div class="sub"></div>
          <div class="verdict"></div>
          <button class="link cmp" hidden></button>
          <input class="guess" placeholder="napiš: sou2 · jen 2 · nebo nic" autocomplete="off" spellcheck="false">
          <div class="btns"><button class="main">Start</button><button class="sec again" title="Přehrát znovu (mezerník)">↻ Znovu</button></div>
          <div class="hint"></div>
          <div class="opts">
            <label class="chk"><input type="checkbox" class="test"><span>Test: skrýt odpověď, dokud nedám Enter</span></label>
            <div class="row"><span>Tóny:</span>
              <button class="chip" data-t="1">1 ā</button><button class="chip" data-t="2">2 á</button>
              <button class="chip" data-t="3">3 ǎ</button><button class="chip" data-t="4">4 à</button></div>
            <div class="scorerow"><span class="score"></span><button class="link reset">vynulovat</button></div>
          </div>
          <div class="status"></div>
        </div>
      </div>`;
    const $ = s => root.querySelector(s);
    ui = { host, root, box: $('.box'), big: $('.big'), sub: $('.sub'), verdict: $('.verdict'), cmp: $('.cmp'),
           input: $('.guess'), main: $('.main'), again: $('.again'), hint: $('.hint'), test: $('.test'),
           chips: [...root.querySelectorAll('.chip')], score: $('.score'), reset: $('.reset'), status: $('.status') };

    // Tlačítka neberou fokus z políčka pro tip.
    root.querySelectorAll('button').forEach(b => b.addEventListener('mousedown', e => e.preventDefault()));
    ui.main.addEventListener('click', () => send({ cmd: 'enter', guess: ui.input.value }));
    ui.again.addEventListener('click', () => send({ cmd: 'replay' }));
    ui.cmp.addEventListener('click', () => send({ cmd: 'compare' }));
    ui.reset.addEventListener('click', () => send({ cmd: 'reset' }));
    ui.test.addEventListener('change', () => send({ cmd: 'test', value: ui.test.checked }));
    ui.chips.forEach(c => c.addEventListener('click', () => send({ cmd: 'tone', tone: +c.dataset.t })));
    $('.min').addEventListener('click', () => ui.box.classList.toggle('min'));
    $('.x').addEventListener('click', () => send({ cmd: 'quit' }));

    // Panel jde přetáhnout za horní lištu.
    const top = $('.top');
    top.addEventListener('mousedown', e => {
      if (e.target.closest('button')) return;
      const r = ui.box.getBoundingClientRect(), dx = e.clientX - r.left, dy = e.clientY - r.top;
      const move = ev => {
        ui.box.style.left = Math.max(0, Math.min(innerWidth - r.width, ev.clientX - dx)) + 'px';
        ui.box.style.top = Math.max(0, Math.min(innerHeight - 40, ev.clientY - dy)) + 'px';
        ui.box.style.right = 'auto'; ui.box.style.bottom = 'auto';
      };
      const up = () => { removeEventListener('mousemove', move); removeEventListener('mouseup', up); };
      addEventListener('mousemove', move); addEventListener('mouseup', up);
      e.preventDefault();
    });
  }

  function onKey(e) {
    if (!ui) return;
    const path = e.composedPath();
    const inOurs = path.includes(ui.input);
    const t = path[0];
    if (!inOurs && t && t.nodeType === 1 && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    let cmd = null;
    if (e.key === 'Enter' || (e.key === 'ArrowRight' && (!inOurs || ui.input.readOnly))) cmd = 'enter';
    else if (e.key === ' ') cmd = 'replay';
    if (cmd) {
      e.preventDefault(); e.stopImmediatePropagation();
      if (!e.repeat) send({ cmd, guess: ui.input.value });
      return;
    }
    if (inOurs) e.stopImmediatePropagation();   // psaní do panelu neposílat stránce
  }
  const stopOurs = e => { if (ui && e.composedPath().includes(ui.input)) e.stopImmediatePropagation(); };
  addEventListener('keydown', onKey, true);
  addEventListener('keypress', stopOurs, true);
  addEventListener('keyup', stopOurs, true);

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup);
  else setup();

  window.__pt = {
    ready: () => !!ui,
    status() {
      const t = tabs();
      return { panel: !!ui, tabs: t.map(Boolean), cells: cellMap(0).size,
               perTone: [1, 2, 3, 4].map(x => cellMap(x).size), detail: !!detailRoot() };
    },
    tagTab(tone) { const t = tabs()[tone - 1]; if (t) ensureVisible(t); return tag(t, 'data-pt-tab'); },
    cells: tone => [...cellMap(tone).keys()],
    tagCell(syl, tone, attr) {
      const el = cellMap(tone).get(syl);
      if (el) ensureVisible(el);
      return tag(el, attr || 'data-pt-cell');
    },
    jsClick(sel) { const el = document.querySelector(sel); if (!el) return false; el.click(); return true; },
    tagged: attr => !!document.querySelector('[' + attr + ']'),
    settle: (quiet, max) => settle(quiet || 120, max || 800),
    hide(on) { document.documentElement.classList.toggle('pt-hidden', !!on); },
    highlight(on) {
      document.querySelectorAll('.pt-hit').forEach(e => e.classList.remove('pt-hit'));
      const el = on && document.querySelector('[data-pt-cell]');
      if (el) { const b = box(el); void b.offsetWidth; b.classList.add('pt-hit'); }
    },
    cursor(x, y) {   // hrot šipky míří na pravý dolní kraj buňky, aby text zůstal vidět
      if (!cursor) return;
      cursor.classList.add('on');
      cursor.style.left = (x - 3) + 'px'; cursor.style.top = (y - 2) + 'px';
    },
    tap() { if (!cursor) return; cursor.classList.remove('tap'); void cursor.offsetWidth; cursor.classList.add('tap'); },
    hideCursor() { if (cursor) cursor.classList.remove('on'); },
    focus() { if (ui && ui.input.style.display !== 'none' && !ui.input.readOnly) ui.input.focus({ preventScroll: true }); },
    render(s) {
      if (!ui) return;
      ui.big.textContent = s.big;
      ui.big.className = 'big' + (s.big === '?' || s.big === '–' ? ' q' : '');
      ui.sub.textContent = s.sub;
      ui.verdict.innerHTML = s.verdict || '';
      ui.cmp.hidden = !s.compare;
      if (s.compare) ui.cmp.textContent = '▶ porovnat s ' + s.compare;
      ui.input.style.display = s.showInput ? '' : 'none';
      ui.input.readOnly = !!s.readonly;
      if (s.clear) ui.input.value = '';
      ui.main.textContent = s.main;
      ui.hint.textContent = s.hint;
      ui.test.checked = !!s.test;
      ui.chips.forEach((c, i) => c.setAttribute('aria-pressed', String(s.tones.includes(i + 1))));
      ui.score.textContent = s.score;
      ui.reset.hidden = !s.showReset;
      ui.status.textContent = s.status || '';
      ui.status.className = 'status' + (s.err ? ' err' : '');
    },
  };
})();
""".replace("__SYLLABLES__", json.dumps(SYLLABLES, ensure_ascii=False))


def tip(b):
    """Bod, kam míří šipka: kousek vpravo dole od středu buňky."""
    return [b["x"] + b["width"] * 0.78, b["y"] + b["height"] * 0.72]


class Trainer:
    def __init__(self, page, tones, test):
        self.page = page
        self.tones = sorted(set(tones))
        self.test = test
        self.cur = None          # {"syl", "tone", "revealed", "guess"}
        self.round = 0
        self.score = dict(tn=0, tok=0, sn=0, sok=0, streak=0, best=0)
        self.verdict = ""
        self.compare = None      # (slabika, tón) pro tlačítko „porovnat“
        self.status, self.err = "", False
        self.busy_until = 0      # zprávy z doby, kdy skript klikal, se zahodí

    # ---- pomocné ----
    def js(self, expr, arg=None):
        return self.page.evaluate(expr, arg)

    def set_status(self, text, err=False):
        self.status, self.err = text, err
        if text:
            print(("  ! " if err else "  · ") + text)

    def click(self, selector, show):
        """Klikne skutečnou myší (Playwright); oranžový kurzor ukáže kam."""
        loc = self.page.locator(selector).first
        if show:
            try:
                b = loc.bounding_box(timeout=2000)
            except PWError:
                b = None
            if b:
                self.js("([x, y]) => __pt.cursor(x, y)", tip(b))
                self.page.wait_for_timeout(260)
        try:
            loc.click(timeout=1500)
        except PWError:
            # Něco přes buňku leží (cookie lišta apod.) – klikneme přímo v JS.
            self.js("s => __pt.jsClick(s)", selector)
        if show:
            self.js("() => __pt.tap()")

    def select_tone(self, tone, show):
        if not self.js("t => __pt.tagTab(t)", tone):
            raise RuntimeError("Nenašel jsem nahoře přepínač tónů (ā á ǎ à).")
        self.click("[data-pt-tab]", show)
        self.js("() => __pt.settle(120, 800)")
        try:
            self.page.wait_for_function("t => __pt.cells(t).length >= 100", arg=tone, timeout=3000, polling=60)
        except PWTimeout:
            pass
        cells = self.js("t => __pt.cells(t)", tone)
        if not cells:
            raise RuntimeError("Po přepnutí tónu jsem v tabulce nenašel žádné slabiky.")
        return cells

    def click_cell(self, syl, tone, show, attr="data-pt-cell"):
        for attempt in range(2):
            if not self.js("([s, t, a]) => __pt.tagCell(s, t, a)", [syl, tone, attr]):
                raise RuntimeError(f"Slabiku {with_tone(syl, tone)} jsem v tabulce nenašel.")
            t0 = self.js("() => performance.now()")
            self.click(f"[{attr}]", show)
            try:
                self.page.wait_for_function("t0 => window.__ptLastPlay > t0", arg=t0, timeout=1500, polling=50)
                return
            except PWTimeout:
                # Buňka mohla zmizet (stránka tabulku překreslila) – pak to zkusíme znovu.
                if self.js("a => __pt.tagged(a)", attr):
                    break
                self.js("() => __pt.settle(120, 800)")
        self.set_status("Kliknuto, ale stránka nespustila zvuk. Pokud nic neslyšíš, dej vědět.", err=True)

    # ---- akce ----
    def next(self):
        hidden = self.test
        self.set_status("")
        self.js("h => __pt.hide(h)", hidden)
        self.js("() => __pt.highlight(false)")
        if hidden:
            self.js("() => __pt.hideCursor()")
        tone = random.choice(self.tones)
        prev = self.cur["syl"] if self.cur else None
        self.round += 1
        self.cur = dict(syl=None, tone=tone, revealed=not hidden, guess=None)
        self.verdict, self.compare = "", None
        self.render(clear=True)
        cells = self.select_tone(tone, show=not hidden)
        syl = random.choice([s for s in cells if s != prev] or cells)
        self.cur["syl"] = syl
        self.click_cell(syl, tone, show=not hidden)
        if hidden:
            print(f"#{self.round:<3} ???   poslouchej… (tip napiš do panelu nebo sem, Enter = odhalit)")
        else:
            self.js("() => __pt.settle(120, 600)")
            self.show_answer_on_page()
            print(f"#{self.round:<3} {with_tone(syl, tone):<8} {tone}. tón")
        self.render()
        self.js("() => __pt.focus()")

    def reveal(self, guess):
        c = self.cur
        g_syl, g_tone = parse_guess(guess)
        sc = self.score
        tone_ok = syl_ok = None
        if g_tone:
            tone_ok = g_tone == c["tone"]
            sc["tn"] += 1
            sc["tok"] += tone_ok
        if g_syl:
            syl_ok = g_syl == c["syl"]
            sc["sn"] += 1
            sc["sok"] += syl_ok
        if g_tone or g_syl:
            if tone_ok is not False and syl_ok is not False:
                sc["streak"] += 1
                sc["best"] = max(sc["best"], sc["streak"])
            else:
                sc["streak"] = 0

        lines = []
        if not (g_tone or g_syl):
            lines.append('<span class="muted">Bez tipu, jen odhalení.</span>')
        if g_tone:
            lines.append('<span class="ok">✓ Tón správně</span>' if tone_ok else
                         f'<span class="bad">✗ Tón: tipoval jsi {g_tone}., byl to {c["tone"]}.</span>')
        if g_syl:
            if syl_ok:
                lines.append('<span class="ok">✓ Slabika správně</span>')
            else:
                exists = "" if g_syl in SYL2INI else " (taková slabika není)"
                lines.append(f'<span class="bad">✗ Slabika: napsal jsi <b>{html.escape(g_syl)}</b>{exists}</span>')
                if g_syl in SYL2INI:
                    self.compare = (g_syl, g_tone or c["tone"])
        self.verdict = "<br>".join(lines)

        c["revealed"] = True
        self.js("() => __pt.hide(false)")
        self.show_answer_on_page()
        res = []
        if tone_ok is not None:
            res.append("tón " + ("✓" if tone_ok else f"✗ (tvůj {g_tone})"))
        if syl_ok is not None:
            res.append("slabika " + ("✓" if syl_ok else f"✗ (tvoje {g_syl})"))
        print(f"     → {with_tone(c['syl'], c['tone']):<8} {c['tone']}. tón   " + "   ".join(res))
        self.render()

    def show_answer_on_page(self):
        c = self.cur
        if self.js("([s, t]) => __pt.tagCell(s, t, 'data-pt-cell')", [c["syl"], c["tone"]]):
            self.js("() => __pt.highlight(true)")
            try:
                b = self.page.locator("[data-pt-cell]").first.bounding_box(timeout=1500)
                if b:
                    self.js("([x, y]) => __pt.cursor(x, y)", tip(b))
            except PWError:
                pass

    def replay(self):
        c = self.cur
        if not c or not c["syl"]:
            return
        show = c["revealed"]
        self.select_tone(c["tone"], show)
        self.click_cell(c["syl"], c["tone"], show)
        if show:
            self.js("() => __pt.settle(120, 600)")
            self.show_answer_on_page()
        self.js("() => __pt.focus()")

    def play_compare(self):
        if not self.compare or not self.cur or not self.cur["revealed"]:
            return
        syl, tone = self.compare
        self.select_tone(tone, True)
        self.click_cell(syl, tone, True, attr="data-pt-cmp")
        self.js("() => __pt.settle(120, 600)")
        self.show_answer_on_page()   # rámeček zůstane na správné odpovědi

    def primary(self, guess=""):
        if not self.cur or not self.cur["syl"]:
            self.next()
        elif not self.cur["revealed"]:
            self.reveal(guess)
        else:
            self.next()

    # ---- panel ----
    def render(self, clear=False):
        c = self.cur
        if not c:
            big, sub = "–", "Stiskni Enter (nebo Start) a jedeme."
            main, hint = "Start", "⏎ start"
        elif c["revealed"] and c["syl"]:
            big = with_tone(c["syl"], c["tone"])
            sub = f"{c['tone']}. tón ({TONE_NAMES[c['tone']]}) · {parts(c['syl'])}"
            main, hint = "Další", "⏎ nebo → další · mezerník = znovu"
        elif c["revealed"]:
            big, sub = "…", "vybírám slabiku"
            main, hint = "Další", ""
        else:
            big, sub = "?", "Poslouchej…"
            main, hint = "Odhalit", "⏎ vyhodnotit · mezerník = znovu"
        sc = self.score
        if self.test or sc["tn"] or sc["sn"]:
            score = (f"Kolo {self.round} · tóny {sc['tok']}/{sc['tn']} · slabiky {sc['sok']}/{sc['sn']}"
                     f" · série {sc['streak']}")
        else:
            score = f"Kolo {self.round}"
        state = dict(
            big=big, sub=sub, verdict=self.verdict, main=main, hint=hint,
            compare=with_tone(*self.compare) if self.compare else None,
            showInput=self.test, readonly=bool(c and c["revealed"]), clear=clear,
            test=self.test, tones=self.tones, score=score,
            showReset=bool(sc["tn"] or sc["sn"]), status=self.status, err=self.err,
        )
        self.js("s => __pt.render(s)", state)

    def handle(self, kind, msg):
        """Zpracuje jednu zprávu z panelu ('ui') nebo z terminálu ('cli'). Vrátí 'quit' pro konec."""
        if kind == "load":
            self.render()
            return None
        if kind == "cli":
            line = msg.strip()
            if line.lower() in ("q", "quit", "konec", "exit"):
                return "quit"
            msg = {"cmd": "replay"} if line.lower() == "r" else {"cmd": "enter", "guess": line}
        elif msg.get("t", 0) < self.busy_until and msg.get("cmd") in ("enter", "replay", "compare"):
            return None  # zmáčknuto, zatímco se klikalo – ignorovat
        cmd = msg.get("cmd")
        try:
            if cmd == "quit":
                return "quit"
            if cmd == "enter":
                self.primary(msg.get("guess", ""))
            elif cmd == "replay":
                self.replay()
            elif cmd == "compare":
                self.play_compare()
            elif cmd == "test":
                self.test = bool(msg.get("value"))
                if not self.test and self.cur and self.cur["syl"] and not self.cur["revealed"]:
                    self.cur["revealed"] = True
                    self.js("() => __pt.hide(false)")
                    self.show_answer_on_page()
                self.render()
                self.js("() => __pt.focus()")
            elif cmd == "tone":
                t = msg.get("tone")
                if t in self.tones and len(self.tones) > 1:
                    self.tones.remove(t)
                elif t in (1, 2, 3, 4) and t not in self.tones:
                    self.tones = sorted(self.tones + [t])
                self.render()
            elif cmd == "reset":
                self.score = dict(tn=0, tok=0, sn=0, sok=0, streak=0, best=0)
                self.render()
        except PWError as e:
            if self.page.is_closed():
                return "quit"
            self.set_status("Chyba při ovládání stránky: " + str(e).splitlines()[0], err=True)
            self.safe_render()
        except RuntimeError as e:
            self.set_status(str(e), err=True)
            self.js("() => __pt.hide(false)")
            self.safe_render()
        self.busy_until = time.time() * 1000
        return None

    def safe_render(self):
        try:
            self.render()
        except PWError:
            pass


def launch(p, headless=False):
    args = ["--autoplay-policy=no-user-gesture-required", "--start-maximized"]
    for channel in ("chrome", "msedge", None):
        try:
            if channel:
                return p.chromium.launch(headless=headless, channel=channel, args=args)
            return p.chromium.launch(headless=headless, args=args)
        except PWError:
            continue
    sys.exit("Nenašel jsem Chrome ani Edge. Spusť jednou:  python -m playwright install chromium")


def open_trainer(p, url, tones, test, headless=False):
    q = queue.Queue()
    browser = launch(p, headless)
    ctx = browser.new_context(no_viewport=not headless)
    page = ctx.new_page()
    page.expose_binding("ptSend", lambda source, msg: q.put(("ui", msg)))
    page.add_init_script(INIT_JS)
    page.on("load", lambda _: q.put(("load", None)))
    print(f"Otevírám {url} …")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_function(
            "() => window.__pt && __pt.ready() && __pt.status().tabs.every(Boolean) && __pt.status().cells >= 100",
            timeout=25000, polling=500)
    except PWTimeout:
        st = page.evaluate("() => window.__pt ? __pt.status() : null")
        print("! Tabulku na stránce se nepodařilo spolehlivě najít. Diagnostika:", json.dumps(st))
    tr = Trainer(page, tones, test)
    tr.render()
    return browser, page, tr, q


def loop(page, tr, q, until=None):
    while until is None or time.time() < until:
        try:
            page.wait_for_timeout(50)
        except PWError:
            return "closed"
        if page.is_closed():
            return "closed"
        while True:
            try:
                kind, msg = q.get_nowait()
            except queue.Empty:
                break
            if tr.handle(kind, msg) == "quit":
                return "quit"
    return None


def stdin_reader(q):
    try:
        for line in sys.stdin:
            q.put(("cli", line))
    except Exception:
        pass


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Náhodně kliká do pinyinové tabulky na studycli.org.")
    ap.add_argument("--test", action="store_true", help="skrýt odpověď, dokud nedáš Enter")
    ap.add_argument("--tones", type=int, nargs="+", choices=[1, 2, 3, 4], default=[1, 2, 3, 4],
                    help="které tóny procvičovat, např. --tones 2 3")
    ap.add_argument("--url", default=URL, help=argparse.SUPPRESS)
    args = ap.parse_args()

    with sync_playwright() as p:
        browser, page, tr, q = open_trainer(p, args.url, args.tones, args.test)
        print("Hotovo. V okně prohlížeče: Enter = další, mezerník = znovu.")
        print("Tady v terminálu: Enter = další, r = znovu, q = konec, nebo napiš tip (sou2).")
        threading.Thread(target=stdin_reader, args=(q,), daemon=True).start()
        try:
            loop(page, tr, q)
        except KeyboardInterrupt:
            pass
        sc = tr.score
        if sc["tn"] or sc["sn"]:
            print(f"\nSkóre: tóny {sc['tok']}/{sc['tn']}, slabiky {sc['sok']}/{sc['sn']}, nejlepší série {sc['best']}.")
        try:
            browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()

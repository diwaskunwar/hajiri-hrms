/*
 * Screen translator: shows the app in Nepali (or with the company's own words) without changing any page.
 *
 * Pages are written in English. When a person picks Nepali, or HR has changed the wording of a label, this swaps the
 * visible text of the page in place: text nodes and the placeholder, title and aria-label attributes. It never touches
 * what people type (inputs, text areas, editable areas), code, or anything marked translate="no" / .hj-no-translate.
 *
 * Why it is fast and safe with React:
 * - One MutationObserver on <body> (so dialogs and menus rendered outside the app root are covered). Its callback runs
 *   before the browser paints, so English never flashes.
 * - Lookups are Map hits on the trimmed text; nothing is re-rendered.
 * - React updates a text node by setting its value; that shows up as a new source text and is translated again. Our
 *   own writes are remembered per node, so they are not mistaken for new text (no loops).
 * - With English, no wording changes and Latin numerals, nothing is observed at all (zero cost).
 */

const ATTRS = ['placeholder', 'title', 'aria-label'];
const SKIP = 'textarea,input,code,pre,script,style,noscript,[contenteditable="true"],[contenteditable=""],[translate="no"],.hj-no-translate';
const DIGITS = '०१२३४५६७८९';
const TAIL = /^(.*?)(\s*[:*…?.!]+)$/s;

let config = { lang: 'en', numerals: 'latin', dict: null, wording: {} };
let observer = null;
const mine = new WeakMap(); // text node -> the value we wrote
const source = new WeakMap(); // text node -> the English text it came with
const attrMine = new WeakMap(); // element -> {attr: value we wrote}
const attrSource = new WeakMap(); // element -> {attr: English value}

function toDevanagari(s) {
  return s.replace(/[0-9]/g, (d) => DIGITS[d]);
}

function lookup(core) {
  const own = config.wording[core];
  if (own) return own;
  if (config.lang === 'ne' && config.dict) {
    const hit = config.dict.get(core);
    if (hit) return hit;
    // "Name:" or "Reason *" or "Loading…": translate the words and keep the mark.
    const m = TAIL.exec(core);
    if (m) {
      const w = config.wording[m[1]] || config.dict.get(m[1]);
      if (w) return w + m[2];
    }
  }
  return null;
}

/** One piece of English text as it should be shown now. */
export function tr(text) {
  if (text == null || typeof text !== 'string') return text;
  if (!active()) return text;
  const lead = text.match(/^\s*/)[0];
  const trail = text.match(/\s*$/)[0];
  const core = text.slice(lead.length, text.length - trail.length).replace(/\s+/g, ' ');
  if (!core) return text;
  let out = lookup(core) ?? core;
  if (config.numerals === 'devanagari') out = toDevanagari(out);
  return out === core ? text : lead + out + trail;
}

function active() {
  return config.lang !== 'en' || config.numerals !== 'latin' || Object.keys(config.wording).length > 0;
}

function skipped(el) {
  return !el || !!el.closest(SKIP);
}

function doText(node) {
  const cur = node.nodeValue;
  if (!cur || mine.get(node) === cur) return;
  if (!/\S/.test(cur)) return;
  if (skipped(node.parentElement)) return;
  source.set(node, cur);
  const out = tr(cur);
  if (out !== cur) {
    mine.set(node, out);
    node.nodeValue = out;
  } else {
    mine.delete(node);
  }
}

function doAttrs(el) {
  // Placeholders of inputs are translated; only explicitly excluded areas are left alone.
  if (el.closest('[translate="no"],.hj-no-translate,code,pre')) return;
  let written = attrMine.get(el);
  let src = attrSource.get(el);
  for (const a of ATTRS) {
    const cur = el.getAttribute(a);
    if (!cur || (written && written[a] === cur)) continue;
    if (!src) attrSource.set(el, (src = {}));
    src[a] = cur;
    const out = tr(cur);
    if (out !== cur) {
      if (!written) attrMine.set(el, (written = {}));
      written[a] = out;
      el.setAttribute(a, out);
    }
  }
}

function walk(root) {
  if (root.nodeType === Node.TEXT_NODE) {
    doText(root);
    return;
  }
  if (root.nodeType !== Node.ELEMENT_NODE) return;
  if (root.matches?.(SKIP) && !root.matches('input,textarea')) return;
  const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = tw.nextNode(); n; n = tw.nextNode()) doText(n);
  if (root.hasAttribute?.('placeholder') || root.hasAttribute?.('title') || root.hasAttribute?.('aria-label')) doAttrs(root);
  for (const el of root.querySelectorAll('[placeholder],[title],[aria-label]')) doAttrs(el);
}

function onMutations(list) {
  for (const m of list) {
    if (m.type === 'characterData') doText(m.target);
    else if (m.type === 'attributes') doAttrs(m.target);
    else for (const n of m.addedNodes) walk(n);
  }
}

/** Put every node we changed back to its English text (switching back to English). */
function restore() {
  const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = tw.nextNode(); n; n = tw.nextNode()) {
    const w = mine.get(n);
    if (w !== undefined && n.nodeValue === w && source.has(n)) n.nodeValue = source.get(n);
    mine.delete(n);
  }
  for (const el of document.body.querySelectorAll('[placeholder],[title],[aria-label]')) {
    const w = attrMine.get(el);
    const s = attrSource.get(el);
    if (!w || !s) continue;
    for (const a of ATTRS) if (w[a] !== undefined && el.getAttribute(a) === w[a] && s[a] !== undefined) el.setAttribute(a, s[a]);
    attrMine.delete(el);
  }
}

/**
 * Apply a language. dict: Map of English -> Nepali (null for English); wording: the company's own words for this
 * language ({text on screen: show instead}).
 */
export function configureTranslator({ lang = 'en', numerals = 'latin', dict = null, wording = {} }) {
  const hasDom = typeof document !== 'undefined';
  if (hasDom && active()) restore();
  config = { lang, numerals, dict, wording: wording || {} };
  if (!hasDom) return;
  document.documentElement.lang = lang === 'ne' ? 'ne' : 'en';
  if (!active()) {
    observer?.disconnect();
    observer = null;
    return;
  }
  if (!observer) {
    observer = new MutationObserver(onMutations);
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ATTRS,
    });
  }
  walk(document.body);
}

export function translatorState() {
  return { ...config, dict: undefined };
}

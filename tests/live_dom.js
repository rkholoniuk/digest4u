// Runs web/live.js against a page built by build_site, for tests/test_live_js.py.
//
// stdin: {"script": path, "page": tree, "now": ISO time, "storage": {...} | null}
// The tree is the page parsed by Python's html.parser: {"tag", "attrs", "children"},
// text nodes as strings. storage null means localStorage throws, as when it is blocked.
// stdout: what the script left on the page, and localStorage afterwards.
//
// The DOM is the small part live.js uses: tag, class, [attr] and descendant selectors
// with commas, attributes, classList, textContent, hidden, createElement, insertBefore
// and prepend.
"use strict";
const fs = require("fs");
const vm = require("vm");

const input = JSON.parse(fs.readFileSync(0, "utf8"));

class Text {
  constructor(text) { this.text = text; this.parent = null; }
  get textContent() { return this.text; }
}

class Element {
  constructor(tag, attrs) {
    this.tag = tag;
    this.attrs = Object.assign({}, attrs);
    this.children = [];
    this.parent = null;
    const el = this;
    this.classList = {
      contains(name) { return el.classes().includes(name); },
      toggle(name, force) {
        const has = el.classes().includes(name);
        const want = force === undefined ? !has : Boolean(force);
        const rest = el.classes().filter(function (c) { return c !== name; });
        el.attrs.class = (want ? rest.concat([name]) : rest).join(" ");
        return want;
      },
    };
  }
  classes() { return (this.attrs.class || "").split(/\s+/).filter(Boolean); }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  removeAttribute(name) { delete this.attrs[name]; }
  set className(value) { this.attrs.class = value; }
  get className() { return this.attrs.class || ""; }
  set hidden(value) { if (value) this.attrs.hidden = ""; else delete this.attrs.hidden; }
  get hidden() { return "hidden" in this.attrs; }
  get textContent() { return this.children.map(function (c) { return c.textContent; }).join(""); }
  set textContent(value) { this.children = []; this.append(new Text(String(value))); }
  get firstChild() { return this.children[0] || null; }
  append(node) { node.parent = this; this.children.push(node); }
  prepend(node) { node.parent = this; this.children.unshift(node); }
  insertBefore(node, ref) {
    const i = ref ? this.children.indexOf(ref) : -1;
    node.parent = this;
    if (i < 0) this.children.push(node); else this.children.splice(i, 0, node);
  }
  descendants() {
    const out = [];
    (function walk(el) {
      el.children.forEach(function (c) { if (c instanceof Element) { out.push(c); walk(c); } });
    })(this);
    return out;
  }
  // Like a browser's NodeList: forEach, length and item, but no filter or map, so a
  // live.js change that relies on Array methods fails here as it would in a browser.
  querySelectorAll(selectors) { return nodeList(this.all(selectors)); }
  all(selectors) {
    const groups = selectors.split(",").map(function (s) { return s.trim().split(/\s+/).map(parseCompound); });
    const root = this;
    return this.descendants().filter(function (el) {
      return groups.some(function (parts) { return matchesChain(el, parts, root); });
    });
  }
  querySelector(selectors) { return this.all(selectors)[0] || null; }
}

function nodeList(items) {
  return Object.freeze({
    length: items.length,
    item(i) { return items[i] || null; },
    forEach(fn, self) { items.forEach(fn, self); },
  });
}

function parseCompound(text) {
  const m = /^([a-z0-9]*)((?:\.[\w-]+)*)((?:\[[\w-]+\])*)$/i.exec(text);
  if (!m) throw new Error("selector not supported by tests/live_dom.js: " + text);
  return {
    tag: m[1].toLowerCase(),
    classes: m[2].split(".").filter(Boolean),
    attrs: (m[3].match(/[\w-]+/g) || []),
  };
}

function matches(el, part) {
  return (!part.tag || el.tag === part.tag)
    && part.classes.every(function (c) { return el.classList.contains(c); })
    && part.attrs.every(function (a) { return a in el.attrs; });
}

// The last part matches el; the earlier ones match ancestors in order, inside root.
function matchesChain(el, parts, root) {
  if (!matches(el, parts[parts.length - 1])) return false;
  let i = parts.length - 2;
  for (let node = el.parent; i >= 0 && node && node !== root; node = node.parent) {
    if (matches(node, parts[i])) i--;
  }
  return i < 0;
}

function build(node) {
  if (typeof node === "string") return new Text(node);
  const el = new Element(node.tag, node.attrs);
  node.children.forEach(function (c) { el.append(build(c)); });
  return el;
}

const document = build(input.page);
document.createElement = function (tag) { return new Element(tag, {}); };

const blocked = input.storage === null;
const store = Object.assign({}, input.storage || {});
const localStorage = {
  getItem(key) { if (blocked) throw new Error("blocked"); return key in store ? store[key] : null; },
  setItem(key, value) { if (blocked) throw new Error("blocked"); store[key] = String(value); },
};

const fixed = Date.parse(input.now);
class FixedDate extends Date {
  constructor(...args) { if (args.length) super(...args); else super(fixed); }
  static now() { return fixed; }
}

vm.runInNewContext(fs.readFileSync(input.script, "utf8"),
  { document: document, localStorage: localStorage, Date: FixedDate });

function text(el) { return el ? el.textContent.replace(/\s+/g, " ").trim() : null; }
const status = document.querySelector("[data-new-status]");
const updated = document.querySelector("[data-updated]");
const dayCount = document.querySelector("[data-day-count]");
const today = document.querySelector(".week li[data-day]")
  && document.all(".week li[data-day]").filter(function (li) { return li.classList.contains("today"); });
process.stdout.write(JSON.stringify({
  status: text(status),
  new: document.all("[data-seen]")
    .filter(function (el) { return el.querySelector(".new-tag"); })
    .map(function (el) { return el.getAttribute("data-seen"); }),
  // What a screen reader hears for each marked story's title.
  new_titles: document.all("[data-seen]")
    .filter(function (el) { return el.querySelector(".new-tag"); })
    .map(function (el) { return text(el.querySelector("h2, h3, p")); }),
  updated: text(updated),
  updated_class: updated ? updated.className : null,
  today: today ? today.map(function (li) { return li.getAttribute("data-day"); }) : [],
  day_count: dayCount ? (dayCount.hidden ? "hidden" : text(dayCount)) : null,
  day_labels: document.all(".day h2 time[datetime]").map(text),
  storage: blocked ? null : store,
}));

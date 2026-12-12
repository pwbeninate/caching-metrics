// A minimal DOM, just enough to run the dashboard's view and chart code under Node and inspect
// the result. It is not a browser: nothing here checks layout, CSS or events firing.
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

class FakeNode {
  constructor() { this.childNodes = []; this.parentNode = null; }
  append(...items) {
    for (const x of items) {
      const n = typeof x === "string" ? new FakeText(x) : x;
      n.parentNode = this;
      this.childNodes.push(n);
    }
  }
  replaceChildren(...items) { this.childNodes = []; this.append(...items); }
  remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); }
}
class FakeText extends FakeNode {
  constructor(data) { super(); this.data = String(data); }
  get textContent() { return this.data; }
}
class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.tag = tag;
    this.attrs = {};
    this.styleProps = {};
    this.style = { setProperty: (k, v) => { this.styleProps[k] = v; } };
    this.listeners = {};
    this.clientWidth = 800;
    this.offsetWidth = 160;
    this.offsetHeight = 60;
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  get hidden() { return "hidden" in this.attrs; }
  set hidden(v) { if (v) this.attrs.hidden = ""; else delete this.attrs.hidden; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.childNodes = [new FakeText(v)]; }
  getBoundingClientRect() { return { left: 0, top: 0, width: this.clientWidth, height: 220 }; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => {
      for (const c of n.childNodes) {
        if (!(c instanceof FakeElement)) continue;
        const cls = (c.attrs.class || "").split(/\s+/);
        if (c.tag === sel || (sel.startsWith(".") && cls.includes(sel.slice(1)))) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  toString() {
    const attrs = { ...this.attrs };
    const style = Object.entries(this.styleProps).map(([k, v]) => `${k}:${v}`).join(";");
    if (style) attrs.style = style;
    const a = Object.entries(attrs).map(([k, v]) => ` ${k}="${esc(v)}"`).join("");
    return `<${this.tag}${a}>${this.childNodes.map((c) => (c instanceof FakeText ? esc(c.data) : c.toString())).join("")}</${this.tag}>`;
  }
}

export function installFakeDom() {
  const body = new FakeElement("body");
  globalThis.Node = FakeNode;
  globalThis.document = {
    body,
    createElement: (t) => new FakeElement(t),
    createElementNS: (_ns, t) => new FakeElement(t),
    createTextNode: (s) => new FakeText(s),
    getElementById: () => null,
  };
  globalThis.window = { innerWidth: 1280, innerHeight: 900 };
  return { body };
}
export { FakeElement };

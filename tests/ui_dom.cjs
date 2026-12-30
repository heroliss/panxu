// Minimal isolated DOM shared by the advisor and cleanup page tests.
'use strict';
module.exports = function dom() {
  class Node {
    constructor(tag, text = '') {
      this.tag = tag;
      this.textContent = text;
      this.value = '';
      this.style = {};
      this.isConnected = true;
      this.className = '';
      this.children = [];
      this.attrs = {};
      this.dataset = {};
      this.listeners = {};
      this.classList = {
        toggle: (name, on) => on ? this.classList.add(name) : this.classList.remove(name),
        contains: name => this.className.split(' ').includes(name),
        add: name => { this.className += ' ' + name; },
        remove: name => { this.className = this.className.split(' ').filter(v => v !== name).join(' '); },
      };
    }
    get firstChild() { return this.children[0]; }
    get lastChild() { return this.children.at(-1); }
    prepend(...children) { this.children.unshift(...children); }
    appendChild(child) { this.children.push(child); return child; }
    append(...children) { for (const child of children) this.appendChild(child instanceof Node ? child : document.createTextNode(child)); }
    removeChild(child) { this.children.splice(this.children.indexOf(child), 1); }
    setAttribute(key, value) { this.attrs[key] = value; if (key === 'value' && this.tag === 'button') this.value = value; }
    getAttribute(key) { return this.attrs[key] ?? null; }
    removeAttribute(key) { delete this.attrs[key]; }
    querySelector(selector) { return this.flat().find(n => n.classList.contains(selector.slice(1))) || null; }
    scrollIntoView() {}
    addEventListener(type, fn) { this.listeners[type] = fn; }
    focus() { document.activeElement = this; }
    setSelectionRange(start, end) { this.selection = [start, end]; }
    click() { if (!this.disabled) this.listeners.click(); }
    flat() { return [this, ...this.children.flatMap(c => c.flat())]; }
  }
  const document = { body: new Node('body'), createElement: tag => new Node(tag),
    createTextNode: text => new Node('#text', text), querySelector: () => null, addEventListener() {} };
  return { Node, document };
};

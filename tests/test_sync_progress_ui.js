const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.attrs = {}; }
  setAttribute(k,v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  append(...items) { this.children.push(...items); }
  prepend(item) { this.children.unshift(item); }
  replaceChildren(...items) { this.children = items; }
}
const host = new Element('main');
const context = { window: {}, document: { getElementById: () => host, createElement: tag => new Element(tag) } };
vm.runInNewContext(fs.readFileSync('ui/sync-progress.js', 'utf8'), context);
const render = context.window.LatchSync.render;
render({}); assert.equal(host.children.length, 0);
render({sync:{phase:'running',completed:0,total:null,current:'Finding repositories'}});
const panel = host.children[0];
const [heading, meter, current, details] = panel.children;
assert.match(heading.textContent, /discovering/);
assert.equal(meter.hidden, false);
render({sync:{phase:'running',completed:1,total:2,current:'repo-b',rows:[{status:'OK',repo:'repo-a',branch:'main',result:'up to date'}]}});
assert.equal(host.children.length, 1);
assert.equal(meter.value, 1); assert.equal(meter.max, 2);
assert.equal(current.textContent, 'repo-b');
assert.equal(details.children[1].children.length, 1);
render({sync:{phase:'failed',completed:2,total:2,summary:'1 failed',error:'offline',rows:[{status:'FAILED',repo:'<script>',branch:'main',result:'offline'}]}});
assert.equal(heading.textContent, '1 failed');
assert.equal(meter.hidden, true); assert.equal(current.textContent, 'offline');
assert.match(details.children[1].children[0].textContent, /<script>/);
render({sync:{phase:'complete',completed:0,total:0,summary:'No repositories found',rows:[]}});
assert.equal(details.hidden, true); assert.equal(heading.textContent, 'No repositories found');
console.log('Sync panel: discovery, progress, failure, safe text and empty completion passed');

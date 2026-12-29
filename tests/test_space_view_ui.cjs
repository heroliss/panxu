// A rescan started on 文件类型 must load the new breakdown without a second click.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { Node, document } = require('./ui_dom.cjs')();
const ctx = vm.createContext({ window: { addEventListener() {} }, document, Node, clearTimeout, setTimeout });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), ctx, { filename: name });
load('ui.js');
const PX = ctx.PX = ctx.window.PX;
const errors = [];
let pass = 0, typeReads = 0, delayed, startError, typeError;
Object.assign(PX, {
  go() {}, workBlocked: () => false, fail: e => errors.push(e),
  api: {
    run: async (method, { root }) => {
      assert.equal(method, 'space_scan');
      if (startError) throw startError;
      return { scanned_at: ++pass, root: { id: 0, path: root }, stats: {} };
    },
    call: async name => {
      if (name === 'space_node') return { node: { id: 0 } };
      if (name === 'space_treemap') return { size: 99 };
      assert.equal(name, 'space_types');
      typeReads++;
      if (typeError) throw typeError;
      if (delayed) return new Promise(resolve => { delayed = resolve; });
      return [{ count: pass }];
    },
  },
});
load('page-space.js');
const { state, start } = PX.space;
module.exports = (async () => {
  await start('C:\\');
  assert.equal(typeReads, 0);
  state.view = 'types';
  await start('D:\\');
  assert.equal(state.types[0].count, 2);
  assert.equal(state.view, 'types');
  assert.equal(typeReads, 1);
  startError = { cancelled: true };
  await start('E:\\');
  assert.equal(state.target, 'D:\\');
  assert.equal(state.types[0].count, 2);
  assert.equal(state.status, 'done');
  assert.equal(errors.length, 0);
  startError = new Error('missing drive');
  await start('X:\\');
  assert.equal(state.types[0].count, 2);
  assert.equal(state.target, 'D:\\');
  assert.deepEqual(errors, [startError]);
  startError = null;
  typeError = new Error('unavailable');
  await start('E:\\');
  assert.equal(state.typesFailed, true);
  assert.equal(state.types, null);
  assert.equal(errors[1], typeError);
  typeError = null;
  delayed = true;
  const earlier = start('C:\\');
  await new Promise(resolve => setImmediate(resolve));
  const finish = delayed;
  delayed = false;
  assert.equal(typeof finish, 'function');
  await start('D:\\');
  assert.equal(state.types[0].count, 5);
  assert.equal(state.typesFailed, false);
  finish([{ count: 4 }]);
  await earlier;
  assert.equal(state.types[0].count, 5);
  assert.equal(state.target, 'D:\\');
})();

// Model just the DOM used by the advisor. Setting a textarea's value attribute
// deliberately does not update its live value, as in WebView2.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const { Node, document } = require('./ui_dom.cjs')();
const context = vm.createContext({ window: {}, document, Node });
const load = name => vm.runInContext(fs.readFileSync(require.resolve('../web/' + name), 'utf8'), context);
load('ui.js');
const PX = context.PX = context.window.PX;
const asks = [];
const toasts = [];
let signature = 'one';
Object.assign(PX, {
  state: { init: { settings: { ai: { base_url: 'https://example.invalid', model: 'demo', send_file_content: true } },
    presets: [], rules: [], sandbox: true } },
  checkupAIReady: () => true, aiStatus: { signature: () => signature },
  connections: { manual() {} }, icon: () => new Node('svg'), progressBar: () => new Node('progress'),
  toast: message => toasts.push(message),
  api: { run: (method, payload) => new Promise((resolve, reject) => {
    assert.equal(method, 'ai_ask');
    asks.push({ data: structuredClone(payload), resolve, reject });
  }) },
});
load('advisor.js');
const pick = (cls, i = 0) => document.body.flat().filter(el => el.classList.contains(cls))[i];
const editor = () => pick('ask-line').children[0];
const submit = () => pick('ask-line').children[1];
const enter = (props = {}) => editor().listeners.keydown({ key: 'Enter', preventDefault() {}, ...props });
function type(text) { editor().value = text; editor().listeners.input({ target: editor() }); }
const flush = () => new Promise(resolve => setImmediate(resolve));

module.exports = (async () => {
  const rule = { type: 'rule', id: 'component_store' };
  const first = '这项清理删的是什么？', second = '清理后会有什么影响？';
  PX.ask(rule, '组件存储清理（WinSxS）');
  assert.equal(submit().disabled, true);
  for (const [idx, question] of [[0, first], [1, second], [0, first]]) {
    pick('chip', idx).click();
    assert.equal(editor().value, question);
    assert.equal(document.activeElement, editor());
    assert.deepEqual(editor().selection, [question.length, question.length]);
    assert.equal(pick('chip', idx).attrs['aria-pressed'], 'true');
    assert.equal(pick('chip', 1 - idx).attrs['aria-pressed'], 'false');
    assert.equal(submit().disabled, false);
  }
  enter({ isComposing: true }); enter({ keyCode: 229 }); enter({ shiftKey: true });
  assert.equal(asks.length, 0, 'no request on open, prompt choice, IME or new line');
  type('保留手写问题');
  pick('chip', 0).click(); pick('chip', 1).click();
  pick('ask-prompt-head').children.at(-1).click();
  assert.equal(editor().value, '保留手写问题');
  PX.advisor.close(); PX.ask(rule);
  assert.equal(editor().value, '保留手写问题', 'draft restored to live textarea on redraw');
  pick('chip', 0).click(); submit().click(); enter();
  assert.equal(asks.length, 1);
  assert.deepEqual(asks[0].data.target, rule);
  assert.equal(asks[0].data.messages[0].content, first);
  asks[0].reject(new Error('模拟失败')); await flush();
  assert.equal(editor().value, first, 'restore even the first prompt on error');
  assert.equal(submit().disabled, false);
  pick('chip', 1).click(); enter();
  assert.equal(asks.length, 2);
  assert.deepEqual(asks[1].data.messages, [{ role: 'user', content: second }]);
  asks[1].resolve({ answer: '演练回复' }); await flush();
  assert.equal(editor().value, '');
  assert.equal(pick('chip', 1), undefined);
  pick('chip').click();
  assert.equal(editor().value, first, 'the other prompt is still available as a follow-up');
  type('   '); enter();
  assert.equal(asks.length, 2);
  type('追问'); enter();
  assert.deepEqual(asks[2].data.messages.map(m => m.content), [second, '演练回复', '追问']);
  PX.advisor.open();
  pick('chip', 1).click();
  const draft = editor().value;
  asks[2].resolve({ answer: '另一项的回复' }); await flush();
  assert.equal(editor().value, draft, 'unrelated response leaves current editor intact');
  const file = { type: 'file', path: 'example.txt' };
  PX.ask(file, '演练文件');
  pick('inline-check').firstChild.listeners.change({ target: { checked: true } });
  PX.advisor.open(); PX.ask(file);
  pick('chip').click(); submit().click();
  assert.equal(asks[3].data.include_content, false, 'leaving a file resets permission for its excerpt');
  asks[3].resolve({ answer: '演练回复' }); await flush();
  PX.advisor.open();
  signature = 'two';
  submit().click();
  assert.equal(asks.length, 4, 'changed connection must not receive a previous draft');
  assert.match(toasts.at(-1), /模型连接已变更/);

  let copied = '';
  PX.copyText = text => { copied = text; };
  PX.connections.manual = () => assert.fail('must not open a disk consultation on a performance snapshot');
  PX.currentPage = () => 'resources';
  const target = { type: 'performance', token: 'frozen' };
  const reading = { about: { '本次关注': 'GPU', '可读 GPU 最高主温度': '53 °C' }, questions: ['这组温度怎样看？'] };
  PX.ask(target, 'GPU', null, reading);
  assert.ok(pick('ask-key-readings'));
  assert.ok(pick('ask-snapshot'));
  pick('chip').click();
  assert.equal(editor().value, reading.questions[0]);
  assert.equal(asks.length, 4);
  pick('ask-destination').children.at(-1).click();
  assert.match(copied, /可读 GPU 最高主温度　53 °C/);
  assert.doesNotMatch(copied, /frozen|问题|文件/);
  PX.advisor.close();
  PX.advisor.open();
  assert.equal(editor().value, reading.questions[0]);
  submit().click();
  assert.deepEqual(asks.at(-1).data.target, target);
  assert.equal(asks.at(-1).data.include_content, false);
  assert.doesNotMatch(JSON.stringify(asks.at(-1).data), /53 °C/);
  asks.at(-1).resolve({ answer: '只读摘要' }); await flush();
  vm.runInContext('Date.now = () => 9000000000000', context);
  type('仍要保留的追问'); submit().click();
  assert.equal(asks.length, 5);
  assert.equal(editor().value, '仍要保留的追问');
  PX.advisor.close();
  assert.equal(PX.advisor.hasWork(), true);
  PX.advisor.open();
  assert.equal(editor().value, '仍要保留的追问', 'an expired snapshot must not erase an unsent question');
  submit().click();
  assert.equal(asks.length, 5, 'reopening cannot reactivate stale readings');
})();

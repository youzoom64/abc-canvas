const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname,'../static/js/render.js'),'utf8');
const body = source.slice(source.indexOf('function powanFaceEmoji('),source.indexOf('function powanVisualElements('));

test('disconnection overrides an outstanding HTTP request thinking face', () => {
  const context = vm.createContext({runningPowanRuns:new Map([['n',{status:'disconnected'}]]), conversationActiveRequests:new Map([['n',{}]])});
  vm.runInContext(body,context);
  assert.equal(context.powanFaceEmoji({id:'n'}),'😵');
});

test('a stalled run cannot show the thinking face while a send request remains open', () => {
  const context = vm.createContext({runningPowanRuns:new Map([['n',{status:'stalled'}]]), conversationActiveRequests:new Map([['n',{}]])});
  vm.runInContext(body,context);
  assert.equal(context.powanFaceEmoji({id:'n'}),'😴');
});

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

test('automatic text fitting keeps the first root node center fixed', () => {
  const source = fs.readFileSync(path.join(__dirname, '../static/js/world.js'), 'utf8');
  const body = source.slice(source.indexOf('function fitFrameToText('), source.indexOf('function classifyPointerIntent('));
  const node = {id:'root',parent:null,layout:{x:4860,y:4920,width:280,height:160}};
  const element = {style:{}};
  const context = vm.createContext({
    displayLayoutForNode:n => ({...n.layout}),
    calculateFrameSize:() => ({width:188,height:114}),
    growFrame:() => {}, preventTextOvertake:() => {},
    powanExplorer:{syncChildCoordinatesFromWorld:(id,parent,patch) => Object.assign(node.layout,patch)},
  });
  vm.runInContext(body, context);
  context.fitFrameToText(node, element);
  assert.equal(node.layout.x + node.layout.width / 2,5000);
  assert.equal(node.layout.y + node.layout.height / 2,5000);
  assert.equal(element.style.left, '4906px');
  assert.equal(element.style.top, '4943px');
});

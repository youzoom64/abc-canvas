const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
test('dragged cloud points remain inside the backing canvas bitmap',()=>{
  const context=vm.createContext({window:{devicePixelRatio:1},viewport:{scale:1}});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../static/js/soft_body_view.js'),'utf8'),context);
  const state={width:180,height:104,element:{classList:{contains:()=>false}},skin:{width:0,height:0,style:{}},softBody:{points:[{x:-250,y:-80},{x:700,y:200}]},controlled:true};
  context.powanSoftBodyView.setSkinSize(state);
  for(const p of state.softBody.points){
    assert.ok(p.x+state.drawPadding>=0);
    assert.ok(p.y+state.drawPadding>=0);
    assert.ok(p.x+state.drawPadding<state.skin.width);
    assert.ok(p.y+state.drawPadding<state.skin.height);
  }
});

// Run with node test_panel.js. No network or real target account is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(process.cwd()+'/panel.html','utf8');
const script = html.split('<script>')[1].split('</script>')[0];
const calls = [], fields = new Map();
const config = {
  title:'{channel} {title}', mode:'vod', next:2, description:'demo',
  channel:'demo', channels:['second'], privacy:'private', video_encoder:'auto',
  max_downloads:1, backup_dir:'sensitive', playlist_id:'sensitive',
  channel_settings:{second:{title:'Canlı {bolum:03d}',mode:'record',backup_dir:'sensitive'}},
  token:'sensitive'
};
const state = {youtube_account:'ChannelABC',public_uploads:true,deletes_local:true,critical_error:'Disk uyarısı',config, active:config, next:2, total_pages:2, total_videos:31,
  update:{version:'1.2.0'}, token:true, free:1e9, watching:[], videos:[
    {state:'needs_review',key:'job',_revision:3,in_flight:'video_01.mp4'}
  ]};
function fakeElement(tag){
  return {tagName:tag.toUpperCase(),dataset:{},style:{},value:'',children:[],
    append(...args){this.children.push(...args)},
    querySelectorAll(){return []},querySelector(){return {}},
    replaceChildren(...args){this.children=args;if(tag==='select')this.value=args[0]?.value||''}
  }
}
for(const [_,tag,attrs,id] of html.matchAll(/<(\w+)([^<>]*?\bid="([^"]+)"[^<>]*)>/g)){
  assert(!fields.has(id),'Repeated element ID '+id);
  const f=fakeElement(tag);
  if(attrs.includes('type="number"'))f.type='number';
  if(tag==='select')f.options=Array.from(html.split('id="'+id+'"')[1].split('</select>')[0].matchAll(/option value="([^"]+)"/g),m=>({value:m[1]}));
  fields.set(id,f);
}
function el(id){assert(fields.has(id),'Missing element '+id);return fields.get(id)}
const context = vm.createContext({
  window:{}, document:{getElementById:el,createElement:fakeElement,addEventListener(){}},
  Option:function(text,value){this.value=value},confirm:()=>true,prompt:()=>'12345678901',
  setTimeout(){},clearTimeout(){},AbortSignal,
  async fetch(url,opts={}){
    if(opts.body)calls.push([url,JSON.parse(opts.body)]);
    return {ok:true,json:async()=>url.startsWith('/state?')?{...state,page:Number(url.split('=')[1])}:
      url==='/files'?[]:url==='/archive'?{local:{},rows:[],channel:'demo'}:
      {account:'demo',longUploadsStatus:'allowed'}};
  }
});
const run=source=>vm.runInContext(source,context);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  run(script);await tick();

  assert.match(el('activeTarget').textContent,/ChannelABC/);
  assert.match(el('uploadTarget').textContent,/ChannelABC/);
  assert.match(el('queueWarning').textContent,/MP4/);
  assert(!el('publicWarning').hidden && !el('deleteWarning').hidden);
  assert.match(el('critical').textContent,/Disk uyarısı/);
  context.confirm=()=>false;
  await run("post('start')");
  assert.equal(calls.length,0);
  context.confirm=()=>true;
  await run("post('latest')");
  assert.deepEqual(calls.at(-1),['/latest',{expected_account:'ChannelABC',confirm_public:true}]);
  context.window.p2Dirty=()=>true;
  await run("post('upload-pause',{paused:false})");
  await run("post('start')");
  assert.equal(calls.length,1);
  await run("post('stop')");
  assert.equal(calls.length,2);
  context.window.p2Dirty=()=>false;
  state.videos[0].expired_upload=state.videos[0].in_flight;
  await tick();await run("refresh()");await tick();
  const retry=el("videos").children[0].children[0].children.find(b=>b.textContent?.includes('baştan gönder'));
  retry.onclick(); await tick();
  assert.deepEqual(calls.at(-1),['/restart-expired',{key:'job',revision:3,confirm:true,expected_account:'ChannelABC',confirm_public:true}]);
  el('form').oninput({target:el('title')});
  assert(!el('pendingSettings').hidden);
  await run("post('latest')");
  assert.equal(calls.length,3);
  console.log('P0 panel 1.3.1 OK');
})().catch(error=>{console.error(error);process.exitCode=1});

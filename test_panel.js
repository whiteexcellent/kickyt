// Run with node test_panel.js. No network or real target account is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(__dirname+'/panel.html','utf8');
const script = html.split('<script>')[1].split('</script>')[0];
const calls = [], fields = new Map();
const config = {
  title:'{channel} {title}', mode:'vod', next:2, description:'demo',
  channel:'demo', channels:['second'], privacy:'private', video_encoder:'auto',
  max_downloads:1, backup_dir:'sensitive', playlist_id:'sensitive',
  channel_settings:{second:{title:'Canlı {bolum:03d}',mode:'record',backup_dir:'sensitive'}},
  token:'sensitive'
};
const state = {config, active:config, next:2, total_pages:2, total_videos:31,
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
  assert.equal(el('title-preview').textContent,'demo Örnek yayın');
  el('previewChannel').value='second';el('previewChannel').onchange();
  assert.equal(el('title-preview').textContent,'Canlı 002');
  assert.equal(el('overviewChannel').textContent,'demo');
  assert.equal(el('overviewPrivacy').textContent,'Gizli');
  assert.equal(el('overviewCount').textContent,'31');
  el('previewChannel').value='demo';
  el('previewSource').value='🎮'.repeat(110);
  el('previewParts').value='2/2';
  el('form').oninput({target:el('previewParts')});
  assert.equal(Array.from(el('title-preview').textContent).length,100);
  assert(el('title-preview').textContent.endsWith(' (Kısım 2/2)'));
  assert.equal(el('previewNote').dataset.alert,'true');
  el('previewParts').value='';
  el('title').value='{{örnek}} {date} {bolum:3d}';
  el('previewDate').value='2026-02-15';
  el('form').oninput({target:el('previewDate')});
  assert.equal(el('title-preview').textContent,'{örnek} 15.02.2026   2');
  el('title').value='{invalid}';run('preview()');
  assert.match(el('previewNote').textContent,/Şablonu kontrol/);
  el('title').value=config.title;
  assert(!run('dirty'));
  assert(!run('JSON.stringify(portable(savedPrefs))').includes('sensitive'));
  el('nextPage').onclick();await tick();
  assert.match(el('pageInfo').textContent,/2 \/ 2/);
  await el('health').onclick();await tick();
  assert.match(el('healthInfo').textContent,/izni var/);
  await el('pauseUploads').onclick();await tick();
  assert.deepEqual(calls.at(-1),['/upload-pause',{paused:true}]);
  el('videos').children[0].children[0].children.at(-1).onclick();await tick();
  assert.deepEqual(calls.at(-1),['/reconcile',{key:'job',revision:3,video_id:'12345678901'}]);
  state.queue_error=true;await run('refresh()');
  assert(!el('queueRestore').disabled&&el('toggle').disabled);
  await el('queueRestore').onclick();await tick();
  assert.deepEqual(calls.at(-1),['/queue-restore',{confirm:true}]);
  state.running=true;await run('refresh()');
  assert(el('queueRestore').disabled);
  const prefs={format:'kickyt-settings-1',settings:{channel:'demo',title:'new',backup_dir:'bad',channel_settings:{second:{title:'new',backup_dir:'bad'}}}};
  await el('prefsFile').onchange({target:{files:[{text:async()=>JSON.stringify(prefs)}]}});
  assert(run('dirty'));
  assert.equal(el('title').value,'new');
  assert.equal(el('backup_dir').value,'sensitive');
  assert.equal(JSON.parse(el('channel_settings').value).second.backup_dir,'sensitive');
  assert(!calls.some(([name])=>name==='/save'));
  assert.match(run('explain("quotaExceeded")'),/kota/);
  assert.match(run('explain("playlistNotFound")'),/Oynatma listesi/);
  assert.match(run('explain("WinError 32")'),/başka bir uygulamada/);
  assert.match(run('explain("invalid_client")'),/istemcisi/);
  console.log('Panel checks passed');
})().catch(error=>{console.error(error);process.exitCode=1});

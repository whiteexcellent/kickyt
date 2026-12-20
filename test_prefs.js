const assert = require('node:assert/strict');
const src = require('node:fs').readFileSync(__dirname+'/panel.html','utf8');
const section = src.slice(src.indexOf('const portableFields='),src.indexOf('function downloadJSON'));
const portable = new Function('checkFields',section+';return portable;')(['keep_files']);
assert.throws(()=>portable({channel:'../tmp'}));
assert.throws(()=>portable({channel_settings:{demo:{},DEMO:{}}}));
assert.throws(()=>portable({channel_settings:{demo:{schedule:'24:01-00:01'}}}));
assert.throws(()=>portable({channel_settings:{demo:{part_hours:13}}}));
assert.throws(()=>portable({max_downloads:1.5}));
const data = portable({channel:'demo',max_downloads:2,token:'secret',
  channel_settings:{demo:{backup_dir:'secret',playlist_id:'secret',part_hours:10,quality:'best',schedule:'22:00-07:00'}}});
assert(!JSON.stringify(data).includes('secret'));
assert.deepEqual(data.channel_settings.demo,{quality:'best',schedule:'22:00-07:00',part_hours:10});
console.log('Portable profile checks passed');

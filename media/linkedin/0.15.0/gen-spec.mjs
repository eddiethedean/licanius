import fs from 'node:fs'
import { gunzipSync } from 'node:zlib'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
const read = f => fs.readFileSync(f)
const raw = JSON.parse(gunzipSync(read('data/benchmark.json.gz')))
const release = read('data/npm-manifest.json')
assert.equal(createHash('sha256').update(release).digest('hex'), '09369dbe801b82374154286de6f9d10f4e16f9b5ca532b61959ae6b2585b2e84')
assert.deepEqual(JSON.parse(release), raw.artifact)
assert.equal(raw.artifact.version,'0.15.0')
assert.equal(raw.environment.node,'v26.7.0')
assert.match(raw.environment.cpu,/Apple M4 Pro/)
const median = a => [...a].sort((x,y)=>x-y)[Math.floor(a.length/2)]
const expected = []
for(let i=17;i<1e6;i+=997) expected.push([i,0,'lower_bound'], [i,1,i%2?'upper_bound':'lower_bound'])
assert.equal(expected.length,2006)
const entries = {'node-licanius-rows':'Licanius',typia:'Typia',ajv:'Ajv',zod:'Zod'}
const results = []
for(const [engine,label] of Object.entries(entries)){
  const rows=raw.runs.filter(x=>x.engine===engine && x.route==='json')
  assert.equal(rows.length,5)
  const times=rows.map(r=>{
    assert.equal(r.case,'rows:1000000:sparse:100')
    assert.equal(r.warmups_ns.length,10)
    assert.equal(r.timings_ns.length,15)
    assert.equal(r.outputs.length,15)
    for(const result of r.outputs){
      assert.equal(result.valid,false)
      assert.equal(result.count,expected.length)
      assert.deepEqual(result.details,expected.slice(0,100))
    }
    return median(r.timings_ns)/1e6
  })
  const ms=median(times)
  assert.equal(ms,raw.summary.find(x=>x.route==='json' && x.engine===engine).median_ms)
  results.push({label,ms,processMedians:times})
}
results.sort((a,b)=>a.ms-b.ms)
console.table(results)
const spec = {
 schema_version:1,chart_type:'cartesian',
 meta:{title:'Time to validate one million JSON rows',subtitle:'From UTF-8 bytes to report on Node.js 26.7.0, Apple M4 Pro',width:1000,height:960,theme:'dark',locale:'en'},
 data:{columns:[{id:'validator',type:'string',values:results.map(x=>x.label)},{id:'elapsed',type:'number',unit:'ms',values:results.map(x=>x.ms)}]},
 encoding:{x:{column:'validator',scale:'band',label:'Validator'}, y:{scale:'linear',zero:true,label:'Median time (ms)'}},
 series:[{id:'time',mark:'bar',y:'elapsed',label:'Median time'}]
}
fs.writeFileSync('data/chart.json', JSON.stringify(spec,null,2)+'\n')

import {readFileSync, writeFileSync} from 'node:fs'
import assert from 'node:assert/strict'
const read = path => readFileSync(path, 'utf8')
const svg = read('data/chart.svg')
const [names,ms] = JSON.parse(read('data/chart.json')).data.columns.map(d=>d.values)
const marks=[...svg.matchAll(/<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"[^>]*\/>/g)]
assert.equal(marks.length,names.length)
const longest=Math.max(...marks.map(d=>Number(d[4])))
const bars=marks.map(([rect,x,y,w,h],i)=>{
  const length=540*Number(h)/longest
  assert.ok(Math.abs(length-540*ms[i]/Math.max(...ms)) < .1)
  const fill=i===0?'#53e2cd':'#7293b5'
  const bar='<svg aria-hidden="true" width="'+length.toFixed(3)+'" height="25" viewBox="'+[y,x,h,w].join(' ')+'" preserveAspectRatio="none"><g fill="'+fill+'" transform="matrix(0 1 1 0 0 0)">'+rect+'</g></svg>'
  return '<div class="bar"><span>'+names[i]+'</span>'+bar+'<b>'+ms[i].toFixed(1)+' ms</b></div>'
}).join('\n')
const code=read('demo.mjs').split('// Graphic excerpt\n')[1].split('\n// End excerpt')[0].split('\n').map(line=>{
 if(line.startsWith('//')) return '<span class="comment">'+line+'</span>'
 const text=line.replace(/'licanius'|\b(?:const|from|import|object|uint32|ge|float64|between|boolean|compile|validateJson|Row|lc|\d+)\b/g,token=>{
   const tag=/^(import|from|const)$/.test(token)?'em':/^(lc|Row)$/.test(token)?'s':/^[0-9']/.test(token)?'u':'strong'
   return '<'+tag+'>'+token+'</'+tag+'>'
 })
 return '<span>'+text+'</span>'
}).join('')
let html=read('template.html').replace('{{code}}',code).replace('{{chart}}',bars).replace('{{time}}',ms[names.indexOf('Licanius')].toFixed(1))
html=html.replace(/assets\/[\w-]+\.(woff2|svg)/g,(file,ext)=>'data:'+(ext==='svg'?'image/svg+xml':'font/woff2')+';base64,'+readFileSync(file).toString('base64'))
writeFileSync('graphic.html',html)

from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
a=s.index('    for index in start..limit {')
b=s.index('    Ok(limit)',a)
body=s[s.index('        let row = unsafe {',a):b-6].replace('return Ok(index);','return Ok(start);')
case=sys.argv[1]
replacement='''    thread_local! { static LAST: std::cell::Cell<usize> = const {std::cell::Cell::new(0)}; }
    let span=limit-start;
    let scan = LAST.with(|state| { let prev=state.get(); state.set(prev.wrapping_add(1)); prev });
'''
if case=='reverse':
    replacement='''    let span=limit-start;
    let scan=1;
'''
if case=='rotate':
    replacement+='''    let split=limit-(scan.wrapping_mul(16384)%span);
    for (step,index) in (split..limit).chain(start..split).enumerate() {
        if step.is_multiple_of(1024){py.check_signals()?;}
''' + body+'    }\n    return Ok(limit);\n'
else:
    replacement+='''    if scan%2!=0 {
    for (step,index) in (start..limit).rev().enumerate() {
        if step.is_multiple_of(1024){py.check_signals()?;}
''' + body+'    }\n    return Ok(limit);\n    }\n'
s=s[:a]+replacement+s[a:]
p.write_text(s)

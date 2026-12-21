from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
mode=sys.argv[1]
s=s.replace('ffi::PyDict_CheckExact(row) == 0 || size(row) != 1','ffi::PyDict_CheckExact(row) == 0')
a=s.index('        let mut fields = [(0, null_mut()')
b=s.index('        if mismatch {',a)
if mode=='interleave':
    s=s[:a]+'''        let mut mismatch=false;
        for row in rows {
            let mut pos=0;
            let mut name=null_mut();
            let mut value=null_mut();
            mismatch |= unsafe {ffi::PyDict_Next(row, &mut pos,&mut name,&mut value)} ==0;
            mismatch |= unsafe {size(row)} != 1;
            mismatch |= name != key || value != checked;
        }
'''+s[b:]
else:
    s=s[:b]+'''        for row in rows {
            mismatch |= unsafe {size(row)} != 1;
        }
'''+s[b:]
    if mode=='wide':
        s=s.replace('const WIDTH: usize = 8;', 'const WIDTH: usize = 12;')
p.write_text(s)

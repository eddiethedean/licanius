from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
mode=sys.argv[1]
if mode=='skip':
    s=s.replace('unsafe { _mm_prefetch(row.cast(), _MM_HINT_T0) };','')
if mode=='streaming':
    s=s.replace('_MM_HINT_T0','_MM_HINT_NTA')
if mode=='compact':
    s=s.replace('const WIDTH: usize = 8;', 'const WIDTH: usize = 4;')
    s=s.replace('    let mut fields = [(0, null_mut(), null_mut()); WIDTH];', '    let mut fields = [(0, null_mut(), null_mut()); WIDTH];')
    s=s.replace('if (start + WIDTH - 1) % 1024 < WIDTH {','if (start + WIDTH - 1) % 1024 < WIDTH {')
p.write_text(s)

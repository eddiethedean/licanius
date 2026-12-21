from pathlib import Path
import sys
mode=sys.argv[1]
p=Path('crates/licanius-pyo3/src/output/copies.rs')
q=p.parent.parent/'output.rs'
r=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
if mode in ('ordinary','both'):
    q.write_text(q.read_text().replace('return count >= 16_384;', 'return false;'))
    s=s.replace('8 * 1024','2048').replace('MAX_SWAPS: usize = 16','MAX_SWAPS: usize = 64')
if mode in ('lean','both'):
    s=s.replace('if let Some(check) = (*state).check {','if let Some(check) = (*state).check.as_ref() {')
    r.write_text(r.read_text().replace('const PROBE: usize = 1024;', 'const PROBE: usize = 64;'))
p.write_text(s)

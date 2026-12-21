from pathlib import Path
import sys
mode=sys.argv[1]
p=Path('crates/licanius-pyo3/src/output/copies.rs')
q=p.parent.parent/'output.rs'
s=p.read_text()
if mode in ('ordinary','combined'):
    q.write_text(q.read_text().replace('return count >= 16_384;', 'return false;'))
    s=s.replace('8 * 1024','2048').replace('MAX_SWAPS: usize = 16','MAX_SWAPS: usize = 64')
if mode in ('post','combined'):
    s=s.replace('if let Some(check) = (*state).check {','if let Some(check) = (*state).check.as_ref() && check.total - remaining >= 1024 {')
    s=s.replace('                || (check.size)(row) != 1\n','').replace('                || key != check.key','                || (check.size)(row) != 1\n                || key != check.key')
p.write_text(s)

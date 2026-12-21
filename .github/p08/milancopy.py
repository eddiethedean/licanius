from pathlib import Path
import sys
mode=sys.argv[1]
p=Path('crates/licanius-pyo3/src/output/copies.rs')
s=p.read_text()
s=s.replace('if let Some(check) = (*state).check {','if let Some(check) = (*state).check.as_ref() && check.total - remaining >= 1024 {')
if mode=='direct':
    s=s.replace('(check.size)(row)', 'ffi::PyDict_Size(row)')
if mode=='post':
    s=s.replace('                || (check.size)(row) != 1\n','').replace('                || key != check.key','                || (check.size)(row) != 1\n                || key != check.key')
p.write_text(s)

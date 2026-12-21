from pathlib import Path
import sys
mode=sys.argv[1]
p=Path('crates/licanius-pyo3/src/output/copies.rs')
q=p.parent.parent/'output.rs'
r=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
s=s.replace('if let Some(check) = (*state).check {','if let Some(check) = (*state).check.as_ref() {')
s=s.replace('8 * 1024','2048').replace('MAX_SWAPS: usize = 16','MAX_SWAPS: usize = 64')
r.write_text(r.read_text().replace('const PROBE: usize = 1024;', 'const PROBE: usize = 128;'))
s=s.replace('    mismatch: bool,','''    mismatch: bool,
    secondary: *mut ffi::PyObject,
    boundary: isize,''')
s=s.replace('    let state = iter.as_ptr().cast::<Copies>();','''    let secondary = PyDict::new(py);
    secondary.set_item(key, value)?;
    let state = iter.as_ptr().cast::<Copies>();''')
s=s.replace('        (*state).mismatch = false;', '''        (*state).mismatch = false;
        (*state).secondary = secondary.as_ptr();
        (*state).boundary = BOUND;'''.replace('BOUND',{'half':'expected / 2','third':'expected * 2 / 3','twothirds':'expected / 3'}[mode]))
s=s.replace('        ffi::PyDict_Copy((*state).template)','        ffi::PyDict_Copy(if remaining > (*state).boundary { (*state).secondary } else { (*state).template })')
s=s.replace('        (*state).check = None;', '        (*state).check = None;\n        (*state).secondary = ptr::null_mut();')
p.write_text(s)

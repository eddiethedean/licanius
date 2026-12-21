from pathlib import Path
import sys
p=Path('crates/licanius-pyo3/src/output/copies.rs')
q=p.parent.parent/'output.rs'
s=p.read_text()
src=q.read_text()
mode=sys.argv[1]
if mode in ('dense','loose'):
    src=src.replace('return count >= 16_384;','return false;')
elif mode=='blend':
    src=src.replace('        copies::extend(&output, &template, count - start)?;', '''        let combined = PyDict::new(py);
        combined.set_item(key, value)?;
        copies::extend(&output, &template, &combined, count - start)?;''')
    s=s.replace('    template: *mut ffi::PyObject,','    template: *mut ffi::PyObject,\n    combined: *mut ffi::PyObject,').replace("    count: usize,","    combined: &Bound<'_, PyDict>,\n    count: usize,").replace('(*state).template = template.as_ptr();','(*state).template = template.as_ptr();\n        (*state).combined = combined.as_ptr();').replace('ffi::PyDict_Copy((*state).template)','ffi::PyDict_Copy(if remaining > 32768 { (*state).template } else { (*state).combined })')
if mode!='loose':
    s=s.replace('8 * 1024','2048').replace('MAX_SWAPS: usize = 16','MAX_SWAPS: usize = 64')
p.write_text(s)
q.write_text(src)

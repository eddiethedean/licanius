from pathlib import Path
import sys
p=Path('crates/licanius-pyo3/src/output/copies.rs')
q=p.parent.parent/'output.rs'
s=p.read_text()
if sys.argv[1]=='writes':
    src=q.read_text().replace('if cfg!(Py_GIL_DISABLED) {','if true {')
    a=src.index('    #[cfg(not(Py_GIL_DISABLED))]',src.index('pub fn repeat_flat_record'))
    b=src.index('    Ok(Some(output.unbind()))',a)
    src=src[:a]+'''    copies::writes(&output, &template, start, count)?;
    copies::distribute_tail(&output)?;
'''+src[b:]
    q.write_text(src)
    s+='''
pub(super) fn writes(output: &Bound<'_, PyList>,template: &Bound<'_, PyDict>, start:usize, count:usize) -> PyResult<()> {
    let py = output.py();
    let dest = output.as_ptr();
    let src = template.as_ptr();
    for i in start..count {
        if i & 1023 == 0 { py.check_signals()?; }
        unsafe {
            let item=ffi::PyDict_Copy(src);
            if item.is_null() || ffi::PyList_SetItem(dest,i as isize,item)<0 {return Err(PyErr::fetch(py));}
        }
    }
    Ok(())
}
'''
elif sys.argv[1]=='hint':
    s=s.replace('        ffi::PyDict_Copy((*state).template)','''        let x=ffi::PyDict_Copy((*state).template);
        if !x.is_null() {
            core::arch::x86_64::_mm_prefetch(x.cast::<i8>().wrapping_add(8 * 64),core::arch::x86_64::_MM_HINT_T0);
        }
        x''')
else:
    s=s.replace('    remaining: isize,','    remaining: isize,\n    ready:usize,\n    copies:[*mut ffi::PyObject;8],')
    s=s.replace('        (*state).remaining -= 1;\n        ffi::PyDict_Copy((*state).template)','''        if (*state).ready == 0 {
            let src=(*state).template;
            for i in 0..(remaining as usize).min(8) {
                let c=ffi::PyDict_Copy(src);
                if c.is_null(){return ptr::null_mut();}
                (*state).copies[i]=c;
                (*state).ready+=1;
            }
        }
        (*state).remaining -= 1;
        (*state).ready -= 1;
        (*state).copies[(*state).ready]''')
    s=s.replace('        (*state).remaining = 0;', '''        for i in 0..(*state).ready { ffi::Py_DECREF((*state).copies[i]); }
        (*state).remaining = 0;''')
p.write_text(s)

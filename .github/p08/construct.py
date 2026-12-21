from pathlib import Path
import sys
p=Path('crates/licanius-pyo3/src/output/copies.rs')
q=p.parent.parent/'output.rs'
s=p.read_text()
src=q.read_text()
mode=sys.argv[1]
if mode=='insert':
    src=src.replace('return count >= 16_384;','return false;')
    s=s.replace('    remaining: isize,','    remaining: isize,\n    key:*mut ffi::PyObject,\n    value:*mut ffi::PyObject,')
    s=s.replace('        (*state).template = template.as_ptr();','''        (*state).template = template.as_ptr();
        let mut pos=0;
        assert!(ffi::PyDict_Next(template.as_ptr(),&mut pos,&mut (*state).key,&mut (*state).value)!=0);''')
    s=s.replace('        ffi::PyDict_Copy((*state).template)','''        let d=ffi::PyDict_New();
        if !d.is_null() && ffi::PyDict_SetItem(d,(*state).key,(*state).value)<0 {
            ffi::Py_DECREF(d);
            return ptr::null_mut();
        }
        d''').replace('8 * 1024','2048').replace('MAX_SWAPS: usize = 16','MAX_SWAPS: usize = 32')
elif mode=='append':
    a=s.index('    let ty = iterator_type(py)?;')
    b=s.index('    Ok(())',a)
    s=s[:a]+'''    let src=template.as_ptr();
    let dest=output.as_ptr();
    for i in 0..count {
        if i%1024==0 {py.check_signals()?;}
        unsafe {
            let copy=ffi::PyDict_Copy(src);
            if copy.is_null() {return Err(PyErr::fetch(py));}
            let err=ffi::PyList_Append(dest,copy);
            ffi::Py_DECREF(copy);
            if err<0 {return Err(PyErr::fetch(py));}
        }
    }
'''+s[b:]
else:
    src=src.replace('        copies::extend(&output, &template, count - start)?;', '''        let mut left=count-start;
        while left>0 {
            py.check_signals()?;
            let n=left.min(1024);
            copies::extend(&output, &template, n)?;
            left-=n;
        }''')
    s=s.replace('remaining & 1023 == 0 && (remaining == 0 || ffi::PyErr_CheckSignals() != 0)','remaining == 0')
p.write_text(s)
q.write_text(src)

from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
a=s.index('    for index in start..limit {')
if sys.argv[1]=='stream':
    replacement='''    let mut start=start;
    while start + 16 <= limit {
        py.check_signals()?;
        let end=(start+1024).min(limit);
        let mut pending=[std::ptr::null_mut();16];
        for i in 0..16 {
            unsafe {
                let row=ffi::PyList_GetItem(source.as_ptr(),(start+i) as isize);
                if row.is_null(){return Err(PyErr::fetch(py));}
                core::arch::x86_64::_mm_prefetch(row.cast(),core::arch::x86_64::_MM_HINT_NTA);
                pending[i]=row;
            }
        }
        for index in start..end {
            let slot=index%16;
            let slot=(index-start)%16;
            let row=pending[slot];
            if index+16 < end {
                unsafe {
                    let next=ffi::PyList_GetItem(source.as_ptr(),(index+16) as isize);
                    if next.is_null(){return Err(PyErr::fetch(py));}
                    core::arch::x86_64::_mm_prefetch(next.cast(),core::arch::x86_64::_MM_HINT_NTA);
                    pending[slot]=next;
                }
            }
            let obj=unsafe {pyo3::Borrowed::from_ptr_or_err(py,row)?};
            let Ok(dict)=obj.cast_exact::<PyDict>() else {return Ok(index)};
            if single_value(&dict,key)!=Some(checked.as_ptr()) { return Ok(index); }
        }
        start=end;
    }
'''
else:
    replacement='''    let mut start=start;
    while start + 8 <= limit {
        if (start - 1).is_multiple_of(1024){py.check_signals()?;}
        unsafe {
            let mut pending = [std::ptr::null_mut();8];
            for i in 0..8 {
                let row=ffi::PyList_GetItem(source.as_ptr(),(start+i) as isize);
                if row.is_null(){return Err(PyErr::fetch(py));}
                pending[i]=row;
            }
            for i in 0..8 {
                let obj=pyo3::Borrowed::from_ptr_or_err(py,pending[i])?;
                let Ok(dict)=obj.cast_exact::<PyDict>() else {return Ok(start+i)};
                if single_value(&dict,key)!=Some(checked.as_ptr()) { return Ok(start+i); }
            }
        }
        start+=8;
    }
'''
p.write_text(s[:a]+replacement+s[a:])

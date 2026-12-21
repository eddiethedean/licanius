import sys
from pathlib import Path
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
a=s.index('    for index in start..limit {')
if sys.argv[1]=='prefetch':
    replacement=Path('.github/p08/group.py').read_text().split("replacement='''")[1].split("'''")[0].replace('_MM_HINT_NTA','_MM_HINT_T0').replace('16','32')
else:
    replacement='''    let mut start=start;
    while start + 8 <= limit {
        if (start - 1).is_multiple_of(1024){py.check_signals()?;}
        unsafe {
            let mut pending = [std::ptr::null_mut();8];
            let mut bad=false;
            for i in 0..8 {
                let row=ffi::PyList_GetItem(source.as_ptr(),(start+i) as isize);
                if row.is_null(){return Err(PyErr::fetch(py));}
                pending[i]=row;
                if ffi::PyDict_CheckExact(row)==0 || ffi::PyDict_Size(row)!=1 { bad=true; break; }
            }
            if bad {break;}
            let mut outputs=[(0,std::ptr::null_mut(),std::ptr::null_mut());8];
            for i in 0..8 {
                let (pos,k,v)=&mut outputs[i];
                if ffi::PyDict_Next(pending[i],pos,k,v)==0 {bad=true;}
            }
            for (_,k,v) in outputs {bad|= k!=key || v!=checked.as_ptr();}
            if bad {break;}
        }
        start+=8;
    }
'''
    if sys.argv[1]=='stride':
        replacement='''    let mut start=start;
    while start + 1024 <= limit {
        py.check_signals()?;
        let mut bad=false;
        'outer: for i in 0..256 {
            for j in 0..4 {
                let index=start+i+j*256;
                let row=unsafe {pyo3::Borrowed::from_ptr_or_err(py,ffi::PyList_GetItem(source.as_ptr(),index as isize))?};
                let Ok(dict)=row.cast_exact::<PyDict>() else {bad=true;break 'outer;};
                if single_value(&dict,key)!=Some(checked.as_ptr()) {bad=true;break 'outer;}
            }
        }
        if bad {break;}
        start+=1024;
    }
'''
s=s[:a]+replacement+s[a:]
p.write_text(s)

from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
a=s.index('    for index in start..limit {')
case=sys.argv[1]
replacement='''    let mut start=start;
    const WIDTH:usize = 8;
    let size:ffi::lenfunc=unsafe {std::mem::transmute(ffi::PyType_GetSlot(py.get_type::<PyDict>().as_type_ptr(),ffi::Py_mp_length))};
    while start + WIDTH <= limit {
        if (start - 1).is_multiple_of(1024){py.check_signals()?;}
        unsafe {
            let mut pending = [std::ptr::null_mut();WIDTH];
            for i in 0..WIDTH {
                let row=ffi::PyList_GetItem(source.as_ptr(),(start+i) as isize);
                if row.is_null(){return Err(PyErr::fetch(py));}
                pending[i]=row;
                core::arch::x86_64::_mm_prefetch(row.cast(),core::arch::x86_64::_MM_HINT_T0);
            }
            if pending.iter().any(|&row|ffi::PyDict_CheckExact(row)==0 || size(row)!=1) {break;}
            let mut outputs=[(0,std::ptr::null_mut(),std::ptr::null_mut());WIDTH];
            let mut bad=false;
            for i in 0..WIDTH {
                let (pos,k,v)=&mut outputs[i];
                bad |= ffi::PyDict_Next(pending[i],pos,k,v)==0;
            }
            for (_,k,v) in outputs {bad|= k!=key || v!=checked.as_ptr();}
            if bad {break;}
        }
        start+=WIDTH;
    }
'''
if case=='sixteen':
    replacement=replacement.replace('WIDTH:usize = 8','WIDTH:usize = 16')
if case=='split':
    replacement=replacement.replace('WIDTH:usize = 8','WIDTH:usize = 16').replace('core::arch::x86_64::_mm_prefetch(row.cast(),core::arch::x86_64::_MM_HINT_T0);','')
    x=replacement.index('            if pending')
    y=replacement.index('            let mut outputs')
    z=replacement.index('            for (_,k')
    replacement=replacement[:x]+'''            if pending.iter().any(|&row|ffi::PyDict_CheckExact(row)==0) {break;}
'''+replacement[y:z]+'''            for row in pending {bad |= size(row)!=1;}
'''+replacement[z:]
p.write_text(s[:a]+replacement+s[a:])

from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
a=s.index('    for index in start..limit {')
case=sys.argv[1]
replacement='''    let mut start=start;
    const WIDTH:usize = 8;
    let size:ffi::lenfunc=unsafe {std::mem::transmute(ffi::PyType_GetSlot(py.get_type::<PyDict>().as_type_ptr(),ffi::Py_mp_length))};
    'outer: while start + WIDTH <= limit {
        py.check_signals()?;
        let end=start+(limit-start).min(1024)/WIDTH*WIDTH;
        unsafe {
            let mut pending = [std::ptr::null_mut();WIDTH];
            let mut previous=[(0,key,checked.as_ptr());WIDTH];
            for i in 0..WIDTH {
                let row=ffi::PyList_GetItem(source.as_ptr(),(start+i) as isize);
                if row.is_null(){return Err(PyErr::fetch(py));}
                pending[i]=row;
                core::arch::x86_64::_mm_prefetch(row.cast(),core::arch::x86_64::_MM_HINT_T0);
            }
            let mut group=start;
            loop {
                let current=pending;
                if group+WIDTH < end {
                    for i in 0..WIDTH {
                        let row=ffi::PyList_GetItem(source.as_ptr(),(group+WIDTH+i) as isize);
                        if row.is_null(){return Err(PyErr::fetch(py));}
                        pending[i]=row;
                        core::arch::x86_64::_mm_prefetch(row.cast(),core::arch::x86_64::_MM_HINT_T0);
                    }
                }
                if current.iter().any(|&row|ffi::PyDict_CheckExact(row)==0 || size(row)!=1) {break 'outer;}
                let mut outputs=[(0,std::ptr::null_mut(),std::ptr::null_mut());WIDTH];
                let mut bad=false;
                for i in 0..WIDTH {
                    let (pos,k,v)=&mut outputs[i];
                    bad |= ffi::PyDict_Next(current[i],pos,k,v)==0;
                }
                for (_,k,v) in previous {bad|= k!=key || v!=checked.as_ptr();}
                if bad {break 'outer;}
                previous=outputs;
                start=group;
                group+=WIDTH;
                if group==end {break;}
            }
            if previous.iter().any(|&(_,k,v)| k!=key || v!=checked.as_ptr()){break;}
        }
        start=end;
    }
'''
if case=='ahead':
    replacement=replacement.replace('in previous','in outputs').replace('start=group;', 'start=group+WIDTH;')
if case=='simple':
    replacement=Path('.github/p08/pipeline.py').read_text().split("replacement='''")[1].split("'''")[0]
    replacement='\n'.join(x for x in replacement.splitlines() if 'let size:' not in x).replace('size(row)','ffi::PyDict_Size(row)')+'\n'
p.write_text(s[:a]+replacement+s[a:])

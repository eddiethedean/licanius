from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
mode=sys.argv[1]
a=s.index('    while start + WIDTH')
b=s.index('    Ok(start)',a)
s=s[:a]+'''    while start + WIDTH <= limit {
        py.check_signals()?;
        let end = limit.min(start + 1024);
        let mut rows = [null_mut();WIDTH];
        let mut i=start;
        while i < end {
            let slot=(i-start)%WIDTH;
            let next=unsafe {ffi::PyList_GetItem(source.as_ptr(),i as isize)};
            if next.is_null() { return Err(PyErr::fetch(py)); }
            unsafe { _mm_prefetch(next.cast(), _MM_HINT_T0) };
            if i>=start+WIDTH {
                let row=rows[slot];
                if unsafe {ffi::PyDict_CheckExact(row)==0 || size(row)!=1} {return Ok(i-WIDTH);}
                let mut pos=0;
                let mut k=null_mut();
                let mut v=null_mut();
                if unsafe {ffi::PyDict_Next(row,&mut pos,&mut k,&mut v)}==0 || k!=key || v!=checked {
                    return Ok(i-WIDTH);
                }
            }
            rows[slot]=next;
            i+=1;
        }
        for i in end-WIDTH..end {
            let row=rows[(i-start)%WIDTH];
            if unsafe {ffi::PyDict_CheckExact(row)==0 || size(row)!=1} {return Ok(i);}
            let mut pos=0;
            let mut k=null_mut();
            let mut v=null_mut();
            if unsafe {ffi::PyDict_Next(row,&mut pos,&mut k,&mut v)}==0 || k!=key || v!=checked {
                return Ok(i);
            }
        }
        start=end;
    }
'''+s[b:]
s=s.replace('const WIDTH: usize = 8;', 'const WIDTH: usize = '+{'shallow':'4','middle':'8','deeper':'16'}[mode]+';')
p.write_text(s)

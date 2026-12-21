from pathlib import Path
import sys
mode=sys.argv[1]
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text().replace('    uniform: &mut Option<Bound', '''    repeat_limit: Option<u64>,
    ready: &mut Option<Py<PyList>>,
    uniform: &mut Option<Bound''').replace('    let mut uniform = None;', '''    let mut ready = None;
    let mut uniform = None;''').replace('                &mut uniform,','''                repeat_limit,
                &mut ready,
                &mut uniform,''')
s=s.replace('                        cursor = matching_end(source, cursor, limit, key, &value)?;', '''                        if let Some(budget)=repeat_limit {
                            cursor=matching_end(source,cursor,1024,key,&value)?;
                            if cursor==1024 {
                                *ready=licanius_pyo3::output::repeat_flat_record(config.field_keys[0].bind(py), &value, limit, budget, Some(source))?;
                                if ready.is_some() {return Ok((limit,None));}
                            }
                        }
                        cursor = matching_end(source, cursor, limit, key, &value)?;''')
s=s.replace('    if let (Some(limit), Some(value), [key])', '''    if let Some(rows)=ready { return Ok((report,Some((rows,).into_pyobject(py)?.unbind().into_any()))); }
    if let (Some(limit), Some(value), [key])''').replace('&value, row_number, limit)?','&value, row_number, limit,None)?')
p.write_text(s)
p=Path('crates/licanius-pyo3/src/output.rs')
s=p.read_text().replace('    limit: u64,\n) -> PyResult<Option<Py<PyList>>>','    limit: u64,\n    source: Option<&Bound<\'_,PyList>>,\n) -> PyResult<Option<Py<PyList>>>')
s=s.replace('        copies::extend(&output, &template, count - start)?;', '''        if !copies::extend(&output,&template,count-start,source,key,value)? {return Ok(None);}''')
if mode=='regular':
    s=s.replace('return count >= 16_384;','return false;')
p.write_text(s)
p=Path('crates/licanius-pyo3/src/output/copies.rs')
s=p.read_text().replace('    remaining: isize,','''    remaining: isize,
    rows:*mut ffi::PyObject,
    total:isize,
    key:*mut ffi::PyObject,
    value:*mut ffi::PyObject,
    size:ffi::lenfunc,''').replace('    count: usize,\n) -> PyResult<()>','''    count: usize,
    source:Option<&Bound<'_,PyList>>,
    key:&Bound<'_,PyString>,
    value:&Bound<'_,PyAny>,
) -> PyResult<bool>''')
s=s.replace('        (*state).remaining = remaining;', '''        (*state).remaining = remaining;
        (*state).rows=source.map_or(ptr::null_mut(),|s|s.as_ptr());
        (*state).key=key.as_ptr();
        (*state).value=value.as_ptr();
        (*state).total=expected as isize;
        (*state).size=std::mem::transmute(ffi::PyType_GetSlot(py.get_type::<PyDict>().as_type_ptr(),ffi::Py_mp_length));''')
s=s.replace('        (*state).remaining -= 1;', '''        let i=(*state).total-remaining;
        if i>=1024 && !(*state).rows.is_null() {
            let row=ffi::PyList_GetItem((*state).rows,i);
            if row.is_null(){return ptr::null_mut();}
            if ffi::PyDict_CheckExact(row)==0 || ((*state).size)(row)!=1 {return ptr::null_mut();}
            let mut pos=0;
            let mut k=ptr::null_mut();
            let mut v=ptr::null_mut();
            let ok=ffi::PyDict_Next(row,&mut pos,&mut k,&mut v);
            COPY
            if ok==0 || k!=(*state).key || v!=(*state).value {CLEAN return ptr::null_mut();}
            DONE
        }
        (*state).remaining -= 1;'''.replace('COPY','let result=ffi::PyDict_Copy((*state).template);' if mode!='early' else '').replace('CLEAN','ffi::Py_XDECREF(result);' if mode!='early' else '').replace('DONE','(*state).remaining -= 1; return result;' if mode!='early' else ''))
a=s.index('    if output.len() != expected')
b=s.index('\n}',a)
s=s[:a]+'''    Ok(output.len()==expected)'''+s[b:]
if mode=='regular':
    s=s.replace('8 * 1024','2048').replace('MAX_SWAPS: usize = 16','MAX_SWAPS: usize = 64')
p.write_text(s)

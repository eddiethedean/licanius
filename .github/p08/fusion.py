from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text().replace('    uniform: &mut Option<Bound', '''    repeat_limit: Option<u64>,
    ready: &mut Option<Py<PyList>>,
    uniform: &mut Option<Bound''').replace('    let mut uniform = None;', '''    let mut ready = None;
    let mut uniform = None;''').replace('                &mut uniform,','''                repeat_limit,
                &mut ready,
                &mut uniform,''')
a=s.index('                        cursor = matching_end')
s=s[:a]+'''                        if let Some(budget)=repeat_limit {
                            let mut confirmed=cursor;
                            let mut check=|end| {
                                confirmed=matching_end(source,confirmed,end,key,&value)?;
                                Ok(confirmed==end)
                            };
                            *ready=licanius_pyo3::output::repeat_flat_record(config.field_keys[0].bind(py), &value, limit, budget, Some(&mut check))?;
                            cursor=confirmed;
                        }
'''+s[a:]
s=s.replace('    if let (Some(limit), Some(value), [key])', '''    if let Some(rows)=ready { return Ok((report,Some((rows,).into_pyobject(py)?.unbind().into_any()))); }
    if let (Some(limit), Some(value), [key])''').replace('&value, row_number, limit)?','&value, row_number, limit,None)?')
p.write_text(s)
p=Path('crates/licanius-pyo3/src/output.rs')
s=p.read_text().replace('    limit: u64,\n) -> PyResult<Option<Py<PyList>>>','    limit: u64,\n    mut check: Option<&mut dyn FnMut(usize) -> PyResult<bool>>,\n) -> PyResult<Option<Py<PyList>>>')
s=s.replace('    let output = if cfg!(Py_GIL_DISABLED) {','''    if let Some(test)=check.as_mut() && !test(1024)? {return Ok(None);}
    let output = if cfg!(Py_GIL_DISABLED) {''',1)
s=s.replace('        copies::extend(&output, &template, count - start)?;', '''        if let Some(test)=check.as_mut() {
            let mut i = start;
            let mut end=1024;
            loop {
                copies::extend(&output,&template,end-i)?;
                if end==count {break;}
                i=end;
                end=(end+BLOCK).min(count);
                if !test(end)? {return Ok(None);}
            }
        }else{
            copies::extend(&output, &template, count - start)?;
        }'''.replace('BLOCK',{'small':'64','medium':'512','large':'4096'}[sys.argv[1]]))
p.write_text(s)

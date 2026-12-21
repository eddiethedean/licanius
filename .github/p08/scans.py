from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
a=s.index('    for index in start..limit {')
b=s.index('    Ok(limit)',a)
case=sys.argv[1]
if case=='profile':
    s=s.replace('    let mut uniform = None;', '''    let timing = std::time::Instant::now();
    let mut uniform = None;''').replace('    let report = render_row_report(py, &workspace, schema, workspace.managed_bytes)?;', '''    let elapsed = timing.elapsed();
    let report = render_row_report(py, &workspace, schema, workspace.managed_bytes)?;''').replace('        return Ok((report, Some((rows,).into_pyobject(py)?.unbind().into_any())));','''        eprintln!("profile {} {} {}",row_number,elapsed.as_nanos(),timing.elapsed().as_nanos());
        return Ok((report, Some((rows,).into_pyobject(py)?.unbind().into_any())));''')
else:
    body=s[s.index('        let row = unsafe {',a):b-6].replace('if single_value(&dict, key) != Some(checked.as_ptr()) {','''let mut pos=0;
        let mut k=std::ptr::null_mut();
        let mut v=std::ptr::null_mut();
        if unsafe {ffi::PyDict_Next(dict.as_ptr(),&mut pos,&mut k,&mut v)}==0 || k!=key || v!=checked.as_ptr() || unsafe {size(dict.as_ptr())}!=1 {''')
    intro='''    let size:ffi::lenfunc=unsafe {std::mem::transmute(ffi::PyType_GetSlot(py.get_type::<PyDict>().as_type_ptr(),ffi::Py_mp_length))};
'''
    if case=='slots':
        s=s[:a]+intro+s[a:s.index('        let row = unsafe {',a)]+body+'    }\n'+s[b:]
    else:
        s=s[:a]+intro+'''    let mut index=start;
    while index + 4 <= limit {
        if (index-1)%1024==0 {py.check_signals()?;}
''' + (body+'        index+=1;\n')*4+'    }\n    let start=index;\n'+s[a:]
p.write_text(s)

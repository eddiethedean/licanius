from pathlib import Path
p=Path('crates/licanius-pyo3/src/output.rs')
s=p.read_text().replace('        copies::extend(&output, &template, count - start)?;', '''        let combined = PyDict::new(py);
        combined.set_item(key, value)?;
        copies::extend(&output, &combined, count / 2 - start)?;
        copies::extend(&output, &template, count - count / 2)?;''')
p.write_text(s)

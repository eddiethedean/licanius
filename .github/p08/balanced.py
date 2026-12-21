from pathlib import Path
p=Path('crates/licanius-pyo3/src/output/copies.rs')
s=p.read_text()
s=s[:s.index('    let stride =')] + '''    for offset in 0..32usize {
        let i = offset + 1;
        let denom = 2 << i.ilog2();
        let index = n * (2 * (i ^ (denom / 2)) + 1) / denom;
''' + s[s.index('        let other ='):]
p.write_text(s.replace('    const MAX_SWAPS: usize = 8;', ''))

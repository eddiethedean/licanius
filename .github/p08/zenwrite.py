from pathlib import Path
import sys
p=Path('crates/licanius-pyo3/src/output/copies.rs')
s=p.read_text()
mode=sys.argv[1]
s=s.replace('    remaining: isize,','    remaining: isize,\n    last: usize,')
s=s.replace('        ffi::PyDict_Copy((*state).template)','''        let item = ffi::PyDict_Copy((*state).template);
        let here = item as usize;
        let stride = here.wrapping_sub((*state).last);
        (*state).last = here;
        if stride as isize == 64 || stride as isize == -64 {
            let hint = here.wrapping_add(stride.wrapping_mul(DISTANCE));
            core::arch::asm!("prefetchw [{0}]",in(reg) hint,options(nostack,preserves_flags,readonly));
        }
        item'''.replace('DISTANCE',{'near':'2','ahead':'6','far':'12'}[mode]))
p.write_text(s)

//! Measure native compilation and check that serial regex scans reuse their reservations.
use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};

use arrow_array::{RecordBatch, StringArray};
use licanius_core::{
    ArrowExecution, CompiledSchema, ErrorCode, FieldRules, FieldSpec, Member, PrimitiveType,
    ScalarRuleDeclaration, WorkspacePlan,
};

struct CountingAllocator;

#[global_allocator]
static ALLOCATOR: CountingAllocator = CountingAllocator;
static LIVE: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);
static REQUESTS: AtomicUsize = AtomicUsize::new(0);

fn allocated(pointer: *mut u8, previous: usize, size: usize) {
    if !pointer.is_null() {
        REQUESTS.fetch_add(1, Relaxed);
        let live = if size >= previous {
            LIVE.fetch_add(size - previous, Relaxed) + (size - previous)
        } else {
            LIVE.fetch_sub(previous - size, Relaxed) - (previous - size)
        };
        PEAK.fetch_max(live, Relaxed);
    }
}

// SAFETY: All operations forward their original arguments to System. The
// counters only observe successful allocation sizes and matching deallocations.
unsafe impl GlobalAlloc for CountingAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        // SAFETY: The caller supplies the layout required by GlobalAlloc.
        let pointer = unsafe { System.alloc(layout) };
        allocated(pointer, 0, layout.size());
        pointer
    }

    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        // SAFETY: The caller supplies the layout required by GlobalAlloc.
        let pointer = unsafe { System.alloc_zeroed(layout) };
        allocated(pointer, 0, layout.size());
        pointer
    }

    unsafe fn realloc(&self, pointer: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        // SAFETY: The pointer, layout and new size satisfy the caller's contract.
        let pointer = unsafe { System.realloc(pointer, layout, size) };
        allocated(pointer, layout.size(), size);
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        LIVE.fetch_sub(layout.size(), Relaxed);
        // SAFETY: The pointer belongs to System with this layout.
        unsafe { System.dealloc(pointer, layout) };
    }
}

struct Measurement {
    peak_bytes: usize,
    retained_bytes: usize,
    allocation_requests: usize,
}

// These windows each run on a single thread. The returned result stays live
// while the final allocation count is read.
fn measure<T>(call: impl FnOnce() -> T) -> (T, Measurement) {
    let before = LIVE.load(Relaxed);
    let requests = REQUESTS.load(Relaxed);
    PEAK.store(before, Relaxed);
    let result = call();
    let measurement = Measurement {
        peak_bytes: PEAK.load(Relaxed) - before,
        retained_bytes: LIVE.load(Relaxed) - before,
        allocation_requests: REQUESTS.load(Relaxed) - requests,
    };
    (result, measurement)
}

fn text_field(name: String) -> FieldSpec {
    FieldSpec {
        name,
        primitive: PrimitiveType::Utf8,
        nullable: false,
        lower: None,
        upper: None,
        rules: FieldRules::default(),
    }
}

fn compile(pattern: &str, cardinality: usize) -> CompiledSchema {
    let rules = ScalarRuleDeclaration {
        pattern: Some((pattern.into(), true)),
        membership: (cardinality != 0).then(|| {
            (0..cardinality)
                .map(|index| Member::Text(format!("token{index:04}")))
                .collect()
        }),
        ..Default::default()
    };
    CompiledSchema::with_scalar_rules(vec![text_field("text".into())], vec![], vec![Some(rules)])
        .unwrap()
}

fn measure_compile(pattern: &str, cardinality: usize) {
    let (schema, measurement) = measure(|| compile(pattern, cardinality));
    println!(
        "{{\"case\":\"compile\",\"pattern\":\"{pattern}\",\"members\":{cardinality},\
         \"peak_live_bytes\":{},\"retained_schema_bytes\":{},\"peak_above_retained_bytes\":{},\
         \"retained_rule_bytes\":{},\"pattern_states\":{},\"allocation_requests\":{}}}",
        measurement.peak_bytes,
        measurement.retained_bytes,
        measurement.peak_bytes - measurement.retained_bytes,
        schema.prepared_scalar_bytes(),
        schema.max_pattern_states(),
        measurement.allocation_requests,
    );
}

fn verify_scan_allocations(pattern: &str, valid: &str, invalid: &str, long_nonmatch: &str) {
    let schema = compile(pattern, 0);
    let values = (0..2048).map(|index| match index {
        2047 => long_nonmatch,
        _ if index % 4 == 0 => valid,
        _ => invalid,
    });
    let batch = RecordBatch::try_new(
        schema.arrow_schema(),
        vec![Arc::new(StringArray::from_iter_values(values))],
    )
    .unwrap();
    for cap in [0, 100, 1025] {
        let plan = WorkspacePlan::for_arrow_schema(&schema, cap, 1, true).unwrap();
        let (mut execution, _issues) =
            ArrowExecution::try_new(&schema, cap, 1, true, plan.required_bytes).unwrap();
        let (result, measurement) = measure(|| execution.add_batch(&batch));
        result.unwrap();
        assert_eq!(measurement.allocation_requests, 0);
        let report = execution.finish().unwrap();
        assert_eq!(report.rows_examined, 2048);
        assert_eq!(report.error_count, 1536);
        assert_eq!(report.samples.len(), cap);
        for (sample, row) in report
            .samples
            .iter()
            .zip((0..2048).filter(|row| row % 4 != 0))
        {
            assert_eq!((sample.row, sample.code), (row, ErrorCode::PatternMismatch));
        }
        println!(
            "{{\"case\":\"scan\",\"rows\":2048,\"max_errors\":{cap},\"managed_bytes\":{},\
             \"pattern_scratch_bytes\":{},\"allocation_requests\":{}}}",
            report.plan.required_bytes, report.plan.pattern_bytes, measurement.allocation_requests,
        );
    }
}

fn compile_patch_aggregate() -> CompiledSchema {
    let fields = (0..160).map(|i| text_field(format!("field{i}"))).collect();
    let declarations = (0..160)
        .map(|i| {
            let (pattern, membership) = if i < 32 {
                let values = (0..64)
                    .map(|member| {
                        use std::fmt::Write;
                        let mut value = String::with_capacity(3900);
                        value.extend(std::iter::repeat_n('a', 3898));
                        write!(value, "{member:02}").unwrap();
                        Member::Text(value)
                    })
                    .collect();
                ("a+[0-9]{2}", Some(values))
            } else {
                ("[a-z]+[0-9]*", None)
            };
            Some(ScalarRuleDeclaration {
                pattern: Some((pattern.into(), true)),
                membership,
                ..Default::default()
            })
        })
        .collect();
    CompiledSchema::with_scalar_rules(fields, vec![], declarations).unwrap()
}

fn main() {
    if std::env::args().nth(1).as_deref() == Some("--patch") {
        for pattern in ["[a-z][a-z0-9_]*", "[0-9a-fé中💡é]{24}[p-z]?"] {
            measure_compile(pattern, 0);
        }
        let (schema, measurement) = measure(compile_patch_aggregate);
        println!(
            "{{\"case\":\"compile_aggregate\",\"fields\":160,\"peak_live_bytes\":{},\
             \"retained_schema_bytes\":{},\"retained_rule_bytes\":{},\"allocation_requests\":{}}}",
            measurement.peak_bytes,
            measurement.retained_bytes,
            schema.prepared_scalar_bytes(),
            measurement.allocation_requests,
        );
        println!("{{\"case\":\"scan_pattern\",\"pattern\":\"[a-z][a-z0-9_]*\"}}");
        let mut long_nonmatch = "a".repeat(65_535);
        long_nonmatch.push('!');
        verify_scan_allocations("[a-z][a-z0-9_]*", "user_1000", "Bad!", &long_nonmatch);
        println!("{{\"case\":\"scan_pattern\",\"pattern\":\"[ab]*a[ab]{{16}}\"}}");
        let valid = format!("bba{}", "b".repeat(16));
        verify_scan_allocations("[ab]*a[ab]{16}", &valid, "bbbbb", &"b".repeat(65_536));
        return;
    }
    for cardinality in [2, 32, 1024, 4096] {
        measure_compile("token[0-9]{4}", cardinality);
    }
    measure_compile("a{32768}", 0);
    verify_scan_allocations("(a+)+z", "az", "aaaa", &"a".repeat(65_536));
}

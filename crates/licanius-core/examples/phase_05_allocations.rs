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

fn compile(pattern: &str, cardinality: usize) -> CompiledSchema {
    let field = FieldSpec {
        name: "text".into(),
        primitive: PrimitiveType::Utf8,
        nullable: false,
        lower: None,
        upper: None,
        rules: FieldRules::default(),
    };
    let rules = ScalarRuleDeclaration {
        pattern: Some((pattern.into(), true)),
        membership: (cardinality != 0).then(|| {
            (0..cardinality)
                .map(|index| Member::Text(format!("token{index:04}")))
                .collect()
        }),
        ..Default::default()
    };
    CompiledSchema::with_scalar_rules(vec![field], vec![], vec![Some(rules)]).unwrap()
}

fn measure_compile(pattern: &str, cardinality: usize) {
    let (schema, measurement) = measure(|| compile(pattern, cardinality));
    println!(
        "{{\"case\":\"compile\",\"pattern\":{pattern:?},\"members\":{cardinality},\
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

fn verify_scan_allocations() {
    let schema = compile("(a+)+z", 0);
    let long_nonmatch = "a".repeat(65_536);
    let values = (0..2048).map(|index| match index {
        2047 => long_nonmatch.as_str(),
        _ if index % 4 == 0 => "az",
        _ => "aaaa",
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

fn main() {
    for cardinality in [2, 32, 1024, 4096] {
        measure_compile("token[0-9]{4}", cardinality);
    }
    measure_compile("a{32768}", 0);
    verify_scan_allocations();
}

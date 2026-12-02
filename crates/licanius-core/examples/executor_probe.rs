//! Compare setup and reuse for two executor designs on the same UInt64 reduction.
use rayon::prelude::*;
use std::{hint::black_box, thread, time::Instant};

fn count(values: &[u64]) -> usize {
    values.iter().fold(0, |count, &value| {
        count + usize::from(value.wrapping_sub(1) > 999_999_999)
    })
}

fn main() {
    let values: Vec<u64> = (1..=5_000_000).collect();
    println!("executor,batches,elapsed_ns");
    for batches in [1, 16] {
        let values = if batches == 16 {
            &values[..1_000_000]
        } else {
            &values
        };
        let partition_len = values.len() / 4;
        for executor in ["scoped_std", "scoped_rayon"] {
            for _ in 0..7 {
                let started = Instant::now();
                let failures = if executor == "scoped_std" {
                    (0..batches)
                        .map(|_| {
                            thread::scope(|scope| {
                                let handles: Vec<_> = black_box(values)
                                    .chunks(partition_len)
                                    .map(|chunk| scope.spawn(|| count(chunk)))
                                    .collect();
                                handles
                                    .into_iter()
                                    .map(|handle| handle.join().unwrap())
                                    .sum::<usize>()
                            })
                        })
                        .sum::<usize>()
                } else {
                    rayon::ThreadPoolBuilder::new()
                        .num_threads(4)
                        .build_scoped(
                            |thread| thread.run(),
                            |pool| {
                                (0..batches)
                                    .map(|_| {
                                        pool.install(|| {
                                            black_box(values)
                                                .par_chunks(partition_len)
                                                .map(count)
                                                .sum::<usize>()
                                        })
                                    })
                                    .sum::<usize>()
                            },
                        )
                        .unwrap()
                };
                let ns = started.elapsed().as_nanos();
                assert_eq!(failures, 0);
                println!("{executor},{batches},{ns}");
            }
        }
    }
}

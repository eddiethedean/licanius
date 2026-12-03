//! Runtime dispatch for contiguous, fully valid UInt64 two-sided ranges.
#![allow(unsafe_code)]

use crate::arrow_kernels::RangeKernel;

pub(crate) const PORTABLE: u8 = 1;
#[cfg(target_arch = "aarch64")]
const NEON: u8 = 2;
#[cfg(target_arch = "x86_64")]
const AVX2: u8 = 4;

pub(crate) type Reducer<T> = fn(&[T], T, T) -> usize;

pub(crate) fn u64_reducer(lo: u64, hi: u64, len: usize, native: bool) -> (Reducer<u64>, u8) {
    if native && !cfg!(feature = "portable-only") && len >= 256 && lo != u64::MIN && hi != u64::MAX
    {
        #[cfg(target_arch = "aarch64")]
        if std::arch::is_aarch64_feature_detected!("neon") {
            return (neon, NEON);
        }
        #[cfg(target_arch = "x86_64")]
        if std::arch::is_x86_feature_detected!("avx2") {
            return (avx2, AVX2);
        }
    }
    (u64::count, PORTABLE)
}

#[cfg(target_arch = "aarch64")]
fn neon(values: &[u64], lo: u64, hi: u64) -> usize {
    // SAFETY: callers can obtain this private function only after runtime
    // feature detection in u64_reducer.
    unsafe { neon_count(values, lo, hi - lo) }
}

#[cfg(target_arch = "aarch64")]
#[target_feature(enable = "neon")]
fn neon_count(values: &[u64], lo: u64, width: u64) -> usize {
    use std::arch::aarch64::*;

    let minimum = vdupq_n_u64(lo);
    let maximum = vdupq_n_u64(width);
    let mut counts = [vdupq_n_u64(0); 4];
    let mut chunks = values.chunks_exact(8);
    for block in &mut chunks {
        for (pair, count) in counts.iter_mut().enumerate() {
            // SAFETY: pair ranges from 0 through 3, so each two-lane load
            // is contained in the initialized eight-element slice. NEON
            // loads permit unaligned addresses.
            let input = unsafe { vld1q_u64(block.as_ptr().add(pair * 2)) };
            let bad = vcgtq_u64(vsubq_u64(input, minimum), maximum);
            // The comparison yields all ones for true. Subtraction adds one
            // per failing lane, and counts are bounded by the input length.
            *count = vsubq_u64(*count, bad);
        }
    }
    let count = vaddvq_u64(vaddq_u64(
        vaddq_u64(counts[0], counts[1]),
        vaddq_u64(counts[2], counts[3]),
    )) as usize;
    count + scalar_tail(chunks.remainder(), lo, width)
}

#[cfg(target_arch = "x86_64")]
fn avx2(values: &[u64], lo: u64, hi: u64) -> usize {
    // SAFETY: callers can obtain this private function only after runtime
    // feature detection in u64_reducer, which also checks OS AVX support.
    unsafe { avx2_count(values, lo, hi - lo) }
}

#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "avx2")]
fn avx2_count(values: &[u64], lo: u64, width: u64) -> usize {
    use std::arch::x86_64::*;

    let sign = _mm256_set1_epi64x(i64::MIN);
    let minimum = _mm256_set1_epi64x(lo as i64);
    let maximum = _mm256_set1_epi64x((width ^ (1u64 << 63)) as i64);
    let mut counts = [_mm256_setzero_si256(); 4];
    let mut chunks = values.chunks_exact(16);
    for block in &mut chunks {
        for (quartet, count) in counts.iter_mut().enumerate() {
            // SAFETY: quartet ranges from 0 through 3, so each unaligned
            // four-lane load fits the initialized sixteen-element slice.
            let input = unsafe { _mm256_loadu_si256(block.as_ptr().add(quartet * 4).cast()) };
            // Flip the sign bit to translate unsigned ordering to signed ordering.
            let displaced = _mm256_xor_si256(_mm256_sub_epi64(input, minimum), sign);
            let bad = _mm256_cmpgt_epi64(displaced, maximum);
            *count = _mm256_sub_epi64(*count, bad);
        }
    }
    let count = _mm256_add_epi64(
        _mm256_add_epi64(counts[0], counts[1]),
        _mm256_add_epi64(counts[2], counts[3]),
    );
    let mut lanes = [0u64; 4];
    // SAFETY: lanes provides 32 writable bytes and storeu permits unaligned addresses.
    unsafe { _mm256_storeu_si256(lanes.as_mut_ptr().cast(), count) };
    lanes.into_iter().sum::<u64>() as usize + scalar_tail(chunks.remainder(), lo, width)
}

#[cfg(any(target_arch = "aarch64", target_arch = "x86_64"))]
fn scalar_tail(values: &[u64], lo: u64, width: u64) -> usize {
    values
        .iter()
        .filter(|&&value| value.wrapping_sub(lo) > width)
        .count()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ranged_count_matches_scalar_at_every_offset_and_tail() {
        let mut state = 0x0037_1114_u64;
        let values: Vec<_> = (0..512)
            .map(|i| {
                state ^= state << 13;
                state ^= state >> 7;
                state ^= state << 17;
                match i % 7 {
                    0 => 0,
                    1 => 1,
                    2 => i64::MAX as u64,
                    3 => i64::MAX as u64 + 1,
                    4 => u64::MAX - 1,
                    5 => u64::MAX,
                    _ => state,
                }
            })
            .collect();

        for (lo, hi) in [
            (1, 1),
            (1, u64::MAX - 1),
            (1, i64::MAX as u64),
            (i64::MAX as u64 + 1, u64::MAX - 1),
            (17, 99_999),
        ] {
            for offset in 0..64 {
                for tail in 0..16 {
                    let slice = &values[offset..offset + 256 + tail];
                    let expected = slice.iter().filter(|&&v| v < lo || v > hi).count();
                    for enabled in [false, true] {
                        let (reducer, flag) = u64_reducer(lo, hi, slice.len(), enabled);
                        if !enabled || cfg!(feature = "portable-only") {
                            assert_eq!(flag, PORTABLE);
                        }
                        #[cfg(target_arch = "aarch64")]
                        if enabled
                            && !cfg!(feature = "portable-only")
                            && std::arch::is_aarch64_feature_detected!("neon")
                        {
                            assert_eq!(flag, NEON);
                        }
                        #[cfg(target_arch = "x86_64")]
                        if enabled
                            && !cfg!(feature = "portable-only")
                            && std::arch::is_x86_feature_detected!("avx2")
                        {
                            assert_eq!(flag, AVX2);
                        }
                        assert_eq!(reducer(slice, lo, hi), expected);
                    }
                }
            }
        }
    }
}

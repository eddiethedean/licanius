//! Call-owned cache storage for repeated Arrow dictionary values.
use std::mem::size_of;

use crate::{CoreError, ErrorCode};

const KEYED_CACHE_SLOTS: usize = 64;
pub(crate) const DENSE_CACHE_SLOTS: usize = 128;

pub(crate) type Outcome = Option<Option<ErrorCode>>;

struct CacheStorage {
    keys: [usize; KEYED_CACHE_SLOTS],
    outcomes: [Outcome; DENSE_CACHE_SLOTS],
}

#[derive(Default)]
pub(crate) struct DictionaryCache(Vec<CacheStorage>);

pub(crate) enum DictionaryLookup<'a> {
    Dense(&'a mut [Outcome]),
    Keyed(KeyedLookup<'a>),
    Uncached,
}

pub(crate) struct KeyedLookup<'a>(&'a mut CacheStorage);

impl std::fmt::Debug for DictionaryCache {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("DictionaryCache")
            .field("bytes", &self.bytes())
            .finish()
    }
}

impl DictionaryCache {
    pub(crate) const RESERVED_BYTES: usize = if cfg!(feature = "dictionary-uncached") {
        0
    } else {
        size_of::<CacheStorage>()
    };

    pub(crate) fn try_new() -> Result<Self, CoreError> {
        let mut storage = Vec::new();
        if Self::RESERVED_BYTES != 0 {
            storage
                .try_reserve_exact(1)
                .map_err(|_| CoreError::Reservation("could not reserve dictionary outcomes"))?;
            storage.push(CacheStorage {
                keys: [usize::MAX; KEYED_CACHE_SLOTS],
                outcomes: [None; DENSE_CACHE_SLOTS],
            });
        }
        Ok(Self(storage))
    }

    pub(crate) fn bytes(&self) -> usize {
        self.0.capacity() * size_of::<CacheStorage>()
    }

    pub(crate) fn fits_dense(values_len: usize) -> bool {
        values_len <= DENSE_CACHE_SLOTS
    }

    pub(crate) fn prepare(&mut self, values_len: usize) -> DictionaryLookup<'_> {
        let Some(storage) = self.0.first_mut() else {
            return DictionaryLookup::Uncached;
        };
        if Self::fits_dense(values_len) {
            let dense = &mut storage.outcomes[..values_len];
            dense.fill(None);
            DictionaryLookup::Dense(dense)
        } else {
            DictionaryLookup::Keyed(Self::reset_keyed(storage))
        }
    }

    pub(crate) fn prepare_keyed(&mut self) -> Option<KeyedLookup<'_>> {
        self.0.first_mut().map(Self::reset_keyed)
    }

    fn reset_keyed(storage: &mut CacheStorage) -> KeyedLookup<'_> {
        storage.keys.fill(usize::MAX);
        KeyedLookup(storage)
    }
}

impl KeyedLookup<'_> {
    #[inline]
    pub(crate) fn keyed_outcome(
        &mut self,
        key: usize,
        evaluate: impl FnOnce() -> Option<ErrorCode>,
    ) -> Option<ErrorCode> {
        let storage = &mut self.0;
        let slot = key % KEYED_CACHE_SLOTS;
        if storage.keys[slot] != key {
            storage.keys[slot] = key;
            storage.outcomes[slot] = Some(evaluate());
        }
        storage.outcomes[slot].flatten()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keyed_cache_checks_collisions_and_resets_between_columns() {
        if DictionaryCache::RESERVED_BYTES == 0 {
            return;
        }
        let mut cache = DictionaryCache::try_new().unwrap();
        let mut storage = cache.prepare_keyed().unwrap();
        assert_eq!(
            storage.keyed_outcome(0, || Some(ErrorCode::LowerBound)),
            Some(ErrorCode::LowerBound)
        );
        assert_eq!(
            storage.keyed_outcome(0, || panic!("duplicate lookup")),
            Some(ErrorCode::LowerBound)
        );
        assert_eq!(storage.keyed_outcome(KEYED_CACHE_SLOTS, || None), None);
        assert_eq!(
            storage.keyed_outcome(0, || Some(ErrorCode::UpperBound)),
            Some(ErrorCode::UpperBound)
        );
        let mut storage = cache.prepare_keyed().unwrap();
        assert_eq!(storage.keyed_outcome(0, || None), None);
    }

    #[test]
    fn prepare_clears_dense_outcomes_after_keyed_use() {
        let mut cache = DictionaryCache::try_new().unwrap();
        if DictionaryCache::RESERVED_BYTES == 0 {
            assert!(matches!(cache.prepare(1), DictionaryLookup::Uncached));
            assert!(cache.prepare_keyed().is_none());
            return;
        }
        let DictionaryLookup::Keyed(mut keyed) = cache.prepare(DENSE_CACHE_SLOTS + 1) else {
            panic!("expected keyed lookup");
        };
        assert_eq!(
            keyed.keyed_outcome(0, || Some(ErrorCode::LowerBound)),
            Some(ErrorCode::LowerBound)
        );
        let DictionaryLookup::Dense(dense) = cache.prepare(1) else {
            panic!("expected dense lookup");
        };
        assert_eq!(dense, [None]);
        dense[0] = Some(None);
        let DictionaryLookup::Dense(dense) = cache.prepare(1) else {
            panic!("expected dense lookup");
        };
        assert_eq!(dense, [None]);
    }
}

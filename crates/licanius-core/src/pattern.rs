//! Bounded boolean matchers for text predicates.
use regex_automata::{
    MatchKind,
    dfa::onepass,
    nfa::thompson::{NFA, State, WhichCaptures},
    util::{primitives::StateID, syntax},
};
use std::mem::size_of;

use crate::CoreError;

pub const PATTERN_INPUT_BYTES: usize = 64 * 1024;
const NFA_BYTES: usize = 1024 * 1024;
// The builder's intermediate states can be larger than the finished NFA's.
// Bound the intermediate separately and check the finished matcher.
const NFA_BUILD_BYTES: usize = 4 * NFA_BYTES;
const DFA_BYTES: usize = 8 * 1024;
const MAX_DFA_NFA_STATES: usize = 256;

fn dfa_config(budget: usize) -> onepass::Config {
    onepass::Config::new()
        .match_kind(MatchKind::All)
        .size_limit(Some(budget))
}

#[derive(Debug, Clone)]
pub(crate) struct Pattern {
    source: String,
    engine: Engine,
}

#[derive(Debug, Clone)]
enum Engine {
    Search(NFA),
    Full(NFA),
    FullDfa(Box<onepass::DFA>),
}

impl PartialEq for Pattern {
    fn eq(&self, other: &Self) -> bool {
        self.source == other.source
            && matches!(self.engine, Engine::Search(_)) == matches!(other.engine, Engine::Search(_))
    }
}

impl Pattern {
    pub(crate) fn compile(source: String, full: bool) -> Result<Self, String> {
        let nfa = NFA::compiler()
            .configure(
                NFA::config()
                    .which_captures(WhichCaptures::None)
                    .nfa_size_limit(Some(NFA_BUILD_BYTES)),
            )
            .syntax(syntax::Config::new().nest_limit(64))
            .build(&source)
            .map_err(|_| "invalid, unsupported or oversized regular expression".to_owned())?;
        if nfa.memory_usage() > NFA_BYTES {
            return Err("compiled regular expression exceeds its size limit".into());
        }
        Ok(Self {
            source,
            engine: if full {
                Engine::Full(nfa)
            } else {
                Engine::Search(nfa)
            },
        })
    }

    /// Try a deterministic matcher only after the whole schema has been admitted.
    pub(crate) fn accelerate(&mut self, spare: usize) {
        let Engine::Full(nfa) = &self.engine else {
            return;
        };
        if nfa.states().len() > MAX_DFA_NFA_STATES || nfa.look_set_any().contains_word_unicode() {
            return;
        }
        // The DFA references the original NFA. Charge the table and its owner
        // as additional compiled storage, and skip undersized reservations.
        let Some(budget) = spare.min(DFA_BYTES).checked_sub(size_of::<onepass::DFA>()) else {
            return;
        };
        let Ok(table) = onepass::Builder::new()
            .configure(dfa_config(budget))
            .build_from_nfa(nfa.clone())
        else {
            return;
        };
        if table.memory_usage() > budget {
            return;
        }
        self.engine = Engine::FullDfa(Box::new(table));
    }

    pub(crate) fn retained_bytes(&self) -> usize {
        self.source.capacity()
            + match &self.engine {
                Engine::Search(nfa) | Engine::Full(nfa) => nfa.memory_usage(),
                Engine::FullDfa(dfa) => {
                    size_of::<onepass::DFA>() + dfa.memory_usage() + dfa.get_nfa().memory_usage()
                }
            }
    }

    pub(crate) fn states(&self) -> usize {
        match &self.engine {
            Engine::Search(nfa) | Engine::Full(nfa) => nfa.states().len(),
            Engine::FullDfa(dfa) => dfa.get_nfa().states().len(),
        }
    }

    pub(crate) fn matches(
        &self,
        text: &str,
        scratch: &mut PatternScratch,
    ) -> Result<bool, CoreError> {
        let bytes = text.as_bytes();
        let n = self.states();
        let scratch = scratch.0.get_mut(..n * 4).ok_or(CoreError::InvalidOption(
            "regex scratch is too small for the compiled pattern",
        ))?;
        let (nfa, full) = match &self.engine {
            Engine::Search(nfa) => (nfa, false),
            Engine::Full(nfa) => (nfa, true),
            Engine::FullDfa(dfa) => {
                // Compilation disabled captures, so this cache has no heap
                // storage. The one-pass engine starts at byte zero. MatchKind::All
                // retains the longest match, including alternatives ending there.
                let mut cache = dfa.create_cache();
                return Ok(dfa
                    .find(&mut cache, text)
                    .is_some_and(|found| found.end() == bytes.len()));
            }
        };
        let (arena, rest) = scratch.split_at_mut(n * 2);
        let (mut current, mut next) = (StateSet::new(arena), StateSet::new(rest));
        next.clear();
        current.clear();
        for at in 0..=bytes.len() {
            if at == 0 || (!full && text.is_char_boundary(at)) {
                current.insert(nfa.start_anchored());
            }
            let mut cursor = 0;
            // The queue also visits the epsilon closure at this byte position.
            // Each state is inserted once, including in an epsilon cycle.
            while cursor < current.len {
                let id = current.ids[cursor];
                cursor += 1;
                let consuming = match &nfa.states()[id.as_usize()] {
                    State::ByteRange { trans } => trans.matches(bytes, at).then_some(trans.next),
                    State::Sparse(trans) => trans.matches(bytes, at),
                    State::Dense(trans) => trans.matches(bytes, at),
                    State::Look { look, next } => {
                        if nfa.look_matcher().matches(*look, bytes, at) {
                            current.insert(*next);
                        }
                        None
                    }
                    State::Union { alternates } => {
                        for &alternative in alternates {
                            current.insert(alternative);
                        }
                        None
                    }
                    State::BinaryUnion { alt1, alt2 } => {
                        current.insert(*alt1);
                        current.insert(*alt2);
                        None
                    }
                    State::Capture { next, .. } => {
                        current.insert(*next);
                        None
                    }
                    State::Match { .. } if !full || at == bytes.len() => return Ok(true),
                    State::Fail | State::Match { .. } => None,
                };
                if let Some(id) = consuming {
                    next.insert(id);
                }
            }
            if full && next.len == 0 {
                break;
            }
            current.clear();
            std::mem::swap(&mut current, &mut next);
        }
        Ok(false)
    }
}

struct StateSet<'a> {
    ids: &'a mut [StateID],
    seen: &'a mut [StateID],
    len: usize,
}

impl<'a> StateSet<'a> {
    fn new(arena: &'a mut [StateID]) -> Self {
        let (ids, seen) = arena.split_at_mut(arena.len() / 2);
        Self { ids, seen, len: 0 }
    }

    fn clear(&mut self) {
        self.seen.fill(StateID::ZERO);
        self.len = 0;
    }

    fn insert(&mut self, id: StateID) {
        let slot = &mut self.seen[id.as_usize()];
        if *slot == StateID::ZERO {
            *slot = StateID::MAX;
            self.ids[self.len] = id;
            self.len += 1;
        }
    }
}

#[derive(Debug, Default)]
pub struct PatternScratch(Vec<StateID>);

impl PatternScratch {
    pub fn required_bytes(states: usize) -> Option<usize> {
        states.checked_mul(4 * size_of::<StateID>())
    }

    pub fn try_new(states: usize) -> Result<Self, CoreError> {
        let slots = states.checked_mul(4).ok_or(CoreError::WorkspaceOverflow)?;
        let mut arena = Vec::new();
        arena
            .try_reserve_exact(slots)
            .map_err(|_| CoreError::Reservation("could not reserve regex search states"))?;
        arena.resize(slots, StateID::ZERO);
        Ok(Self(arena))
    }

    pub fn bytes(&self) -> usize {
        self.0.capacity() * size_of::<StateID>()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn deterministic_full_matches_agree_with_thompson_at_end_of_input() {
        let mut values = vec![String::new()];
        for _ in 0..3 {
            let extended: Vec<_> = values
                .iter()
                .flat_map(|prefix| {
                    ['a', 'b', 'é', '\0', '\r', '\n'].map(|ch| format!("{prefix}{ch}"))
                })
                .collect();
            values.extend(extended);
        }
        for source in [
            "",
            "a|ab",
            "a*?",
            "(?:a?|ab)*",
            "(?s:.)+",
            r"(?mR:^a$)",
            r"\Aa?\z",
            r"(?-u:\b)a",
            r"\p{Greek}|é",
            r"[a-z][a-z0-9_]*",
        ] {
            let reference = Pattern::compile(source.into(), true).unwrap();
            let mut fast = reference.clone();
            fast.accelerate(64 * 1024);
            assert_eq!(reference, fast);
            let mut scratch = PatternScratch::try_new(reference.states()).unwrap();
            for value in &values {
                assert_eq!(
                    reference.matches(value, &mut scratch),
                    fast.matches(value, &mut scratch),
                    "{source:?} on {value:?}"
                );
            }
        }
    }

    #[test]
    fn optional_tables_respect_headroom_and_preserve_fallbacks() {
        for (source, full) in [
            (r"\b[a-z][a-z0-9_]*\b", true),
            ("x{300}", true),
            ("[ab]*a[ab]{16}", true),
            ("[a-z]+", false),
        ] {
            let mut pattern = Pattern::compile(source.into(), full).unwrap();
            pattern.accelerate(64 * 1024);
            assert!(!matches!(pattern.engine, Engine::FullDfa(_)));
        }
        let mut pattern = Pattern::compile("[a-z][a-z0-9_]*".into(), true).unwrap();
        let original = pattern.retained_bytes();
        pattern.accelerate(0);
        assert!(pattern.retained_bytes() <= original);
    }

    #[test]
    fn release_patterns_cover_acceleration_and_compile_size_fallback() {
        for source in [
            "[a-z][a-z0-9_]*",
            "[0-9a-fé中💡é]+",
            "[é中💡é]+!",
            "[aé中💡]+",
        ] {
            let mut pattern = Pattern::compile(source.into(), true).unwrap();
            pattern.accelerate(DFA_BYTES);
            let Engine::FullDfa(dfa) = pattern.engine else {
                panic!("{source} should use the DFA");
            };
            assert_eq!(dfa.create_cache().memory_usage(), 0);
        }

        let mut pattern = Pattern::compile("[0-9a-fé中💡é]{24}[p-z]?".into(), true).unwrap();
        let Engine::Full(nfa) = &pattern.engine else {
            unreachable!()
        };
        assert!(nfa.states().len() <= MAX_DFA_NFA_STATES);
        let error = onepass::Builder::new()
            .configure(dfa_config(DFA_BYTES))
            .build_from_nfa(nfa.clone())
            .unwrap_err();
        assert!(error.to_string().contains("size limit"));
        pattern.accelerate(DFA_BYTES);
        assert!(matches!(pattern.engine, Engine::Full(_)));
    }
}

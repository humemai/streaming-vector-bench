//! What the driver holds around the calls of one handle when two threads call it and the adapter may not be called that way: a
//! reader-writer lock, searches as readers and writes as writers, as a database would do it. An adapter that claims
//! "search_beside_write" gets no lock, unless its maintenance must not run beside a call: then the lock keeps the searches out of it.
//! `run --two-threads 1` and `conformance` hold it.
use crate::ffi::Caps;
use std::sync::{Mutex, RwLock, RwLockReadGuard, RwLockWriteGuard};
use std::time::{Duration, Instant};

pub(crate) struct Gate {
    lock: RwLock<()>,
    pub gated: bool,
    /// when a probe held the lock (from, to): that time is not part of the measure
    probes: Mutex<Vec<(Instant, Instant)>>,
}
impl Gate {
    pub fn new(caps: &Caps) -> Gate {
        Gate {
            lock: RwLock::new(()),
            gated: !caps.search_beside_write || (caps.maintain && !caps.maintain_concurrent),
            probes: Mutex::new(Vec::new()),
        }
    }
    pub fn search(&self) -> Option<RwLockReadGuard<'_, ()>> {
        self.gated
            .then(|| self.lock.read().unwrap_or_else(|e| e.into_inner()))
    }
    pub fn write(&self) -> Option<RwLockWriteGuard<'_, ()>> {
        self.gated
            .then(|| self.lock.write().unwrap_or_else(|e| e.into_inner()))
    }
    /// An untimed search from the writing thread. Under the lock it takes the writer's side (the adapter may not take two searches at
    /// once), and what a measured search waits for it is taken out of its latency.
    pub fn probe<T>(&self, f: impl FnOnce() -> T) -> T {
        let _g = self.write();
        let t = Instant::now();
        let r = f();
        if self.gated {
            // recorded before the lock is given up, so a search that waited for it sees it
            self.held().push((t, Instant::now()));
        }
        r
    }
    fn held(&self) -> std::sync::MutexGuard<'_, Vec<(Instant, Instant)>> {
        self.probes.lock().unwrap_or_else(|e| e.into_inner())
    }
    /// How much of a search's wait for the lock, from `from` to `to`, was a probe holding it. One searcher, so its waits do not go
    /// back in time: a probe that ended before `from` is forgotten.
    pub fn probed(&self, from: Instant, to: Instant) -> Duration {
        if !self.gated {
            return Duration::ZERO;
        }
        let mut held = self.held();
        held.retain(|p| p.1 > from);
        held.iter()
            .map(|p| p.1.min(to).saturating_duration_since(p.0.max(from)))
            .sum()
    }
}

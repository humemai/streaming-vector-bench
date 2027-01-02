//! The search thread of `run --two-threads 1`. The stream is that of the one-at-a-time test and operation `i` is due at the same time.
//! This thread sends the searches, the thread that runs `run` sends the writes, and each follows the stream's schedule. Both stop at every
//! checkpoint, before the burst, and at the end, where the slower one is waited for; the wait moves only the schedule of the thread that
//! waited.
//!
//! A search is timed from its due time, so the wait for the lock of an adapter without "search_beside_write" is part of it.
use crate::callstats::{self, Calls};
use crate::driver::{P99Limit, scored_ids};
use crate::ffi::Index;
use crate::gate::Gate;
use crate::memstat::ThreadClock;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering::SeqCst};
use std::sync::mpsc::{Receiver, Sender, channel};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};
use vector_stream::Res;
use vector_stream::data::K;
use vector_stream::score::Lat;

/// What the write thread has done, as far as the search thread needs it to judge a result.
pub(crate) struct Seen {
    /// for each id, the number (from 1) of its delete among the deletes, 0 while it is not deleted
    deleted_at: Vec<AtomicU32>,
    deletes: AtomicU32,
    /// the highest id that a write has been started for
    issued: AtomicU64,
}
impl Seen {
    /// Ids are 1..n at the load and count up from there; no id is used twice.
    pub fn new(n: usize, ops: usize) -> Seen {
        // written here, so that the pages are the driver's before the library is opened
        let deleted_at: Vec<AtomicU32> = (0..n + ops + 1).map(|_| AtomicU32::new(1)).collect();
        deleted_at.iter().for_each(|x| x.store(0, SeqCst));
        Seen {
            deleted_at,
            deletes: AtomicU32::new(0),
            issued: AtomicU64::new(n as u64),
        }
    }
    /// Before the add of `id` is called.
    pub fn add_started(&self, id: u32) {
        self.issued.store(id as u64, SeqCst);
    }
    /// After the delete of `id` has returned. One write thread.
    pub fn delete_returned(&self, id: u32) {
        let seq = self.deletes.load(SeqCst) + 1;
        self.deleted_at[id as usize].store(seq, SeqCst);
        self.deletes.store(seq, SeqCst);
    }
    /// The deletes that have returned so far: read before a search starts.
    fn deletes(&self) -> u32 {
        self.deletes.load(SeqCst)
    }
    /// The rows of a result that break the rules: a repeat, an id that no write was started for, and an id whose delete had returned
    /// before the search started (`before`). A delete that ran beside the search may or may not show.
    fn violations(&self, ids: &[u64], before: u32) -> u64 {
        let ok = scored_ids(ids);
        let issued = self.issued.load(SeqCst);
        let bad = ok
            .iter()
            .filter(|id| {
                let id = **id as u64;
                id == 0 || id > issued || {
                    let at = self.deleted_at[id as usize].load(SeqCst);
                    at != 0 && at <= before
                }
            })
            .count();
        (ids.len() - ok.len() + bad) as u64
    }
}

/// What both threads hold.
pub(crate) struct Shared {
    pub gate: Gate,
    pub seen: Seen,
    /// the untimed work that moves both schedules (checkpoints and the burst), in nanoseconds
    pub untimed_ns: AtomicU64,
    /// either thread gave up: the other one stops before its next operation
    pub stop: AtomicBool,
}
impl Shared {
    pub fn new(gate: Gate, seen: Seen) -> Shared {
        Shared {
            gate,
            seen,
            untimed_ns: AtomicU64::new(0),
            stop: AtomicBool::new(false),
        }
    }
}

/// When operation `i` is due, from the start of the stream: `skipped` operations before it had no due time (the burst), `untimed` moves
/// both schedules, and `waited` is how long this thread has waited for the other one.
pub(crate) fn due(
    rate: f64,
    i: usize,
    skipped: usize,
    untimed: Duration,
    waited: Duration,
) -> Duration {
    if rate > 0.0 {
        Duration::from_secs_f64((i - skipped) as f64 / rate) + untimed + waited
    } else {
        Duration::ZERO
    }
}

/// The longest the search thread sleeps before it looks for a stop again.
const SLICE: Duration = Duration::from_millis(10);

/// What the search thread says when it has sent the searches of a stretch.
pub(crate) struct Arrived {
    pub at: Instant,
    /// how long probes have kept this thread from the index so far: its schedule is that much later
    pub blocked: Duration,
    /// every search up to the end of the stretch has returned
    pub complete: bool,
}

/// One stretch of the stream: the searches up to operation `until`.
pub(crate) struct Go {
    pub until: usize,
    pub start: Instant,
    pub skipped: usize,
    pub waited: Duration,
}

/// What the search thread is given, and what it gives back.
pub(crate) struct Searcher {
    /// (operation number in the stream, row of the query file), in stream order
    pub plan: Arc<Vec<(usize, usize)>>,
    pub queries: Arc<Vec<Vec<f32>>>,
    pub effort: f64,
    pub rate: f64,
    pub max_lag_s: Option<f64>,
    pub ops: usize,
    pub lat: Lat,
    pub calls: Calls,
    pub p99: Option<P99Limit>,
    pub violations: u64,
    /// searches sent, and the number of the last one
    pub done: usize,
    pub last_op: usize,
    /// this thread's CPU for the driver's own reads and notes around its calls
    pub read_cpu: f64,
    pub p99_stopped: bool,
    /// how long probes have kept this thread from the index: its schedule moves by that, and by nothing for a probe that ran beside it
    pub blocked: Duration,
    /// when the last search returned
    pub ended: Option<Instant>,
}
impl Searcher {
    fn stretches(
        &mut self,
        idx: &Index,
        shared: &Shared,
        go: Receiver<Go>,
        arrived: Sender<Arrived>,
    ) -> Res<()> {
        let clock = ThreadClock::of_this_thread();
        let thread = callstats::Thread::this();
        let mut own = Vec::<f32>::new();
        let mut next = 0;
        while let Ok(stretch) = go.recv() {
            while let Some(&(i, qi)) = self.plan.get(next).filter(|x| x.0 <= stretch.until) {
                if shared.stop.load(SeqCst) {
                    break;
                }
                next += 1;
                let untimed = Duration::from_nanos(shared.untimed_ns.load(SeqCst));
                let waited = stretch.waited + self.blocked;
                let due = due(self.rate, i, stretch.skipped, untimed, waited);
                if self.rate > 0.0 {
                    // in slices: a stop must not wait for the next search to become due
                    while let Some(wait) =
                        (stretch.start + due).checked_duration_since(Instant::now())
                        && !shared.stop.load(SeqCst)
                    {
                        std::thread::sleep(wait.min(SLICE));
                    }
                    // the run may have stopped meanwhile: this search was then not yet due
                    if shared.stop.load(SeqCst) {
                        break;
                    }
                }
                let r0 = clock.s();
                let (read_from, m0) = (Instant::now(), thread.mark());
                // a query is in the driver's memory, so it is always copied
                let v = callstats::ready(&self.queries[qi], false, &mut own);
                let m1 = thread.mark();
                self.calls.read(read_from, m0, m1);
                self.read_cpu += clock.s() - r0;
                let t = Instant::now();
                let guard = shared.gate.search();
                let locked = Instant::now();
                let gated = guard.is_some();
                let before = shared.seen.deletes();
                let (ids, _) = idx.search(v, K, self.effort)?;
                drop(guard);
                // checked inside the timed interval, as with one thread
                let bad = shared.seen.violations(&ids, before);
                let us = t.elapsed().as_micros() as u64;
                let sch = if self.rate > 0.0 {
                    stretch.start.elapsed().saturating_sub(due).as_micros() as u64
                } else {
                    us
                };
                self.ended = Some(Instant::now());
                let r1 = clock.s();
                let m2 = thread.mark();
                // the driver's own probe is not the library's doing: its share of the wait for the lock is taken out
                let probed = shared.gate.probed(t, locked);
                self.blocked += probed;
                let probe = probed.as_micros() as u64;
                // without a lock there is nothing to wait for
                let wait = if gated {
                    ((locked - t).as_micros() as u64).saturating_sub(probe)
                } else {
                    0
                };
                let (us, sch) = (us.saturating_sub(probe), sch.saturating_sub(probe));
                self.calls.call(us, m1, m2);
                self.read_cpu += clock.s() - r1;
                self.violations += bad;
                self.lat.push(us, sch, i, wait, 0);
                self.done += 1;
                self.last_op = i;
                if self.rate > 0.0 && self.max_lag_s.is_some_and(|s| sch as f64 > s * 1e6) {
                    shared.stop.store(true, SeqCst);
                }
                // on the last operation of the stream the full latency record decides the outcome
                if i < self.ops && self.p99.as_mut().is_some_and(|p| p.record(sch)) {
                    self.p99_stopped = true;
                    shared.stop.store(true, SeqCst);
                }
            }
            let now = Arrived {
                at: Instant::now(),
                blocked: self.blocked,
                complete: self.plan.get(self.done).is_none_or(|x| x.0 > stretch.until),
            };
            if arrived.send(now).is_err() {
                break;
            }
        }
        Ok(())
    }
}

/// The running search thread. It is stopped and joined on every way out of `run_cmd`.
pub(crate) struct SearchThread {
    shared: Arc<Shared>,
    go: Option<Sender<Go>>,
    arrived: Receiver<Arrived>,
    handle: Option<JoinHandle<Result<Searcher, String>>>,
}
impl SearchThread {
    /// Starts the thread; it waits for its first stretch. Returns its CPU clock too.
    pub fn start(
        idx: Arc<Index>,
        shared: Arc<Shared>,
        mut searcher: Searcher,
    ) -> Res<(SearchThread, ThreadClock)> {
        let (go, stretches) = channel();
        let (arrive, arrived) = channel();
        let (send_clock, clock) = channel();
        let theirs = shared.clone();
        let handle = std::thread::Builder::new()
            .name("search".into())
            .spawn(move || {
                let _ = send_clock.send(ThreadClock::of_this_thread());
                let r = searcher.stretches(&idx, &theirs, stretches, arrive);
                if r.is_err() {
                    theirs.stop.store(true, SeqCst);
                }
                r.map(|()| searcher).map_err(|e| e.to_string())
            })?;
        let thread = SearchThread {
            shared,
            go: Some(go),
            arrived,
            handle: Some(handle),
        };
        Ok((thread, clock.recv()?))
    }
    /// Sends the next stretch. A thread that has ended is found out by `wait`.
    pub fn go(&self, stretch: Go) {
        if let Some(go) = &self.go {
            let _ = go.send(stretch);
        }
    }
    /// When the searches of the stretch were all sent; None when the thread has ended with an error.
    pub fn wait(&self) -> Option<Arrived> {
        self.arrived.recv().ok()
    }
    /// Ends the thread after its stretch and returns what it measured.
    pub fn finish(mut self) -> Res<Searcher> {
        self.go = None;
        let handle = self.handle.take().ok_or("the search thread has ended")?;
        Ok(handle.join().map_err(|_| "the search thread panicked")??)
    }
}
impl Drop for SearchThread {
    fn drop(&mut self) {
        if let Some(handle) = self.handle.take() {
            self.shared.stop.store(true, SeqCst);
            self.go = None;
            let _ = handle.join();
        }
    }
}

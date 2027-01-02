// Searches beside writes, through include/bakeoff.h: one thread writes the study's kind of stream (adds, deletes of the oldest row,
// updates, a burst of deletes), `--searchers` threads search, and bk_maintain runs on its own thread where the adapter allows it.
// With --lock 1 a reader-writer lock is held around the writes and the searches: that run is what the run without it is compared with.
// An adapter that does not declare "search_beside_write" never promised two searches at once either, so under the lock its searches
// take it alone.
//
// A violation (exit status 1) is: a failed call; more than k results; an id twice in one result; an id never added; an id whose
// bk_remove (or the removing half of an update) had returned before the search started, with no add of it begun by the time the search ended; a
// distance that belongs to no vector the id had while the search ran (off with --dist-tol -1, for codes too coarse to check); an error text that another thread's failure changed. Also counted, and compared
// between the two runs by eye: rows not found by their own vector just after their write, and recall@10 at the end.
//
// A run in which no search ran, or (without the lock) none overlapped a write, showed nothing: INCONCLUSIVE, exit status 3.
//
// A run without a violation shows that these interleavings did not break the library. It does not show that none can.
#include <dlfcn.h>
#include <pthread.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <memory>
#include <random>
#include <string>
#include <thread>
#include <vector>

#include "../../include/bakeoff.h"

namespace {

struct Api {
#define F(n) decltype(&::n) n = nullptr
  F(bk_capabilities);
  F(bk_open);
  F(bk_build);
  F(bk_add);
  F(bk_update);
  F(bk_remove);
  F(bk_search);
  F(bk_maintain);
  F(bk_last_error);
  F(bk_close);
#undef F
} api;

struct Args {
  std::string adapter, params = "{}";
  uint32_t dim = 32, k = 10, searchers = 2;
  int metric = BK_METRIC_L2;
  uint64_t n = 4000, writes = 8000, seed = 1;
  double effort = 100, dist_tol = 1e-3;
  bool lock = false;
} args;

enum class Kind { Add, Remove, Update };
struct Op {
  Kind kind;
  uint64_t id;
  uint32_t version;  // of Add and Update: the index of the vector
};

struct Row {
  std::vector<uint32_t> vec;  // index into the pool, one per version (filled before the threads start)
  std::atomic<uint64_t> added{0};       // clock when the first add started
  std::atomic<uint64_t> removed{0};     // clock when bk_remove returned
  std::atomic<uint64_t> removing{0};    // clock when bk_remove started
  std::atomic<uint32_t> ver_started{0};  // newest version whose write has started
  std::atomic<uint32_t> ver_done{0};     // newest version whose write has returned
  // per version, clock (0: not yet): when the call that brings it in started, and when the call that takes it out returned. An update that is a
  // remove and an add leaves the row absent between the two.
  std::unique_ptr<std::atomic<uint64_t>[]> began, gone;
};

std::vector<float> pool;
std::vector<float> centres;
const float* vec(uint32_t i) { return pool.data() + (size_t)i * args.dim; }

uint32_t new_vector(std::mt19937_64& rng) {
  std::normal_distribution<float> g;
  const size_t c = rng() % (centres.size() / args.dim);
  const size_t at = pool.size() / args.dim;
  for (uint32_t i = 0; i < args.dim; ++i) pool.push_back(centres[c * args.dim + i] + 0.6f * g(rng));
  return (uint32_t)at;
}

double dist(const float* a, const float* b) {
  double l2 = 0, ab = 0, aa = 0, bb = 0;
  for (uint32_t i = 0; i < args.dim; ++i) {
    const double d = (double)a[i] - b[i];
    l2 += d * d;
    ab += (double)a[i] * b[i];
    aa += (double)a[i] * a[i];
    bb += (double)b[i] * b[i];
  }
  return args.metric == BK_METRIC_L2 ? l2 : 1.0 - ab / std::sqrt(aa * bb);
}

std::atomic<uint64_t> clk{1};
std::atomic<uint64_t> writes_done{0};
std::unique_ptr<std::atomic<uint64_t>[]> write_start, write_end;  // per write, the clock around its calls (0: not yet)

// Whether one of the writes from `first` on (the ones before it had returned when the search started) was running at some time in [t0, t1].
bool overlaps_a_write(uint64_t first, size_t writes, uint64_t t0, uint64_t t1) {
  for (uint64_t i = first; i < writes; ++i) {
    const uint64_t start = write_start[i].load();
    if (start == 0 || start > t1) return false;
    uint64_t end;  // a write that has started always publishes it: wait, rather than guess whether it had ended before t0
    while ((end = write_end[i].load()) == 0) std::this_thread::yield();
    if (end > t0) return true;
  }
  return false;
}
std::atomic<uint64_t> last_written{UINT64_MAX};
std::atomic<bool> stop{false}, go{false};
std::atomic<bool> broken{false};  // a call returned BK_E_INTERNAL: only bk_close may follow (bakeoff.h)

struct Counts {
  std::atomic<uint64_t> searches{0}, overlapping{0}, failed{0}, too_many{0}, duplicate{0}, never_added{0}, deleted{0}, wrong_distance{0},
      bad_error_text{0}, short_results{0}, probes{0}, probe_misses{0}, maintain_work{0};
} counts;

void note(const char* what, const std::string& detail) {
  static std::atomic<int> shown{0};
  if (shown++ < 20) std::fprintf(stderr, "VIOLATION %s: %s\n", what, detail.c_str());
}

pthread_rwlock_t rw;
bool declared = false;  // the adapter says "search_beside_write"
// maintenance the adapter cannot run beside a search (no "maintain_concurrent") is kept apart from searches, with or without --lock
pthread_rwlock_t maintenance_rw;
bool maintain_apart = false;
struct Shared {
  Shared() {
    if (args.lock) declared ? pthread_rwlock_rdlock(&rw) : pthread_rwlock_wrlock(&rw);
    if (maintain_apart) pthread_rwlock_rdlock(&maintenance_rw);
  }
  ~Shared() {
    if (maintain_apart) pthread_rwlock_unlock(&maintenance_rw);
    if (args.lock) pthread_rwlock_unlock(&rw);
  }
};
struct Exclusive {
  Exclusive() { if (args.lock) pthread_rwlock_wrlock(&rw); }
  ~Exclusive() { if (args.lock) pthread_rwlock_unlock(&rw); }
};

constexpr uint64_t kNoRow = 1ULL << 61;  // never added

// A failing call whose text the thread keeps, and expects to read back unchanged while other threads fail too.
struct ErrorText {
  const std::string& expected;
  void check(bk_index* h, int rc, int want, const char* who) {
    const char* t = api.bk_last_error(h);
    const std::string got = t ? t : "";
    if (rc == BK_E_INTERNAL) {  // only bk_close may follow
      broken = true;
      stop = true;
    }
    if (rc != want || got.empty() || got != expected) {
      counts.bad_error_text++;
      note("error text", std::string(who) + " rc=" + std::to_string(rc) + " text='" + got + "' expected='" + expected + "'");
    }
  }
};

struct Expected {
  std::string k0, effort0, remove;  // of a search with k = 0, a search with effort 0, and the removal of an id that is not there
} expected;
bool effort_auto = false;  // the adapter has a default effort: a search with effort 0 succeeds

void failed(bk_index* h, const char* call, int rc) {
  counts.failed++;
  note("call failed", std::string(call) + " rc=" + std::to_string(rc) + " " + api.bk_last_error(h));
  if (rc == BK_E_INTERNAL) {
    broken = true;
    stop = true;
  }
}

void searcher(bk_index* h, Row* rows, uint64_t ids, size_t writes, uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::vector<float> q(args.dim);
  std::normal_distribution<float> g;
  std::vector<uint64_t> out(args.k);
  std::vector<float> d(args.k);
  ErrorText err{expected.k0}, effort_err{expected.effort0};
  struct Interval { uint64_t done0, t0, t1; };
  std::vector<Interval> ran;  // classified after the run: waiting for a write's end here would hold back the next search
  while (!go.load()) std::this_thread::yield();
  for (uint64_t it = 0; !stop.load(); ++it) {
    uint64_t probe = UINT64_MAX;
    uint32_t probe_ver = 0;
    if (it % 4 == 0) probe = last_written.load();
    if (probe != UINT64_MAX) {
      probe_ver = rows[probe].ver_done.load();
      std::memcpy(q.data(), vec(rows[probe].vec[probe_ver]), args.dim * sizeof(float));
    } else {
      const size_t c = rng() % (centres.size() / args.dim);
      for (uint32_t i = 0; i < args.dim; ++i) q[i] = centres[c * args.dim + i] + 0.6f * g(rng);
    }
    uint32_t n = 0;
    int rc;
    uint64_t done0, t0, t1;
    {
      Shared s;  // the clocks and counters are read inside it: a wait for the lock is not part of the search
      if (broken.load()) break;
      done0 = writes_done.load();
      t0 = clk.fetch_add(1);
      rc = api.bk_search(h, q.data(), args.k, args.effort, out.data(), d.data(), &n);
      t1 = clk.fetch_add(1);
      if (rc != BK_OK) failed(h, "bk_search", rc);  // its error text is read before the lock is given up
    }
    counts.searches++;
    ran.push_back({done0, t0, t1});
    if (rc != BK_OK) continue;
    if (n > args.k) {
      counts.too_many++;
      note("more than k", std::to_string(n));
      continue;
    }
    if (n < args.k) counts.short_results++;
    bool found = false;
    for (uint32_t i = 0; i < n; ++i) {
      const uint64_t id = out[i];
      for (uint32_t j = 0; j < i; ++j)
        if (out[j] == id) {
          counts.duplicate++;
          note("duplicate id", std::to_string(id));
        }
      const uint64_t added = id < ids ? rows[id].added.load() : 0;
      if (added == 0 || added > t1) {
        counts.never_added++;
        note("id never added", std::to_string(id));
        continue;
      }
      // the versions the row could have while the search ran: brought in by a call that started before it ended, and not taken out by one that
      // had returned before it started. None: the row was not there.
      const Row& row = rows[id];
      bool there = false, matches = false;
      double best = 1e300, truth = 0;
      for (uint32_t v = 0; v < row.vec.size(); ++v) {
        const uint64_t began = row.began[v].load(), gone = row.gone[v].load();
        if (began == 0 || began > t1 || (gone != 0 && gone < t0)) continue;
        there = true;
        if (args.dist_tol < 0) continue;
        const double t = dist(q.data(), vec(row.vec[v]));
        matches = matches || std::fabs(t - d[i]) <= args.dist_tol * std::max(1.0, t);
        if (std::fabs(t - d[i]) < best) {
          best = std::fabs(t - d[i]);
          truth = t;
        }
      }
      if (!there) {
        counts.deleted++;
        note("deleted id", "id " + std::to_string(id) + " was not there between " + std::to_string(t0) + " and " + std::to_string(t1));
      } else if (args.dist_tol >= 0 && !matches) {
        counts.wrong_distance++;
        note("wrong distance", "id " + std::to_string(id) + " got " + std::to_string(d[i]) + " nearest version gives " + std::to_string(truth));
      }
      found = found || id == probe;
    }
    if (probe != UINT64_MAX && rows[probe].removing.load() == 0 && rows[probe].ver_started.load() == probe_ver) {
      counts.probes++;
      if (!found) counts.probe_misses++;
    }
    // the probes of the error text fail on purpose: without "search_beside_write" an adapter has one text per handle, and they may only
    // run under the lock
    if (it % 97 == 0 && (declared || args.lock)) {
      Shared s;
      uint32_t zero = 0;
      if (!broken.load()) err.check(h, api.bk_search(h, q.data(), 0, args.effort, out.data(), d.data(), &zero), BK_E_ARG, "searcher");
      // k = 0 can be rejected before the library is reached (the JVM bridge does that). Effort 0 is refused by the adapter itself where
      // it has no default effort ("effort_auto").
      if (!broken.load()) {
        const int rc = api.bk_search(h, q.data(), args.k, 0, out.data(), d.data(), &zero);
        if (!effort_auto) effort_err.check(h, rc, BK_E_ARG, "searcher, effort 0");
        else if (rc != BK_OK) failed(h, "bk_search (effort 0)", rc);
      }
    }
  }
  for (const Interval& s : ran)
    if (overlaps_a_write(s.done0, writes, s.t0, s.t1)) counts.overlapping++;
}

double recall(bk_index* h, Row* rows, const std::deque<uint64_t>& live, uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::normal_distribution<float> g;
  std::vector<float> q(args.dim), d(args.k);
  std::vector<uint64_t> out(args.k);
  std::vector<std::pair<double, uint64_t>> all;
  const uint32_t queries = 200;
  uint64_t hit = 0, want = 0;
  for (uint32_t n_q = 0; n_q < queries && !broken.load(); ++n_q) {
    const size_t c = rng() % (centres.size() / args.dim);
    for (uint32_t i = 0; i < args.dim; ++i) q[i] = centres[c * args.dim + i] + 0.6f * g(rng);
    all.clear();
    for (uint64_t id : live) all.emplace_back(dist(q.data(), vec(rows[id].vec[rows[id].ver_done.load()])), id);
    const size_t k = std::min<size_t>(args.k, all.size());
    std::partial_sort(all.begin(), all.begin() + k, all.end());
    uint32_t n = 0;
    const int rc = api.bk_search(h, q.data(), args.k, args.effort, out.data(), d.data(), &n);
    if (rc != BK_OK) {
      failed(h, "bk_search (recall)", rc);
      continue;
    }
    if (n > args.k) {
      counts.too_many++;
      note("more than k", std::to_string(n));
      continue;
    }
    for (size_t i = 0; i < k; ++i) hit += std::find(out.begin(), out.begin() + n, all[i].second) != out.begin() + n;
    for (uint32_t i = 0; i < n; ++i) {
      for (uint32_t j = 0; j < i; ++j)
        if (out[j] == out[i]) {
          counts.duplicate++;
          note("duplicate id at the end", std::to_string(out[i]));
        }
      if (std::find(live.begin(), live.end(), out[i]) == live.end()) {
        counts.deleted++;
        note("deleted or unknown id at the end", std::to_string(out[i]));
        continue;
      }
      if (args.dist_tol < 0) continue;
      const double t = dist(q.data(), vec(rows[out[i]].vec[rows[out[i]].ver_done.load()]));
      if (!(std::fabs(t - d[i]) <= args.dist_tol * std::max(1.0, t))) {
        counts.wrong_distance++;
        note("wrong distance at the end", "id " + std::to_string(out[i]) + " got " + std::to_string(d[i]) + " should be " + std::to_string(t));
      }
    }
    want += k;
  }
  return want ? (double)hit / (double)want : 0;
}

bool cap_true(const std::string& caps, const char* key) {
  const auto at = caps.find(std::string("\"") + key + "\"");
  if (at == std::string::npos) return false;
  auto p = caps.find(':', at);
  while (p + 1 < caps.size() && caps[p + 1] == ' ') ++p;
  return caps.compare(p + 1, 4, "true") == 0;
}

}  // namespace

int main(int argc, char** argv) {
  for (int i = 1; i + 1 < argc; i += 2) {
    const std::string k = argv[i], v = argv[i + 1];
    if (k == "--adapter") args.adapter = v;
    else if (k == "--params") args.params = v;
    else if (k == "--dim") args.dim = std::stoul(v);
    else if (k == "--metric") args.metric = v == "cosine" ? BK_METRIC_COSINE : BK_METRIC_L2;
    else if (k == "--n") args.n = std::stoull(v);
    else if (k == "--writes") args.writes = std::stoull(v);
    else if (k == "--seed") args.seed = std::stoull(v);
    else if (k == "--effort") args.effort = std::stod(v);
    else if (k == "--k") args.k = std::stoul(v);
    else if (k == "--searchers") args.searchers = std::stoul(v);
    else if (k == "--dist-tol") args.dist_tol = std::stod(v);
    else if (k == "--lock") args.lock = v == "1";
    else { std::fprintf(stderr, "unknown option %s\n", k.c_str()); return 2; }
  }
  void* so = dlopen(args.adapter.c_str(), RTLD_NOW | RTLD_LOCAL);
  if (!so) { std::fprintf(stderr, "%s\n", dlerror()); return 2; }
#define F(n) if (!(api.n = reinterpret_cast<decltype(api.n)>(dlsym(so, #n)))) { std::fprintf(stderr, "no %s\n", #n); return 2; }
  F(bk_capabilities) F(bk_open) F(bk_build) F(bk_add) F(bk_update) F(bk_remove) F(bk_search) F(bk_maintain) F(bk_last_error) F(bk_close)
#undef F
  const std::string caps = api.bk_capabilities();
  const bool native_update = cap_true(caps, "native_update");
  declared = cap_true(caps, "search_beside_write");
  effort_auto = cap_true(caps, "effort_auto");
  const bool maintains = cap_true(caps, "maintain");
  const bool concurrent_maintain = cap_true(caps, "maintain_concurrent");

  pthread_rwlockattr_t attr;
  pthread_rwlockattr_init(&attr);
  pthread_rwlockattr_setkind_np(&attr, PTHREAD_RWLOCK_PREFER_WRITER_NONRECURSIVE_NP);
  pthread_rwlock_init(&rw, &attr);
  pthread_rwlock_init(&maintenance_rw, &attr);
  maintain_apart = maintains && !concurrent_maintain;

  // the whole stream and every vector are made before the threads start
  std::mt19937_64 rng(args.seed);
  std::normal_distribution<float> g;
  centres.resize(64 * args.dim);
  for (auto& x : centres) x = g(rng);
  const uint64_t n0 = args.n / 2;
  std::vector<Op> ops;
  std::vector<std::vector<uint32_t>> versions;
  std::deque<uint64_t> live;
  auto add = [&](bool op) {
    const uint64_t id = versions.size();
    versions.push_back({new_vector(rng)});
    live.push_back(id);
    if (op) ops.push_back({Kind::Add, id, 0});
  };
  auto drop_oldest = [&] {
    ops.push_back({Kind::Remove, live.front(), 0});
    live.pop_front();
  };
  for (uint64_t i = 0; i < n0; ++i) add(false);
  for (uint64_t i = n0; i < args.n; ++i) add(true);  // growth
  const uint64_t burst = args.n / 10;
  bool burst_done = false;
  const uint64_t total = args.n - n0 + args.writes;
  while (ops.size() < total) {  // sliding window
    const uint64_t left = total - ops.size();
    if (!burst_done && ops.size() >= args.n - n0 + args.writes / 2) {
      const uint64_t pairs = std::min(burst, left / 2);
      for (uint64_t i = 0; i < pairs; ++i) drop_oldest();
      for (uint64_t i = 0; i < pairs; ++i) add(true);
      burst_done = true;
    } else if (rng() % 10 == 0 || left == 1) {
      const uint64_t id = live[rng() % live.size()];
      versions[id].push_back(new_vector(rng));
      ops.push_back({Kind::Update, id, (uint32_t)versions[id].size() - 1});
    } else {
      add(true);
      drop_oldest();
    }
  }
  const uint64_t ids = versions.size();
  std::vector<Row> rows(ids);
  for (uint64_t i = 0; i < ids; ++i) {
    rows[i].vec = std::move(versions[i]);
    rows[i].began = std::make_unique<std::atomic<uint64_t>[]>(rows[i].vec.size());
    rows[i].gone = std::make_unique<std::atomic<uint64_t>[]>(rows[i].vec.size());
  }

  std::string params = args.params;
  if (params.find("capacity_hint") == std::string::npos) {
    const auto at = params.rfind('}');
    params.insert(at, std::string(params.find(':') == std::string::npos ? "" : ",") + "\"capacity_hint\":" + std::to_string(args.n + args.n / 2));
  }
  std::vector<float> data;  // an adapter with "borrows_vectors" keeps the pointers, so it lives until bk_close
  bk_index* h = nullptr;
  int rc = api.bk_open(args.dim, args.metric, params.c_str(), 2, &h);
  if (rc != BK_OK) { std::fprintf(stderr, "bk_open %d %s\n", rc, api.bk_last_error(nullptr)); return 2; }
  {
    std::vector<uint64_t> first(n0);
    data.reserve(n0 * args.dim);
    for (uint64_t i = 0; i < n0; ++i) {
      first[i] = i;
      data.insert(data.end(), vec(rows[i].vec[0]), vec(rows[i].vec[0]) + args.dim);
      rows[i].added = 1;
      rows[i].began[0] = 1;
    }
    rc = api.bk_build(h, n0, first.data(), data.data());
    if (rc != BK_OK) { std::fprintf(stderr, "bk_build %d %s\n", rc, api.bk_last_error(h)); return 2; }
  }

  std::vector<std::thread> threads;
  {
    std::vector<float> q(args.dim, 0.5f), d(args.k);
    std::vector<uint64_t> out(args.k);
    uint32_t n = 0;
    auto text = [&](const char* call, int r, int want) {
      std::string t = r == BK_OK ? std::string() : std::string(api.bk_last_error(h));
      if (r != want) {  // nothing more is asked of the handle: after BK_E_INTERNAL only bk_close is allowed
        std::printf("FAIL {\"setup probe\":\"%s\",\"rc\":%d,\"expected_rc\":%d,\"error\":\"%s\"}\n", call, r, want, t.c_str());
        api.bk_close(h);
        std::fflush(stdout);
        std::_Exit(1);
      }
      return t;
    };
    expected.k0 = text("search with k = 0", api.bk_search(h, q.data(), 0, args.effort, out.data(), d.data(), &n), BK_E_ARG);
    expected.effort0 = text("search with effort 0", api.bk_search(h, q.data(), args.k, 0, out.data(), d.data(), &n), effort_auto ? BK_OK : BK_E_ARG);
    expected.remove = text("remove of a missing id", api.bk_remove(h, kNoRow), BK_E_NOT_FOUND);
  }
  write_start = std::make_unique<std::atomic<uint64_t>[]>(ops.size());
  write_end = std::make_unique<std::atomic<uint64_t>[]>(ops.size());
  for (uint32_t i = 0; i < args.searchers; ++i) threads.emplace_back(searcher, h, rows.data(), ids, ops.size(), args.seed * 1000 + i);
  std::thread maintainer;
  if (maintains && concurrent_maintain) {
    maintainer = std::thread([&] {
      while (!go.load()) std::this_thread::yield();
      while (!stop.load() && !broken.load()) {
        uint32_t did = 0;
        const int r = api.bk_maintain(h, 1000, &did);
        if (r != BK_OK) { failed(h, "bk_maintain", r); break; }
        if (did) counts.maintain_work++;
        else std::this_thread::sleep_for(std::chrono::milliseconds(1));
      }
    });
  }

  // the writer is this thread
  const auto started = std::chrono::steady_clock::now();
  ErrorText err{expected.remove};
  go = true;
  auto must = [&](const char* call, int r) { if (r != BK_OK) failed(h, call, r); };
  for (size_t i = 0; i < ops.size() && !broken.load(); ++i) {
    const Op& op = ops[i];
    Row& row = rows[op.id];
    {
      Exclusive x;
      if (broken.load()) break;
      write_start[i] = clk.fetch_add(1);
      if (op.kind == Kind::Add) {
        row.added = clk.fetch_add(1);
        row.began[0] = row.added.load();
        must("bk_add", api.bk_add(h, op.id, vec(row.vec[0])));
      } else if (op.kind == Kind::Remove) {
        row.removing = clk.fetch_add(1);
        must("bk_remove", api.bk_remove(h, op.id));
        row.removed = clk.fetch_add(1);
        row.gone[row.ver_done.load()] = row.removed.load();
      } else {
        row.ver_started = op.version;
        if (native_update) {
          row.began[op.version] = clk.fetch_add(1);
          must("bk_update", api.bk_update(h, op.id, vec(row.vec[op.version])));
          row.gone[op.version - 1] = clk.fetch_add(1);
        } else {
          must("bk_remove (update)", api.bk_remove(h, op.id));
          row.gone[op.version - 1] = clk.fetch_add(1);
          row.began[op.version] = clk.fetch_add(1);
          if (!broken.load()) must("bk_add (update)", api.bk_add(h, op.id, vec(row.vec[op.version])));
        }
        row.ver_done = op.version;
      }
      write_end[i] = clk.fetch_add(1);
      writes_done++;  // the write is over: a search beside the maintenance or the error probe below does not count as overlapping it
      if (maintains && !concurrent_maintain && !broken.load()) {
        uint32_t did = 0;
        pthread_rwlock_wrlock(&maintenance_rw);
        must("bk_maintain", api.bk_maintain(h, 1000, &did));
        if (did) counts.maintain_work++;
        pthread_rwlock_unlock(&maintenance_rw);
      }
      if (i % 101 == 0 && !broken.load() && (declared || args.lock)) err.check(h, api.bk_remove(h, kNoRow), BK_E_NOT_FOUND, "writer");
    }
    if (op.kind != Kind::Remove) last_written = op.id;
  }
  stop = true;
  for (auto& t : threads) t.join();
  if (maintainer.joinable()) maintainer.join();
  const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
  const double r = broken.load() ? 0 : recall(h, rows.data(), live, args.seed + 7);
  api.bk_close(h);

  const uint64_t bad = counts.failed + counts.too_many + counts.duplicate + counts.never_added + counts.deleted + counts.wrong_distance +
                       counts.bad_error_text;
  const bool showed = counts.searches > 0 && (args.lock || counts.overlapping > 0);
  std::printf(
      "%s {\"lock\":%d,\"declared\":%d,\"metric\":\"%s\",\"dim\":%u,\"n\":%llu,\"writes\":%zu,\"seed\":%llu,\"seconds\":%.1f,\"searches\":%llu,"
      "\"searches_overlapping_a_write\":%llu,\"maintain_runs_with_work\":%llu,\"recall\":%.4f,\"probes\":%llu,\"probe_misses\":%llu,"
      "\"short_results\":%llu,\"failed\":%llu,\"duplicate\":%llu,\"never_added\":%llu,\"deleted\":%llu,\"wrong_distance\":%llu,"
      "\"bad_error_text\":%llu}\n",
      bad ? "FAIL" : showed ? "PASS" : "INCONCLUSIVE", (int)args.lock, (int)declared, args.metric == BK_METRIC_L2 ? "l2" : "cosine", args.dim, (unsigned long long)args.n,
      ops.size(), (unsigned long long)args.seed, seconds, (unsigned long long)counts.searches, (unsigned long long)counts.overlapping,
      (unsigned long long)counts.maintain_work, r, (unsigned long long)counts.probes, (unsigned long long)counts.probe_misses,
      (unsigned long long)counts.short_results, (unsigned long long)counts.failed, (unsigned long long)counts.duplicate,
      (unsigned long long)counts.never_added, (unsigned long long)counts.deleted, (unsigned long long)counts.wrong_distance,
      (unsigned long long)counts.bad_error_text);
  std::fflush(stdout);
  const int status = bad ? 1 : showed ? 0 : 3;
#if defined(STRESS_TSAN)  // set by run.sh: compilers name the sanitizer differently
  std::exit(status);  // a normal exit: ThreadSanitizer then replaces the status with its own when it reported a race, whatever the line above says
#else
  // the adapters that start a JVM or a thread pool of their own are not torn down: leave without running their destructors
  std::_Exit(status);
#endif
}

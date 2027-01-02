//! What `run` reports, against an adapter whose costs are known (tests/fake_adapter.c): the CPU of the stream without the driver's untimed
//! searches and with the maintenance that is still owed at its end, the second probe, the effort between two grid values, the adapter's own
//! mapped file in its memory, and the vectors a borrowing adapter leaves to its caller. Needs a C compiler (`CC`, default `cc`).
use serde_json::Value;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;

const DIM: usize = 8;

fn dir(name: &str) -> PathBuf {
    let d = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d
}

fn compile(d: &Path, extra: &[&str]) -> String {
    let so = d.join("libbk_fake.so");
    let ok = Command::new(std::env::var("CC").unwrap_or_else(|_| "cc".into()))
        .args(["-O1", "-std=gnu11", "-fPIC", "-shared", "-pthread"])
        .args(extra)
        .arg("-o")
        .arg(&so)
        .arg(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fake_adapter.c"))
        .arg("-lm")
        .status()
        .unwrap()
        .success();
    assert!(ok, "the fake adapter does not compile");
    so.to_str().unwrap().to_string()
}

fn vectors(path: &Path, n: usize, seed: u64) {
    vectors_of(path, n, seed, DIM);
}

fn vectors_of(path: &Path, n: usize, seed: u64, dim: usize) {
    let mut f = std::io::BufWriter::new(std::fs::File::create(path).unwrap());
    f.write_all(&(n as u32).to_le_bytes()).unwrap();
    f.write_all(&(dim as u32).to_le_bytes()).unwrap();
    let mut x = seed;
    for _ in 0..n * dim {
        x = x
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        f.write_all(&((x >> 40) as f32 / (1u64 << 24) as f32 - 0.5).to_le_bytes())
            .unwrap();
    }
}

fn streaming_bench(args: &[&str]) {
    let out = Command::new(env!("CARGO_BIN_EXE_streaming-bench"))
        .args(args)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

/// `gen` and `run` of 2,000 rows of the write stream at its default length, unpaced.
fn run(d: &Path, so: &str, params: &str) -> Value {
    run_with(d, so, params, &[])
}

fn run_with(d: &Path, so: &str, params: &str, extra: &[&str]) -> Value {
    let p = |x: &str| d.join(x).to_str().unwrap().to_string();
    let (pool, q, truth, out) = (p("pool.bin"), p("q.bin"), p("truth.bin"), p("out.jsonl"));
    vectors(Path::new(&pool), 4000, 1);
    vectors(Path::new(&q), 5000, 2);
    let same = [
        "--pool",
        &pool,
        "--queries",
        &q,
        "--n",
        "2000",
        "--mix",
        "write",
        "--scored-queries",
        "100",
        "--tune-queries",
        "50",
    ];
    streaming_bench(&[&["gen"], &same[..], &["--out", &truth]].concat());
    streaming_bench(
        &[
            &["run"],
            &same[..],
            &[
                "--truth",
                &truth,
                "--adapter",
                so,
                "--params",
                params,
                "--work",
                d.to_str().unwrap(),
                "--out",
                &out,
                "--rate",
                "0",
                "--late-probe-writes",
                "100",
            ],
            extra,
        ]
        .concat(),
    );
    serde_json::from_str(std::fs::read_to_string(out).unwrap().trim()).unwrap()
}

#[test]
fn calibration_requires_a_key_and_value() {
    for args in [
        &["--calibrate-only"][..],
        &["--no-save", "--calibrate-only"],
    ] {
        let out = Command::new(env!("CARGO_BIN_EXE_streaming-bench"))
            .arg("run")
            .args(args)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(2));
        assert!(
            String::from_utf8_lossy(&out.stderr).contains("needs a value")
                || String::from_utf8_lossy(&out.stderr).contains("must be a key")
        );
    }
}

#[test]
fn calibration_stops_after_the_tuning_sweep() {
    let d = dir("calibration");
    // Four grid settings and five bisection steps, two passes of 50 queries each.
    let so = compile(&d, &["-DSEARCH_LIMIT=900"]);
    let r = run_with(&d, &so, r#"{"need_effort":57}"#, &["--calibrate-only", "1"]);
    assert_eq!(r["kind"], "calibration");
    assert_eq!(r["setting"], 57.0);
    assert_eq!(r["effort_tune_recall"], 1.0);
    assert_eq!(r["target_met"], true);
    assert_eq!(r["tune_truth_from_file"], true);
    assert_eq!(r["params"]["capacity_hint"], r["capacity_hint"]);
    let sweep = r["sweep"].as_array().unwrap();
    assert_eq!(sweep.len(), 9);
    assert!(sweep[4..].iter().all(|s| s["bisect"] == true));
    assert!(r.get("checkpoints").is_none());
    assert!(r.get("ops_done").is_none());
}

#[test]
fn opt_in_cutoff_stops_both_streams_at_the_first_unrecoverable_search() {
    use vector_stream::aging::{Aging, AgingPlan, AgingSpec};
    use vector_stream::data::{Op, Workload};
    use vector_stream::score::pct_index;

    for mix in ["write", "aging", "growth", "window"] {
        let d = dir(&format!("p99-{mix}"));
        let so = compile(&d, &["-DBORROWS"]);
        let p = |x: &str| d.join(x).to_str().unwrap().to_string();
        let (pool, q, truth, out) = (p("pool.bin"), p("q.bin"), p("truth.bin"), p("out.jsonl"));
        let spec = AgingSpec {
            n: 100,
            ops: 1000,
            seed: 3,
            settle_ops: 30,
        };
        let plan = AgingPlan::for_mix(spec, mix);
        if plan.is_some() {
            let source = p("src.bin");
            vectors(Path::new(&source), 1100, 1);
            streaming_bench(&[
                "aging-pool",
                "--pool",
                &source,
                "--out",
                &pool,
                "--mix",
                mix,
                "--n",
                "100",
                "--ops",
                "1000",
                "--seed",
                "3",
                "--settle-ops",
                "30",
            ]);
        } else {
            vectors(Path::new(&pool), 1100, 1);
        }
        vectors(Path::new(&q), 5000, 2);
        let same = [
            "--pool",
            &pool,
            "--queries",
            &q,
            "--n",
            "100",
            "--mix",
            mix,
            "--ops",
            "1000",
            "--seed",
            "3",
            "--settle-ops",
            "30",
            "--scored-queries",
            "1",
            "--tune-queries",
            "1",
        ];
        streaming_bench(&[&["gen"], &same[..], &["--out", &truth]].concat());
        let run = |extra: &[&str]| {
            streaming_bench(
                &[
                    &["run"],
                    &same[..],
                    &[
                        "--truth",
                        &truth,
                        "--adapter",
                        &so,
                        "--work",
                        d.to_str().unwrap(),
                        "--out",
                        &out,
                        "--effort-grid",
                        "10",
                    ],
                    extra,
                ]
                .concat(),
            );
            let lines = std::fs::read_to_string(&out).unwrap();
            serde_json::from_str::<Value>(lines.lines().last().unwrap()).unwrap()
        };
        let mut age = plan.map(|plan| Aging::new(plan, Aging::layout(plan).ordered));
        let mut write = Workload::new(3, 100, 5000, mix);
        let (mut searches, mut before_writes, mut written) = (Vec::new(), 0, false);
        for i in 1..=spec.ops {
            let op = if let Some(age) = &mut age {
                age.next_op()
            } else {
                write.next_op()
            };
            if matches!(op, Op::Search(_)) {
                searches.push(i);
                before_writes += usize::from(!written);
            } else {
                written = true;
            }
        }
        let planned = searches.len();
        let allowed = planned - 1 - pct_index(planned, 0.99);

        let r = run(&[
            "--search-p99-limit-us",
            "100000",
            "--rate",
            "0",
            "--params",
            r#"{"written_search_us":105000}"#,
        ]);
        assert_eq!(r["search_p99_limit_us"], 100_000);
        assert_eq!(r["planned_searches"], planned);
        let initial = &r["checkpoints"][0];
        // the static test times the stream's queries: those of the file that are neither scored nor tuned on
        assert_eq!(initial["idle_timed_queries"], 4998);
        assert_eq!(r.get("max_lag_s"), Some(&Value::Null));
        assert_eq!(r["p99_stopped"], true);
        // the searches before the first write are not slow
        assert_eq!(r["aborted_at_op"], searches[allowed + before_writes]);
        assert_eq!(r["ops_done"], r["aborted_at_op"]);
        assert_eq!(r["search"]["n"], allowed + before_writes + 1);
        assert_eq!(r["meets_limits"], false);
        assert_eq!(r["maintain"]["drain"]["complete"], true);
        assert_eq!(r["adapter_stats_end"]["pending"], 0);
        assert_eq!(r["checkpoints"].as_array().unwrap().len(), 1);
        assert!(r["aging"]["fresh_control"].is_null());
        assert!(r["aging"]["recall_end"].is_null());

        let r = run(&["--rate", "1000", "--max-lag-s", "0"]);
        assert_eq!(r["ops_done"], 1);
        assert_eq!(r["aborted_at_op"], 1);
        assert!(r.get("p99_stopped").is_none());
        assert!(r.get("max_lag_s").is_none());
        assert_eq!(r["search"]["n"], usize::from(searches[0] == 1));
        assert_eq!(r["meets_limits"], false);

        let r = run(&["--search-p99-limit-us", "100000", "--rate", "0"]);
        assert_eq!(r.get("max_lag_s"), Some(&Value::Null));
        assert_eq!(r["p99_stopped"], false);
        assert_eq!(r["aborted_at_op"], 0);
        assert_eq!(r["ops_done"], spec.ops);
        assert_eq!(r["search"]["n"], planned);
        assert_eq!(r["meets_limits"], true);
        assert_eq!(r["mix"], mix);
        if plan.is_some() {
            assert_eq!(r["aging"]["burst"]["deletes"], 10);
            assert!(r["aging"]["fresh_control"].is_object());
        }
    }
}

/// `--static-only 1` ends after the static test, with what identifies the reading; a full run has the same static test and the memory
/// it starts the stream with.
/// `--two-threads 1` sends the same operations: every add, update, delete and search of the stream, with the same answers at every
/// checkpoint. The fake adapter does not say that it may search beside a write, so it runs behind the driver's lock.
#[test]
fn two_threads_run_the_same_stream_and_stop_on_a_write_limit() {
    use vector_stream::score::pct_index;

    for mix in ["growth", "window"] {
        let d = dir(&format!("two-{mix}"));
        let so = compile(&d, &["-DBORROWS"]);
        let p = |x: &str| d.join(x).to_str().unwrap().to_string();
        let (pool, q, truth, out) = (p("pool.bin"), p("q.bin"), p("truth.bin"), p("out.jsonl"));
        let size = [
            "--n",
            "100",
            "--ops",
            "1000",
            "--seed",
            "3",
            "--settle-ops",
            "30",
        ];
        if mix == "window" {
            let source = p("src.bin");
            vectors(Path::new(&source), 1100, 1);
            let aging = [
                "aging-pool",
                "--pool",
                &source,
                "--out",
                &pool,
                "--mix",
                mix,
            ];
            streaming_bench(&[&aging[..], &size[..]].concat());
        } else {
            vectors(Path::new(&pool), 1100, 1);
        }
        vectors(Path::new(&q), 5000, 2);
        let same = [
            &["--pool", &pool, "--queries", &q, "--mix", mix],
            &size[..],
            &["--scored-queries", "50", "--tune-queries", "10"],
        ]
        .concat();
        streaming_bench(&[&["gen"], &same[..], &["--out", &truth]].concat());
        let run = |extra: &[&str]| {
            let work = d.to_str().unwrap();
            streaming_bench(
                &[
                    &["run"],
                    &same[..],
                    &["--truth", &truth, "--adapter", &so, "--work", work],
                    &["--out", &out, "--effort-grid", "10"],
                    extra,
                ]
                .concat(),
            );
            let lines = std::fs::read_to_string(&out).unwrap();
            serde_json::from_str::<Value>(lines.lines().last().unwrap()).unwrap()
        };
        let checkpoints = |r: &Value| -> Vec<(u64, u64, f64)> {
            r["checkpoints"]
                .as_array()
                .unwrap()
                .iter()
                .map(|c| {
                    (
                        c["op"].as_u64().unwrap(),
                        c["live"].as_u64().unwrap(),
                        f(&c["recall"]),
                    )
                })
                .collect()
        };
        let n = |r: &Value, class: &str| r[class]["n"].as_u64().unwrap();

        // writes that cost 3 ms at 500 operations per second overrun their 2 ms, so searches come due while a write holds the lock
        let paced = ["--rate", "500", "--params", r#"{"write_us":3000}"#];
        let one = run(&paced);
        let two = run(&[&paced[..], &["--two-threads", "1"]].concat());
        assert_eq!(one["thread_mode"], "one-at-a-time");
        assert_eq!(one["locked"], false);
        assert_eq!(two["thread_mode"], "two");
        assert_eq!(two["locked"], true);
        for class in ["search", "add", "update", "delete", "write"] {
            assert_eq!(n(&one, class), n(&two, class), "{mix} {class}");
        }
        assert_eq!(checkpoints(&one), checkpoints(&two), "{mix}");
        for r in [&one, &two] {
            assert_eq!(r["ops_done"], 1000);
            assert_eq!(r["aborted_at_op"], 0);
            assert_eq!(r["violations_deleted_returned"], 0);
            assert_eq!(r["probe_checked"], one["probe_checked"]);
        }
        // a search that waited for the lock has that wait in its latency
        assert_eq!(one["search"]["wait_max_us"], 0);
        assert!(
            two["search"]["wait_max_us"].as_u64().unwrap() > 100,
            "{}",
            two["search"]
        );
        assert!(two["search"]["sched_max_us"].as_u64() >= two["search"]["wait_max_us"].as_u64());
        if mix == "window" {
            assert_eq!(two["aging"]["burst"]["deletes"], 10);
            assert!(two["aging"]["fresh_control"].is_object());
        }

        // every write over the limit: the run stops as soon as the final p99 cannot meet it, with either thread count
        let planned = n(&one, "write") as usize;
        let allowed = planned - 1 - pct_index(planned, 0.99);
        for threads in ["0", "1"] {
            let r = run(&[
                "--rate",
                "0",
                "--two-threads",
                threads,
                "--write-p99-limit-us",
                "2000",
                "--params",
                r#"{"write_us":3000}"#,
            ]);
            assert_eq!(r["planned_writes"], planned);
            assert_eq!(r["write_p99_stopped"], true);
            assert_eq!(n(&r, "write"), allowed as u64 + 1);
            // the operation it stopped at: with two threads, searches not yet sent leave the count below it
            let (at, done) = (
                r["aborted_at_op"].as_u64().unwrap(),
                r["ops_done"].as_u64().unwrap(),
            );
            if threads == "0" {
                assert_eq!(at, done);
            } else {
                assert!(at >= done && at <= 1000, "{at} {done}");
            }
            assert!(done < 1000);
            assert_eq!(r["meets_limits"], false);
            assert_eq!(r.get("max_lag_s"), Some(&Value::Null));
            assert!(r.get("p99_stopped").is_none());
        }

        // and a search over its limit stops both threads
        let r = run(&[
            "--rate",
            "500",
            "--two-threads",
            "1",
            "--search-p99-limit-us",
            "100000",
            "--params",
            r#"{"written_search_us":105000}"#,
        ]);
        assert_eq!(r["p99_stopped"], true);
        assert!(r["ops_done"].as_u64().unwrap() < 1000);
        assert_eq!(r["meets_limits"], false);
    }
}

#[test]
fn static_only_stops_before_the_stream() {
    let d = dir("static-only");
    let so = compile(&d, &[]);
    let r = run_with(&d, &so, "{}", &["--static-only", "1", "--seed", "1"]);
    assert_eq!(r["kind"], "static");
    assert_eq!(r["seed"], 1);
    assert_eq!(r["truth"]["seed"], 1);
    assert!(r.get("ops_done").is_none() && r.get("search").is_none());
    let checks = r["checkpoints"].as_array().unwrap();
    assert_eq!(checks.len(), 1);
    assert_eq!(checks[0]["idle_timed_queries"], 5000 - 100 - 50);
    assert!(f(&checks[0]["idle_s"]) > 0.0);
    assert!(checks[0].get("idle_throttled_ms").is_some());
    assert!(checks[0].get("idle_memory_max_events").is_some());
    assert!(f(&checks[0]["idle_p99_us"]) >= f(&checks[0]["idle_p50_us"]));
    assert_eq!(checks[0]["recall"], 1.0);
    assert!(r["mem"]["library_start_trimmed"]["total_kib"].is_u64());

    std::fs::remove_file(d.join("out.jsonl")).unwrap();
    let full = run(&d, &so, "{}");
    assert_eq!(full["kind"], "core");
    assert_eq!(
        full["checkpoints"][0]["idle_timed_queries"],
        checks[0]["idle_timed_queries"]
    );
    assert!(full["mem"]["library_start_trimmed"]["total_kib"].is_u64());
}

fn f(v: &Value) -> f64 {
    v.as_f64().unwrap_or_else(|| panic!("not a number: {v}"))
}

#[test]
fn cpu_counts_the_stream_and_the_owed_maintenance_only() {
    let d = dir("measures-cpu");
    let so = compile(&d, &[]);
    let r = run(
        &d,
        &so,
        r#"{"search_us":1000,"maint_us":3000,"need_effort":57}"#,
    );
    // the effort: the grid gives 80, the bisection the first integer within 2 percent above 57
    assert_eq!(f(&r["setting"]), 57.0, "{}", r["sweep"]);
    assert!((f(&r["effort_tune_recall"]) - 1.0).abs() < 1e-9);
    assert_eq!(r["target_met"], true);
    assert_eq!(r["recall_min"], 1.0);
    let searches = f(&r["search"]["n"]);
    let owed = f(&r["update"]["n"]) + f(&r["delete"]["n"]);
    let known = searches * 0.001 + owed * 0.003;
    let ops = f(&r["ops_done"]);
    let cpu = f(&r["cpu_s_per_1000_ops"]) * ops / 1000.0;
    assert!(
        cpu > 0.95 * known && cpu < 1.3 * known + 0.2,
        "{cpu} s against {known} s of known work: {}",
        r["cpu"]
    );
    // ten checkpoints of 300 searches, and a probe for each probed write
    let untimed = 0.001 * (3000.0 + f(&r["probe_checked"]) + f(&r["late_probe_checked"]));
    assert!(
        (f(&r["cpu"]["untimed_s"]) - untimed).abs() < 0.3 * untimed,
        "{}",
        r["cpu"]
    );
    // unpaced, the stream is much shorter than the maintenance it causes: most of it is done after the last operation
    assert!(f(&r["maintain"]["drain"]["cpu_s"]) > 0.3 * owed * 0.003);
    assert_eq!(r["maintain"]["drain"]["complete"], true);
    assert_eq!(r["adapter_stats_end"]["pending"], 0);
    assert!(f(&r["maintain"]["full_cleanups"]) >= 1.0);
    assert!(f(&r["maintain"]["cpu_s"]) > 0.9 * owed * 0.003);
    assert!(f(&r["probe_checked"]) > 0.0 && f(&r["late_probe_checked"]) > 0.0);
    assert_eq!(r["late_probe_not_found"], 0);
    assert_eq!(r["vectors_caller_must_keep_bytes_end"], 0);
}

/// Searches on threads of the library's own, beside maintenance that never stops: the untimed ones are still taken out in full.
#[test]
fn untimed_searches_on_the_librarys_own_threads_are_taken_out_beside_maintenance() {
    let d = dir("measures-own-threads");
    let so = compile(&d, &["-DOWN_THREADS"]);
    let r = run(
        &d,
        &so,
        r#"{"search_us":1000,"maint_us":3000,"pool_search":1}"#,
    );
    let untimed = 0.001 * (3000.0 + f(&r["probe_checked"]) + f(&r["late_probe_checked"]));
    assert!(
        (f(&r["cpu"]["untimed_s"]) - untimed).abs() < 0.3 * untimed,
        "{}",
        r["cpu"]
    );
    assert!(f(&r["cpu"]["untimed_blocks_measured_as_process_less_maintenance_thread"]) > 0.0);
    // the hint follows the stream: the most live rows and 5 percent
    let peak = f(&r["peak_live_rows"]);
    assert_eq!(f(&r["capacity_hint"]), (peak * 1.05).ceil());
    assert!(peak >= f(&r["live_end"]) && peak < 2000.0 + f(&r["add"]["n"]) + 1.0);
    assert_eq!(r["dead_rows_after_drain"], 0);
    assert!(r["dead_rows_at_stream_end"].as_u64().is_some());
}

/// Drops the pages of a file from the page cache (it is written out first, so that they are clean).
fn drop_pages(path: &str) {
    use std::os::fd::AsRawFd;
    unsafe extern "C" {
        fn posix_fadvise(fd: i32, offset: i64, len: i64, advice: i32) -> i32;
    }
    const DONTNEED: i32 = 4;
    let file = std::fs::File::open(path).unwrap();
    file.sync_all().unwrap();
    // SAFETY: an open file; 0, 0 is all of it
    assert_eq!(
        unsafe { posix_fadvise(file.as_raw_fd(), 0, 0, DONTNEED) },
        0
    );
}

/// A row of the pool that is on disk only is read before the timer: its major fault is the driver's, and no call has one.
#[test]
fn a_page_fault_of_the_pool_is_not_the_librarys_time() {
    let d = dir("measures-faults");
    let so = compile(&d, &["-DDIM=768"]);
    let p = |x: &str| d.join(x).to_str().unwrap().to_string();
    let (pool, q, truth, out) = (p("pool.bin"), p("q.bin"), p("truth.bin"), p("out.jsonl"));
    vectors_of(Path::new(&pool), 5000, 1, 768);
    vectors_of(Path::new(&q), 5000, 2, 768);
    let same = [
        "--pool",
        &pool,
        "--queries",
        &q,
        "--n",
        "1000",
        "--ops",
        "2000",
        "--min-dead-share",
        "0",
        "--mix",
        "write",
        "--scored-queries",
        "10",
        "--tune-queries",
        "10",
    ];
    streaming_bench(&[&["gen"], &same[..], &["--out", &truth]].concat());
    drop_pages(&pool);
    // the initial rows are read back in, as a sequential read of the file leaves them, so that the build does not read ahead into the rows
    // that the stream adds
    {
        use std::io::Read;
        let mut first = vec![0u8; 8 + 1000 * 768 * 4];
        std::fs::File::open(&pool)
            .unwrap()
            .read_exact(&mut first)
            .unwrap();
    }
    streaming_bench(
        &[
            &["run"],
            &same[..],
            &[
                "--truth",
                &truth,
                "--adapter",
                &so,
                "--work",
                d.to_str().unwrap(),
                "--out",
                &out,
                "--rate",
                "0",
                "--effort",
                "10",
            ],
        ]
        .concat(),
    );
    let r: Value = serde_json::from_str(std::fs::read_to_string(out).unwrap().trim()).unwrap();
    // the rows are read, not mapped: the pool's pages, dropped or reclaimed, are never in the process's memory
    assert_eq!(
        r["pool_pages"]["in_process_rss"], false,
        "{}",
        r["pool_pages"]
    );
    // 1,000 initial rows of 768 numbers, in a block of the driver's own that the build is given
    assert_eq!(r["mem"]["driver_load_block_kib"], 1000 * 768 * 4 / 1024);
    assert_eq!(r["mem"]["driver_kept_rows_kib"], 0);
    assert_eq!(r["add"]["call_major_faults"], 0, "{}", r["add"]);
    assert_eq!(r["update"]["call_major_faults"], 0, "{}", r["update"]);
    assert_eq!(f(&r["add"]["driver_read"]["n"]), f(&r["add"]["n"]));
}

#[test]
fn memory_the_late_probe_and_the_borrowed_vectors() {
    let d = dir("measures-memory");
    let so = compile(&d, &["-DBORROWS"]);
    let file = d.join("own.map");
    let params = format!(
        "{{\"map_mib\":64,\"map_path\":\"{}\",\"fade_writes\":50}}",
        file.display()
    );
    let r = run(&d, &so, &params);
    let lib = &r["mem"]["library_peak_stream"];
    assert!(f(&lib["file_kib"]) >= 63.0 * 1024.0, "{lib}");
    assert!(f(&lib["total_kib"]) >= 63.0 * 1024.0, "{lib}");
    assert!(
        f(&r["mem"]["library_peak_load"]["total_kib"]) < 100.0 * 1024.0,
        "{}",
        r["mem"]
    );
    // a row that fades 50 writes after its write is found at once and lost 100 writes later
    assert_eq!(r["probe_not_found"], 0);
    assert!(f(&r["late_probe_checked"]) > 0.0);
    assert_eq!(r["late_probe_not_found"], r["late_probe_checked"]);
    assert_eq!(
        f(&r["vectors_caller_must_keep_bytes_after_load"]),
        (2000 * DIM * 4) as f64
    );
    assert_eq!(
        f(&r["vectors_caller_must_keep_bytes_end"]),
        f(&r["live_end"]) * (DIM * 4) as f64
    );
}

/// A checkpoint's searches are timed after the maintenance call that was running has ended, and not beside it.
#[test]
fn a_checkpoint_waits_for_the_running_maintenance_call() {
    let d = dir("measures-quiet");
    let so = compile(&d, &[]);
    // unpaced: maintenance is owed all the time, so a call is running when a checkpoint comes
    let r = run(
        &d,
        &so,
        r#"{"search_us":100,"maint_sleep_us":30000,"busy_search_us":20000}"#,
    );
    let ck = r["checkpoints"].as_array().unwrap();
    assert_eq!(ck.len(), 11);
    for c in ck {
        assert_eq!(c["quiet_wait_ended"], true, "{c}");
        assert!(f(&c["idle_p99_us"]) < 10_000.0, "{c}");
    }
    assert!(ck.iter().any(|c| f(&c["quiet_wait_s"]) > 0.001), "{ck:?}");
    assert!(f(&r["maintain"]["idle_polls"]) >= 0.0);
}

/// The flush inside a build is apart from the load time, and the search time at equal recall is taken at the end.
#[test]
fn the_flush_is_not_load_time_and_equal_recall_is_measured_at_the_end() {
    let d = dir("measures-flush");
    let so = compile(&d, &[]);
    let r = run(
        &d,
        &so,
        r#"{"search_us":100,"flush_us":1500000,"need_effort":57}"#,
    );
    assert_eq!(r["result_version"], 4);
    for field in [
        "search_p99_limit_us",
        "planned_searches",
        "p99_stopped",
        "max_lag_s",
    ] {
        assert!(r.get(field).is_none());
    }
    assert_eq!(r["truth"]["version"], 2);
    assert!((f(&r["load_flush_s"]) - 1.5).abs() < 1e-9);
    assert!(f(&r["load_wall_s"]) >= 1.5);
    assert!(f(&r["load_s"]) < 1.0, "{}", r["load_s"]);
    let e = &r["equal_recall_end"];
    assert_eq!(e["effort"], 57.0, "{e}");
    assert_eq!(e["used"]["effort"], 57.0);
    assert!(
        f(&e["lo"]["effort"]) < 57.0 && f(&e["lo"]["recall"]) < 0.97,
        "{e}"
    );
    let (lo, hi, at) = (&e["lo"], &e["hi"], f(&e["p50_us_at_target"]));
    let (a, b) = (f(&lo["p50_us"]), f(&hi["p50_us"]));
    assert!(at >= a.min(b) - 1.0 && at <= a.max(b) + 1.0, "{e}");
    for k in ["library_end", "library_end_trimmed"] {
        assert!(r["mem"][k]["total_kib"].as_u64().is_some(), "{}", r["mem"]);
    }
    assert!(
        r["checkpoints"][10]["library"]["anon_kib"]
            .as_u64()
            .is_some()
    );
    assert!(r["pool_pages"]["major_faults_run"].as_u64().is_some());
    assert!(r["maintain"]["idle_polls"].as_u64().unwrap() > 0);
    assert!(r["disk_io"]["tune"]["write_bytes"].as_u64().is_some());
    // `gen` left the tuning queries' answers beside the truth file
    assert_eq!(r["tune_truth_from_file"], true);
    assert!(r["mem"]["driver_peak_before_open_kib"].as_u64().is_some());
    assert!(d.join("truth.bin.tune").is_file());
}

/// A peak that lasts 2 ms is in the figure, the driver's own threads are not in the CPU, and a library without files says so.
#[test]
fn short_peaks_idle_polls_and_no_files() {
    let d = dir("measures-peaks");
    let so = compile(&d, &[]);
    let r = run(
        &d,
        &so,
        r#"{"search_us":300,"spike_mib":50,"idle_poll_us":200}"#,
    );
    let load = &r["mem"]["library_peak_load"];
    // 1 MiB of room: the kernel keeps the resident size in counters of each CPU and sums them late, so it is off by up to a few hundred KiB
    assert!(f(&load["total_kib"]) >= 49.0 * 1024.0, "{load}");
    for (phase, over) in r["mem"]["sampled_over_hwm_kib"].as_object().unwrap() {
        assert!(f(over) <= 8192.0, "{phase}: {}", r["mem"]);
    }
    let c = &r["cpu"];
    assert_eq!(c["idle_polls_taken_out"], true, "{c}");
    assert!(
        f(&c["idle_polls_s"]) > 0.0 && f(&c["sampler_thread_s"]) > 0.0,
        "{c}"
    );
    let cpu = f(&r["cpu_s_per_1000_ops"]) * f(&r["ops_done"]) / 1000.0;
    let own = f(&c["stream_s"])
        - f(&c["untimed_s"])
        - f(&c["driver_reads_s"])
        - f(&c["sampler_thread_s"])
        - f(&c["idle_polls_s"])
        + f(&c["drain_s"])
        - f(&c["drain_sampler_thread_s"]);
    assert!((cpu - own).abs() < 0.01, "{cpu} against {own}: {c}");
    assert!(
        r["live_files"]["peak_bytes_sampled"].is_null(),
        "{}",
        r["live_files"]
    );
    assert!(r["live_files"]["reason"].as_str().is_some());
    assert!(f(&r["open_s"]) >= 0.0 && f(&r["load_cpu_s"]) >= 0.0);
}

#[test]
fn the_librarys_live_files_are_counted() {
    let d = dir("measures-live");
    let so = compile(&d, &[]);
    let r = run(&d, &so, r#"{"live_mib":8}"#);
    let l = &r["live_files"];
    assert!(f(&l["end_bytes"]) >= 8.0 * 1048576.0, "{l}");
    assert!(f(&l["peak_bytes_sampled"]) >= f(&l["end_bytes"]), "{l}");
}

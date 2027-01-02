//! An adapter that returns deleted rows, or loses new ones, when a search runs beside the write (tests/broken_adapter.c) must be caught by
//! `conformance` and counted by `run --two-threads 1`, as must one that returns another user's row from a
//! filtered search (`conformance` and `filtered`). Needs a C compiler (`CC`, default `cc`).
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

const DIM: usize = 8;

fn dir(name: &str) -> PathBuf {
    let d = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d
}

fn adapter(d: &Path) -> String {
    let so = d.join("libbk_broken.so");
    let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/broken_adapter.c");
    let ok = Command::new(std::env::var("CC").unwrap_or_else(|_| "cc".into()))
        .args(["-O1", "-std=gnu11", "-fPIC", "-shared", "-pthread", "-o"])
        .args([&so, &src])
        .status()
        .unwrap()
        .success();
    assert!(ok, "the broken adapter does not compile");
    so.to_str().unwrap().to_string()
}

fn streaming_bench(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_streaming-bench"))
        .args(args)
        .output()
        .unwrap()
}

/// A big-ann style file of `n` pseudo-random rows.
fn vectors(path: &Path, n: usize, seed: u64) {
    let mut f = std::io::BufWriter::new(std::fs::File::create(path).unwrap());
    f.write_all(&(n as u32).to_le_bytes()).unwrap();
    f.write_all(&(DIM as u32).to_le_bytes()).unwrap();
    let mut x = seed;
    for _ in 0..n * DIM {
        x = x
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        f.write_all(&((x >> 40) as f32 / (1u64 << 24) as f32).to_le_bytes())
            .unwrap();
    }
}

#[test]
fn conformance_catches_what_only_shows_beside_writes() {
    let d = dir("broken-conformance");
    let so = adapter(&d);
    for (fault, says) in [
        ("none", None),
        ("deleted", Some("after the delete of")),
        ("lost_new", Some("was not found by a search")),
    ] {
        let params = format!("{{\"fault\":\"{fault}\"}}");
        let out = streaming_bench(&[
            "conformance",
            "--adapter",
            &so,
            "--work",
            d.to_str().unwrap(),
            "--params",
            &params,
            "--only",
            "beside writes",
        ]);
        let text = String::from_utf8_lossy(&out.stdout);
        match says {
            None => assert!(
                out.status.success() && text.contains("1 passed, 0 failed"),
                "{text}"
            ),
            Some(s) => assert!(!out.status.success() && text.contains(s), "{fault}: {text}"),
        }
    }
}

#[test]
fn two_threads_count_what_a_broken_adapter_returns_and_loses() {
    let d = dir("broken-two");
    let so = adapter(&d);
    let p = |n: &str| d.join(n).to_str().unwrap().to_string();
    let (pool, queries, truth) = (p("pool.bin"), p("queries.bin"), p("truth.bin"));
    vectors(Path::new(&pool), 2500, 1);
    vectors(Path::new(&queries), 5000, 2);
    let stream = [
        "--n",
        "600",
        "--ops",
        "2000",
        "--mix",
        "write",
        "--metric",
        "l2",
        "--tune-queries",
        "10",
        "--scored-queries",
        "100",
    ];
    let out = streaming_bench(
        &[
            &[
                "gen",
                "--pool",
                &pool,
                "--queries",
                &queries,
                "--out",
                &truth,
            ],
            &stream[..],
        ]
        .concat(),
    );
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let run = |fault: &str| -> serde_json::Value {
        let params = format!("{{\"fault\":\"{fault}\"}}");
        let result = p(&format!("{fault}.jsonl"));
        let out = streaming_bench(
            &[
                &[
                    "run",
                    "--adapter",
                    &so,
                    "--pool",
                    &pool,
                    "--queries",
                    &queries,
                    "--truth",
                    &truth,
                    "--work",
                    d.to_str().unwrap(),
                    "--out",
                    &result,
                    "--params",
                    &params,
                    "--rate",
                    "2000",
                    "--effort",
                    "1",
                    "--two-threads",
                    "1",
                ],
                &stream[..],
            ]
            .concat(),
        );
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        serde_json::from_str(&std::fs::read_to_string(result).unwrap()).unwrap()
    };
    let sound = run("none");
    assert_eq!(sound["violations_deleted_returned"], 0);
    assert_eq!(sound["probe_not_found"], 0);
    assert_eq!(sound["recall_min"], 1.0);
    assert_eq!(sound["thread_mode"], "two");
    assert_eq!(sound["locked"], false);
    assert_eq!(sound["ops_done"], 2000);
    let n = |v: &serde_json::Value| v["n"].as_u64().unwrap();
    assert_eq!(n(&sound["search"]) + n(&sound["write"]), 2000);
    let p = |v: &serde_json::Value, k: &str| v[k].as_u64().unwrap();
    // writes that take longer than their schedule: only the writes fall behind
    let slow = run("slow_writes");
    assert_eq!(slow["ops_done"], 2000);
    assert!(
        p(&slow["write"], "sched_p99_us") > 1_000_000,
        "{}",
        slow["write"]
    );
    assert!(p(&slow["search"], "p50_us") < 3_900, "{}", slow["search"]);
    // writes that hold the adapter's own lock: the searches wait for them, and the wait shows in their latency
    let queued = run("locking_writes");
    assert!(
        p(&queued["search"], "p50_us") > p(&slow["search"], "p50_us") + 1_000,
        "{} {}",
        queued["search"],
        slow["search"]
    );
    assert!(
        run("deleted")["violations_deleted_returned"]
            .as_u64()
            .unwrap()
            > 0
    );
    assert!(run("lost_new")["probe_not_found"].as_u64().unwrap() > 0);
}

#[test]
fn another_users_row_is_caught_by_conformance_and_counted_by_filtered() {
    let d = dir("broken-filtered");
    let so = adapter(&d);
    for (fault, ok) in [("none", true), ("other_user", false)] {
        let params = format!("{{\"fault\":\"{fault}\"}}");
        let out = streaming_bench(&[
            "conformance",
            "--adapter",
            &so,
            "--work",
            d.to_str().unwrap(),
            "--params",
            &params,
            "--only",
            "filtered",
        ]);
        let text = String::from_utf8_lossy(&out.stdout);
        assert_eq!(out.status.success(), ok, "{text}");
        assert_eq!(text.contains("of owner"), !ok, "{text}");
    }
    let p = |n: &str| d.join(n).to_str().unwrap().to_string();
    let (pool, queries, truth) = (p("pool.bin"), p("queries.bin"), p("truth.bin"));
    vectors(Path::new(&pool), 4000, 1);
    vectors(Path::new(&queries), 5000, 2);
    let stream = [
        "--n", "2000", "--ops", "1000", "--mix", "even", "--metric", "l2", "--layout", "topic",
    ];
    let out = streaming_bench(
        &[
            &[
                "gen",
                "--pool",
                &pool,
                "--queries",
                &queries,
                "--out",
                &truth,
            ],
            &stream[..],
        ]
        .concat(),
    );
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let run = |name: &str, fault: &str, filter: &str| -> serde_json::Value {
        let params = format!("{{\"fault\":\"{fault}\"}}");
        let result = p(&format!("{name}.jsonl"));
        let out = streaming_bench(
            &[
                &[
                    "filtered",
                    "--adapter",
                    &so,
                    "--pool",
                    &pool,
                    "--queries",
                    &queries,
                    "--truth",
                    &truth,
                    "--work",
                    d.to_str().unwrap(),
                    "--out",
                    &result,
                    "--params",
                    &params,
                    "--filter",
                    filter,
                    "--rate",
                    "2000",
                    "--tune-queries",
                    "10",
                    "--effort",
                    "1",
                ],
                &stream[..],
            ]
            .concat(),
        );
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        serde_json::from_str(&std::fs::read_to_string(result).unwrap()).unwrap()
    };
    // a brute force finds every exact answer, by its own filter and by the driver's
    for filter in ["native", "post"] {
        let r = run(filter, "none", filter);
        assert_eq!(r["violations_other_user_returned"], 0, "{filter}");
        assert_eq!(r["violations_deleted_returned"], 0, "{filter}");
        assert_eq!(r["probe_not_found"], 0, "{filter}");
        let sizes = r["sizes"].as_array().unwrap();
        assert_eq!(sizes.len(), 4);
        for s in sizes {
            // the post-filter asks for twice the rows that hold ten on average, so it may miss some of a topic user
            if filter == "native" {
                assert_eq!(s["recall_min"], 1.0, "{}", s["percent"]);
                assert_eq!(s["returned_fewer_than_ten"], 0, "{}", s["percent"]);
            }
            assert!(s["search"]["n"].as_u64().unwrap() > 0);
            assert_eq!(s["checkpoints"].as_array().unwrap().len(), 11);
        }
    }
    let r = run("other", "other_user", "native");
    assert!(r["violations_other_user_returned"].as_u64().unwrap() > 0);
    assert_eq!(r["meets_limits"], false);
}

#[test]
fn a_run_that_cannot_start_ends_with_the_setup_code() {
    let out = streaming_bench(&["run", "--adapter", "/nonexistent/libbk_none.so"]);
    assert_eq!(out.status.code(), Some(2));
}

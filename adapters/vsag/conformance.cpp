// Use fp32 so that quantization cannot hide a missed change.
#include "../../include/bakeoff.h"

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <thread>

static void check(bool ok, const char* message) {
  if (!ok) {
    std::fprintf(stderr, "%s\n", message);
    std::_Exit(1);
  }
}

int main() {
  constexpr size_t n = 32;
  uint64_t ids[n];
  float rows[n * n] = {};
  for (size_t i = 0; i < n; ++i) {
    ids[i] = i;
    rows[i * n + i] = 1;
  }
  bk_index* h = nullptr;
  check(bk_open(n, BK_METRIC_L2, R"({"base":"fp32","rerank":"none","remove_batch":0,"max_degree":64})", 2, &h) == BK_OK, "open");
  check(bk_build(h, n, ids, rows) == BK_OK, "build");
  auto nearest = [&](const float* q) {
    uint64_t id;
    float distance;
    uint32_t count;
    check(bk_search(h, q, 1, 200, &id, &distance, &count) == BK_OK, "search");
    check(count == 1 && id == 0, "row disappeared during replacement");
    return distance;
  };
  float edited[n] = {1, 0.02f};
  check(bk_update(h, 0, edited) == BK_OK, "update");
  check(nearest(edited) < 1e-8f, "small update was skipped");

  for (int i = 0; i < 100; ++i)
    check(bk_update(h, 0, edited) == BK_OK, "identical update");
  check(bk_remove(h, n - 1) == BK_OK, "mark");
  char stats[4096];
  size_t needed;
  check(bk_stats(h, stats, sizeof(stats), &needed) == BK_OK, "stats");
  const auto bytes = std::to_string(n * n * sizeof(float));
  check(std::string(stats).find("\"saved_full_vector_bytes\":" + bytes + ",") != std::string::npos, "incorrect saved vector size");
  check(std::string(stats).find("\"dead_rows\":1,") != std::string::npos, "identical updates left marked copies");

  // Row 0 moves beside row 1 and back. Both positions beat row 1 for the same query.
  float moved[n] = {0, 1.1f}, query[n] = {1.2f, 1.15f};

  std::atomic<bool> started{false}, done{false};
  std::thread reader([&] {
    do {
      nearest(query);
      started = true;
    } while (!done);
  });
  while (!started) std::this_thread::yield();
  for (int i = 0; i < 16; ++i)
    check(bk_update(h, 0, i % 2 ? edited : moved) == BK_OK, "replacement");
  done = true;
  reader.join();
  check(bk_stats(h, stats, sizeof(stats), &needed) == BK_OK, "stats");
  check(std::string(stats).find("\"relabelled_adds\":0,") == std::string::npos, "no replacement exercised");
  check(bk_close(h) == BK_OK, "close");
}

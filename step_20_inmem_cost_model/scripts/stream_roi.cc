// Copyright (c) 2026
// SPDX-License-Identifier: BSD-3-Clause
//
// STREAM (copy / scale / add / triad) for the Step 16/19 gem5 ROI harness
// (MODELING_PLAN.md L2: streaming, write-heavy traffic for the MAC_old store).
//
// Drop-in for /tmp/gapbs_kernel_roi: accepts the GAPBS arguments the guest
// script passes and marks the ROI with the same gem5-bridge hypercalls.
//   -g G   array length = 2^(G+5) doubles per array (G=16 -> 2M = 16 MiB;
//          3 arrays = 48 MiB, 24x the 2 MiB L3 and 6x the data covered by a
//          1 MiB MAC store)
//   -i N   STREAM iterations (each = copy, scale, add, triad); the gem5 ROI
//          cap (ROI_MAX_INSTS) usually ends the run first
//   -n, -f ignored; --no-roi skips the hypercalls (native testing)
// Arrays are initialised before the ROI, so every ROI write is a dirty
// writeback of a line that was read (or RFO-read) during the ROI or init.
//
// Build (static, plain SSE2 like the GAPBS binaries; keep the loops as loops):
//   g++ -O2 -static -fno-tree-loop-distribute-patterns -fno-builtin \
//       -o stream_roi stream_roi.cc && strip stream_roi

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

static void hypercall(int n, bool no_roi) {
    if (no_roi)
        return;
    char cmd[64];
    std::snprintf(cmd, sizeof cmd, "gem5-bridge hypercall %d", n);
    const int st = std::system(cmd);
    if (st != 0)
        std::fprintf(stderr, "warning: '%s' exited with %d\n", cmd, st);
}

int main(int argc, char **argv) {
    int g = 16, iters = 20;
    bool no_roi = false;
    for (int i = 1; i < argc; ++i) {
        const std::string a(argv[i]);
        auto val = [&]() -> const char * {
            if (i + 1 >= argc) { std::fprintf(stderr, "missing value for %s\n", a.c_str()); std::exit(2); }
            return argv[++i];
        };
        if (a == "-g") g = std::atoi(val());
        else if (a == "-i") iters = std::atoi(val());
        else if (a == "-n" || a == "-f" || a == "-t") (void)val();
        else if (a == "--no-roi") no_roi = true;
        else { std::fprintf(stderr, "unknown argument %s\n", a.c_str()); return 2; }
    }
    if (g < 1 || g > 26 || iters < 1) { std::fprintf(stderr, "bad -g/-i\n"); return 2; }

    const size_t n = size_t(1) << (g + 5);
    double *a = static_cast<double *>(std::aligned_alloc(64, n * sizeof(double)));
    double *b = static_cast<double *>(std::aligned_alloc(64, n * sizeof(double)));
    double *c = static_cast<double *>(std::aligned_alloc(64, n * sizeof(double)));
    if (!a || !b || !c) { std::fprintf(stderr, "alloc failed\n"); return 1; }
    for (size_t j = 0; j < n; ++j) { a[j] = 1.0; b[j] = 2.0; c[j] = 0.0; }

    std::printf("STEP16_CONFIG kernel=stream scale=%d elems=%zu bytes_per_array=%zu iters=%d no_roi=%d omp_threads=1\n",
                g, n, n * sizeof(double), iters, no_roi ? 1 : 0);
    std::fflush(stdout);

    const double s = 3.0;
    hypercall(4, no_roi);   // ROI begins
    for (int k = 0; k < iters; ++k) {
        for (size_t j = 0; j < n; ++j) c[j] = a[j];             // copy
        for (size_t j = 0; j < n; ++j) b[j] = s * c[j];         // scale
        for (size_t j = 0; j < n; ++j) c[j] = a[j] + b[j];      // add
        for (size_t j = 0; j < n; ++j) a[j] = b[j] + s * c[j];  // triad
    }
    hypercall(3, no_roi);   // ROI ends (harness exits here under gem5)

    // Checksum so nothing is optimised away; matches the closed form.
    double ea = 1.0, eb = 2.0, ec = 0.0;
    for (int k = 0; k < iters; ++k) { ec = ea; eb = s * ec; ec = ea + eb; ea = eb + s * ec; }
    double sa = 0, sb = 0, sc = 0;
    for (size_t j = 0; j < n; ++j) { sa += a[j]; sb += b[j]; sc += c[j]; }
    const bool ok = sa == ea * n && sb == eb * n && sc == ec * n;
    std::printf("STREAM_RESULT ok=%d sum_a=%.6e sum_b=%.6e sum_c=%.6e\n", ok ? 1 : 0, sa, sb, sc);
    return ok ? 0 : 1;
}

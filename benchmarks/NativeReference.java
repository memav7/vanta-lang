// Java reference: standard library only, same workloads and output as
// native_reference.cpp and native_reference.rs. Run by benchmarks/rc5_run.py
// as `java -cp DIR NativeReference MODE COUNT SEED`. Cold-process timings
// include JVM startup and JIT warm-up, which dominate these short workloads.
import java.util.Arrays;

public final class NativeReference {
    private NativeReference() {}

    // 32-bit linear congruential generator with unsigned wrap-around, as the
    // C++ and Rust references use.
    private static int next(int state) {
        return state * 1664525 + 1013904223;
    }

    private static long[] values(int n, int state) {
        long[] xs = new long[n];
        for (int i = 0; i < n; i++) {
            state = next(state);
            xs[i] = Integer.remainderUnsigned(state, 2000001) - 1000000L;
        }
        return xs;
    }

    public static void main(String[] args) throws InterruptedException {
        if (args.length != 3) throw new IllegalArgumentException("usage: MODE COUNT SEED");
        int n = Integer.parseInt(args[1]);
        int seed = Integer.parseUnsignedInt(args[2]);
        StringBuilder out = new StringBuilder();
        switch (args[0]) {
            case "integer" -> {
                int state = seed;
                long sum = 0;
                for (int i = 0; i < n; i++) {
                    state = next(state);
                    sum += Integer.remainderUnsigned(state, 1000000);
                }
                out.append(sum).append('\n');
            }
            case "sort" -> {
                long[] xs = values(n, seed);
                if (xs.length < 5) throw new IllegalArgumentException("count must be at least 5");
                Arrays.sort(xs);
                long middle = xs[n / 2];
                int lo = 0, hi = n;  // first index with xs[i] >= middle
                while (lo < hi) {
                    int mid = (lo + hi) >>> 1;
                    if (xs[mid] < middle) lo = mid + 1; else hi = mid;
                }
                long[] top = new long[5];
                for (int i = 0; i < 5; i++) top[i] = xs[n - 1 - i];
                out.append(xs[0]).append('\n').append(middle).append('\n').append(xs[n - 1])
                   .append('\n').append(lo).append('\n').append(Arrays.toString(top)).append('\n');
            }
            case "parallel" -> {
                long[] xs = values(n, seed);
                long[] squares = new long[n];
                final int workers = 4;  // one partition on the caller, three threads
                Thread[] threads = new Thread[workers - 1];
                for (int w = 1; w < workers; w++) {
                    final int a = (int) ((long) n * w / workers), b = (int) ((long) n * (w + 1) / workers);
                    threads[w - 1] = new Thread(() -> { for (int i = a; i < b; i++) squares[i] = xs[i] * xs[i]; });
                    threads[w - 1].start();
                }
                for (int i = 0, b = n / workers; i < b; i++) squares[i] = xs[i] * xs[i];
                for (Thread t : threads) t.join();
                long sum = 0;
                for (long s : squares) sum += s;
                out.append(sum).append('\n').append(squares[0]).append('\n').append(squares[n - 1]).append('\n');
            }
            default -> throw new IllegalArgumentException("unknown workload " + args[0]);
        }
        System.out.print(out);
    }
}

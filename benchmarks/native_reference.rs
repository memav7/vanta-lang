// Rust reference: standard library only, optimized with rustc -C opt-level=3.
// It uses runtime arguments rather than a hardcoded checksum.
use std::{env, thread};

fn values(n: usize, mut state: u32) -> Vec<i64> {
    (0..n).map(|_| {
        state = state.wrapping_mul(1664525).wrapping_add(1013904223);
        (state % 2000001) as i64 - 1000000
    }).collect()
}

fn main() {
    let args: Vec<String> = env::args().collect();
    assert_eq!(args.len(), 4);
    let n: usize = args[2].parse().expect("count");
    let seed: u32 = args[3].parse().expect("seed");
    match args[1].as_str() {
        "integer" => {
            let mut state = seed;
            let mut sum = 0i64;
            for _ in 0..n {
                state = state.wrapping_mul(1664525).wrapping_add(1013904223);
                sum += (state % 1000000) as i64;
            }
            println!("{}", sum);
        }
        "sort" => {
            let mut xs = values(n, seed);
            assert!(xs.len() >= 5);
            xs.sort_unstable();
            let middle = xs[n / 2];
            let index = xs.partition_point(|x| *x < middle);
            let top: Vec<_> = xs.iter().rev().take(5).copied().collect();
            println!("{}\n{}\n{}\n{}\n{:?}", xs[0], middle, xs[n - 1], index, top);
        }
        "parallel" => {
            let xs = values(n, seed);
            let mut out = vec![0i64; n];
            let workers = 4;
            // Exactly four partitions (one on caller, three scoped workers).
            thread::scope(|scope| {
                let mut remaining = out.as_mut_slice();
                let mut caller: Option<(&mut [i64], &[i64])> = None;
                for w in 0..workers {
                    let a = n * w / workers;
                    let b = n * (w + 1) / workers;
                    let (chunk, rest) = remaining.split_at_mut(b - a);
                    remaining = rest;
                    let src = &xs[a..b];
                    if w == 0 {caller = Some((chunk, src));}
                    else { scope.spawn(move || {
                        for (o, x) in chunk.iter_mut().zip(src.iter()) { *o = *x * *x; }
                    }); }
                }
                if let Some((chunk, src)) = caller {
                    for (o, x) in chunk.iter_mut().zip(src.iter()) { *o = *x * *x; }
                }
            });
            let sum: i64 = out.iter().sum();
            println!("{}\n{}\n{}", sum, out[0], out[n - 1]);
        }
        _ => panic!("unknown workload")
    }
}

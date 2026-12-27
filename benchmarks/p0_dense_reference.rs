// Same signed Int64 input data as the generated C++ harness. In-process loop
// timing; checked additions in original order. No guest fuel or frame budget.
use std::{env, fs::File, hint::black_box, io::{BufRead, BufReader}, time::Instant};

#[inline(never)]
fn checked(xs: &[i64], initial: i64) -> i64 {
    let mut total = initial;
    for &x in xs {
        total = total.checked_add(x).expect("integer overflow");
    }
    total
}
fn main() {
    let args: Vec<String> = env::args().collect();
    assert_eq!(args.len(), 3);
    let xs: Vec<i64> = BufReader::new(File::open(&args[1]).expect("fixture"))
        .lines().map(|line| line.expect("fixture read").parse().expect("fixture integer")).collect();
    let passes: usize = args[2].parse().expect("passes");
    let expected = checked(&xs, -17);
    let mut checksum: u64 = 0;
    let start = Instant::now();
    for j in 0..passes {
        let initial = -17 + (j % 7) as i64;
        checksum = checksum.wrapping_add(checked(black_box(&xs), black_box(initial)) as u64);
    }
    let elapsed = start.elapsed().as_secs_f64() * 1000.0;
    let expected_checksum = (0..passes).fold(0u64, |s, j| s.wrapping_add((expected + (j%7) as i64) as u64));
    assert_eq!(checksum, expected_checksum);
    println!("{:.9} {}", elapsed, checksum);
}

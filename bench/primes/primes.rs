fn is_prime(n: i64) -> bool { if n < 2 { return false; } let mut d = 2i64; while d * d <= n { if n % d == 0 { return false; } d += 1; } true }
fn main() { let mut c = 0i64; for n in 0..std::hint::black_box(3_000_000i64) { if is_prime(n) { c += 1; } } println!("{}", c); }

fn main() { let mut t = 0i64; for i in 0..std::hint::black_box(50_000_000i64) { t = (t + i * 3 + 7) % 1000003; } println!("{}", t); }

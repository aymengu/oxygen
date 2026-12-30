fn walk(n: i64, path: i64) -> i64 { if n < 2 { return n + path % 7; } walk(n - 1, path * 2) + walk(n - 2, path * 2 + 1) }
fn main() { println!("{}", walk(35, std::hint::black_box(0))); }

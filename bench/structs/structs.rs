#[derive(Clone, Copy)] struct P { x: i64, y: i64, vx: i64, vy: i64 }
fn main() { let mut ps = [P { x: 0, y: 0, vx: 0, vy: 0 }; 1000]; for i in 0..1000 { ps[i].vx = i as i64 % 7; ps[i].vy = i as i64 % 5; } for _ in 0..std::hint::black_box(20000) { for p in ps.iter_mut() { p.x += p.vx; p.y += p.vy; } } let mut t = 0i64; for p in ps.iter() { t += p.x + p.y; } println!("{}", t); }

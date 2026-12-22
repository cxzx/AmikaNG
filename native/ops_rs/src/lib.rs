//! AmikaNG native operator ABI implementation (Rust cdylib build used when a
//! C++/CUDA compiler is unavailable). Mirrors native/amika_ops.cpp exactly.
use std::slice;

#[no_mangle]
pub extern "C" fn amika_ops_impl_name() -> *const i8 {
    b"rust_cdylib\0".as_ptr() as *const i8
}

#[no_mangle]
pub unsafe extern "C" fn amika_matmul_f32(
    a: *const f32, b: *const f32, out: *mut f32, m: i32, k: i32, n: i32,
) {
    let (m, k, n) = (m as usize, k as usize, n as usize);
    let a = slice::from_raw_parts(a, m * k);
    let b = slice::from_raw_parts(b, k * n);
    let out = slice::from_raw_parts_mut(out, m * n);
    for i in 0..m {
        for j in 0..n {
            let mut acc = 0.0f32;
            for t in 0..k { acc += a[i * k + t] * b[t * n + j]; }
            out[i * n + j] = acc;
        }
    }
}

#[no_mangle]
pub unsafe extern "C" fn amika_add_f32(a: *const f32, b: *const f32, out: *mut f32, n: i32) {
    let n = n as usize;
    let a = slice::from_raw_parts(a, n);
    let b = slice::from_raw_parts(b, n);
    let out = slice::from_raw_parts_mut(out, n);
    for i in 0..n { out[i] = a[i] + b[i]; }
}

#[no_mangle]
pub unsafe extern "C" fn amika_relu_f32(a: *const f32, out: *mut f32, n: i32) {
    let n = n as usize;
    let a = slice::from_raw_parts(a, n);
    let out = slice::from_raw_parts_mut(out, n);
    for i in 0..n { out[i] = if a[i] > 0.0 { a[i] } else { 0.0 }; }
}

#[no_mangle]
pub unsafe extern "C" fn amika_softmax_f32(x: *const f32, out: *mut f32, rows: i32, cols: i32) {
    let (rows, cols) = (rows as usize, cols as usize);
    let x = slice::from_raw_parts(x, rows * cols);
    let out = slice::from_raw_parts_mut(out, rows * cols);
    for r in 0..rows {
        let row = &x[r * cols..(r + 1) * cols];
        let mx = row.iter().cloned().fold(f32::NEG_INFINITY, f32::max);
        let mut sum = 0.0f32;
        for j in 0..cols {
            let v = (row[j] - mx).exp();
            out[r * cols + j] = v;
            sum += v;
        }
        for j in 0..cols { out[r * cols + j] /= sum; }
    }
}

#[no_mangle]
pub unsafe extern "C" fn amika_layernorm_f32(
    x: *const f32, weight: *const f32, bias: *const f32, out: *mut f32,
    rows: i32, cols: i32, eps: f32,
) {
    let (rows, cols) = (rows as usize, cols as usize);
    let x = slice::from_raw_parts(x, rows * cols);
    let out = slice::from_raw_parts_mut(out, rows * cols);
    let w = if weight.is_null() { None } else { Some(slice::from_raw_parts(weight, cols)) };
    let bi = if bias.is_null() { None } else { Some(slice::from_raw_parts(bias, cols)) };
    for r in 0..rows {
        let row = &x[r * cols..(r + 1) * cols];
        let mean = row.iter().sum::<f32>() / cols as f32;
        let var = row.iter().map(|v| (v - mean) * (v - mean)).sum::<f32>() / cols as f32;
        let inv = 1.0 / (var + eps).sqrt();
        for j in 0..cols {
            let wj = w.map(|v| v[j]).unwrap_or(1.0);
            let bj = bi.map(|v| v[j]).unwrap_or(0.0);
            out[r * cols + j] = (row[j] - mean) * inv * wj + bj;
        }
    }
}
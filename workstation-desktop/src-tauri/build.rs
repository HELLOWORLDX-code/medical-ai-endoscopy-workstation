fn main() {
    // Re-embed the Vite output whenever the desktop frontend changes.
    println!("cargo:rerun-if-changed=../dist");
    println!("cargo:rerun-if-changed=resources/backend");
    tauri_build::build()
}

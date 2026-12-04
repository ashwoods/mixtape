fn main() {
    gst_plugin_version_helper::info();
    // macOS: where the plugin finds the GStreamer it links when that is GStreamer's PyPI wheels,
    // whose libraries are named @rpath/…: those of `mixtape[gst]`, beside mixtape_sink/ in
    // site-packages, then Homebrew's. A plugin linked against Homebrew's names its libraries by
    // their full paths and ignores both.
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        for rpath in ["@loader_path/../gstreamer_libs/lib", "/opt/homebrew/lib"] {
            println!("cargo:rustc-cdylib-link-arg=-Wl,-rpath,{rpath}");
        }
    }
}

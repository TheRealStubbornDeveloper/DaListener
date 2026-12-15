fn main() {
    println!("cargo:rerun-if-changed=../dalistener/assets/DaListener.ico");
    if std::env::var("TARGET").unwrap().ends_with("windows-gnu") {
        let root = std::path::PathBuf::from(std::env::var_os("OUT_DIR").unwrap());
        let rc = root.join("icon.rc");
        let obj = root.join("icon.o");
        std::fs::write(&rc, "1 ICON \"../dalistener/assets/DaListener.ico\"\n").unwrap();
        let status = std::process::Command::new("windres")
            .arg(&rc)
            .arg("-O")
            .arg("coff")
            .arg(&obj)
            .status()
            .unwrap();
        assert!(status.success(), "Unable to embed application icon");
        println!("cargo:rustc-link-arg={}", obj.display());
    }
}

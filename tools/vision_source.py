"""Export only the two OCR/visual crates from the patched upstream workspace.

Usage: python tools/vision_source.py vendor/goodscanner build/vision
The destination must not exist. The source is never modified.
"""
from pathlib import Path
import argparse
import re
import shutil


def export(src, dest):
    src,dest=Path(src).resolve(),Path(dest).resolve()
    if dest.is_relative_to(src):
        raise ValueError('Use an independent output directory')
    dest.mkdir(parents=True)
    def copy(name):
        out=dest/name
        out.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(src/name,out)
    def part(name, blocks=(), omit=(), additions=''):
        s=(src/name).read_text(encoding='utf8')
        for begin,end,new in blocks:
            start=s.index(begin)
            s=s[:start]+new+s[s.index(end,start+len(begin)):]
        lines=[line for line in s.splitlines() if not line.strip().startswith(omit)]
        out=dest/name
        out.parent.mkdir(parents=True,exist_ok=True)
        out.write_text('\n'.join(lines)+'\n'+additions,encoding='utf8')
    for folder in ('yas/src','genshin/window_info','genshin/src/manager','genshin/src/scanner'):
        for file in (src/folder).rglob('*'):
            if file.is_file() and not file.is_symlink():
                copy(file.relative_to(src))
    for name in ('Cargo.lock','yas/Cargo.toml','genshin/src/fs_utils.rs','genshin/src/server.rs',
                 'genshin/src/bin/workbench_goodscanner.rs','THIRD_PARTY_NOTICES.md'):
        copy(name)
    part('Cargo.toml',omit=('"application"', '"experimental/hsr"'))
    part('genshin/Cargo.toml',
         [('capture = [','[dependencies]',''),('# capture-only dependencies',"[target.",'')],
         ('pktmon =', 'futures =', 'reqwest =', 'zip ='),
         '\n[dev-dependencies]\nreqwest = { version = "0.11", features = ["blocking", "json"] }\n')
    part('genshin/src/lib.rs',omit=('#[cfg(feature = "capture")]', 'pub mod capture;', 'pub mod updater;'))
    part('genshin/src/cli.rs',[
        ('// ONNX Runtime auto-download','// Rayon thread pool', '''// Local ONNX Runtime only.
#[cfg(target_os = "windows")]
fn ensure_onnxruntime() -> Result<()> {
    let path = std::env::var_os("ORT_DYLIB_PATH").context("bundled ONNX runtime required")?;
    anyhow::ensure!(std::path::Path::new(&path).is_file(), "missing bundled ONNX runtime");
    Ok(())
}

'''),
        ('    // --- GOODCapture GUI settings', '    /// Advanced: force OCR v5',''),
        ('            capture_include_characters: true,','            ocr_pool_v5_override:', ''),
        ('    #[test]\n    fn user_config_persists_goodcapture_options()', '\n}', '')])
    part('genshin/src/scanner/common/mappings.rs',[
        ('const MAPPINGS_URL:', '/// Constellation bonus info', '''const MAPPINGS_CACHE_PATH: &str = "data/mappings.json";

'''),
        ('/// Check cache freshness', 'impl MappingManager {', '''fn fetch_if_needed() -> Result<()> {
    anyhow::ensure!(Path::new(MAPPINGS_CACHE_PATH).is_file(), "bundled mappings missing");
    Ok(())
}

''')])
    part('genshin/src/scanner/achievement/catalog.rs',[
        ('fn fetch_if_needed() -> Result<()> {', '#[cfg(test)]', '''fn fetch_if_needed() -> Result<()> {
    anyhow::bail!("This Workbench build accepts artifact scans only")
}

''')],('const CATALOG_URL:',))
    for f in (dest/'genshin/src').rglob('*.rs'):
        if re.search(r'\b(?:ReadProcessMemory|WriteProcessMemory|CreateRemoteThread|VirtualAllocEx|pktmon)\b',
                     f.read_text(encoding='utf8')):
            raise ValueError(f'Unexpected non-visual code in {f.name}')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    export(args.source,args.output)

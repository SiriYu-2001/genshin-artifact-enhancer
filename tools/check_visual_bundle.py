"""Build-time Windows release checks. Not part of the application runtime."""
from pathlib import Path
import pefile

EXPECTED_PROGRAMS = {
    'ArtifactWorkbench.exe',
    'bin/goodscanner/workbench_goodscanner.exe',
    'vendor/yas/target/release/yas_readonly.exe',
}
BLOCKED_IMPORTS = {
    b'readprocessmemory', b'writeprocessmemory', b'ntreadvirtualmemory', b'ntwritevirtualmemory',
    b'zwreadvirtualmemory', b'zwwritevirtualmemory', b'virtualallocex', b'createremotethread',
    b'createremotethreadex', b'pcap_open_live', b'pcap_create', b'pcap_loop', b'windivertopen',
}
BLOCKED_LIBS = {b'packet.dll', b'wpcap.dll', b'pcap.dll', b'windivert.dll', b'npcap.dll'}


def verify_visual_bundle(root):
    root=Path(root)
    files={p.relative_to(root).as_posix():p for p in root.rglob('*') if p.is_file()}
    if {name for name,p in files.items() if p.suffix.lower()=='.exe'}!=EXPECTED_PROGRAMS:
        raise ValueError('Unexpected or missing program in visual-only package')
    checked=0
    for name,p in files.items():
        if (p.suffix.lower() in ('.sys','.pcap','.pcapng','.etl','.db','.sqlite','.sqlite3','.log') or
            any(part in name.lower() for part in ('/psutil/', '_psutil_', 'ggcapture', 'goodcapture','pktmon','windivert')) or
            name.lower().startswith(('runtime/','.git/','bin/gg')) or p.name.lower().encode() in BLOCKED_LIBS):
            raise ValueError(f'Unexpected component in visual-only package: {name}')
        if p.suffix.lower() not in ('.exe','.dll','.pyd'):
            continue
        checked+=1
        # Examine actual direct and delayed imports. Windows API-set forwarder
        # DLLs contain export names, which are not evidence of use by a caller.
        with pefile.PE(str(p),fast_load=True) as pe:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY[k] for k in
                ('IMAGE_DIRECTORY_ENTRY_IMPORT','IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT')])
            for group in ('DIRECTORY_ENTRY_IMPORT','DIRECTORY_ENTRY_DELAY_IMPORT'):
                for entry in getattr(pe,group,[]):
                    names={x.name.lower() for x in entry.imports if x.name}
                    if entry.dll.lower() in BLOCKED_LIBS or names & BLOCKED_IMPORTS:
                        raise ValueError(f'Unexpected process-memory or capture dependency: {name}')
        if name in EXPECTED_PROGRAMS:
            blob=p.read_bytes().lower()
            markers=BLOCKED_IMPORTS|BLOCKED_LIBS|{b'pktmon',b'windivert',b'goodcapture'}
            if any(m in blob or m.decode('ascii').encode('utf-16-le') in blob for m in markers):
                raise ValueError(f'Unexpected non-visual marker in {name}')
    return checked

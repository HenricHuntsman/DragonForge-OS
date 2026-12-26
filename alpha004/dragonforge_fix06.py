#!/usr/bin/env python3
"""DragonForge OS Alpha003 Fix06. Existing Fedora build and disposable QEMU test with opt-in user NAT."""
import argparse, hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile
P=pathlib.Path
HERE=P(__file__).resolve().parent
WORK=P.home()/'DragonHub/DragonForge-OS/Alpha003-Fix01'
SOURCE=P.home()/'Downloads/DragonDeck-3.10.3/SteamOS-3.10.3-rootfs.img'
EXPECTED='b700e81192562aee362fe8f837e914dfcda5041172f677fc7583205603d5f0e0'
FILES=['kernel','initrd','system.raw']
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def check(ok,msg):
    if not ok: raise ValueError(msg)
def require(*names):
    absent=[n for n in names if not shutil.which(n)]
    check(not absent,'Missing tools: '+', '.join(absent)+'. Fedora packages: sudo dnf install /usr/bin/guestfish /usr/bin/lsinitrd /usr/bin/qemu-system-x86_64 qemu-ui-gtk qemu-device-display-virtio-vga')
def new(prefix):
    WORK.mkdir(parents=True,exist_ok=True)
    return P(tempfile.mkdtemp(prefix=prefix+'-',dir=WORK))
def command(d,run,bus,kvm,internet=False,nic_model="virtio-net-pci"):
    check(nic_model in ("virtio-net-pci","e1000"),"Unsupported NIC")
    nic=f"user,model={nic_model},ipv6=off" if internet else "none"
    flag=" dragonforge.internet=1" if internet else ""
    root='vda' if bus=='virtio' else 'sda'
    return ['qemu-system-x86_64','-name','DragonForge OS Alpha003 Fix06','-machine','q35,accel='+('kvm' if kvm else 'tcg'),
        '-cpu','host' if kvm else 'max','-m','4096','-smp','4' if kvm else '2',
        '-kernel',str(d/'kernel'),'-initrd',str(d/'initrd'),
        '-append',f'root=/dev/{root} rootfstype=btrfs rw rootwait=45 disablehooks=holo console=tty0 console=ttyS0,115200 systemd.unit=graphical.target systemd.mask=holo-install-steamcl.service systemd.mask=systemd-repart.service systemd.mask=serial-getty@ttyS0.service systemd.show_status=yes{flag}',
        '-drive',f'file={d}/system.raw,format=raw,if={bus},snapshot=on','-nic',nic,
        '-display','gtk','-vga','virtio','-monitor','none','-no-reboot','-serial','file:'+str(run/'serial.log')]
def select(path=None):
    if path: return path.expanduser().resolve()
    builds=[p for p in WORK.glob('build-*') if (p/'build.json').is_file() and not p.is_symlink()]
    check(builds,'No completed Fix01 build found in '+str(WORK))
    return max(builds,key=lambda p:(p/'build.json').stat().st_mtime_ns)
OBS='#!/bin/bash\nset -u\nexec >/dev/ttyS0 2>&1\nmark(){ printf \'\\nDF06:%s\\n\' "$1"; }\nmark "userspace-$(uname -r)"\ndiagnose(){\n  systemctl --no-pager --failed\n  systemctl list-jobs --full --no-pager\n  systemctl show home.mount -p What -p Where -p FragmentPath -p DropInPaths -p After -p Requires -p ActiveState\n  findmnt /home\n  grep -rsnF \'partsets/shared/home\' /usr/lib/systemd/system /etc/systemd/system /run/systemd/generator* 2>/dev/null | head -20\n  loginctl list-sessions --no-legend --no-pager\n  ls -l /dev/dri\n  journalctl -b -n 30 -u sddm --no-pager\n  journalctl -b _UID=1000 --no-pager -n 35 -g \'kwin|plasma|egl|drm|failed|error\'\n}\nsystemctl cat --no-pager home.mount\nif systemctl is-active --quiet home.mount && mountpoint -q /home && [[ /home/deck -ef /dfhome/deck ]] && runuser -u deck -- test -w /home/deck; then\n    mark home-ready\nelse\n    mark home-unverified\n    diagnose\nfi\nseen=0; count=0; prev=\'\'\nfor ((i=0;i<360;i++)); do\n    pgrep -x \'steam|steamwebhelper|steam-runtime|steam-launcher|gamescope|gamescope-sessi\' >/dev/null\n    case $? in\n    0) if (( seen==0 )); then mark client-seen; fi; seen=1;;\n    1) ;;\n    *) mark probe-error; exit 1;;\n    esac\n    if (( i%10 == 0 )); then\n        state=$(systemctl is-active sddm.service)\n        if [[ "$state" != "$prev" ]]; then mark "sddm-$state"; prev=$state; fi\n        mark "sample-$i"\n    fi\n    if (( i==15 || i==45 || i==150 )); then diagnose; fi\n    if pgrep -u deck -x plasmashell >/dev/null && pgrep -u deck -x kwin_wayland >/dev/null; then\n        ((count+=1))\n        if ((count==1)); then mark plasma-started; fi\n        if ((count>=31)); then\n            for sid in $(loginctl list-sessions --no-legend --no-pager | awk \'$3=="deck" {print $1}\'); do\n                props=$(loginctl show-session "$sid" -p Type -p Active -p Remote -p Name -p Service)\n                if grep -qx Type=wayland <<<"$props" && grep -qx Active=yes <<<"$props" && grep -qx Remote=no <<<"$props" && grep -qx Name=deck <<<"$props"; then\n                    echo "$props"\n                    mark wayland-active\n                    if grep -qx Service=sddm-autologin <<<"$props"; then mark automatic-login; fi\n                    if ((seen==0)); then mark clean-samples; fi\n                    mark finished\n                    exit 0\n                fi\n            done\n        fi\n    else\n        count=0\n    fi\n    sleep 1\ndone\ndiagnose\nmark timeout\n'
import time, zipfile
def patch_disk(d,run,disk):
    check(shutil.disk_usage(run).free>14*1024**3,'Allow 14 GiB free for a temporary guest disk.')
    print('Making a private temporary copy. The original build stays unchanged.',flush=True)
    subprocess.run(['cp','--reflink=auto','--sparse=always','--',str(d/'system.raw'),str(disk)],check=True)
    (run/'observe').write_text(OBS)
    for name in ('netcheck.sh','netcheck.service'):
        shutil.copyfile(HERE/name,run/name)
    (run/'login').write_text('[Autologin]\nUser=deck\nSession=plasma.desktop\nRelogin=false\n')
    (run/'hidden').write_text('[Desktop Entry]\nType=Application\nName=Steam\nExec=/usr/bin/steam -silent %U\nHidden=true\n')
    (run/'fstab').write_text('# DragonForge disposable single-volume guest\nLABEL=DFOS003 / btrfs defaults 0 0\n')
    (run/'home.mount').write_text('[Unit]\nDescription=DragonForge disposable guest home\nBefore=local-fs.target\n\n[Mount]\nWhat=/dfhome\nWhere=/home\nType=none\nOptions=bind\n\n[Install]\nWantedBy=local-fs.target\n')
    preflight="""run
mount-ro /dev/sda /
download /etc/fstab fstab.before
download /etc/passwd passwd.before
download /usr/share/wayland-sessions/plasma.desktop plasma.before
vfs-label /dev/sda
is-dir /home/deck
is-dir /dfhome
umount-all
"""
    with (run/'guest-preflight.log').open('w') as log:
        result=subprocess.run(['guestfish','--ro','--format=raw','-a',str(disk)],input=preflight,text=True,cwd=run,stdout=log,stderr=subprocess.STDOUT,env=dict(os.environ,LIBGUESTFS_BACKEND='direct'),timeout=180)
    check(result.returncode==0,'Guest preflight failed; see guest-preflight.log')
    lines=(run/'guest-preflight.log').read_text(errors='replace').splitlines()
    check(lines[-3:]==['DFOS003','true','false'],'Unexpected guest volume label or home layout; see guest-preflight.log')
    check(re.search(r'^deck:[^:]*:1000:1000:[^:]*:/home/deck:',(run/'passwd.before').read_text(),re.M),'Unexpected guest user')
    (run/'passwd.before').unlink()
    check('startplasma-wayland' in (run/'plasma.before').read_text(),'Unexpected KDE Wayland session')
    script="""run
mount /dev/sda /
cat /etc/fstab
-cat /usr/lib/systemd/system/home.mount
-cat /etc/systemd/system/home.mount
mkdir /dfhome
mv /home/deck /dfhome/deck
rm-f /etc/fstab
upload fstab /etc/fstab
download /etc/fstab fstab.read
chown 1000 1000 /dfhome/deck
chmod 0700 /dfhome/deck
rm-f /etc/systemd/system/home.mount
upload home.mount /etc/systemd/system/home.mount
mkdir-p /etc/systemd/system/local-fs.target.wants
ln-sf ../home.mount /etc/systemd/system/local-fs.target.wants/home.mount
download /etc/systemd/system/home.mount home.mount.read
rm-f /usr/bin/dragonforge-observe
upload observe /usr/bin/dragonforge-observe
chmod 0755 /usr/bin/dragonforge-observe
rm-f /usr/bin/dragonforge-netcheck
upload netcheck.sh /usr/bin/dragonforge-netcheck
chmod 0755 /usr/bin/dragonforge-netcheck
rm-f /etc/systemd/system/dragonforge-netcheck.service
upload netcheck.service /etc/systemd/system/dragonforge-netcheck.service
ln-sf ../dragonforge-netcheck.service /etc/systemd/system/multi-user.target.wants/dragonforge-netcheck.service
download /usr/bin/dragonforge-netcheck netcheck.sh.read
download /etc/systemd/system/dragonforge-netcheck.service netcheck.service.read
rm-f /etc/sddm.conf
upload login /etc/sddm.conf
rm-f /etc/xdg/autostart/steam.desktop
upload hidden /etc/xdg/autostart/steam.desktop
ln-sf /usr/lib/systemd/system/sddm.service /etc/systemd/system/display-manager.service
ln-sf ../dragonforge-observe.service /etc/systemd/system/multi-user.target.wants/dragonforge-observe.service
download /etc/sddm.conf login.read
download /etc/xdg/autostart/steam.desktop hidden.read
download /usr/bin/dragonforge-observe observe.read
sync
umount-all
"""
    with (run/'guestfish.log').open('w') as log:
        result=subprocess.run(['guestfish','--rw','--format=raw','-a',str(disk)],input=script,text=True,cwd=run,stdout=log,stderr=subprocess.STDOUT,env=dict(os.environ,LIBGUESTFS_BACKEND='direct'),timeout=300)
    check(result.returncode==0,'Guestfish failed. See guestfish.log in the report.')
    for key in ['login','hidden','observe','home.mount','fstab','netcheck.sh','netcheck.service']:
        check((run/key).read_bytes()==(run/(key+'.read')).read_bytes(),'Guest read-back failed: '+key)
def snap(proc,path):
    import select
    def receive():
        deadline=time.monotonic()+4
        while True:
            check(select.select([proc.stdout],[],[],max(0,deadline-time.monotonic()))[0],'QMP timeout')
            msg=json.loads(proc.stdout.readline())
            if 'event' not in msg: return msg
    def send(cmd):
        proc.stdin.write(json.dumps(cmd).encode()+b'\n')
        proc.stdin.flush()
        res=receive()
        check('return' in res,str(res))
    if not getattr(proc,'greeted',False):
        check('QMP' in receive(),'No QMP greeting')
        send({'execute':'qmp_capabilities'})
        proc.greeted=True
    send({'execute':'screendump','arguments':{'filename':str(path)}})
def markers(raw):
    return set(re.findall(rb'DF06:([a-z0-9._+-]{1,100})(?=[\r\n])',raw))
def result_for(raw,code):
    marks=sorted(x.decode() for x in markers(raw))
    faults=[e for e in ['EFI partition not found','Kernel panic','Unable to mount root','Dependency failed for /home','Timed out waiting for device'] if e.lower().encode() in raw.lower()]
    needed={'home-ready','plasma-started','wayland-active','automatic-login','clean-samples','finished'}
    ok=needed.issubset(marks) and any(x.startswith('userspace-7.3.9') for x in marks) and not set(marks).intersection(['client-seen','probe-error','timeout']) and not faults and code==0
    userspace=any(x.startswith('userspace-') for x in marks)
    stage='kde-process-and-session-evidence' if ok else 'userspace-partial' if userspace else 'kernel-or-initramfs-unconfirmed'
    return dict(markers=marks,errors=faults,qemu_exit=code,stage=stage,
                kernel_banner=bool(re.search(rb'Linux version [^\r\n]+',raw)),
                kde_autologin_without_client_sampled=ok,verified_desktop=False,
                visual_confirmation_required=True,serial_square_count=raw.count('■'.encode()))
def network_result(raw,internet,nic_model):
    marks={x.decode() for x in markers(raw)}
    required={'network-test-started','network-default-route','network-dns-ok','network-https-ok'}
    return {"network_requested":internet,"nic_model":nic_model if internet else None,
            "network_https_observed":internet and required.issubset(marks),
            "network_markers":sorted(m for m in marks if m.startswith("network-"))}
def launch(d,run,tmp,a):
    disk=tmp/'guest.raw'
    patch_disk(d,run,disk)
    serial=run/'serial.log'
    kvm=not a.tcg and os.access('/dev/kvm',os.R_OK|os.W_OK)
    args=command(d,run,a.bus,kvm,a.internet,a.nic_model)
    args[args.index('-drive')+1]=f'file={disk},format=raw,if={a.bus},snapshot=on'
    i=args.index('-append')+1
    args[i]=args[i].replace('disablehooks=holo ','disablehooks=holo,plymouth ')+ ' plymouth.enable=0 rd.plymouth=0 systemd.setenv=LIBGL_ALWAYS_SOFTWARE=1 systemd.mask=plymouth-start.service systemd.mask=plymouth-quit-wait.service'
    args[args.index('-display')+1]='gtk,gl=off'
    args[args.index('-vga')+1]=a.vga
    if not a.no_screens: args+=['-qmp','stdio']
    (run/'boot.txt').write_text(args[i]+f'\nKVM={kvm} VGA={a.vga} bus={a.bus}\n')
    (run/'launch.json').write_text(json.dumps({'argv':args,'build':str(d),'build_manifest':json.loads((d/'build.json').read_text())},indent=2))
    print('Opening QEMU with '+('user-mode IPv4 NAT (guest can reach external networks)' if a.internet else 'network disabled')+'. Wait for finished or timeout, then close the VM.',flush=True)
    prev=set(); start=time.monotonic(); offset=0; capture=0
    targets=[12,45,100,220]
    with (run/'qemu.log').open('w') as log, subprocess.Popen(args,cwd=tmp,stdin=subprocess.PIPE,stdout=subprocess.PIPE if not a.no_screens else log,stderr=log,bufsize=0) as proc:
        try:
            while proc.poll() is None:
                if serial.exists():
                    with serial.open('rb') as f:
                        f.seek(offset); data=f.read(); offset=max(0,f.tell()-150)
                else: data=b''
                updates=markers(data)-prev
                prev.update(updates)
                scheduled=targets and time.monotonic()-start>=targets[0]
                if scheduled: targets.pop(0)
                if not a.no_screens and (scheduled or updates.intersection({b'plasma-started',b'finished',b'timeout'})) and capture<8:
                    capture+=1
                    try: snap(proc,run/f'guest-{capture:02d}.ppm')
                    except (OSError,ValueError) as e:
                        with (run/'capture.log').open('a') as f: print(e,file=f)
                for token in sorted(updates): print('Guest:',token.decode(),flush=True)
                if b'finished' in updates: print('Check the KDE panel, open Konsole and close QEMU when ready.',flush=True)
                if b'timeout' in updates: print('Session not confirmed. Close QEMU to collect the report.',flush=True)
                if time.monotonic()-start>=a.max_seconds:
                    (run/'host-timeout.txt').write_text('Host observation limit reached; QEMU terminated. No desktop success inferred.\n')
                    proc.terminate()
                    try: proc.wait(timeout=8)
                    except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=8)
                    break
                time.sleep(1)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=8)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=8)
    raw=serial.read_bytes() if serial.exists() else b''
    clean=re.sub(rb'\x1b(?:\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])',b'',raw)
    lines=clean.decode('utf8','replace').splitlines()
    (run/'boot-summary.txt').write_text('\n'.join(line[:500] for line in lines if 'A start job is running' not in line and re.search(r'DF06:|home.mount|shared/home|dfhome|sddm|failed|timed out|kwin|plasma|dependency',line,re.I))+'\n')
    result=result_for(raw,proc.returncode)
    result['host_timeout']=(run/'host-timeout.txt').exists()
    result.update(network_result(raw,a.internet,a.nic_model))
    (run/'observations.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
    return 0 if result['kde_autologin_without_client_sampled'] else 2
def main():
    check(os.geteuid()!=0,'Run without sudo.')
    os.umask(0o077)
    ap=argparse.ArgumentParser(description='DragonForge Alpha003 Fix06. Private VM, no host disk passthrough. Records guest-only screenshots by default.')
    ap.add_argument('--build',type=P)
    ap.add_argument('--bus',choices=['virtio','ide'],default='virtio')
    ap.add_argument('--vga',choices=['virtio','std'],default='virtio')
    ap.add_argument('--no-screens',action='store_true')
    ap.add_argument('--tcg',action='store_true')
    ap.add_argument('--internet',action='store_true',help='Opt in to QEMU user-mode IPv4 NAT. No port forwarding or bridge.')
    ap.add_argument('--nic-model',choices=['virtio-net-pci','e1000'],default='virtio-net-pci')
    ap.add_argument('--max-seconds',type=int,default=480,choices=range(120,901),metavar='120..900')
    a=ap.parse_args()
    require('guestfish','qemu-system-x86_64','cp')
    check(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'),'Run in your Fedora desktop.')
    d=select(a.build).resolve()
    check(d.parent==WORK.resolve() and d.name.startswith('build-') and ',' not in str(WORK),'Select a Fix01 build directory without commas.')
    info=json.loads((d/'build.json').read_text())
    check(info.get('source_sha256')==EXPECTED,'Wrong source. Expected the 3.10.3 build.')
    print('Checking',d,flush=True)
    for n in FILES:
        p=d/n
        check(p.is_file() and not p.is_symlink() and digest(p)==info['sha256'][n],'Changed file: '+n)
    run=new('fix06')
    print('Evidence:',run,flush=True)
    if not a.no_screens: print('Capturing guest display only. Do not enter personal data.',flush=True)
    try:
        with tempfile.TemporaryDirectory(dir=WORK,prefix='vm-') as t:
            return launch(d,run,P(t),a)
    finally:
        out=P.home()/'Downloads'/('DragonForge-Fix06-'+run.name[6:]+'.zip')
        out.parent.mkdir(exist_ok=True,parents=True)
        with zipfile.ZipFile(out,'x',zipfile.ZIP_DEFLATED,compresslevel=3) as z:
            for p in run.iterdir():
                if p.is_file() and not p.is_symlink() and p.suffix in ('.log','.json','.ppm','.txt','.read'):
                    z.write(p,p.name)
            if sys.exc_info()[0]:
                import traceback
                z.writestr('failure.txt',traceback.format_exc())
        print('Review logs and guest screenshots before sharing:',out)
if __name__=='__main__':
    try: sys.exit(main())
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.CalledProcessError,subprocess.TimeoutExpired) as e: sys.exit(str(e))

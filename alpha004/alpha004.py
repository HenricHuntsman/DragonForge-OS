#!/usr/bin/env python3
"""Persistent, independently staged DragonForge Alpha004 VM + local signed update manager."""
import argparse, contextlib, datetime, fcntl, hashlib, json, os, pathlib, re, shutil, signal, socket, subprocess, sys, tempfile, time, uuid, zipfile
import dragonforge_fix06 as prior
import dragonforge_release as rel

P=pathlib.Path
HERE=P(__file__).resolve().parent
WORK=P.home()/"DragonHub/DragonForge-OS/Alpha004"
GEN_RE=re.compile(r"g[0-9]{6}-[0-9a-f]{12}\Z")
GUEST="/usr/local/share/dragonforge"
GIB=1024**3
def require(x,msg):
    if not x: raise ValueError(msg)
def timestamp(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def digest(p): return prior.digest(p)
def tools(*names): prior.require(*names)
def fsync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)
def fsync_file(path):
    with open(path,"rb") as f: os.fsync(f.fileno())
def atomic_json(path,obj):
    fd,name=tempfile.mkstemp(prefix=".state-",dir=path.parent)
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(obj,f,indent=2); f.write("\n"); f.flush(); os.fsync(f.fileno())
        os.replace(name,path); fsync_dir(path.parent)
    finally:
        if os.path.exists(name): os.unlink(name)
@contextlib.contextmanager
def locked():
    require(not WORK.is_symlink(),"Alpha004 directory is a symlink")
    WORK.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd=os.open(WORK/".lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError("Another Alpha004 operation or VM is running. Shut it down first.")
        yield fd
    finally: os.close(fd)
def read_state():
    path=WORK/"state.json"
    require(path.is_file() and not path.is_symlink(),"No Alpha004 state. Run create first.")
    data=json.loads(path.read_text())
    require(data.get("format")==1 and isinstance(data.get("generations"),dict) and data.get("active") in data["generations"],"Invalid state")
    for gen,item in data["generations"].items():
        require(GEN_RE.fullmatch(gen) and type(item.get("revision")) is int,"Invalid generation metadata")
    return data
def disk_path(gen):
    require(isinstance(gen,str) and GEN_RE.fullmatch(gen),"Invalid generation id")
    p=WORK/"generations"/gen/"disk.qcow2"
    require(p.is_file() and not p.is_symlink() and not p.parent.is_symlink(),"Generation disk unavailable")
    require(p.resolve()==p,"Generation disk path traverses a symlink")
    return p
def disk_info(path):
    data=json.loads(subprocess.check_output(["qemu-img","info","--output=json","-f","qcow2",str(path)],text=True))
    require(data.get("format")=="qcow2" and not data.get("backing-filename") and not data.get("full-backing-filename"),"Refusing disk with backing file")
    require(not data.get("format-specific",{}).get("data",{}).get("data-file"),"Refusing external data file")
    return data
def check_disk(path):
    disk_info(path)
    subprocess.run(["qemu-img","check","-f","qcow2",str(path)],check=True)
def fish(disk,fmt,root,script,readonly=False,name="guestfish"):
    log=root/(name+".log")
    argv=["guestfish","--ro" if readonly else "--rw","--format="+fmt,"-a",str(disk)]
    result=subprocess.run(argv,input=script,text=True,cwd=root,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                         env=dict(os.environ,LIBGUESTFS_BACKEND="direct"),timeout=600)
    log.write_text(result.stdout)
    require(result.returncode==0,f"Guestfish failed. See {log}")
    return result.stdout
def generation(revision): return f"g{revision:06d}-{uuid.uuid4().hex[:12]}"
def verify_source(path):
    path=prior.select(path).resolve()
    require(path.parent==prior.WORK.resolve() and path.name.startswith("build-"),"Select a completed Alpha003-Fix01 build")
    info=json.loads((path/"build.json").read_text())
    require(info.get("source_sha256")==prior.EXPECTED,"Unexpected original source")
    for name in prior.FILES:
        p=path/name
        require(p.is_file() and not p.is_symlink() and digest(p)==info["sha256"][name],"Source changed: "+name)
    return path,info
def check_source_unchanged(path,info):
    for name in prior.FILES:
        require(digest(path/name)==info["sha256"][name],"Alpha003 source changed during create: "+name)
def filesystem_capacity(text):
    vals={}
    for line in text.splitlines():
        if m:=re.fullmatch(r"\s*(bsize|frsize|blocks):\s*(\d+)\s*",line):
            vals[m[1]]=int(m[2])
    require("blocks" in vals and (vals.get("frsize") or vals.get("bsize")),"Unable to verify guest filesystem capacity")
    return vals["blocks"]*(vals.get("frsize") or vals["bsize"])
def ensure_free(size):
    require(shutil.disk_usage(WORK).free>=size,"Insufficient host free space; preserve existing generations")
def generation_commit(stage,gen):
    # No pointer change until candidate is complete; interruption can leave an unreferenced disk.
    dst=WORK/"generations"/gen
    require(not dst.exists(),"Generation already exists")
    fsync_file(stage/"disk.qcow2")
    os.rename(stage,dst); fsync_dir(dst.parent)
    return dst
def release_patch(disk,root,files,initial=False):
    for name, data in files.items(): (root/name).write_bytes(data)
    commands=["run","mount /dev/sda /"]
    if initial:
        commands += ["mkdir-p "+GUEST,"chmod 0755 "+GUEST,
            "mkdir-p /usr/local/bin","rm-f /usr/local/bin/dragonforge-info",
            "upload dragonforge_info.sh /usr/local/bin/dragonforge-info","chmod 0755 /usr/local/bin/dragonforge-info"]
        shutil.copyfile(HERE/"dragonforge_info.sh",root/"dragonforge_info.sh")
    for name in rel.FILES:
        commands += [f"rm-f {GUEST}/{name}",f"upload {name} {GUEST}/{name}",f"chmod 0644 {GUEST}/{name}"]
    commands += ["sync","umount-all"]
    fish(disk,"qcow2",root,"\n".join(commands)+"\n",name="release-write")
    readback=["run","mount-ro /dev/sda /"]+[f"download {GUEST}/{name} {name}.read" for name in rel.FILES]
    if initial: readback+= ["download /usr/local/bin/dragonforge-info dragonforge_info.sh.read"]
    fish(disk,"qcow2",root,"\n".join(readback+["umount-all"])+"\n",True,"release-readback")
    for n,v in files.items(): require((root/(n+".read")).read_bytes()==v,"Guest release readback mismatch: "+n)
    if initial: require((root/"dragonforge_info.sh.read").read_bytes()==(HERE/"dragonforge_info.sh").read_bytes(),"Guest info command readback mismatch")
def guest_revision(disk,root,revision):
    fish(disk,"qcow2",root,f"run\nmount-ro /dev/sda /\ndownload {GUEST}/release.json current-release.json\numount-all\n",True,"revision-readback")
    require((root/"current-release.json").read_bytes()==rel.release_data(revision,"placeholder")["release.json"],"Guest release revision differs from host metadata")
def disable_vendor_backend(disk,root):
    """Move only identified Holo/SteamOS Discover plugins, never Flatpak; retained in guest."""
    dirs=("/usr/lib/qt6/plugins/discover","/usr/lib/qt/plugins/discover","/usr/lib/qt5/plugins/discover","/usr/lib64/qt6/plugins/discover","/usr/lib64/qt5/plugins/discover")
    pattern=re.compile(r"(?:lib)?(?:holo|steamos)[-_]?backend\.so\Z",re.I)
    moved=[]; inspected=[]
    for index,d in enumerate(dirs):
        present=fish(disk,"qcow2",root,f"run\nmount-ro /dev/sda /\nis-dir {d}\numount-all\n",True,f"discover-dir-{index}").strip().splitlines()
        if not present or present[-1]!="true": continue
        names=fish(disk,"qcow2",root,f"run\nmount-ro /dev/sda /\nls {d}\numount-all\n",True,f"discover-list-{index}").splitlines()
        inspected.append({"directory":d,"entries":names})
        for name in names:
            if pattern.fullmatch(name):
                dst=f"{GUEST}/vendor-disabled/{index}-{name}"
                path=f"{d}/{name}"
                fish(disk,"qcow2",root,f"run\nmount /dev/sda /\nmkdir-p {GUEST}/vendor-disabled\nmv {path} {dst}\nsync\numount-all\n",name=f"discover-quarantine-{len(moved)}")
                verify=fish(disk,"qcow2",root,f"run\nmount-ro /dev/sda /\nis-file {path}\nis-file {dst}\numount-all\n",True,f"discover-verify-{len(moved)}").strip().splitlines()
                require(verify[-2:]==["false","true"],"Vendor plugin relocation not verified")
                moved.append({"original":path,"preserved":dst})
    report={"inspected":inspected,"quarantined":moved,"note":"Only matching Discover plugins were moved. Other vendor update paths are not proven disabled. Verify in GUI; do not apply Holo system updates."}
    (root/"vendor-updates.json").write_text(json.dumps(report,indent=2))
    return report
def boot_assets(state):
    result=[]
    for name in ("kernel","initrd"):
        p=WORK/"boot"/name
        require(p.is_file() and not p.is_symlink() and digest(p)==state["boot_sha256"][name],"Alpha004 boot asset changed: "+name)
        result.append(p)
    return result
def create(a):
    tools("guestfish","qemu-img","cp","openssl")
    require(not (WORK/"state.json").exists(),"Alpha004 already created; use boot")
    require(not (WORK/"boot").exists() and not (WORK/"keys").exists() and not (WORK/"generations").exists(),"Incomplete prior creation; preserve it and inspect before retry")
    source,info=verify_source(a.build)
    require(16<=a.size_gib<=128,"Disk size must be 16..128 GiB")
    ensure_free(24*GIB)
    stage=P(tempfile.mkdtemp(prefix="create-",dir=WORK))
    print("Creating private Alpha004 staging area:",stage,flush=True)
    prior.patch_disk(source,stage,stage/"source-copy.raw")
    # Copy only the verified kernel/initrd, never open the original in write mode.
    boot=stage/"boot"; boot.mkdir()
    for name in ("kernel","initrd"):
        shutil.copyfile(source/name,boot/name)
        require(digest(boot/name)==info["sha256"][name],"Boot copy verification failed")
    disk=stage/"disk.qcow2"
    subprocess.run(["qemu-img","convert","-f","raw","-O","qcow2",str(stage/"source-copy.raw"),str(disk)],check=True)
    before=disk_info(disk)["virtual-size"]
    require(a.size_gib*GIB>=before,"Refusing to shrink original disk")
    if a.size_gib*GIB>before:
        subprocess.run(["qemu-img","resize","-f","qcow2",str(disk),str(a.size_gib*GIB)],check=True)
        fish(disk,"qcow2",stage,"run\nmount /dev/sda /\nbtrfs-filesystem-resize /\nsync\numount-all\n",name="resize")
    fs=fish(disk,"qcow2",stage,"run\nmount-ro /dev/sda /\nvfs-label /dev/sda\nstatvfs /\numount-all\n",True,"filesystem")
    require("DFOS003" in fs.splitlines(),"Unexpected guest root label")
    capacity=filesystem_capacity(fs)
    require(capacity>=int(a.size_gib*GIB*.80) and capacity<=a.size_gib*GIB,"Guest filesystem did not grow as expected")
    require(disk_info(disk)["virtual-size"]==a.size_gib*GIB,"Virtual disk size mismatch")
    release_patch(disk,stage,rel.release_data(0,"Initial persistent DragonForge Alpha004 release. Local signed update channel."),True)
    vendor=disable_vendor_backend(disk,stage)
    check_disk(disk)
    check_source_unchanged(source,info)
    key_fp=rel.key_init(stage/"keys")
    # Keep source-copy only until new disk is verified; no deletion of original.
    (stage/"source-copy.raw").unlink()
    os.rename(boot,WORK/"boot"); os.rename(stage/"keys",WORK/"keys")
    (WORK/"generations").mkdir()
    gen=generation(0); generation_commit(stage,gen)
    state={"format":1,"active":gen,"generations":{gen:{"revision":0,"parent":None,"created":timestamp(),"kind":"initial"}},
           "boot_sha256":{name:info["sha256"][name] for name in ("kernel","initrd")},
           "source":str(source),"source_manifest":info,"source_verified_unchanged_at":timestamp(),
           "public_key_sha256":key_fp,"virtual_size":a.size_gib*GIB,"guest_filesystem_capacity":capacity,"vendor":vendor}
    atomic_json(WORK/"state.json",state)
    print("Alpha004 created:",gen,". Original Alpha003 hashes rechecked.")
    print("Holo/SteamOS Discover plugins quarantined:",len(vendor["quarantined"]))
    print("Run: python3 alpha004.py boot --internet")
def public(state):
    p=WORK/"keys"/"public.pem"; rel.signing(p,state["public_key_sha256"]); return p
def make(a,state):
    tools("openssl")
    revision=state["generations"][state["active"]]["revision"]
    output=a.output.expanduser().resolve() if a.output else WORK/f"DragonForge-Alpha004.{revision+1}.dfu"
    rel.create_bundle(output,WORK/"keys"/"private.pem",public(state),state["public_key_sha256"],revision,revision+1,a.notes)
    print("Signed local data-only update created:",output)
def apply(a,state):
    tools("qemu-img","guestfish","openssl")
    old=state["active"]; revision=state["generations"][old]["revision"]
    bundle=a.bundle.expanduser()
    require(bundle.is_file() and bundle.stat().st_size<=rel.LIMIT*2,"Release missing or oversized")
    bundle_hash=digest(bundle)
    manifest,files=rel.verify_bundle(bundle,public(state),state["public_key_sha256"],revision)
    require(digest(bundle)==bundle_hash,"Release bundle changed during verification")
    disk=disk_path(old); check_disk(disk)
    # Check space for independent copy; sparse conversion usually smaller.
    ensure_free(disk.stat().st_size+4*GIB)
    stage=P(tempfile.mkdtemp(prefix="update-",dir=WORK))
    print("Staging verified update without writing to current disk:",stage,flush=True)
    guest_revision(disk,stage,revision)
    candidate=stage/"disk.qcow2"
    subprocess.run(["qemu-img","convert","-f","qcow2","-O","qcow2",str(disk),str(candidate)],check=True)
    release_patch(candidate,stage,files)
    guest_revision(candidate,stage,manifest["to"])
    check_disk(candidate)
    require(disk_info(candidate)["virtual-size"]==state["virtual_size"],"Unexpected candidate size")
    require(digest(bundle)==bundle_hash,"Release bundle changed during staging")
    gen=generation(manifest["to"]); generation_commit(stage,gen)
    state["generations"][gen]={"revision":manifest["to"],"parent":old,"created":timestamp(),"kind":"signed-local-update","bundle_sha256":bundle_hash}
    state["active"]=gen; atomic_json(WORK/"state.json",state)
    print("Update committed:",gen,". Previous generation retained:",old)
def rollback(a,state):
    tools("qemu-img","guestfish")
    old=state["active"]; target=a.to or state["generations"][old].get("parent")
    require(target and target in state["generations"] and target!=old,"No distinct rollback target")
    require(a.confirm,"Rollback switches all guest files to an older disk. Re-run with --confirm; the current disk will be retained.")
    disk=disk_path(target); check_disk(disk)
    with tempfile.TemporaryDirectory(dir=WORK,prefix="rollback-check-") as t:
        guest_revision(disk,P(t),state["generations"][target]["revision"])
    state["active"]=target; atomic_json(WORK/"state.json",state)
    print("Selected older generation:",target,". Previous active disk retained:",old)
def status(state):
    print(json.dumps({"active":state["active"],"revision":state["generations"][state["active"]]["revision"],"generations":state["generations"],"virtual_gib":state["virtual_size"]/GIB,"guest_filesystem_gib":state.get("guest_filesystem_capacity",0)/GIB,"source_verified_unchanged_at":state["source_verified_unchanged_at"],"public_key_sha256":state["public_key_sha256"],"discover_backend_quarantine":state["vendor"]["quarantined"]},indent=2))
def powerdown(path):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
        sock.settimeout(5); sock.connect(str(path))
        with sock.makefile("rwb",buffering=0) as f:
            require("QMP" in json.loads(f.readline()),"No QMP greeting")
            for cmd in ("qmp_capabilities","system_powerdown"):
                f.write((json.dumps({"execute":cmd,"id":cmd})+"\n").encode())
                for i in range(50):
                    line=f.readline()
                    if not line: raise ValueError("QMP disconnected")
                    data=json.loads(line)
                    if data.get("id")==cmd:
                        require("return" in data,"QMP rejected "+cmd); break
                else: raise ValueError("QMP response not received")
def boot_command(state,run,a,qmp):
    disk=disk_path(state["active"]); kernel,initrd=boot_assets(state)
    require("," not in str(disk),"Comma is unsupported in disk path")
    # Reuse the proven direct-kernel flags, with a real writable standalone disk.
    kvm=not a.tcg and os.access("/dev/kvm",os.R_OK|os.W_OK)
    args=prior.command(WORK/"boot",run,a.bus,kvm,a.internet,a.nic_model)
    args[args.index("-name")+1]="DragonForge OS Alpha004."+str(state["generations"][state["active"]]["revision"])
    args[args.index("-kernel")+1]=str(kernel); args[args.index("-initrd")+1]=str(initrd)
    args[args.index("-drive")+1]=f"file={disk},format=qcow2,if={a.bus}"
    i=args.index("-append")+1
    args[i]=args[i].replace("disablehooks=holo ","disablehooks=holo,plymouth ")+" plymouth.enable=0 rd.plymouth=0 systemd.setenv=LIBGL_ALWAYS_SOFTWARE=1 systemd.mask=plymouth-start.service systemd.mask=plymouth-quit-wait.service"
    args[args.index("-display")+1]="gtk,gl=off"; args[args.index("-vga")+1]=a.vga
    args+=["-qmp",f"unix:{qmp},server=on,wait=off"]
    return args
def boot(a,state,fd):
    tools("qemu-system-x86_64","qemu-img")
    require(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),"Run in Fedora graphical session")
    check_disk(disk_path(state["active"]))
    run=P(tempfile.mkdtemp(prefix="boot-",dir=WORK)); serial=run/"serial.log"
    with tempfile.TemporaryDirectory(prefix="df004-qmp-") as t:
        qmp=P(t)/"control.sock"
        args=boot_command(state,run,a,qmp)
        (run/"launch.json").write_text(json.dumps({"argv":args,"generation":state["active"],"revision":state["generations"][state["active"]]["revision"],"persistent":True},indent=2))
        print("Persistent VM. Use KDE Shut Down; Ctrl+C requests ACPI shutdown. Do not close the window abruptly.",flush=True)
        with (run/"qemu.log").open("w") as log:
            proc=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,pass_fds=(fd,))
            offset=0; tail=b""; seen=set(); shutdown=False
            while proc.poll() is None:
                try:
                    if serial.exists():
                        with serial.open("rb") as f:
                            f.seek(offset); chunk=f.read(); offset=f.tell()
                        data=tail+chunk; tail=data[-150:]
                        for m in sorted(prior.markers(data)-seen):
                            seen.add(m); print("Guest:",m.decode(),flush=True)
                    time.sleep(1)
                except KeyboardInterrupt:
                    if not shutdown:
                        try: powerdown(qmp); shutdown=True; print("ACPI shutdown requested; waiting for guest.",flush=True)
                        except (OSError,ValueError) as e: print("Could not send ACPI shutdown:",e,". Use KDE Shut Down.",flush=True)
                    else: print("Still waiting; shut down from inside guest. No forced kill.",flush=True)
            code=proc.wait()
        raw=serial.read_bytes() if serial.exists() else b""
        result=prior.result_for(raw,code)
        result.update(prior.network_result(raw,a.internet,a.nic_model))
        result.update({"generation":state["active"],"persistent":True,"graceful_guest_shutdown_verified":False,"revision":state["generations"][state["active"]]["revision"]})
        (run/"observations.json").write_text(json.dumps(result,indent=2))
        print(json.dumps(result,indent=2)); print("Evidence:",run)
    return code if code else 0
def main():
    require(os.geteuid()!=0,"Run as normal Fedora user, not sudo")
    os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest="action",required=True)
    c=sub.add_parser("create"); c.add_argument("--build",type=P); c.add_argument("--size-gib",type=int,default=32)
    b=sub.add_parser("boot"); b.add_argument("--internet",action="store_true"); b.add_argument("--nic-model",choices=["virtio-net-pci","e1000"],default="virtio-net-pci"); b.add_argument("--bus",choices=["virtio","ide"],default="virtio"); b.add_argument("--vga",choices=["virtio","std"],default="virtio"); b.add_argument("--tcg",action="store_true")
    sub.add_parser("status")
    m=sub.add_parser("make-update"); m.add_argument("--notes",default="DragonForge Alpha004 local update: persistent release notes and revision metadata."); m.add_argument("--output",type=P)
    v=sub.add_parser("verify-update"); v.add_argument("bundle",type=P)
    u=sub.add_parser("apply-update"); u.add_argument("bundle",type=P)
    r=sub.add_parser("rollback"); r.add_argument("--to"); r.add_argument("--confirm",action="store_true")
    a=ap.parse_args()
    with locked() as fd:
        if a.action=="create": return create(a) or 0
        s=read_state()
        if a.action=="status": return status(s) or 0
        if a.action=="boot": return boot(a,s,fd)
        if a.action=="make-update": return make(a,s) or 0
        if a.action=="verify-update":
            tools("openssl")
            m,_=rel.verify_bundle(a.bundle.expanduser(),public(s),s["public_key_sha256"],s["generations"][s["active"]]["revision"]); print(json.dumps(m,indent=2)); return 0
        if a.action=="apply-update": return apply(a,s) or 0
        if a.action=="rollback": return rollback(a,s) or 0
if __name__=="__main__":
    try: sys.exit(main())
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.CalledProcessError,subprocess.TimeoutExpired,zipfile.BadZipFile) as e:
        print("STOP:",e,file=sys.stderr); sys.exit(1)

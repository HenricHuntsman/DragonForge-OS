import contextlib, json, os, pathlib, shutil, subprocess, tempfile, types, unittest, zipfile
from unittest.mock import patch
import alpha004 as a
import dragonforge_release as r
P=pathlib.Path

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=P(self.tmp.name)
        self.fingerprint=r.key_init(self.root/"keys")
        self.secret=self.root/"keys"/"private.pem"; self.public=self.root/"keys"/"public.pem"
        self.bundle=self.root/"release.dfu"
        r.create_bundle(self.bundle,self.secret,self.public,self.fingerprint,0,1,"Verified local update.")
    def rewrite(self,name, data):
        path=self.root/"modified.dfu"
        with zipfile.ZipFile(self.bundle) as z,zipfile.ZipFile(path,"w") as out:
            for i in z.infolist(): out.writestr(i.filename,data if i.filename==name else z.read(i))
        return path
    def test_signature_real_openssl(self):
        m,d=r.verify_bundle(self.bundle,self.public,self.fingerprint,0)
        self.assertEqual(m["to"],1); self.assertIn(b"Verified local",d["release-notes.txt"])
        self.assertEqual(self.secret.stat().st_mode&0o777,0o600)
    def test_tampered_payload(self):
        p=self.rewrite("release-notes.txt",b"changed")
        with self.assertRaisesRegex(ValueError,"Payload hash mismatch"): r.verify_bundle(p,self.public,self.fingerprint,0)
    def test_tampered_manifest(self):
        p=self.rewrite("manifest.json",b"{}")
        with self.assertRaisesRegex(ValueError,"Invalid release signature"): r.verify_bundle(p,self.public,self.fingerprint,0)
    def test_tampered_signature(self):
        p=self.rewrite("manifest.sig",b"0"*64)
        with self.assertRaisesRegex(ValueError,"Invalid release signature"): r.verify_bundle(p,self.public,self.fingerprint,0)
    def test_wrong_key(self):
        other=r.key_init(self.root/"other")
        with self.assertRaisesRegex(ValueError,"Trusted public key changed"): r.verify_bundle(self.bundle,self.root/"other"/"public.pem",self.fingerprint,0)
        with self.assertRaisesRegex(ValueError,"Invalid release signature"): r.verify_bundle(self.bundle,self.root/"other"/"public.pem",other,0)
    def test_replay_wrong_revision(self):
        with self.assertRaisesRegex(ValueError,"Wrong release sequence"): r.verify_bundle(self.bundle,self.public,self.fingerprint,1)
    def test_disallow_skip(self):
        with self.assertRaisesRegex(ValueError,"next revision"): r.create_bundle(self.root/"skip.dfu",self.secret,self.public,self.fingerprint,0,2,"skip")
    def test_traversal_extra(self):
        with zipfile.ZipFile(self.bundle,"a") as z: z.writestr("../../escape","x")
        with self.assertRaisesRegex(ValueError,"Unexpected"): r.verify_bundle(self.bundle,self.public,self.fingerprint,0)
    def test_duplicate_archive_entry(self):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",UserWarning)
            with zipfile.ZipFile(self.bundle,"a") as z: z.writestr("release.json","x")
        with self.assertRaisesRegex(ValueError,"Unexpected"): r.verify_bundle(self.bundle,self.public,self.fingerprint,0)
    def test_no_overwrite_release(self):
        old=self.bundle.read_bytes()
        with self.assertRaises(FileExistsError): r.create_bundle(self.bundle,self.secret,self.public,self.fingerprint,0,1,"different")
        self.assertEqual(old,self.bundle.read_bytes())
    def test_oversized_payload(self):
        p=self.rewrite("release-notes.txt",b"A"*(r.LIMIT+1))
        with self.assertRaisesRegex(ValueError,"Invalid archive member"): r.verify_bundle(p,self.public,self.fingerprint,0)

class VMTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=P(self.tmp.name).resolve()
        self.patch=patch.object(a,"WORK",self.root); self.patch.start(); self.addCleanup(self.patch.stop)
        self.old="g000000-123456789abc"
        gen=self.root/"generations"/self.old; gen.mkdir(parents=True)
        (gen/"disk.qcow2").write_bytes(b"old user files")
        boot=self.root/"boot"; boot.mkdir()
        for name in ("kernel","initrd"): (boot/name).write_bytes(name.encode())
        fp=r.key_init(self.root/"keys")
        self.state={"format":1,"active":self.old,"generations":{self.old:{"revision":0,"parent":None}},
                    "boot_sha256":{k:a.digest(boot/k) for k in ("kernel","initrd")},
                    "virtual_size":32*a.GIB,"public_key_sha256":fp}
        a.atomic_json(self.root/"state.json",self.state)
    def test_boot_persists_and_is_offline_default(self):
        args=a.boot_command(self.state,self.root,types.SimpleNamespace(tcg=True,bus="virtio",internet=False,nic_model="virtio-net-pci",vga="virtio"),self.root/"socket")
        drive=args[args.index("-drive")+1]
        self.assertIn("format=qcow2",drive); self.assertNotIn("snapshot",drive); self.assertNotIn("-snapshot",args)
        self.assertIn(str(a.disk_path(self.old)),drive)
        self.assertEqual(args[args.index("-nic")+1],"none")
    def test_lock_exclusive(self):
        with a.locked():
            with self.assertRaisesRegex(ValueError,"Another Alpha004"): 
                with a.locked(): pass
    def test_atomic_json(self):
        a.atomic_json(self.root/"state.json",self.state); self.assertEqual(a.read_state()["active"],self.old)
        self.assertEqual(list(self.root.glob(".state-*")),[])
    def test_disk_backing_rejected(self):
        with patch.object(a.subprocess,"check_output",return_value=json.dumps({"format":"qcow2","backing-filename":"/old"})):
            with self.assertRaisesRegex(ValueError,"backing"): a.disk_info(a.disk_path(self.old))
    def test_image_external_data_rejected(self):
        with patch.object(a.subprocess,"check_output",return_value=json.dumps({"format":"qcow2","format-specific":{"data":{"data-file":"outside"}}})):
            with self.assertRaisesRegex(ValueError,"external data"): a.disk_info(a.disk_path(self.old))
    def test_capacity(self):
        self.assertEqual(a.filesystem_capacity("DFOS003\nbsize: 4096\nfrsize: 4096\nblocks: 8388608\n"),32*a.GIB)
        with self.assertRaises(ValueError): a.filesystem_capacity("no size")
    def test_guest_write_verify(self):
        stage=self.root/"verify"; stage.mkdir()
        data=r.release_data(1,"note")
        calls=[]
        def f(disk,fmt,root,script,readonly=False,name=""):
            calls.append((readonly,script))
            if readonly:
                for n in r.FILES: (root/(n+".read")).write_bytes(data[n])
        with patch.object(a,"fish",side_effect=f): a.release_patch(a.disk_path(self.old),stage,data)
        self.assertIn("mount /dev/sda /",calls[0][1]); self.assertTrue(calls[1][0])
        self.assertIn("mount-ro /dev/sda /",calls[1][1])
        self.assertEqual(a.disk_path(self.old).read_bytes(),b"old user files")
    def test_guest_readback_mismatch(self):
        stage=self.root/"verify"; stage.mkdir()
        def f(disk,fmt,root,script,readonly=False,name=""):
            if readonly:
                for n in r.FILES: (root/(n+".read")).write_bytes(b"wrong")
        with patch.object(a,"fish",side_effect=f):
            with self.assertRaisesRegex(ValueError,"readback mismatch"): a.release_patch(a.disk_path(self.old),stage,r.release_data(1,"note"))
    def create_bundle(self):
        p=self.root/"release.dfu"
        r.create_bundle(p,self.root/"keys"/"private.pem",self.root/"keys"/"public.pem",self.state["public_key_sha256"],0,1,"test")
        return p
    @contextlib.contextmanager
    def fake_update(self,fail=False):
        def run(args,**kw):
            self.assertEqual(args[:2],["qemu-img","convert"])
            shutil.copyfile(args[-2],args[-1])
            return subprocess.CompletedProcess(args,0)
        real_run=subprocess.run
        def routed(args,**kw):
            if args[0]=="qemu-img": return run(args,**kw)
            return real_run(args,**kw)
        def patch_release(disk,*args,**kw):
            self.assertNotEqual(disk,a.disk_path(self.old))
            if fail: raise ValueError("staged failure")
            with disk.open("ab") as f: f.write(b" new release")
        with patch.object(a,"tools"),patch.object(a,"check_disk"),patch.object(a,"disk_info",return_value={"virtual-size":self.state["virtual_size"]}),patch.object(a,"ensure_free"),patch.object(a,"guest_revision"),patch.object(a,"release_patch",side_effect=patch_release),patch.object(a.subprocess,"run",side_effect=routed):
            yield
    def test_transaction_retains_old_disk_and_rollback(self):
        p=self.create_bundle()
        with self.fake_update(): a.apply(types.SimpleNamespace(bundle=p),a.read_state())
        now=a.read_state(); fresh=now["active"]
        self.assertNotEqual(fresh,self.old); self.assertEqual(now["generations"][fresh]["revision"],1)
        self.assertEqual(a.disk_path(self.old).read_bytes(),b"old user files")
        self.assertEqual(a.disk_path(fresh).read_bytes(),b"old user files new release")
        with patch.object(a,"tools"),patch.object(a,"check_disk"),patch.object(a,"guest_revision"):
            with self.assertRaisesRegex(ValueError,"--confirm"): a.rollback(types.SimpleNamespace(to=None,confirm=False),now)
            a.rollback(types.SimpleNamespace(to=None,confirm=True),now)
        self.assertEqual(a.read_state()["active"],self.old)
        self.assertTrue(a.disk_path(fresh).exists())
    def test_failed_update_no_pointer_change(self):
        p=self.create_bundle()
        with self.fake_update(fail=True):
            with self.assertRaisesRegex(ValueError,"staged failure"): a.apply(types.SimpleNamespace(bundle=p),a.read_state())
        self.assertEqual(a.read_state()["active"],self.old)
        self.assertEqual(a.disk_path(self.old).read_bytes(),b"old user files")
    def test_vendor_quarantine_preserves_flatpak(self):
        stage=self.root/"vendor"; stage.mkdir()
        calls=[]
        def f(disk,fmt,root,script,readonly=False,name=""):
            calls.append(script)
            if name=="discover-dir-0": return "true\n"
            if name.startswith("discover-dir-"): return "false\n"
            if name.startswith("discover-list-"): return "flatpak-backend.so\nsteamos-backend.so\npackagekit-backend.so\n"
            if name.startswith("discover-verify-"): return "false\ntrue\n"
            return ""
        with patch.object(a,"fish",side_effect=f): result=a.disable_vendor_backend(a.disk_path(self.old),stage)
        self.assertEqual(len(result["quarantined"]),1)
        self.assertTrue(result["quarantined"][0]["original"].endswith("/steamos-backend.so"))
        writes=[s for s in calls if "\nmv " in s]
        self.assertEqual(len(writes),1)
        self.assertNotIn("flatpak",writes[0])
        self.assertNotIn("packagekit",writes[0])
    def test_unsafe_generation_refused(self):
        with self.assertRaises(ValueError): a.disk_path("../Alpha003/system.raw")
if __name__=="__main__": unittest.main(verbosity=2)

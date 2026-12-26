import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import dragonforge_fix06 as f
P=pathlib.Path

class Fix06(unittest.TestCase):
    def test_cmd_virtio(self):
        cmd=f.command(P('/tmp/build'),P('/tmp/run'),'virtio',False)
        self.assertIn('root=/dev/vda',cmd[cmd.index('-append')+1])
        self.assertIn('snapshot=on',cmd[cmd.index('-drive')+1])
        self.assertEqual(cmd[cmd.index('-nic')+1],'none')
        self.assertIn('accel=tcg',cmd[cmd.index('-machine')+1])
    def test_user_nat(self):
        cmd=f.command(P('/tmp/build'),P('/tmp/run'),'virtio',False,True)
        self.assertEqual(cmd[cmd.index('-nic')+1],'user,model=virtio-net-pci,ipv6=off')
        self.assertIn('dragonforge.internet=1',cmd[cmd.index('-append')+1])
        self.assertFalse(any('hostfwd' in a or 'bridge' in a or 'tap,' in a for a in cmd))
    def test_offline_default_flag(self):
        cmd=f.command(P('/tmp/build'),P('/tmp/run'),'virtio',False)
        self.assertNotIn('dragonforge.internet=1',cmd[cmd.index('-append')+1])
    def test_e1000(self):
        cmd=f.command(P('/tmp/build'),P('/tmp/run'),'virtio',False,True,'e1000')
        self.assertEqual(cmd[cmd.index('-nic')+1],'user,model=e1000,ipv6=off')
    def test_invalid_nic(self):
        with self.assertRaises(ValueError):
            f.command(P('/tmp/build'),P('/tmp/run'),'virtio',False,True,'tap')
    def test_network_script_and_conditional_unit(self):
        self.assertEqual(subprocess.run(['bash','-n',str(f.HERE/'netcheck.sh')]).returncode,0)
        unit=(f.HERE/'netcheck.service').read_text()
        self.assertIn('ConditionKernelCommandLine=dragonforge.internet=1',unit)
        self.assertIn('RuntimeMaxSec=65',unit)
        self.assertNotIn('network-online.target',unit)
    def test_network_evidence_gating(self):
        raw=b'DF06:network-test-started\nDF06:network-default-route\nDF06:network-dns-ok\nDF06:network-https-ok\n'
        self.assertTrue(f.network_result(raw,True,'virtio-net-pci')['network_https_observed'])
        self.assertFalse(f.network_result(raw,False,'virtio-net-pci')['network_https_observed'])
        self.assertFalse(f.network_result(b'DF06:network-https-ok\n',True,'virtio-net-pci')['network_https_observed'])
        self.assertFalse(f.network_result(b'DF06:network-dns-ok\nDF06:network-https-failed\n',True,'virtio-net-pci')['network_https_observed'])
    def test_cmd_ide(self):
        cmd=f.command(P('/tmp/build'),P('/tmp/run'),'ide',True)
        self.assertIn('root=/dev/sda',cmd[cmd.index('-append')+1])
        self.assertIn('accel=kvm',cmd[cmd.index('-machine')+1])
    def test_probe_bash_syntax(self):
        self.assertEqual(subprocess.run(['bash','-n'],input=f.OBS,text=True).returncode,0)
    def test_no_false_success(self):
        self.assertFalse(f.result_for(b'Linux version 7.3.9\n',0)['kde_autologin_without_client_sampled'])
        self.assertFalse(f.result_for(b'DF06:userspace-7.3.9\nDF06:finished\n',0)['verified_desktop'])
    def test_fixture_success_is_not_visual(self):
        raw=b'\n'.join(b'DF06:'+x for x in (b'userspace-7.3.9',b'home-ready',b'plasma-started',b'wayland-active',b'automatic-login',b'clean-samples',b'finished'))+b'\n'
        r=f.result_for(raw,0)
        self.assertTrue(r['kde_autologin_without_client_sampled'])
        self.assertFalse(r['verified_desktop'])
        self.assertFalse(f.result_for(raw+b'DF06:client-seen\n',0)['kde_autologin_without_client_sampled'])
        self.assertFalse(f.result_for(raw+b'Kernel panic\n',0)['kde_autologin_without_client_sampled'])
        self.assertFalse(f.result_for(raw,2)['kde_autologin_without_client_sampled'])
    def test_missing_home(self):
        r=f.result_for(b'DF06:userspace-7.3.9\nTimed out waiting for device /dev/partsets/shared/home\n',0)
        self.assertEqual(r['stage'],'userspace-partial')
        self.assertIn('Timed out waiting for device',r['errors'])
    def test_marker_requires_terminator(self):
        self.assertEqual(f.markers(b'DF06:finished'),set())
    def test_guestfish_readback_mock(self):
        with tempfile.TemporaryDirectory() as td:
            base=P(td);run=base/'run';run.mkdir(); disk=base/'guest.raw'; build=base/'build';build.mkdir()
            (build/'system.raw').write_bytes(b'original')
            scripts=[]
            def mock(args,**kwargs):
                if args[0]=='cp':
                    disk.write_bytes((build/'system.raw').read_bytes())
                else:
                    scripts.append(kwargs['input'])
                    if '--ro' in args:
                        (run/'fstab.before').write_text('old')
                        (run/'passwd.before').write_text('deck:x:1000:1000::/home/deck:/bin/bash\n')
                        (run/'plasma.before').write_text('Exec=startplasma-wayland')
                        kwargs['stdout'].write('DFOS003\ntrue\nfalse\n')
                    else:
                        for key in ('fstab','home.mount','login','hidden','observe','netcheck.sh','netcheck.service'):
                            (run/(key+'.read')).write_bytes((run/key).read_bytes())
                return subprocess.CompletedProcess(args,0)
            with patch.object(f.subprocess,'run',side_effect=mock),patch.object(f.shutil,'disk_usage',return_value=type('D',(),{'free':20*1024**3})()):
                f.patch_disk(build,run,disk)
            self.assertEqual((build/'system.raw').read_bytes(),b'original')
            self.assertIn('mount-ro /dev/sda /',scripts[0])
            self.assertIn('upload home.mount /etc/systemd/system/home.mount',scripts[1])
            self.assertIn('download /etc/systemd/system/home.mount home.mount.read',scripts[1])
            self.assertNotIn('partsets/shared/home',(run/'fstab').read_text())
            self.assertTrue((run/'home.mount.read').is_file())
    def test_preflight_refuses_wrong_source_layout(self):
        with tempfile.TemporaryDirectory() as td:
            base=P(td);run=base/'run';run.mkdir();disk=base/'guest.raw';build=base/'build';build.mkdir()
            def mock(args,**kwargs):
                if args[0]=='guestfish': kwargs['stdout'].write('OTHER\ntrue\nfalse\n')
                return subprocess.CompletedProcess(args,0)
            with patch.object(f.subprocess,'run',side_effect=mock) as call,patch.object(f.shutil,'disk_usage',return_value=type('D',(),{'free':20*1024**3})()):
                with self.assertRaises(ValueError): f.patch_disk(build,run,disk)
            self.assertEqual(call.call_count,2)
if __name__=='__main__': unittest.main(verbosity=2)

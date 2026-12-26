import gzip
import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import subprocess
import shutil
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import frfinance_m18_15_f3b4_r70_physical_backup as r
import frfinance_m18_15_f2b_readonly_supervisor as old
import frfinance_m18_15_f3b4_backup as backup

class Archive(unittest.TestCase):
    def test_roundtrip_matches_real_manifest_and_cipher(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            (root/"pg_wal").mkdir();(root/"pg_wal"/"0001").write_bytes(b"\x00\x01"*10000)
            (root/"PG_VERSION").write_bytes(b"18\n");(root/"PG_VERSION").chmod(0o600)
            m=old.manifest(root);raw=r.capture(root)
            self.assertEqual(r.inventory(raw),(*m,20003))
            plan="a"*64
            frame=r.pack(raw,plan,(*m,20003))
            meta,out=r.unpack(frame,plan)
            self.assertEqual(out,raw);self.assertEqual(meta["manifest_sha256"],m[1])
            with self.assertRaises(r.Blocked):r.unpack(frame,"b"*64)
            with self.assertRaises(r.Blocked):r.pack(raw,plan,(m[0],"b"*64,20003))
            # Actual filesystem reconstruction of synthetic fixture, never
            # a new PostgreSQL cluster. CI runner owns these temporary files.
            with tempfile.TemporaryDirectory() as restored:
                dest=Path(restored).resolve()
                with tarfile.open(fileobj=io.BytesIO(raw),mode="r:gz") as archive:
                    archive.extractall(dest,filter="fully_trusted")
                self.assertEqual(old.manifest(dest),m)

    def test_symlink_hardlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();(root/"file").write_bytes(b"data")
            (root/"link").symlink_to(root/"file")
            with self.assertRaisesRegex(r.Blocked,"R70_ENTRY"):r.capture(root)
            (root/"link").unlink();os.link(root/"file",root/"link")
            with self.assertRaisesRegex(r.Blocked,"R70_HARDLINK"):r.capture(root)

    def test_bad_tar_paths_duplicates_types_and_missing_parent(self):
        for mode in ("escape","absolute","duplicate","link","missing_parent"):
            raw=io.BytesIO()
            with tarfile.open(fileobj=raw,mode="w:gz") as archive:
                root=tarfile.TarInfo(".");root.type=tarfile.DIRTYPE;archive.addfile(root)
                names={"escape":["../x"],"absolute":["/x"],"duplicate":["x","x"],
                       "link":["x"],"missing_parent":["x/y"]}[mode]
                for n in names:
                    item=tarfile.TarInfo(n)
                    if mode=="link":item.type=tarfile.SYMTYPE;item.linkname="/etc/passwd"
                    archive.addfile(item)
            with self.assertRaises(r.Blocked):r.inventory(raw.getvalue())

    def test_corruption_and_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();(root/"f").write_bytes(b"data"*100)
            raw=r.capture(root)
            with self.assertRaises((r.Blocked,EOFError,OSError,tarfile.TarError)):r.inventory(raw[:-5])
            with patch.object(r,"PLAIN_LIMIT",100):
                with self.assertRaises(r.Blocked):r.inventory(raw)
            with patch.object(r,"LIMIT",r.META_LIMIT+10):
                with self.assertRaises(r.Blocked):r.capture(root)

    def test_publication_no_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();name=r.existing_name("a"*64)
            cipher=b"age-encryption.org/v1\nsynthetic"
            r.publish(root,name,cipher,backup)
            self.assertEqual(r.read_cipher(root,name,backup),cipher)
            with self.assertRaises(FileExistsError):r.publish(root,name,cipher+b"x",backup)
            self.assertEqual(list(root.iterdir()),[root/name])
            self.assertEqual(r.read_cipher(root,name,backup),cipher)

    def test_existing_requires_current_exact_manifest(self):
        plan="a"*64;meta={"version":1,"plan":plan,"candidate":"E6_R1","entries":12,
            "manifest_sha256":"b"*64,"bytes":500,"archive_sha256":"c"*64,
            "authority":"TERMUX","production":"BLOCKED"}
        result=r.existing_confirmation(plan,meta,(12,"b"*64,500))
        self.assertEqual(r.response(0,result,plan,meta),result)
        with self.assertRaises(r.Blocked):r.existing_confirmation(plan,meta,(12,"d"*64,500))
        with self.assertRaises(r.Blocked):r.response(0,result+b"\n",plan,meta)
        with self.assertRaises(r.Blocked):r.response(1,result,plan,meta)

    def test_trailing_members_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();(root/"f").write_bytes(b"x")
            raw=r.capture(root)
            plain=gzip.decompress(raw)
            with self.assertRaisesRegex(r.Blocked,"R70_TAR_TRAILING"):
                r.inventory(gzip.compress(plain+b"x"*512))

    def test_real_age_encryption_and_authentication(self):
        age=shutil.which("age");keygen=shutil.which("age-keygen")
        self.assertTrue(age and keygen,"CI age tools required")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();pg=root/"fixture";pg.mkdir();(pg/"f").write_bytes(b"data")
            key=root/"fixture-key";subprocess.run([keygen,"-o",str(key)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            recipient=subprocess.check_output([keygen,"-y",str(key)],text=True).strip()
            raw=r.capture(pg);frame=r.pack(raw,"a"*64,(*old.manifest(pg),4))
            cipher=backup.encrypt(age,frame,["-r",recipient],os.environ.copy())
            decoded=backup.decrypt(age,cipher,["-i",str(key)],os.environ.copy())
            self.assertEqual(r.unpack(decoded,"a"*64),r.unpack(frame,"a"*64))
            corrupt=cipher[:-1]+bytes([cipher[-1]^1])
            with self.assertRaises(backup.Blocked):backup.decrypt(age,corrupt,["-i",str(key)],os.environ.copy())

    def test_no_apply(self):
        for mode in ("--restore","--apply","--promote","--start"):
            with self.assertRaisesRegex(r.Blocked,"R70_BACKUP_ONLY"):r.main([mode])

if __name__=="__main__":unittest.main()

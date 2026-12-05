import base64
import io
import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from modal_gitiles_metadata import CAPS, TOTAL, BodyBudget, reconstruct, verify


def body(root, rows):
    return b")]}'\n"+json.dumps({'id':root,'entries':rows}).encode()


class MetadataTests(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory(); self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.git('init','-q')
        self.blob = self.git('hash-object','-w','--stdin',data=b'fixture').decode().strip()
        # Directory sorts after the prefix file and after prefix+'.' in Git.
        self.sub = self.git('mktree',data=f'100755 blob {self.blob}\ttool\n'.encode()).decode().strip()
        self.tree = self.git('mktree',data=(f'100644 blob {self.blob}\ta.c\n040000 tree {self.sub}\ta\n120000 blob {self.blob}\tlink\n').encode()).decode().strip()
        self.commit = f'tree {self.tree}\nauthor Fixture <fixture@example.invalid> 1 +0000\ncommitter Fixture <fixture@example.invalid> 1 +0000\n\nfixture\n'.encode()
        self.rev = self.git('hash-object','-t','commit','--stdin',data=self.commit).decode().strip()
        self.rows = [dict(mode=0o100755,type='blob',id=self.blob,name='a/tool'),dict(mode=0o100644,type='blob',id=self.blob,name='a.c'),dict(mode=0o120000,type='blob',id=self.blob,name='link')]

    def git(self,*args,data=None):
        return subprocess.check_output(['git','-C',str(self.root),*args],input=data,stderr=subprocess.DEVNULL)

    def run_tree(self, rows):
        return reconstruct(body(self.tree,rows),base64.b64encode(self.commit),revision=self.rev,root=self.tree)

    def test_git_canonical_order_and_modes(self):
        r=self.run_tree(self.rows)
        self.assertEqual(r['ids'],[self.blob]); self.assertEqual(r['entries'],4)
        self.assertEqual(r['tree_objects'],2)
        self.assertEqual(r['tree_bytes'],len(self.commit)+len(self.git('cat-file','tree',self.tree))+len(self.git('cat-file','tree',self.sub)))

    def test_missing_directory_rejected(self):
        with self.assertRaises(ValueError): self.run_tree(self.rows[1:])

    def test_mode_or_path_mutation_rejected(self):
        for change in ({'mode':0o100644},{'name':'a/other'},{'name':'a/../tool'},{'type':'tree'},{'target':'unexpected'}):
            with self.assertRaises(ValueError): self.run_tree([self.rows[0]|change,*self.rows[1:]])

    def test_duplicate_and_collision_rejected(self):
        for row in (self.rows[0],self.rows[0]|{'name':'a'}):
            with self.assertRaises(ValueError): self.run_tree(self.rows+[row])

    def test_commit_authentication_and_production_pins(self):
        with self.assertRaises(ValueError): reconstruct(body(self.tree,self.rows),base64.b64encode(self.commit+b'x'),revision=self.rev,root=self.tree)
        with self.assertRaises(ValueError): verify({'tree':body(self.tree,self.rows),'commit':base64.b64encode(self.commit),'capabilities':b'x','sizes':b'x'})

    def test_body_exact_aggregate(self):
        b=BodyBudget()
        for phase,cap in CAPS.items(): self.assertEqual(len(b.read(phase,io.BytesIO(b'x'*cap))),cap)
        self.assertEqual(sum(b.counts.values()),TOTAL)
        with self.assertRaises(ValueError): b.read('tree',io.BytesIO(b'x'))

    def test_body_overrun_fails_closed(self):
        b=BodyBudget(); stream=io.BytesIO(b'x'*(CAPS['commit']+1))
        with self.assertRaises(ValueError): b.read('commit',stream)
        self.assertEqual(b.counts['commit'],CAPS['commit']); self.assertEqual(stream.tell(),CAPS['commit']+1)
        with self.assertRaises(ValueError): b.read('sizes',io.BytesIO(b'x'))

    def test_original_object_info_parser(self):
        from hashlib import sha256
        from modal_gitiles_metadata import verify_sizes
        def pkt(raw): return f'{len(raw)+4:04x}'.encode()+raw
        caps = pkt(b'version 2\n')+pkt(b'object-info\n')+b'0000'
        raw = pkt(b'size\n')+pkt(self.blob.encode()+b' 7\n')+b'0000'
        found, request = verify_sizes([self.blob],caps,raw,sha256(raw).hexdigest())
        self.assertEqual(found,{self.blob:7})
        self.assertIn(self.blob.encode(),request)
        with self.assertRaises(ValueError): verify_sizes([self.blob],caps,raw,'0'*64)
        bad = pkt(b'size\n')+b'0000'
        with self.assertRaises(ValueError): verify_sizes([self.blob],caps,bad,sha256(bad).hexdigest())

    def test_empty_directory_omission_rejected(self):
        empty = self.git('mktree',data=b'').decode().strip()
        tree = self.git('mktree',data=f'040000 tree {empty}\tempty\n'.encode()).decode().strip()
        commit = self.commit.replace(self.tree.encode(),tree.encode(),1)
        rev = self.git('hash-object','-t','commit','--stdin',data=commit).decode().strip()
        with self.assertRaises(ValueError): reconstruct(body(tree,[]),base64.b64encode(commit),revision=rev,root=tree)

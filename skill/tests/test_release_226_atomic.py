"""Bounded atomic replacement, native Windows handles, and real batch resume."""
import base64
import contextlib
import ctypes
from ctypes import wintypes
import errno
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import env_loader
import research_common as C


def win_error(code):
    error = PermissionError(errno.EACCES, 'Synthetic file conflict')
    error.winerror = code
    return error


def open_native(path, sharing=3):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(path), 0x80000000, sharing, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return kernel, handle


STARTUP = r'''
import io, json, os, socket, sys, time
from pathlib import Path
from urllib.parse import urlsplit
root = Path(os.environ['IPSE_ATOMIC226_ROOT']).resolve()
sys.dont_write_bytecode = True
def guard(event, args):
    if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(args[0]))
        if path.name == '.env' and not path.resolve().is_relative_to(root):
            raise AssertionError('Atomic fixture forbids real private configuration')
sys.addaudithook(guard)
def deny(*args, **kwargs):
    raise AssertionError('Atomic fixture forbids external network')
socket.socket.connect = socket.socket.connect_ex = socket.create_connection = socket.getaddrinfo = deny
sys.path.insert(0, os.environ['IPSE_ATOMIC226_SCRIPTS'])
import env_loader
for key in env_loader.CONFIG_KEYS: os.environ.pop(key, None)
original_replace = os.replace
def observed_replace(source, destination):
    try:
        return original_replace(source, destination)
    except OSError as error:
        if Path(destination) == root/'batch.json':
            with (root/'replace-errors.jsonl').open('a', encoding='utf-8') as out:
                out.write(json.dumps({'winerror':getattr(error,'winerror',None), 'type':type(error).__name__})+'\n')
        raise
os.replace = observed_replace
import requests
def send(session, request, **kwargs):
    host = urlsplit(request.url).hostname
    assert host in {'api.crossref.org','api.openalex.org'}, request.url
    with (root/'http.jsonl').open('a', encoding='utf-8') as out:
        out.write(json.dumps({'host':host})+'\n')
    if host == 'api.crossref.org':
        data = {'status':'ok','message':{'items':[{'DOI':'10.5555/atomic226a', 'title':['Atomic checkpoint study'],
            'author':[{'given':'Alice','family':'Smith'}], 'published':{'date-parts':[[2026]]}}]}}
    else:
        if os.environ.get('IPSE_ATOMIC226_INTERRUPT') == '1':
            (root/'second-provider-entered').write_text('entered')
            time.sleep(30)
        data = {'results':[{'id':'https://openalex.org/W226','doi':'https://doi.org/10.5555/atomic226b',
            'title':'Atomic followup study','publication_year':2026,
            'authorships':[{'author':{'display_name':'Bob Chen'}}]}]}
    response=requests.Response();response.status_code=200;response.url=request.url;response.request=request
    response._content=json.dumps(data).encode();response._content_consumed=True;response.raw=io.BytesIO(response._content)
    response.headers.update({'Content-Type':'application/json','Content-Length':str(len(response._content))})
    return response
requests.sessions.Session.send=send
'''


class Atomic226(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        config = env_loader.config_path(home=self.root/'home')
        config.parent.mkdir(parents=True)
        config.write_text('', encoding='utf-8')
        self.stack.enter_context(patch.object(env_loader, 'ENV_FILE', config))
        self.stack.enter_context(patch.dict(os.environ, {**{k:'' for k in env_loader.CONFIG_KEYS},
            'HOME':str(self.root/'home'),'USERPROFILE':str(self.root/'home'),
            'PYTHONDONTWRITEBYTECODE':'1','IPSE_ORIGIN_COOLDOWNS':'{}'}))
        self.stack.enter_context(patch.object(socket, 'getaddrinfo', side_effect=AssertionError('Unexpected DNS')))
        self.stack.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('Unexpected network')))
        self.path = self.root/'batch.json'
        self.path.write_bytes(b'{"generation":1}')
        self.before = self.path.read_bytes()
        self.after = b'{"generation":2}'

    def assert_clean(self):
        self.assertEqual(list(self.root.glob('.ipse-*.tmp')), [])

    def test_closed_temporary_is_complete_before_single_atomic_replace(self):
        original = os.replace
        calls = []
        def replace(source, destination):
            calls.append((source,destination))
            self.assertEqual(Path(source).read_bytes(), self.after)
            self.assertEqual(self.path.read_bytes(), self.before)
            if sys.platform == 'win32':
                kernel, handle = open_native(source, sharing=0)
                self.assertTrue(kernel.CloseHandle(handle))
            return original(source,destination)
        with patch.object(C.os, 'replace', side_effect=replace):
            C._atomic_write(self.path,self.after)
        self.assertEqual(len(calls),1)
        self.assertEqual(self.path.read_bytes(), self.after)
        self.assert_clean()

    def test_new_file_write_succeeds_without_an_existing_destination(self):
        path = self.root/'new'/'state.json'
        C._atomic_write(path,self.after)
        self.assertEqual(path.read_bytes(),self.after)
        self.assertEqual(list(path.parent.glob('.ipse-*.tmp')),[])

    def test_transient_codes_retry_same_complete_temporary_without_rewriting(self):
        original = os.replace
        for code in (5,32,33):
            with self.subTest(winerror=code):
                self.path.write_bytes(self.before)
                paths = []
                def replace(source,destination):
                    paths.append(source)
                    self.assertEqual(Path(source).read_bytes(),self.after)
                    if len(paths)<3:
                        self.assertEqual(self.path.read_bytes(),self.before)
                        raise win_error(code)
                    return original(source,destination)
                with patch.object(C.sys,'platform','win32'), patch.object(C.os,'replace',side_effect=replace), \
                     patch.object(C.time,'sleep') as sleep:
                    C._atomic_write(self.path,self.after)
                self.assertEqual(len(paths),3)
                self.assertEqual(len(set(paths)),1)
                self.assertAlmostEqual(sum(c.args[0] for c in sleep.call_args_list),.15)
                self.assertEqual(self.path.read_bytes(),self.after)
                self.assert_clean()

    def test_persistent_conflict_has_six_attempts_and_bounded_backoff(self):
        error = win_error(5)
        with patch.object(C.sys,'platform','win32'), patch.object(C.os,'replace',side_effect=error) as replace, \
             patch.object(C.time,'sleep') as sleep:
            with self.assertRaises(PermissionError) as caught: C._atomic_write(self.path,self.after)
        self.assertIs(caught.exception,error)
        self.assertEqual(replace.call_count,6)
        self.assertLessEqual(sum(c.args[0] for c in sleep.call_args_list),1.5)
        self.assertIn('after 6 attempts',str(error))
        self.assertEqual(self.path.read_bytes(),self.before)
        self.assert_clean()

    def test_non_windows_permission_failure_is_not_retried(self):
        error=win_error(5)
        with patch.object(C.sys,'platform','linux'), patch.object(C.os,'replace',side_effect=error) as replace, \
             patch.object(C.time,'sleep') as sleep:
            with self.assertRaises(PermissionError): C._atomic_write(self.path,self.after)
        self.assertEqual(replace.call_count,1);sleep.assert_not_called()
        self.assertEqual(self.path.read_bytes(),self.before);self.assert_clean()

    def test_other_error_codes_and_missing_winerror_are_not_retried(self):
        for error in (OSError(errno.ENOSPC,'disk full'),FileNotFoundError(errno.ENOENT,'missing'),
                      PermissionError(errno.EACCES,'denied'),win_error(17),win_error(19)):
            with self.subTest(error=str(error)), patch.object(C.sys,'platform','win32'), \
                 patch.object(C.os,'replace',side_effect=error) as replace, patch.object(C.time,'sleep') as sleep:
                with self.assertRaises(type(error)) as caught: C._atomic_write(self.path,self.after)
                self.assertIs(caught.exception,error);self.assertEqual(replace.call_count,1);sleep.assert_not_called()
                self.assertEqual(self.path.read_bytes(),self.before);self.assert_clean()

    def test_directory_destination_is_rejected_without_retry_or_removal(self):
        path=self.root/'directory';path.mkdir();marker=path/'keep';marker.write_bytes(b'preserve')
        with patch.object(C.time,'sleep') as sleep:
            with self.assertRaises(OSError): C._atomic_write(path,self.after)
        sleep.assert_not_called();self.assertEqual(marker.read_bytes(),b'preserve');self.assert_clean()

    def test_unreadable_stat_preserves_original_replace_error(self):
        error=win_error(5)
        original=Path.stat
        def inspect(path,*args,**kwargs):
            if path==self.path:raise PermissionError('cannot inspect')
            return original(path,*args,**kwargs)
        with patch.object(C.sys,'platform','win32'), patch.object(C.os,'replace',side_effect=error) as replace, \
             patch.object(Path,'stat',inspect), patch.object(C.time,'sleep') as sleep:
            with self.assertRaises(PermissionError) as caught: C._atomic_write(self.path,self.after)
        self.assertIs(caught.exception,error);self.assertEqual(replace.call_count,1);sleep.assert_not_called()
        self.assertEqual(self.path.read_bytes(),self.before);self.assert_clean()

    def test_readonly_file_is_not_chmodded_or_retried(self):
        if sys.platform == 'win32':
            self.path.chmod(stat.S_IREAD)
            try:
                with patch.object(C.time,'sleep') as sleep:
                    with self.assertRaises(PermissionError): C._atomic_write(self.path,self.after)
                self.assertTrue(self.path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
                sleep.assert_not_called();self.assertEqual(self.path.read_bytes(),self.before);self.assert_clean()
            finally: self.path.chmod(stat.S_IWRITE)
        else:
            info=type('Info',(),dict(st_mode=stat.S_IFREG,st_file_attributes=stat.FILE_ATTRIBUTE_READONLY))()
            with patch.object(C.sys,'platform','win32'),patch.object(Path,'stat',return_value=info):
                self.assertFalse(C._retryable_file_error(win_error(5),(self.path,)))

    def test_native_open_destination_releases_then_replacement_succeeds(self):
        if sys.platform != 'win32':
            with self.path.open('rb') as reader:
                C._atomic_write(self.path,self.after)
                self.assertEqual(reader.read(),self.before)
            self.assertEqual(self.path.read_bytes(),self.after);return
        for sharing in (3,7):
            with self.subTest(sharing=sharing):
                self.path.write_bytes(self.before)
                kernel,handle=open_native(self.path,sharing)
                released=False;errors=[];original=os.replace
                def replace(source,destination):
                    try:return original(source,destination)
                    except OSError as error:errors.append(error.winerror);raise
                def release(delay):
                    nonlocal released
                    self.assertEqual(self.path.read_bytes(),self.before)
                    self.assertTrue(kernel.CloseHandle(handle));released=True
                try:
                    with patch.object(C.os,'replace',side_effect=replace),patch.object(C.time,'sleep',side_effect=release):
                        C._atomic_write(self.path,self.after)
                    self.assertEqual(errors,[5]);self.assertEqual(self.path.read_bytes(),self.after);self.assert_clean()
                finally:
                    if not released:kernel.CloseHandle(handle)

    def test_native_persistent_destination_retains_old_bytes_and_cleans_temp(self):
        if sys.platform != 'win32':
            error=win_error(5)
            with patch.object(C.sys,'platform','win32'),patch.object(C.os,'replace',side_effect=error),patch.object(C.time,'sleep'):
                with self.assertRaises(PermissionError):C._atomic_write(self.path,self.after)
        else:
            kernel,handle=open_native(self.path)
            try:
                with patch.object(C.time,'sleep') as sleep:
                    with self.assertRaises(PermissionError) as caught:C._atomic_write(self.path,self.after)
                self.assertEqual(caught.exception.winerror,5);self.assertEqual(sleep.call_count,5)
            finally:kernel.CloseHandle(handle)
        self.assertEqual(self.path.read_bytes(),self.before);self.assert_clean()

    def test_native_source_lock_release_recovers_without_new_temp(self):
        original=os.replace;handle=None;kernel=None;errors=[]
        def replace(source,destination):
            nonlocal handle,kernel
            if not errors:
                if sys.platform=='win32':kernel,handle=open_native(source)
                else:errors.append(32);raise win_error(32)
            try:return original(source,destination)
            except OSError as error:errors.append(error.winerror);raise
        def release(delay):
            nonlocal handle
            if handle:kernel.CloseHandle(handle);handle=None
        try:
            with patch.object(C.sys,'platform','win32' if sys.platform=='win32' else 'linux'), \
                 patch.object(C.os,'replace',side_effect=replace), patch.object(C.time,'sleep',side_effect=release):
                if sys.platform=='win32':C._atomic_write(self.path,self.after)
                else:
                    with self.assertRaises(PermissionError):C._atomic_write(self.path,self.after)
            self.assertEqual(errors,[32]);self.assert_clean()
        finally:
            if handle:kernel.CloseHandle(handle)

    def test_cleanup_failure_retains_original_error_and_reports_temp(self):
        original=win_error(5);remove_error=win_error(32)
        unlink=Path.unlink
        def locked(path,*args,**kwargs):
            if path.name.startswith('.ipse-'):raise remove_error
            return unlink(path,*args,**kwargs)
        with patch.object(C.sys,'platform','win32'),patch.object(C.os,'replace',side_effect=original), \
             patch.object(Path,'unlink',locked),patch.object(C.time,'sleep') as sleep:
            with self.assertRaises(PermissionError) as caught:C._atomic_write(self.path,self.after)
        self.assertIs(caught.exception,original);self.assertEqual(original.winerror,5)
        leftovers=list(self.root.glob('.ipse-*.tmp'));self.assertEqual(len(leftovers),1)
        self.assertIn(str(leftovers[0]),str(original));self.assertIn('Temporary cleanup failed',str(original))
        self.assertEqual(leftovers[0].read_bytes(),self.after);self.assertEqual(self.path.read_bytes(),self.before)
        self.assertEqual(sleep.call_count,10);leftovers[0].unlink();self.assert_clean()

    def test_native_persistent_source_reports_retained_temp_without_masking_error(self):
        if sys.platform!='win32':
            self.test_cleanup_failure_retains_original_error_and_reports_temp();return
        original=os.replace;kernel=handle=None
        def replace(source,destination):
            nonlocal kernel,handle
            if handle is None:kernel,handle=open_native(source)
            return original(source,destination)
        try:
            with patch.object(C.os,'replace',side_effect=replace),patch.object(C.time,'sleep') as sleep:
                with self.assertRaises(PermissionError) as caught:C._atomic_write(self.path,self.after)
            self.assertEqual(caught.exception.winerror,32)
            self.assertIn('Temporary cleanup failed',str(caught.exception))
            leftovers=list(self.root.glob('.ipse-*.tmp'));self.assertEqual(len(leftovers),1)
            self.assertIn(str(leftovers[0]),str(caught.exception));self.assertEqual(sleep.call_count,10)
            self.assertEqual(self.path.read_bytes(),self.before)
        finally:
            if handle:kernel.CloseHandle(handle)
        self.assertEqual(leftovers[0].read_bytes(),self.after);leftovers[0].unlink();self.assert_clean()

    def test_temporary_cleanup_conflict_can_recover(self):
        original=OSError(errno.ENOSPC,'original failure');unlink=Path.unlink;calls=[]
        def remove(path,*args,**kwargs):
            if path.name.startswith('.ipse-'):
                calls.append(path)
                if len(calls)==1:raise win_error(32)
            return unlink(path,*args,**kwargs)
        with patch.object(C.sys,'platform','win32'),patch.object(C.os,'replace',side_effect=original), \
             patch.object(Path,'unlink',remove),patch.object(C.time,'sleep'):
            with self.assertRaises(OSError) as caught:C._atomic_write(self.path,self.after)
        self.assertIs(caught.exception,original);self.assertEqual(len(calls),2)
        self.assertNotIn('cleanup failed',str(original));self.assert_clean()

    def test_keyboard_interrupt_is_preserved_while_temp_is_removed(self):
        with patch.object(C.os,'replace',side_effect=win_error(5)),patch.object(C.sys,'platform','win32'), \
             patch.object(C.time,'sleep',side_effect=KeyboardInterrupt('stop')):
            with self.assertRaises(KeyboardInterrupt):C._atomic_write(self.path,self.after)
        self.assertEqual(self.path.read_bytes(),self.before);self.assert_clean()

    def test_pdf_storage_uses_same_retry_and_keeps_validator_evidence(self):
        from test_release_225_cache import FROZEN_PDF, DOI, TITLE
        data=base64.b64decode(FROZEN_PDF);path=self.root/'article.pdf';original=os.replace;errors=[]
        def replace(source,destination):
            if Path(destination)==path and not errors:
                errors.append(32);raise win_error(32)
            return original(source,destination)
        token=C._ARTICLE_CONTEXT.set({'doi':DOI,'title':TITLE})
        try:
            with patch.object(C.sys,'platform','win32'),patch.object(C.os,'replace',side_effect=replace),patch.object(C.time,'sleep'):
                record=C.save_pdf(data,path,'https://fixture.invalid/article.pdf',DOI,{'version':'published'})
        finally:C._ARTICLE_CONTEXT.reset(token)
        self.assertEqual(path.read_bytes(),data);self.assertEqual(record['pages'],1)
        self.assertEqual(json.loads(path.with_suffix('.pdf.json').read_text())['sha256'],record['sha256'])
        self.assertEqual(errors,[32]);self.assert_clean()

    def test_pdf_replaced_but_blocked_sidecar_remains_a_cache_miss(self):
        from test_release_225_cache import FROZEN_PDF, DOI, TITLE
        data=base64.b64decode(FROZEN_PDF);path=self.root/'article.pdf'
        token=C._ARTICLE_CONTEXT.set({'doi':DOI,'title':TITLE})
        try:
            C.save_pdf(data,path,'https://fixture.invalid/article.pdf',DOI,{'version':'published'})
            sidecar=path.with_suffix('.pdf.json');before=sidecar.read_bytes();original=os.replace
            changed=data+b'\n% Second transfer with identical article content\n'
            def replace(source,destination):
                if Path(destination)==sidecar:raise win_error(5)
                return original(source,destination)
            with patch.object(C.sys,'platform','win32'),patch.object(C.os,'replace',side_effect=replace),patch.object(C.time,'sleep'):
                with self.assertRaises(PermissionError):
                    C.save_pdf(changed,path,'https://fixture.invalid/article.pdf',DOI,{'version':'published'})
            self.assertEqual(path.read_bytes(),changed);self.assertEqual(sidecar.read_bytes(),before)
            self.assertFalse(C.cached_pdf(path));self.assert_clean()
        finally:C._ARTICLE_CONTEXT.reset(token)

    def batch_environment(self,interrupt=False):
        (self.root/'sitecustomize.py').write_text(STARTUP,encoding='utf-8')
        env=dict(os.environ,PYTHONPATH=str(self.root),IPSE_ATOMIC226_ROOT=str(self.root),
                 IPSE_ATOMIC226_SCRIPTS=str(SCRIPTS),IPSE_ATOMIC226_INTERRUPT='1' if interrupt else '0')
        for key in env_loader.CONFIG_KEYS:env.pop(key,None)
        return env

    def seed_batch(self,two_sources=False):
        sources=['crossref','openalex'] if two_sources else ['crossref']
        report={'schema_version':1,'kind':'batch','output_dir':str(self.root/'output'),
            'request':{'run_id':'atomic-226','count':1,'download':False,'version_policy':'any','max_pdf_mb':100,
                       'openalex_anonymous':True,'export_formats':['json','jsonl','csv','bibtex','ris']},
            'jobs':[{'id':'job-'+source,'source':source,'mode':'query','value':'atomic checkpoint','status':'pending'} for source in sources]}
        self.path.write_text(json.dumps(report),encoding='utf-8')
        return self.path.read_bytes()

    def start_batch(self,interrupt=False):
        return subprocess.Popen([sys.executable,'-B','-X','utf8',str(SCRIPTS/'paper_research.py'),
            '--resume',str(self.path)],cwd=self.root,env=self.batch_environment(interrupt),
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')

    def wait_marker(self,process,name):
        marker=self.root/name;deadline=time.monotonic()+25
        while process.poll() is None and not marker.exists() and time.monotonic()<deadline:time.sleep(.02)
        self.assertTrue(marker.exists(),f'{name} absent, child return={process.poll()}')

    def assert_batch_exports(self,expected):
        report=json.loads(self.path.read_text())
        self.assertEqual(len(report['records']),expected)
        self.assertTrue(all(job['status']=='ok' for job in report['jobs']))
        self.assertEqual(set(report['request']['export_paths']),{'json','jsonl','csv','bibtex','ris'})
        for path in report['request']['export_paths'].values():
            text=Path(path).read_text(encoding='utf-8')
            self.assertIn('Atomic checkpoint study',text)
            if expected==2:self.assertIn('Atomic followup study',text)
        self.assertEqual(list(self.root.rglob('.ipse-*.tmp')),[])

    def test_true_cli_native_transient_lock_then_batch_success(self):
        self.seed_batch();kernel=handle=None;child=None
        if sys.platform=='win32':kernel,handle=open_native(self.path)
        try:
            child=self.start_batch()
            if handle:
                self.wait_marker(child,'replace-errors.jsonl')
                self.assertTrue(kernel.CloseHandle(handle));handle=None
            stdout,stderr=child.communicate(timeout=35)
            self.assertEqual(child.returncode,0,stderr+self.path.read_text());self.assert_batch_exports(1)
            if sys.platform=='win32':self.assertIn('"winerror": 5',(self.root/'replace-errors.jsonl').read_text())
        finally:
            if handle:kernel.CloseHandle(handle)
            if child and child.poll() is None:child.kill();child.communicate(timeout=10)

    def test_true_cli_persistent_lock_is_explicit_then_resume_succeeds(self):
        before=self.seed_batch();kernel=handle=None;child=None
        if sys.platform=='win32':kernel,handle=open_native(self.path)
        try:
            child=self.start_batch();stdout,stderr=child.communicate(timeout=35)
            if handle:
                self.assertEqual(child.returncode,2,stderr);self.assertIn('after 6 attempts',stderr)
                self.assertEqual(self.path.read_bytes(),before);self.assertFalse((self.root/'http.jsonl').exists())
                self.assertEqual(len((self.root/'replace-errors.jsonl').read_text().splitlines()),6)
                self.assert_clean();kernel.CloseHandle(handle);handle=None
            else:self.assertEqual(child.returncode,0,stderr)
            child=self.start_batch();stdout,stderr=child.communicate(timeout=35)
            self.assertEqual(child.returncode,0,stderr);self.assert_batch_exports(1)
            calls=[json.loads(x)['host'] for x in (self.root/'http.jsonl').read_text().splitlines()]
            self.assertEqual(calls,['api.crossref.org'])
        finally:
            if handle:kernel.CloseHandle(handle)
            if child and child.poll() is None:child.kill();child.communicate(timeout=10)

    def test_true_cli_lock_interruption_and_resume_preserve_completed_source(self):
        self.seed_batch(two_sources=True);kernel=handle=None;child=None
        if sys.platform=='win32':kernel,handle=open_native(self.path)
        try:
            child=self.start_batch(interrupt=True)
            if handle:
                self.wait_marker(child,'replace-errors.jsonl');kernel.CloseHandle(handle);handle=None
            self.wait_marker(child,'second-provider-entered')
            child.kill();child.communicate(timeout=10)
            completed=json.loads(self.path.read_text())
            self.assertEqual(completed['jobs'][0]['status'],'ok')
            child=self.start_batch();stdout,stderr=child.communicate(timeout=35)
            self.assertEqual(child.returncode,0,stderr);self.assert_batch_exports(2)
            calls=[json.loads(x)['host'] for x in (self.root/'http.jsonl').read_text().splitlines()]
            self.assertEqual(calls.count('api.crossref.org'),1);self.assertEqual(calls.count('api.openalex.org'),2)
        finally:
            if handle:kernel.CloseHandle(handle)
            if child and child.poll() is None:child.kill();child.communicate(timeout=10)


if __name__=='__main__':unittest.main()

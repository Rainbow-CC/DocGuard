"""Run inside the image with --network none; does not call a model service."""
import os
import runpy
import subprocess
import time
from importlib.metadata import version
from urllib.request import urlopen

os.environ['DOCGUARD_DATABASE_PATH'] = '/tmp/docguard-offline-check.sqlite3'
runpy.run_path('/app/init/apply_sql.py')['provision_database'](os.environ['DOCGUARD_DATABASE_PATH'])
from deepseek_harness import DeepSeekHarness
from docguard.domain.models import AuditAttempt
from docguard.services.preprocessing import DocxPreprocessor

preprocessor = DocxPreprocessor('/app/doc-audit-integrate-skill', '/tmp/results')
assert preprocessor.vision_adapter is None, 'Expected direct-image mode without a vision key'
attempt = AuditAttempt(input_manifest_uri='pending', result_uri='pending', input_sha256='a' * 64)
assert 'visual_review_mode' in AuditAttempt.model_fields
print('SDK:', version('deepseek-harness-sdk'))
with DeepSeekHarness(cwd='/var/lib/docguard', dsh_home='/var/lib/docguard/dsh', profile='sdk'):
    print('DSH offline stdio handshake: OK')
p = subprocess.Popen(['/app/.venv/bin/uvicorn', 'docguard.api.app:app', '--host', '127.0.0.1', '--port', '8000'])
try:
    for _ in range(30):
        try:
            print('Health:', urlopen('http://127.0.0.1:8000/healthz', timeout=1).read().decode())
            break
        except Exception:
            if p.poll() is not None:
                raise RuntimeError('Application exited')
            time.sleep(1)
    else:
        raise RuntimeError('Health check timed out')
finally:
    p.terminate()
    p.wait(timeout=10)
print('Offline smoke checks passed; model inference was not tested.')

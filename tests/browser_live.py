"""Real live-client code, simulated CRPT HTTP and simulated Windows signer.

No real code orders or real keys are used. The test loads the same PC UI as LAN.
"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit
from uuid import uuid4
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests.live_fixture import SOURCE

from tests.signer_fixture import submit_next, TOKEN, THUMBPRINT
import httpx


def main():
    with tempfile.TemporaryDirectory() as temp,socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
        env={**os.environ,'SPLIT_DATA':temp,'SPLIT_MODE':'live','SPLIT_FIXTURE_AUTH_REJECTION':'1','SPLIT_SIGNER_TOKEN':TOKEN,'SPLIT_SIGNER_THUMBPRINT':THUMBPRINT}
        server=subprocess.Popen([sys.executable,'-m','uvicorn','tests.live_fixture:create_fixture_app','--factory','--host','127.0.0.1','--port',str(port)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        base=f'http://127.0.0.1:{port}'
        try:
            for _ in range(100):
                try: urllib.request.urlopen(base+'/health',timeout=1).close();break
                except Exception:
                    if server.poll() is not None:raise RuntimeError(server.stderr.read().decode())
                    time.sleep(.1)
            with sync_playwright() as p:
                browser=p.chromium.launch(headless=True)
                context=browser.new_context(viewport={'width':1440,'height':1100},accept_downloads=True)
                def forward(route):
                    target=urlsplit(route.request.url)
                    headers=route.request.all_headers();headers['host']=target.netloc
                    route.fulfill(response=route.fetch(url=base+target.path+('?' + target.query if target.query else ''),headers=headers))
                context.route('http://km-split.test:*/**',forward)
                page=context.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                signatures=[]
                signer=httpx.Client(base_url=base,timeout=15,trust_env=False)
                plugin_requests=[]
                page.on('request', lambda request: plugin_requests.append(request.url) if 'cadesplugin' in request.url else None)
                page.goto(f'http://km-split.test:{port}')
                assert not page.evaluate('window.isSecureContext')
                try: expect(page.locator('#mode')).to_have_text('ЧЗ · рабочий режим')
                except AssertionError:
                    print('Page errors:',errors,'Notice:',page.locator('#notice').inner_text());raise
                expect(page.locator('#configurationToggle')).to_have_count(0)
                expect(page.locator('a[href="/admin"]')).to_have_count(0)
                expect(page.locator('#configurationForm')).to_have_count(0)
                page.goto(f'http://km-split.test:{port}/admin')
                expect(page.locator('[data-field=name]')).to_have_count(1)
                expect(page.locator('#fileSigningEnabled')).not_to_be_checked()
                page.locator('[data-field=name]').fill('Пилотная организация')
                page.locator('[data-field=inn]').fill('7700000000')
                page.locator('[data-field=oms_id]').fill(str(uuid4()))
                page.locator('[data-field=oms_connection]').fill(str(uuid4()))
                page.locator('#saveConfiguration').click()
                expect(page.locator('#notice')).to_contain_text('Настройки сохранены')
                page.reload()
                expect(page.locator('[data-field=name]')).to_have_value('Пилотная организация')
                if os.getenv('SPLIT_SCREENSHOTS'):
                    folder=Path(os.environ['SPLIT_SCREENSHOTS']);folder.mkdir(parents=True,exist_ok=True)
                    page.screenshot(path=str(folder/'admin.png'),full_page=True)
                page.goto(f'http://km-split.test:{port}')
                page.locator('#settingsToggle').click()
                page.get_by_role('button',name='Подключить ГИС МТ',exact=True).click()
                expect(page.locator('#liveSign')).to_contain_text('Windows-подписант')
                expect(page.locator('#certificate')).to_have_count(0)
                expect(page.locator('#signAndSubmit')).not_to_be_visible()
                submit_next(signer,signatures=signatures)
                expect(page.locator('#signDialog')).not_to_be_visible(timeout=10000)
                page.get_by_role('button',name='Подключить СУЗ',exact=True).click()
                expect(page.locator('#signDialog')).to_be_visible()
                rejected=submit_next(signer,signatures=signatures)
                assert rejected.json()['state']=='rejected',rejected.text
                expect(page.locator('#notice')).to_contain_text('003',timeout=10000)
                expect(page.locator('#notice')).to_contain_text('Идентификатор соединения')
                expect(page.locator('#signDialog')).not_to_be_visible(timeout=10000)
                page.get_by_role('button',name='Подключить СУЗ',exact=True).click()
                expect(page.locator('#signDialog')).to_be_visible()
                submit_next(signer,signatures=signatures)
                expect(page.locator('#signDialog')).not_to_be_visible(timeout=10000)
                page.locator('#scan').fill(SOURCE.replace('\x1d',''));page.locator('#scan').press('Enter')
                expect(page.locator('#splitDialog')).to_be_visible();expect(page.locator('#splitPN')).to_have_text('PILOT-PN-100')
                page.locator('#quantity').fill('17');page.locator('#createSplit').click()
                expect(page.locator('#signDialog')).to_be_visible();submit_next(signer,signatures=signatures)
                expect(page.locator('#signDialog')).not_to_be_visible(timeout=10000)
                expect(page.locator('#operations')).to_contain_text('Ожидает нанесения и отчёта',timeout=15000)
                expect(page.locator('#operations')).not_to_contain_text('Артикул')
                screenshots=os.getenv('SPLIT_SCREENSHOTS')
                if screenshots:
                    folder=Path(screenshots);folder.mkdir(parents=True,exist_ok=True)
                    page.screenshot(path=str(folder/'live-operations.png'),full_page=True)
                with page.expect_download() as download:page.get_by_role('link',name='Скачать PDF',exact=True).click()
                assert download.value.suggested_filename.endswith('58x40.pdf')
                page.locator('#operations input[type=checkbox]').check();page.once('dialog',lambda dialog:dialog.accept())
                page.locator('#prepareReport').click();expect(page.locator('#signTitle')).to_have_text('Отчёт о разделении')
                submit_next(signer,signatures=signatures)
                expect(page.locator('#signDialog')).not_to_be_visible(timeout=10000)
                expect(page.locator('#operations tr')).to_have_count(0,timeout=15000)
                page.locator('#historyTab').click();expect(page.locator('#operations')).to_contain_text('Успешно нанесено')
                assert [s['detached'] for s in signatures]==[False,False,False,True,True]
                assert not plugin_requests,plugin_requests
                expect(page.locator('#signatureFile')).to_have_count(0)
                expect(page.locator('#signature')).to_have_count(0)
                signer.close()
                assert not errors,errors
                browser.close()
            print('Live UI acceptance passed: configure → Windows-signer auth (attached) → issue (detached) → PDF → DIVISIONMARK (detached) → receipt → history. CRPT and Windows-signer CMS simulated.')
        finally:
            server.terminate();server.wait(timeout=10)


if __name__=='__main__':main()


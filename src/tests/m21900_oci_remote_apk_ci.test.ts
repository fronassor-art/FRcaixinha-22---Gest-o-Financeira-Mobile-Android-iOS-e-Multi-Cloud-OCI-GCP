import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const wf=readFileSync('.github/workflows/fr-finance-oci-staging-apk.yml','utf8');
const native=readFileSync('capacitor.config.ts','utf8');
for(const item of ['workflow_dispatch:','api_https_url:','FR_FINANCE_ANDROID_RELEASE_PROFILE',
  'VITE_API_URL','npm run cap:build','FRCAIXINHA_ANDROID_REQUIRE_STABLE_SIGNING',
  'FRCAIXINHA_ANDROID_KEYSTORE_BASE64','assembleDebug',
  'com.frcaixinha.app.aistudio','https','FRCAIXINHA_ANDROID_VERSION_CODE',
  'fr-finance-oci-staging-debug','http://127.0.0.1:8000',
  'apksigner','upload-artifact@v4']){
  assert.ok(wf.includes(item),'missing staging security gate: '+item);
}
assert.ok(!wf.includes('assembleRelease'));
assert.ok(!wf.includes('terraform apply'));
assert.ok(!/^  push:/m.test(wf));
assert.ok(!/^  pull_request:/m.test(wf));
assert.ok(native.includes('FR_FINANCE_ANDROID_RELEASE_PROFILE'));
assert.ok(native.includes('isOciHttpsOrigin(process.env.VITE_API_URL)'));
assert.ok(!wf.includes('github.run_number'));
for(const marker of ['fetch-depth: 0','ref: ${{ github.sha }}',
 'persist-credentials: false','refs/heads/atualizacao-ai-studio-9b46a63187',
 'backend/scripts/frfinance_android_version_code.py "$GITHUB_SHA"',
 'version_code < 4000048','--print-certs',
 "versionCode='${FRCAIXINHA_ANDROID_VERSION_CODE}'",
 '-storepass:env STORE_PASSWORD'])
 assert.ok(wf.includes(marker),marker);
assert.equal(wf.split('ab003bfd9a496e211370ff4dfcc5044ec19e1151b69ad488d7ec1b0f34ce31c7').length-1,2);
assert.ok(wf.indexOf('Derive shared source versionCode')<wf.indexOf('Load persistent debug signing key'));
console.log('PASS M21900 manual staging HTTPS APK boundary');

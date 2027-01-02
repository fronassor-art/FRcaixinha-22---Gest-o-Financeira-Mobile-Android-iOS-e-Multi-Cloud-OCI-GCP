import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const gradle=readFileSync('android/app/build.gradle','utf8');
const cap=readFileSync('capacitor.config.ts','utf8');
const manifest=readFileSync('android/app/src/main/AndroidManifest.xml','utf8');
for (const item of ['releaseRequested','productionRelease',
  'FR_FINANCE_ANDROID_RELEASE_KEYSTORE_FILE',
  'FR_FINANCE_ANDROID_RELEASE_STORE_PASSWORD',
  'FR_FINANCE_ANDROID_RELEASE_KEY_ALIAS',
  'FR_FINANCE_ANDROID_RELEASE_KEY_PASSWORD',
  'signingConfig signingConfigs.productionRelease',
  'parsed.server?.androidScheme != "https"',
  'parsed.server?.cleartext != false',
  'http://127.0.0.1:8000']) {
  assert.ok(gradle.includes(item),'missing Gradle gate '+item);
}
for(const item of ['FR_FINANCE_ANDROID_RELEASE_PROFILE','VITE_API_URL',
 'release exige origem HTTPS pública','release não aceita Termux.']) {
  assert.ok(cap.includes(item),'missing Capacitor gate '+item);
}
assert.ok(gradle.includes('applicationIdSuffix diagnosticParallel ? ".aistudio.diag" : ".aistudio"'));
assert.ok(gradle.includes('FR_FINANCE_ANDROID_PARALLEL_DIAGNOSTIC'));
assert.ok(gradle.includes('if (releaseRequested && diagnosticParallel)'));
assert.ok(gradle.includes('signingConfig signingConfigs.productionRelease'));
assert.ok(!manifest.includes('android:usesCleartextTraffic="true"'));
for (const marker of ['gradle.taskGraph.whenReady', 'graph.allTasks.any',
  'tarefa release indireta bloqueada', 'FR_FINANCE_ANDROID_RELEASE_CERT_SHA256',
  'approvedDigest == debugDigest', 'actualDigest != approvedDigest',
  'java.security.KeyStore.getInstance("PKCS12")', 'instanceof java.security.PrivateKey',
  'Long.parseLong(androidCiBuildNumber) <= 3911027L', 'bundled.files.isEmpty()',
  'System.getenv("FR_FINANCE_ANDROID_RELEASE_PROFILE") != "1"']) {
  assert.ok(gradle.includes(marker), 'missing M42919 release boundary '+marker);
}
const ci=readFileSync('.github/workflows/validacao-atualizacao.yml','utf8');
assert.ok(ci.includes(':app:assembleRelease --dry-run'));
assert.ok(ci.includes(':app:assemble --dry-run'));
assert.ok(ci.includes('M42919: tarefa release indireta bloqueada'));
console.log('PASS M21700/M42919 release signing, version and indirect task gates');

// Native Node ESM, not tsx/bundler: mirrors the Capacitor config import.
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
const cleanEnv = {...process.env};
for(const key of ['FRCAIXINHA_ANDROID_LOCAL_TEST','FR_FINANCE_ANDROID_RELEASE_PROFILE','VITE_API_URL']) delete cleanEnv[key];
const cases=[
  [{},'https'],
  [{FRCAIXINHA_ANDROID_LOCAL_TEST:'1',VITE_API_URL:'http://127.0.0.1:8000'},'http'],
  [{FR_FINANCE_ANDROID_RELEASE_PROFILE:'1',VITE_API_URL:'https://staging.frfinance.com.br'},'https'],
  [{FR_FINANCE_ANDROID_RELEASE_PROFILE:'1',VITE_API_URL:'https://staging.frfinance.com.br:443/'},'https'],
  [{FR_FINANCE_ANDROID_RELEASE_PROFILE:'1'},null],
  [{FR_FINANCE_ANDROID_RELEASE_PROFILE:'1',VITE_API_URL:'https://staging.frfinance.com.br:8443'},null],
  [{FR_FINANCE_ANDROID_RELEASE_PROFILE:'1',VITE_API_URL:'https://staging.test'},null],
  [{FR_FINANCE_ANDROID_RELEASE_PROFILE:'1',VITE_API_URL:'https://staging.frfinance.com.br/.'},null],
  [{FR_FINANCE_ANDROID_RELEASE_PROFILE:'1',VITE_API_URL:'http://127.0.0.1:8000'},null],
  [{FR_FINANCE_ANDROID_RELEASE_PROFILE:'1',FRCAIXINHA_ANDROID_LOCAL_TEST:'1',VITE_API_URL:'http://127.0.0.1:8000'},null],
  [{FRCAIXINHA_ANDROID_LOCAL_TEST:'1',VITE_API_URL:'http://127.0.0.1:9000'},null],
];
for(const [env,expected] of cases){
  const child=spawnSync(process.execPath,['--input-type=module','-e',
    'const {default:c}=await import("./capacitor.config.ts"); console.log(JSON.stringify(c.server));'],
    {env:{...cleanEnv,...env},encoding:'utf8',timeout:15000});
  assert.ifError(child.error);
  if(expected===null){
    assert.equal(child.status,1,JSON.stringify(env));
    assert.match(child.stderr,/M21700:|Build Android local exige/);
    assert.doesNotMatch(child.stderr,/ERR_MODULE_NOT_FOUND|ERR_UNKNOWN_FILE_EXTENSION/);
  }else{
    assert.equal(child.status,0,child.stderr);
    assert.deepEqual(JSON.parse(child.stdout),{androidScheme:expected,cleartext:false});
  }
}
console.log('M42060 native ESM config: '+cases.length+'/'+cases.length+' PASS');

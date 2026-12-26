import type { CapacitorConfig } from '@capacitor/cli';
import {isOciHttpsOrigin} from './src/services/apiOriginPolicy.ts';

/**
 * FR Finance — configuração Capacitor da aplicação
 * Contrato Técnico Mestre (Cláusulas 11.1 e 16.2)
 *
 * NOTAS DE SEGURANÇA E AMBIENTE:
 * 1. webDir aponta para 'dist' gerado pelo build do Vite.
 * 2. androidScheme configurado como 'https' nativo do Capacitor.
 * 3. cleartext desabilitado por padrão (tráfego seguro HTTPS obrigatório).
 * 4. Nenhuma credencial ou URL privada embutida estaticamente no pacote.
 */
// Variant local de homologação: apenas APK debug e API no próprio celular.
// O CI exige uma URL exata para impedir empacotar hosts remotos sem TLS.
const localAndroidTest = process.env.FRCAIXINHA_ANDROID_LOCAL_TEST === '1';
// Explicit production profile; no Android release may bundle Termux loopback.
const releaseProfile = process.env.FR_FINANCE_ANDROID_RELEASE_PROFILE === '1';
if (releaseProfile) {
  if (localAndroidTest) throw new Error('M21700: release não aceita Termux.');
  if (!isOciHttpsOrigin(process.env.VITE_API_URL)) {
    throw new Error('M21700: release exige origem HTTPS pública sem credenciais.');
  }
}
if (localAndroidTest && process.env.VITE_API_URL !== 'http://127.0.0.1:8000') {
  throw new Error('Build Android local exige VITE_API_URL=http://127.0.0.1:8000.');
}

const config: CapacitorConfig = {
  appId: 'com.frcaixinha.app',
  appName: 'FR Finance',
  webDir: 'dist',
  server: {
    androidScheme: localAndroidTest ? 'http' : 'https',
    cleartext: false,
  },
  plugins: {
    // Edge-to-edge obrigatorio no Android recente; WebViews antigos
    // recebem padding nativo e WebViews modernos usam env(safe-area-inset-*).
    // O modo css injeta --safe-area-inset-* em todas as versões compatíveis.
    SystemBars: {
      insetsHandling: 'css',
      initialViewportFitValueHint: 'cover',
      style: 'DARK',
    },
  },
};

export default config;

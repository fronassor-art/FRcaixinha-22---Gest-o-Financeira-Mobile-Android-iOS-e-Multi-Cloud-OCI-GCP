"""M39089: reject main Android APK downgrade and certificate rotation in CI.

Source-only tests; do not read private keystores, install APK, access database
or call external services. The actual Gradle/signature checks run in Actions.
"""
from pathlib import Path
import runpy
import pytest

ROOT = Path(__file__).resolve().parents[2]
CERT = "ab003bfd9a496e211370ff4dfcc5044ec19e1151b69ad488d7ec1b0f34ce31c7"
LAST_PROVEN_INSTALLED = 3906508
LAST_KNOWN_CANDIDATE = 3906531
PRIMARY = ROOT / ".github/workflows/validacao-atualizacao.yml"
LEGACY = ROOT / ".github/workflows/frfinance-android-debug-m39050.yml"
GRADLE = ROOT / "android/app/build.gradle"


def _android_job() -> str:
    workflow = PRIMARY.read_text()
    return workflow.split("\n  android:\n", 1)[1].split("\n  backend-sem-banco:\n", 1)[0]


def test_main_apk_package_and_fixed_keystore_match_working_m39065():
    android = _android_job()
    legacy = LEGACY.read_text()
    gradle = GRADLE.read_text()
    assert CERT in legacy, "M39089_REFERENCE_CERT_NOT_FOUND"
    assert android.count(CERT) >= 2, "M39089_MUST_PIN_CERT_BEFORE_AND_AFTER_BUILD"
    assert "ORIGINAL_APK_SIGNING_CERT_MISMATCH" in android
    assert "-storepass:env M39089_PRIVATE_STOREPASS" in android
    assert "unset M39089_PRIVATE_STOREPASS" in android
    assert "FRCAIXINHA_ANDROID_KEYSTORE_BASE64" in android
    assert "FRCAIXINHA_ANDROID_REQUIRE_STABLE_SIGNING: '1'" in android
    assert "keytool -genkeypair" not in android
    assert "debug.keystore" not in android
    assert "com.frcaixinha.app.aistudio" in android
    assert 'applicationIdSuffix diagnosticParallel ? ".aistudio.diag" : ".aistudio"' in gradle
    assert "Verified using v2 scheme (APK Signature Scheme v2): true" in android


def test_m39088_regression_cannot_emit_version_lower_than_working_apk():
    android = _android_job()
    legacy = LEGACY.read_text()
    helper = "backend/scripts/frfinance_android_version_code.py"
    for pipeline in (android, legacy):
        assert helper in pipeline
        assert "fetch-depth: 0" in pipeline
        assert "GITHUB_RUN_NUMBER" not in pipeline
    assert LAST_KNOWN_CANDIDATE > LAST_PROVEN_INSTALLED
    assert "ref: ${{ github.event.pull_request.head.sha || github.sha }}" in android
    assert "ref: ${{ github.sha }}" in legacy
    assert "ANDROID_VERSION_CODE_DOWNGRADE" in android
    assert "version_code <= 3911027" in android
    assert 'FRCAIXINHA_ANDROID_VERSION_CODE=$version_code' in android
    assert "FRCAIXINHA_ANDROID_VERSION_CODE: ${{ github.run_number }}" not in android
    assert 'grep -F "versionCode=\'${FRCAIXINHA_ANDROID_VERSION_CODE}\'"' in android
    assert 'test "${FRCAIXINHA_ANDROID_VERSION_CODE:-0}" -gt 3911027' in android
    assert 'versionCode androidCiBuildNumber ? Integer.parseInt(androidCiBuildNumber) : 1' in GRADLE.read_text()


def test_does_not_modify_real_finances_or_allow_release():
    android = _android_job()
    workflow = PRIMARY.read_text()
    assert "Compilar APK debug" in android
    assert "assembleDebug" in android
    # M42919: one negative dry-run, before signing credentials are loaded.
    # Every other release invocation remains forbidden in the debug job.
    direct = 'if ./gradlew --no-daemon :app:assembleRelease --dry-run > "$RUNNER_TEMP/m42919-direct.log" 2>&1; then'
    indirect = 'if ./gradlew --no-daemon :app:assemble --dry-run > "$RUNNER_TEMP/m42919-indirect.log" 2>&1; then'
    negative = android.split("- name: M42919 — negar release direto e indireto sem custodia", 1)[1].split("- name:", 1)[0]
    assert android.count("assembleRelease") == 1
    assert direct in negative and indirect in negative
    assert "Release direto sem assinatura foi aceito" in negative
    assert "Release indireto sem assinatura foi aceito" in negative
    assert negative.count("exit 1") == 2
    assert "grep -F 'M21700: assinatura release separada obrigatoria.'" in negative
    assert "grep -F 'M42919: tarefa release indireta bloqueada'" in negative
    assert "set -euo pipefail" in negative
    assert "secrets." not in negative and "FR_FINANCE_ANDROID_RELEASE_" not in android
    assert "outputs/apk/release" not in android
    assert android.index(direct) < android.index("Preparar assinatura persistente para atualizacoes")
    assert "actions/upload-artifact@v4" in android
    assert "needs: [frontend, backend-sem-banco, postgres-isolado, postgres18-preflight]" in android
    assert "FRCAIXINHA_ANDROID_LOCAL_TEST: '1'" in android
    assert "VITE_API_URL: http://127.0.0.1:8000" in android
    assert "FRCAIXINHA_ANDROID_REQUIRE_STABLE_SIGNING: '1'" in android
    assert "PIX_REAL=ON" not in workflow
    assert "adb install" not in android
    assert "pm install" not in android


def test_m41590_same_sha_same_version_and_first_parent_monotonic():
    ns = runpy.run_path(str(ROOT / "backend/scripts/frfinance_android_version_code.py"))
    version = ns["version_for_history"]
    anchor = ns["ANCHOR"]
    first, second, previous = "a"*40, "b"*40, "c"*40
    h1 = [first, anchor, previous]
    h2 = [second, first, anchor, previous]
    assert version(h1, first) == version(h1, first)
    assert version(h2, second) == version(h1, first) + 1
    assert version(h1, first) > 3911027
    for history, expected in ((h1,second),([first,previous],first),([first,first,anchor],first),([],first),(["not-sha",anchor],"not-sha")):
        with pytest.raises(ValueError):
            version(history,expected)


def test_m41841_cache_scope_and_rate_limit_preserve_real_apk_gate():
    android = _android_job()
    cache = android.split("uses: gradle/actions/setup-gradle@v4",1)[1].split("- name:",1)[0]
    assert "cache-read-only:" in cache
    for fragment in (
        "github.repository == 'fronassor-art/FRcaixinha-22---Gest-o-Financeira-Mobile-Android-iOS-e-Multi-Cloud-OCI-GCP'",
        "github.event.pull_request.number == 2",
        "github.event.pull_request.head.repo.full_name == github.repository",
        "github.event.pull_request.head.ref == 'atualizacao-ai-studio-9b46a63187'",
        "github.ref == 'refs/heads/atualizacao-ai-studio-9b46a63187'",
        "gradle-home-cache-includes:", "caches/modules-2", "cache-cleanup: on-success",
    ):
        assert fragment in cache
    assert "cache-encryption-key" not in cache
    assert "caches/build-cache" not in cache
    assert "cache-write-only" not in cache
    build = android.split("- name: Compilar APK assinado para atualizacoes futuras",1)[1].split("- name: Verificar pacote Android independente",1)[0]
    assert build.index("M41841_MAVEN_RATE_LIMIT=BLOCKED") < build.index("sleep $((attempt * 15))")
    assert 'if grep -Eqi' in build and 'Received status code 429' in build
    assert 'exit 1' in build.split("M41841_MAVEN_RATE_LIMIT=BLOCKED",1)[1].split("fi",1)[0]
    assert "continue-on-error" not in android
    assert "--offline" not in build
    assert "assembleDebug" in build
    assert "M39089_APK_MAIN_SIGNING_AND_VERSION=PASS" in android


def test_m39052_reuses_trusted_dependency_cache_without_weakening_diagnostic_gate():
    workflow = (ROOT / ".github/workflows/frfinance-special-credit-m39010.yml").read_text()
    job = workflow.split("\n  apk-debug-local:\n", 1)[1]
    def cache_block(value):
        return value.split("uses: gradle/actions/setup-gradle@v4", 1)[1].split("- name:", 1)[0].strip()
    assert cache_block(job) == cache_block(_android_job())
    build = job.split("- name: Montar APK debug da branch original", 1)[1].split("- name: Validar arquivo APK gerado", 1)[0]
    assert "set -euo pipefail" in build
    assert "./gradlew --no-daemon --stacktrace :app:assembleDebug" in build
    assert build.count("./gradlew") == 1
    assert "Received status code 429" in build and "M41841_MAVEN_RATE_LIMIT=BLOCKED" in build
    assert build.strip().endswith("exit 1")
    assert "continue-on-error" not in job and "--offline" not in job
    assert "secrets." not in job and "assembleRelease" not in job
    assert 'FR_FINANCE_ANDROID_PARALLEL_DIAGNOSTIC: "1"' in job
    assert 'VITE_API_URL: "http://127.0.0.1:8000"' in job
    assert 'FR_FINANCE_PIX_REAL: "OFF"' in job
    assert 'assert package == "com.frcaixinha.app.aistudio.diag"' in job
    assert 'M39052_SIGNING=RUNNER_DEBUG_KEY_NOT_STABLE' in job
    assert "if-no-files-found: error" in job

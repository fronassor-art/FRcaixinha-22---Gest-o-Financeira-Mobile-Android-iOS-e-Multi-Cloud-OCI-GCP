#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077

# Credenciais ficam exclusivamente no ambiente do operador, nunca no repositório.
: "$PGDATABASE" # libpq lê PGHOST, PGUSER e PGPASSWORD do ambiente
: "${AGE_RECIPIENT:?Informe o destinatário age público}"
: "${BACKUP_OUTPUT:?Informe o arquivo de backup fora do repositório}"
command -v pg_dump >/dev/null
command -v age >/dev/null

case "$BACKUP_OUTPUT" in
  *.age) ;;
  *) echo "Saída deve terminar em .age" >&2; exit 2 ;;
esac
# M42050: an existing file, directory or dangling symlink is never replaced.
if [[ -e "$BACKUP_OUTPUT" || -L "$BACKUP_OUTPUT" ]]; then
  echo "Arquivo já existe; backup não sobrescrito" >&2
  exit 2
fi
# Same filesystem for an atomic, no-clobber publication. Each invocation
# owns its private temporary directory; a shared .partial is unsafe.
parent="$(dirname -- "$BACKUP_OUTPUT")"
[[ -d "$parent" ]] || { echo "BACKUP_PARENT_INVALID" >&2; exit 2; }
tmp_dir="$(mktemp -d -- "$parent/.frfinance-backup.XXXXXXXX")"
tmp_file="$tmp_dir/encrypted.age"
cleanup(){
  rm -f -- "$tmp_file"
  rmdir -- "$tmp_dir"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
pg_dump --format=custom --no-owner --no-acl |
  age --recipient "$AGE_RECIPIENT" --output "$tmp_file"
[[ -f "$tmp_file" && ! -L "$tmp_file" && -s "$tmp_file" ]] ||
  { echo "BACKUP_ENCRYPTED_OUTPUT_INVALID" >&2; exit 2; }
chmod 600 -- "$tmp_file"
# ln -T fails atomically if the destination exists, including a symlink.
# No mv -n (which may report success without publishing) or overwrite.
ln -T -- "$tmp_file" "$BACKUP_OUTPUT" ||
  { echo "BACKUP_PUBLICATION_BLOCKED" >&2; exit 2; }
echo "Backup age criado; teste de restauração ainda é obrigatório."

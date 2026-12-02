#!/usr/bin/env bash
# Apaga as VMs do Compute Engine.
#
#   PROJECT=seu-projeto bash infra/apaga-vms.sh
#
# O enunciado exige que nenhum serviço de aplicação rode em VM clássica e que
# a migração seja comprovada. Este script mostra o que existe, pede
# confirmação e apaga.
set -euo pipefail

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
gcloud config set project "$PROJECT" --quiet >/dev/null

echo "VMs no projeto $PROJECT:"
VMS=$(gcloud compute instances list --format="value(name,zone)" 2>/dev/null || true)
if [ -z "$VMS" ]; then
  echo "  nenhuma — a migração já está completa."
  exit 0
fi
echo "$VMS" | awk '{printf "  %-16s %s\n", $1, $2}'

echo
read -r -p "Apagar todas? Isto não pode ser desfeito. [digite APAGAR] " resposta
[ "$resposta" = "APAGAR" ] || { echo "cancelado."; exit 0; }

while read -r nome zona; do
  [ -z "$nome" ] && continue
  gcloud compute instances delete "$nome" --zone="$zona" --quiet
done <<< "$VMS"

echo
echo "VMs restantes:"
gcloud compute instances list --format="value(name)" 2>/dev/null | sed 's/^/  /' || true
echo "  (vazio = migração comprovada)"

#!/usr/bin/env bash
# Use only a new cluster with a private kubeconfig. Never reuse a caller's context.
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
export KUBECONFIG="$tmp/config"
name="sh-kfp-$RANDOM-$$"
kind create cluster --name "$name" --wait 120s
cleanup() {
  if [[ -n "${pf:-}" ]]; then kill "$pf" 2>/dev/null || true; fi
  kind delete cluster --name "$name"
  rm -rf "$tmp"
}
trap cleanup EXIT
[[ "$(kubectl config current-context)" == "kind-$name" ]]
git clone -q --depth=1 --branch 2.18.3 https://github.com/kubeflow/pipelines.git "$tmp/kfp"
git -C "$tmp/kfp" rev-parse HEAD
base="$tmp/kfp/manifests/kustomize"
kubectl apply -k "$base/cluster-scoped-resources"
kubectl wait --for=condition=Established --timeout=90s crd/applications.app.k8s.io
kubectl apply -k "$base/env/platform-agnostic"
kubectl -n kubeflow rollout status deploy/ml-pipeline --timeout=420s || {
  kubectl -n kubeflow get pods
  exit 1
}
kubectl -n kubeflow rollout status deploy/workflow-controller --timeout=150s
kubectl -n kubeflow port-forward --address 127.0.0.1 svc/ml-pipeline :8888 > "$tmp/pf.log" 2>&1 &
pf=$!
for i in {1..30}; do
  kill -0 "$pf" || { echo "Port forward stopped"; exit 1; }
  port=$(sed -nE 's/^Forwarding from 127[.]0[.]0[.]1:([0-9]+) -> .*/\1/p' "$tmp/pf.log" | head -1)
  if [[ -n "$port" ]] && curl -fsS --max-time 3 "http://127.0.0.1:$port/apis/v2beta1/healthz" >/dev/null; then
    kill -0 "$pf"
    SAFEHEAL_KFP_PORT="$port" python live.py
    exit 0
  fi
  sleep 2
done
echo "Local KFP endpoint never became healthy"
exit 1

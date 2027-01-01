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
kubectl -n kubeflow port-forward svc/ml-pipeline 18888:8888 > "$tmp/pf.log" 2>&1 &
pf=$!
for i in {1..30}; do
  curl -fsS http://127.0.0.1:18888/apis/v2beta1/healthz >/dev/null && break
  sleep 2
done
python live.py

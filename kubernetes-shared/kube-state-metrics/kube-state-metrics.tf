resource "kubernetes_namespace" "kube_state_metrics" {
  metadata {
    name = "kube-state-metrics"
  }
}

resource "helm_release" "kube_state_metrics" {
  name       = "kube-state-metrics"
  repository = "https://prometheus-community.github.io/helm-charts"
  chart      = "kube-state-metrics"
  version    = "7.5.1"
  namespace  = kubernetes_namespace.kube_state_metrics.metadata[0].name
  atomic     = true

  values = [yamlencode({
    # The chart grants list and watch for each collector. Exclude Secret and
    # ConfigMap contents from the monitoring service account's permissions.
    collectors = [
      "certificatesigningrequests", "cronjobs", "daemonsets", "deployments",
      "endpointslices", "horizontalpodautoscalers", "ingresses", "jobs",
      "leases", "limitranges", "mutatingwebhookconfigurations", "namespaces",
      "networkpolicies", "nodes", "persistentvolumeclaims", "persistentvolumes",
      "poddisruptionbudgets", "pods", "replicasets", "replicationcontrollers",
      "resourcequotas", "services", "statefulsets", "storageclasses",
      "validatingwebhookconfigurations", "volumeattachments",
    ]
    resources = {
      requests = { cpu = "10m", memory = "32Mi" }
      limits   = { cpu = "100m", memory = "250Mi" }
    }
  })]
}

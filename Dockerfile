FROM registry.k8s.io/kubectl:v1.35.10@sha256:4e1d541a3d62f74637974e4c71f3cea91b9a36ffd059ab45e355648898783837 AS kubectl

FROM debian:bookworm-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git python3 unzip wget \
    && rm -rf /var/lib/apt/lists/*

ARG TERRAFORM_VERSION=1.8.2
RUN wget --quiet "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_amd64.zip" -O /tmp/terraform.zip \
    && echo "74f3cc4151e52d94e0ecbe900552adc9b8440b4a8dc12f7fdaab2d0280788acc /tmp/terraform.zip" | sha256sum -c - \
    && unzip /tmp/terraform.zip -d /usr/local/bin terraform \
    && rm /tmp/terraform.zip

ARG TERRAGRUNT_VERSION=0.53.8
RUN wget --quiet "https://github.com/gruntwork-io/terragrunt/releases/download/v${TERRAGRUNT_VERSION}/terragrunt_linux_amd64" -O /usr/local/bin/terragrunt \
    && echo "d20345f13c99decbc6018fd836c06fa6a5d4b505d19b04db1138665126df67b5 /usr/local/bin/terragrunt" | sha256sum -c - \
    && chmod +x /usr/local/bin/terragrunt

# Install kubectl
COPY --from=kubectl /bin/kubectl /usr/local/bin/

ARG KUBELOGIN_VERSION=0.2.19
RUN wget --quiet "https://github.com/Azure/kubelogin/releases/download/v${KUBELOGIN_VERSION}/kubelogin-linux-amd64.zip" -O /tmp/kubelogin.zip \
    && echo "ebaeff02aa899c5cae6a2b954b64fc02738185319df2570f7dc053451efa4b2f  /tmp/kubelogin.zip" | sha256sum -c - \
    && unzip /tmp/kubelogin.zip -d /tmp/kubelogin \
    && install -m 0755 /tmp/kubelogin/bin/linux_amd64/kubelogin /usr/local/bin/kubelogin \
    && rm -rf /tmp/kubelogin /tmp/kubelogin.zip

CMD ["sleep", "infinity"]

# Curandero agent image: Python + docker CLI + kubectl. No secrets baked in.
FROM docker:27-cli AS dockercli

FROM python:3.12-slim
ARG TARGETARCH=amd64
ARG KUBECTL_VERSION=v1.31.4
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
ADD --chmod=755 https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl /usr/local/bin/kubectl
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd -r -u 10001 curandero
USER 10001
ENTRYPOINT ["curandero"]
CMD ["--help"]

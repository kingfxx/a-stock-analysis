ARG BASE_IMAGE=investment-local:nas-business-verify
FROM ${BASE_IMAGE}
USER root
RUN sed -i s,http://deb.debian.org,https://deb.debian.org,g /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::By-Hash=no -o Acquire::https::Timeout=30 update \
    && apt-get -o Acquire::https::Timeout=30 install -y --no-install-recommends chromium fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install playwright==1.58.0 && python -m pip check
RUN apt-get -o Acquire::By-Hash=no -o Acquire::https::Timeout=30 update \
    && apt-get -o Acquire::https::Timeout=30 install -y --no-install-recommends chromium-sandbox \
    && rm -rf /var/lib/apt/lists/*
USER 65532:65532

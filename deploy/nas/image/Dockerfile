FROM python:3.11-slim-bookworm@sha256:868a6a1e674d0095a1d8b8c1521a647d7fe811ce10f30a25cad6ab056e921411
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1 \
    TZ=Asia/Shanghai HOME=/tmp INVESTMENT_MODE=nas
WORKDIR /app
RUN sed -i s,http://deb.debian.org,https://deb.debian.org,g /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::By-Hash=no update && apt-get install -y --no-install-recommends \
    chromium chromium-sandbox fonts-noto-cjk ca-certificates tzdata libgl1 libglib2.0-0 libgomp1 libxrender1 libxext6 \
    && rm -rf /var/lib/apt/lists/*
COPY deploy/nas/image/requirements-linux.txt /app/
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --only-binary=:all: --no-binary=jsonpath -r requirements-linux.txt && python -m pip check
# This ignored file must not be visible, even to BuildKit's context mount.
RUN --mount=type=bind,source=.,target=/context \
    test ! -e /context/AGENTS.md && test ! -e /context/data && test ! -e /context/.git \
    && test ! -e /context/stock_analysis/desktop \
    && test ! -e /context/deploy/nas/test/compose.yaml && test -f /context/app.py
COPY stock_analysis/ stock_analysis/
COPY web/ web/
COPY app.py deploy/nas/tools/nas.py deploy/nas/tools/control_socket.py ./
COPY deploy/nas/tools/migration.py deploy/nas/tools/migration_files.py deploy/nas/tools/migration_evidence.py ./
RUN touch .nas-image && mkdir -p /app/data /notes /config /run/secrets
RUN install -d -m 0700 -o 65532 -g 65532 /var/lib/investment-auth /var/lib/investment-proxy /var/lib/investment-ai /var/lib/investment-xueqiu
USER 65532:65532
RUN --network=none python - <<'PY'
from pathlib import Path
from zoneinfo import ZoneInfo
import ssl
from playwright.sync_api import sync_playwright
import akshare, pdfplumber, jwt, plotly, xlrd
from py_mini_racer import py_mini_racer
from stock_analysis.http.server import serve
from stock_analysis.infrastructure.storage import MIGRATIONS
from stock_analysis.domains.research.sectors.shipping.shipping_ocr import engine
assert ZoneInfo("Asia/Shanghai") and ssl.create_default_context().get_ca_certs()
assert py_mini_racer.MiniRacer().eval("1+2") == 3
assert engine() is not None
assert all((Path("stock_analysis/infrastructure/migrations") / name).is_file() for _, name in MIGRATIONS)
assert Path("web/pages/index.html").is_file()
PY
RUN --network=none INVESTMENT_XUEQIU_CHROMIUM_MODE=compat python -c \
    'from stock_analysis.domains.xueqiu.browser import probe_chromium; probe_chromium()'
ENTRYPOINT ["python", "/app/nas.py"]
CMD ["serve"]

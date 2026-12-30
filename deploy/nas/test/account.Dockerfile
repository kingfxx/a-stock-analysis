FROM investment-local:xueqiu-integration
COPY stock_analysis/ stock_analysis/
COPY web/ web/
COPY deploy/nas/tools/nas.py /app/nas.py

FROM python:3.11-slim

WORKDIR /app

# 安装系统运行依赖：
# - gcc：部分 Python 包在无 wheel 时需要编译
# - libgomp1：ONNX Runtime / PaddleOCR 在 slim 镜像下的 OpenMP 运行时依赖
# - ghostscript：PDF 压缩优先使用
# - libreoffice-writer / libreoffice-impress：Word/PPT 转 PDF
# - fontconfig + 中文字体：发票合并、证件照排版渲染中文水印和页码
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libgomp1 \
    ghostscript \
    libreoffice-writer \
    libreoffice-impress \
    fontconfig \
    fonts-noto-cjk \
    fonts-wqy-zenhei \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application
COPY . .

# Create temp/data/OCR model directories（CAJ 转换另需 vendor/caj2pdf/libjbig*.so，已随源码携带）
# OCR 离线模型（PP-OCRv6_small_det/rec_onnx）首次运行时可按需挂载或下载至 ~/.paddlex/official_models
RUN mkdir -p /app/temp /app/data /root/.paddlex/official_models

EXPOSE 8000

# 本地单进程默认入口；生产 4C4G 机器使用 start_ocr.sh（gunicorn --workers 2 --timeout 300）
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

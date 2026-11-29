import json
import os
from typing import Any, List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 可选环境文件覆盖（本地 T2 沙箱联调：API_ENV_FILE=.env.sandbox uvicorn …）。
# 不设置时行为与原先完全一致（读 ./env 同目录 .env）。
_ENV_FILE_OVERRIDE = os.environ.get("API_ENV_FILE") or None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "iPDFToo API"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    CORS_ORIGINS: List[str] = ["http://localhost:3000"]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> List[str] | Any:
        if isinstance(value, str):
            raw_value = value.strip()
            if not raw_value:
                return []

            if raw_value.startswith("["):
                parsed = json.loads(raw_value)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]

            return [item.strip() for item in raw_value.split(",") if item.strip()]

        if isinstance(value, (tuple, set)):
            return list(value)

        return value

    # COS
    COS_SECRET_ID: str = ""
    COS_SECRET_KEY: str = ""
    COS_REGION: str = "ap-guangzhou"
    COS_BUCKET: str = ""
    COS_UPLOAD_EXPIRE: int = 3600

    # Upload limits
    MAX_UPLOAD_SIZE: int = 50 * 1024 * 1024  # 50MB
    MERGE_MAX_TOTAL_SIZE: int = 45 * 1024 * 1024  # 给 Nginx 50MB 留出 multipart 开销
    MAX_FILES_PER_REQUEST: int = 20

    # OFD viewer（docs/OFD_VIEWER_DESIGN.md：20MB 上限，数科官方 5MB 的 4 倍）
    OFD_VIEW_MAX_SIZE: int = 20 * 1024 * 1024

    # PDF 涂黑/脱敏（docs/2026-09-14_231000-redact-pdf-true-redaction-design.md §3.7）
    # 页数上限 100：nginx proxy_read_timeout 60s 约束，M1 实测耗时达标后再放宽
    REDACT_MAX_SIZE: int = 20 * 1024 * 1024
    REDACT_MAX_PAGES: int = 100

    # OCR
    OCR_MAX_SIZE: int = 20 * 1024 * 1024  # 20MB
    OCR_MAX_PAGES: int = 10
    OCR_MIN_IMG_DIM: int = 200
    OCR_ENGINE: str = "onnxruntime"  # "onnxruntime" (Linux) | "mkldnn_false" (Windows local test)

    # 4C4G × 双 Gunicorn worker 全机并发预算（start_ocr.sh --workers 2）
    # - OFD/Visa 为进程内每 worker 信号量，设 1 时全机并发上限 = 2；
    # - OCR/CAJ 通过 CrossProcessLock 跨 worker 全局串行 = 1。
    OFD_WORKER_CONCURRENCY: int = 1
    VISA_WORKER_CONCURRENCY: int = 1
    CONCURRENCY_LOCK_DIR: str = os.path.abspath(
        "/app/temp/.locks" if os.path.exists("/app/temp") else "./temp/.locks"
    )

    # 临时任务与持久化数据目录（统一由 Settings 收口，避免多模块重复硬编码）
    TEMP_DIR: str = os.path.abspath("/app/temp" if os.path.exists("/app/temp") else "./temp")
    DATA_DIR: str = os.path.abspath("/app/data" if os.path.exists("/app/data") else "./data")

    # 匿名用户调研（独立 SQLite，部署 archive 不覆盖 data/）
    SURVEY_DB_PATH: str = os.path.abspath(
        "/app/data/survey.db" if os.path.exists("/app/data") else "./data/survey.db"
    )

    # Pay Skill（支付宝 AI 按量付费 / A402）
    # docs/2026-10-13_invoice-toolkit-pro-p0-design.md §5.5 / §10.1
    # 沙箱凭据见 apps/api/.env.sandbox（gitignore）；本地 T2 联调用
    # API_ENV_FILE=.env.sandbox 启动（显式指定环境文件，生产不受影响）
    SKILLPAY_SANDBOX: bool = False
    SKILLPAY_APP_ID: str = ""
    SKILLPAY_PRIVATE_KEY: str = ""  # 应用私钥（PKCS#8/PKCS#1 裸 base64 或 PEM）
    SKILLPAY_ALIPAY_PUBLIC_KEY: str = ""  # 支付宝公钥（验网关响应签名）
    SKILLPAY_SELLER_ID: str = ""  # 2088 开头
    SKILLPAY_SERVICE_ID: str = ""  # 生产=服务注册所得 API_…；沙箱=api_mock_service_id
    SKILLPAY_SELLER_NAME: str = "iPDFToo"
    SKILLPAY_AMOUNT: str = "0.01"  # 三处一致约束：支付宝登记价=账单 amount=SkillHub 展示价
    SKILLPAY_PAY_BEFORE_MINUTES: int = 15


_settings_cls = Settings
settings = (
    _settings_cls(_env_file=_ENV_FILE_OVERRIDE) if _ENV_FILE_OVERRIDE else _settings_cls()
)

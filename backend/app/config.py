from pydantic_settings import BaseSettings
from functools import lru_cache

# 哨兵默认值：仅为启动校验给出明确报错，任何环境都禁止实际使用（issue #255）
INSECURE_DEFAULT_SECRET_KEY = "your-secret-key-change-in-production"


class Settings(BaseSettings):
    # Database
    db_host: str = "localhost"
    db_port: int = 3306
    db_user: str = "root"
    db_password: str = ""
    db_name: str = "investring"
    database_url: str = ""
    
    # Security
    secret_key: str = INSECURE_DEFAULT_SECRET_KEY
    token_expire_days: int = 7
    
    # Tushare API
    tushare_token: str = ""
    tushare_rate_interval: float = 0.5
    tushare_max_retries: int = 3
    tushare_rate_limit_backoff: str = "10,30,60"

    # AkShare API
    akshare_enabled: bool = False
    akshare_rate_interval: float = 1.0
    akshare_max_retries: int = 3

    # 后台线程池
    sync_worker_count: int = 2

    # APScheduler
    scheduler_enabled: bool = True
    scheduler_cron_daily: str = "0 7 * * *"
    scheduler_cron_snapshot: str = "30 7 * * *"
    scheduler_jobstore_table: str = "apscheduler_jobs"

    # 业务时区（#746）：调度触发与 business_today()/business_now() 共用的单一来源，
    # 与进程/容器时区解耦
    timezone: str = "Asia/Shanghai"

    # 产品列表收益排序摘要的进程内结果缓存（#1077）。
    # 总开关：False 时读侧包装器完全旁路（不读 app_cache_version、不缓存、不 deepcopy），
    # 行为与缓存上线前逐字一致，作为应急回滚开关。
    product_summary_cache_enabled: bool = True
    # 条目 TTL 兜底秒数：版本号是主失效机制，TTL 只兜底未知写入路径/DBA 直改/漏埋点；
    # <=0 表示不保留条目（每次请求重算，仅版本失效语义仍在）。
    product_summary_cache_ttl_seconds: int = 300
    # 每个 uvicorn worker 进程的 LRU 条目上限（运行期只读入，调整后需重启/重建生效）。
    product_summary_cache_max_entries: int = 128

    # Application
    app_name: str = "InvestRing"
    debug: bool = True
    # 日志级别；空 = 由 debug 推导（True→DEBUG / False→INFO），显式设置则覆盖（issue #404）
    log_level: str = ""
    
    class Config:
        env_file = ".env"
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if self.secret_key == INSECURE_DEFAULT_SECRET_KEY:
            raise RuntimeError(
                "SECRET_KEY 仍为默认占位值，拒绝启动（issue #255）。"
                "请生成随机强密钥（≥32 字节，如 `openssl rand -hex 32`）"
                "并写入 backend/.env 的 SECRET_KEY 或环境变量"
            )
        if not self.database_url:
            self.database_url = f"mysql+pymysql://{self.db_user}:{self.db_password}@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"


@lru_cache()
def get_settings() -> Settings:
    return Settings()
